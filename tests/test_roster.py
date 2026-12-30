import json
import stat

import pytest

from agentpad.pins import PinStore
from agentpad.protocol import Event
from agentpad.roster import Roster, Status


def key(name):
    return 'hermes', 'default', name


class Desk:
    """Drives a real roster with the events the bridge would deliver."""

    def __init__(self, pins=None):
        self.roster = Roster(pins)

    def send(self, kind, name=None, conn=1, **data):
        self.roster.apply(Event(kind, 'hermes', 'default', name, data, connection=conn))

    def snapshot(self, *rows, focused=None, visible=False, conn=1):
        sessions = [{'storedId': n, 'busy': 'busy' in flags, 'waiting': 'waiting' in flags, 'used': None, 'max': None}
                    for n, *flags in rows]
        self.send('snapshot', conn=conn, sessions=sessions, focused=focused, visible=visible)

    def start(self, name, conn=1):
        self.send('message.start', name, conn)
        self.send('working', name, conn, busy=True)

    def finish(self, name, outcome='success', conn=1):
        self.send('message.complete', name, conn, outcome=outcome)
        self.send('working', name, conn, busy=False)

    def look(self, name, conn=1):
        self.send('focus', name, conn, visible=True)

    def look_away(self, name, conn=1):
        self.send('focus', name, conn, visible=False)

    def visit(self, *names):
        for name in names:
            self.look(name)
            self.look_away(name)

    def drop(self, conn=1):
        self.roster.apply(Event('disconnect', connection=conn))

    def status(self, name):
        return next(r.status for r in self.rows() if r.key == key(name))

    def rows(self):
        found = [self.roster.row(p, r) for p in range(self.roster.pages) for r in range(8)]
        return [row for row in found if row]

    def names(self, page=0):
        return [row and row.key[2] for row in (self.roster.row(page, r) for r in range(8))]


EIGHT = 'abcdefgh'


# --- rows -----------------------------------------------------------------

def test_ninth_protected_chat_goes_to_the_next_page():
    desk = Desk()
    for name in EIGHT + 'i':
        desk.start(name)
    assert desk.names() == list(EIGHT)
    assert desk.roster.target(1, 0) == key('i')
    assert desk.roster.pages == 2


def test_least_recently_used_idle_row_is_reused_without_moving_others():
    desk = Desk()
    desk.visit(*EIGHT)
    desk.visit('a')
    desk.start('b')
    desk.start('i')
    assert desk.names() == ['a', 'b', 'i', *'defgh']


@pytest.mark.parametrize('protect', [
    lambda d: d.start('a'),
    lambda d: d.send('waiting', 'a', waiting=True),
    lambda d: (d.start('a'), d.finish('a')),
    lambda d: (d.start('a'), d.finish('a', 'failure')),
    lambda d: d.roster.toggle_pin(0, 0),
    lambda d: d.look('a', conn=2),
])
def test_rows_that_matter_are_never_reused(protect):
    desk = Desk()
    desk.visit(*EIGHT)
    protect(desk)
    desk.visit(*'bcdefgh')
    desk.start('i')
    assert desk.names() == ['a', 'i', *'cdefgh']


def test_free_slot_is_used_before_an_idle_row():
    desk = Desk()
    desk.visit(*EIGHT)
    desk.roster.toggle_pin(0, 5)
    desk.drop()
    desk.roster.toggle_pin(0, 5)  # unpinning an unavailable chat clears its row
    assert desk.names()[5] is None
    desk.start('i')
    assert desk.names() == [*'abcde', 'i', *'gh']


def test_background_noise_does_not_claim_a_row():
    desk = Desk()
    desk.send('usage', 'a', used=1, max=2)
    desk.send('working', 'a', busy=False)
    desk.send('tool.complete', 'a', toolId='t', outcome='success')
    desk.look_away('a')
    desk.snapshot(['old'], ['older'])
    assert desk.rows() == []


def test_snapshot_brings_in_active_and_selected_chats_only():
    desk = Desk()
    desk.snapshot(['old'], ['run', 'busy'], ['ask', 'waiting'], ['here'], focused='here')
    assert desk.names()[:4] == ['run', 'ask', 'here', None]


def test_empty_positions_have_no_target():
    roster = Desk().roster
    assert roster.target(0, 0) is None
    assert roster.target(9, 7) is None
    roster.toggle_pin(0, 0)
    assert roster.pages == 1


# --- attention ------------------------------------------------------------

def test_result_stays_until_seen():
    desk = Desk()
    desk.start('a')
    assert desk.status('a') is Status.WORKING
    desk.finish('a')
    desk.look_away('a')
    assert desk.status('a') is Status.DONE
    desk.look('a')
    assert desk.status('a') is Status.IDLE


def test_result_is_already_seen_when_watching():
    desk = Desk()
    desk.look('a')
    desk.start('a')
    desk.finish('a')
    assert desk.status('a') is Status.IDLE


@pytest.mark.parametrize('leave', [
    lambda d: d.look_away('a'),
    lambda d: d.look('b'),
    lambda d: d.drop(),
])
def test_result_after_leaving_is_not_seen(leave):
    desk = Desk()
    desk.look('a')
    desk.start('a')
    desk.start('a', conn=2)
    leave(desk)
    desk.finish('a', conn=2)
    assert desk.status('a') is Status.DONE


def test_opening_does_not_answer_a_request():
    desk = Desk()
    desk.start('a')
    desk.send('waiting', 'a', waiting=True)
    desk.look('a')
    assert desk.status('a') is Status.WAITING
    desk.send('waiting', 'a', waiting=False)
    assert desk.status('a') is Status.WORKING


def test_failure_becomes_idle_when_reviewed_and_a_new_turn_replaces_it():
    desk = Desk()
    desk.start('a')
    desk.finish('a', 'failure')
    assert desk.status('a') is Status.FAILED
    desk.start('a')
    assert desk.status('a') is Status.WORKING
    desk.finish('a', 'failure')
    desk.look('a')
    assert desk.status('a') is Status.IDLE


def test_real_outcome_wins_in_either_event_order():
    desk = Desk()
    desk.start('a')
    desk.send('working', 'a', busy=False)
    assert desk.status('a') is Status.UNKNOWN
    desk.send('message.complete', 'a', outcome='failure')
    assert desk.status('a') is Status.FAILED


def test_second_window_reporting_the_same_end_does_not_alert_again():
    desk = Desk()
    desk.start('a')
    desk.start('a', conn=2)
    desk.finish('a')
    desk.visit('a')
    desk.finish('a', conn=2)
    assert desk.status('a') is Status.IDLE


# --- losing the connection --------------------------------------------------

def test_lost_chat_goes_dark_in_place_and_can_be_asked_for():
    desk = Desk()
    desk.start('a')
    desk.send('waiting', 'a', waiting=True)
    desk.drop()
    assert desk.status('a') is Status.OFFLINE
    assert desk.roster.target(0, 0) == key('a')
    assert desk.names()[0] == 'a'


def test_turn_that_ended_while_disconnected_is_unknown_until_seen():
    desk = Desk()
    desk.start('a')
    desk.drop()
    desk.snapshot(['a'], conn=2)
    assert desk.status('a') is Status.UNKNOWN
    assert desk.roster.target(0, 0) == key('a')
    desk.look('a', conn=2)
    assert desk.status('a') is Status.IDLE


def test_reconnect_keeps_unseen_results_and_running_turns():
    desk = Desk()
    desk.start('a')
    desk.finish('a', 'failure')
    desk.start('b')
    desk.drop()
    desk.snapshot(['a'], ['b', 'busy'], conn=2)
    assert (desk.status('a'), desk.status('b')) == (Status.FAILED, Status.WORKING)


def test_losing_one_window_keeps_what_another_still_reports():
    desk = Desk()
    desk.start('a')
    desk.start('a', conn=2)
    desk.drop(1)
    assert desk.status('a') is Status.WORKING


def test_fresh_snapshot_replaces_what_that_window_said_before():
    desk = Desk()
    desk.start('a')
    desk.send('waiting', 'b', waiting=True)
    desk.snapshot(['b'])
    assert (desk.status('a'), desk.status('b')) == (Status.OFFLINE, Status.IDLE)


def test_new_chat_in_a_snapshot_cannot_take_the_row_of_a_returning_busy_chat():
    desk = Desk()
    desk.visit(*EIGHT)
    desk.drop()
    desk.snapshot(['new', 'busy'], ['a', 'busy'], *([n] for n in 'bcdefgh'), conn=2)
    assert desk.names() == ['a', 'new', *'cdefgh']


# --- pins -------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    return PinStore(tmp_path / 'state' / 'pins.json')


def test_pins_keep_their_position_after_a_restart(store):
    desk = Desk(store)
    desk.visit(*'abc')
    desk.roster.toggle_pin(0, 2)
    assert desk.roster.row(0, 2).pinned
    again = Desk(PinStore(store.path))
    assert again.names() == [None, None, 'c', None, None, None, None, None]
    assert again.status('c') is Status.OFFLINE
    again.snapshot(['c'])
    assert again.status('c') is Status.IDLE
    again.roster.toggle_pin(0, 2)
    assert Desk(PinStore(store.path)).names() == [None] * 8


def test_pin_on_a_later_page_survives(store):
    desk = Desk(store)
    for name in EIGHT + 'i':
        desk.start(name)
    desk.roster.toggle_pin(1, 0)
    again = Desk(PinStore(store.path))
    assert (again.roster.pages, again.names(1)[0]) == (2, 'i')


def test_only_pin_identities_are_stored_privately(store):
    desk = Desk(store)
    desk.start('a')
    desk.roster.toggle_pin(0, 0)
    assert json.loads(store.path.read_text()) == {
        'v': 1, 'pins': [{'slot': 0, 'adapter': 'hermes', 'profile': 'default', 'storedId': 'a'}]}
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert [p.name for p in store.path.parent.iterdir()] == ['pins.json']


@pytest.mark.parametrize('text', [
    'broken', '[]', '{"v": 2, "pins": []}', '{"v": 1, "pins": [{"slot": -1}]}',
    json.dumps({'v': 1, 'pins': [{'slot': s, 'adapter': 'h', 'profile': 'd', 'storedId': 'a'} for s in (0, 1)]}),
    json.dumps({'v': 1, 'pins': [{'slot': 0, 'adapter': 'h', 'profile': 'd', 'storedId': n} for n in 'ab']}),
    json.dumps({'v': 1, 'pins': [{'slot': 10**9, 'adapter': 'h', 'profile': 'd', 'storedId': 'a'}]}),
])
def test_unreadable_pins_are_set_aside_not_overwritten(store, text):
    store.path.parent.mkdir()
    store.path.write_text(text)
    assert Desk(store).rows() == []
    assert store.path.with_suffix('.invalid').read_text() == text


def test_failed_save_leaves_the_pin_unchanged(store):
    desk = Desk(store)
    desk.start('a')
    store.path.parent.write_text('a file where the folder should be')
    with pytest.raises(OSError):
        desk.roster.toggle_pin(0, 0)
    assert not desk.roster.row(0, 0).pinned


def test_pinned_chat_can_be_opened_before_hermes_knows_it_again(store):
    desk = Desk(store)
    desk.visit('a', 'b')
    desk.roster.toggle_pin(0, 0)
    again = Desk(PinStore(store.path))
    assert again.status('a') is Status.OFFLINE
    assert again.roster.target(0, 0) == key('a')
    assert again.roster.has(key('a'))
    assert not again.roster.has(key('b'))


def removable_desk(store):
    desk = Desk(store)
    desk.visit('a', 'b', 'c')
    return desk


def test_removed_row_leaves_a_gap_that_the_next_chat_fills(store):
    desk = removable_desk(store)
    desk.roster.remove(0, 1)
    assert [desk.roster.row(0, i) and desk.roster.row(0, i).key for i in range(3)] == [key('a'), None, key('c')]
    assert not desk.roster.has(key('b'))
    desk.visit('d')
    assert desk.roster.row(0, 1).key == key('d')


def test_removed_chat_returns_only_when_used_again(store):
    desk = removable_desk(store)
    desk.roster.remove(0, 0)
    for kind, data in (('focus', {'visible': False}), ('working', {'busy': False}), ('waiting', {'waiting': False}),
                       ('usage', {'used': 1, 'max': 2})):
        desk.roster.apply(Event(kind, 'hermes', 'default', 'a', data, connection=1))
        assert not desk.roster.has(key('a'))
    desk.roster.apply(Event('message.start', 'hermes', 'default', 'a', connection=1))
    assert desk.roster.row(0, 0).key == key('a')


def test_working_or_waiting_chat_is_not_removed(store):
    desk = removable_desk(store)
    desk.roster.apply(Event('message.start', 'hermes', 'default', 'a', connection=1))
    desk.roster.apply(Event('waiting', 'hermes', 'default', 'b', {'waiting': True}, connection=1))
    for row in (0, 1):
        assert not desk.roster.row(0, row).removable
        desk.roster.remove(0, row)
    assert desk.roster.has(key('a')) and desk.roster.has(key('b'))


def test_dark_row_is_removable_even_if_it_was_working(store):
    desk = removable_desk(store)
    desk.roster.apply(Event('message.start', 'hermes', 'default', 'a', connection=1))
    desk.roster.apply(Event('disconnect', connection=1))
    desk.roster.remove(0, 0)
    assert not desk.roster.has(key('a'))


def test_removing_a_pinned_chat_forgets_the_pin(store):
    desk = removable_desk(store)
    desk.roster.toggle_pin(0, 0)
    desk.roster.toggle_pin(0, 2)
    desk.roster.remove(0, 0)
    assert store.load() == {2: key('c')}


def test_removing_an_empty_row_does_nothing(store):
    roster = Roster(store)
    roster.remove(0, 0)
    roster.remove(9, 0)
    assert roster.row(0, 0) is None
