import pytest

from agentpad.activity import Activity
from agentpad.protocol import Event
from agentpad.roster import Roster
from agentpad.views import AMBER, DIM_GREEN, GREEN, OFF, RED, YELLOW, View, flashing, render


class Desk:
    def __init__(self):
        self.roster, self.activity = Roster(), Activity()

    def send(self, kind, name='a', conn=1, /, **data):
        event = Event(kind, 'hermes', 'default', name, data, connection=conn)
        self.roster.apply(event)
        self.activity.apply(event)

    def snapshot(self, *names, conn=1, busy=False, usage=(None, None), focused=None):
        rows = [{'storedId': n, 'busy': busy, 'waiting': False, 'used': usage[0], 'max': usage[1]} for n in names]
        self.send('snapshot', None, conn, sessions=rows, focused=focused, visible=False)

    def start(self, name='a', conn=1):
        self.send('message.start', name, conn)
        self.send('working', name, conn, busy=True)

    def finish(self, name='a', outcome='success', conn=1):
        self.send('message.complete', name, conn, outcome=outcome)
        self.send('working', name, conn, busy=False)

    def call(self, tool_id, name='terminal', chat='a', conn=1):
        self.send('tool.start', chat, conn, toolId=tool_id, name=name)

    def done(self, tool_id, outcome='success', chat='a', conn=1):
        self.send('tool.complete', chat, conn, toolId=tool_id, outcome=outcome)

    def frame(self, view=View.HOME, page=0, pin_held=False):
        return render(self.roster, self.activity, page, view, pin_held)

    def history(self, row=0):
        return list(self.frame(View.HISTORY).grid[row])


@pytest.fixture
def desk():
    return Desk()


def test_empty_frame_is_complete_and_dark(desk):
    frame = desk.frame()
    assert frame.grid == ((OFF,) * 8,) * 8
    assert frame.side == (OFF,) * 8
    assert frame.top == (GREEN, *(OFF,) * 7)


# --- Home -------------------------------------------------------------------

def test_home_grid_stays_dark_while_chats_work_wait_and_fail(desk):
    for name in 'abc':
        desk.start(name)
        desk.call('1', chat=name)
        desk.done('1', chat=name)
        desk.call('2', chat=name)
    desk.send('waiting', 'b', waiting=True)
    desk.finish('c', 'failure')
    assert desk.frame().grid == ((OFF,) * 8,) * 8
    assert desk.frame().side[:3] == (flashing(GREEN), flashing(AMBER), RED)


def test_failed_tool_is_not_a_failed_chat(desk):
    desk.start()
    desk.call('1')
    desk.done('1', 'failure')
    assert desk.frame().side[0] == flashing(GREEN)


# --- History ----------------------------------------------------------------

def test_history_keeps_failure_then_recovery_newest_on_the_right(desk):
    desk.start()
    for tool_id, outcome in enumerate(['cancelled', 'unknown', 'failure', 'success']):
        desk.call(str(tool_id))
        desk.done(str(tool_id), outcome)
    assert desk.history() == [OFF] * 4 + [AMBER, YELLOW, RED, GREEN]


def test_history_rolls_over_at_eight_and_survives_the_turn(desk):
    desk.start()
    for i in range(10):
        desk.call(str(i))
        desk.done(str(i), 'failure' if i < 3 else 'success')
    desk.finish()
    assert desk.history() == [RED] + [GREEN] * 7


def test_history_follows_completion_order(desk):
    desk.start()
    desk.call('1')
    desk.call('2')
    desk.done('2', 'failure')
    desk.done('1')
    assert desk.history()[-2:] == [RED, GREEN]


def test_two_windows_reporting_one_call_count_once(desk):
    for conn in (1, 2):
        desk.start(conn=conn)
    desk.call('1')
    desk.call('1', conn=2)
    desk.done('1')
    desk.done('1', conn=2)
    desk.call('2')
    desk.done('2', 'failure')
    desk.call('2', conn=2)
    desk.done('2', 'failure', conn=2)
    assert desk.history()[-3:] == [OFF, GREEN, RED]


def test_reused_call_id_counts_again(desk):
    desk.start()
    for _ in range(2):
        desk.call('call_0')
        desk.done('call_0')
    assert desk.history()[-3:] == [OFF, GREEN, GREEN]


# --- losing the connection ----------------------------------------------------

def test_disconnect_leaves_nothing_stale(desk):
    desk.start()
    desk.call('1')
    desk.done('1')
    desk.call('2')
    desk.send('disconnect', None)
    for view in View:
        assert desk.frame(view).grid[0] == (OFF,) * 8
    assert desk.frame().side[0] is OFF
    desk.snapshot('a', conn=2, busy=True)
    assert desk.history() == [OFF] * 8


def test_losing_one_window_keeps_what_the_other_reported(desk):
    for conn in (1, 2):
        desk.start(conn=conn)
        desk.call('1', conn=conn)
        desk.done('1', conn=conn)
    desk.send('disconnect', None, 2)
    assert desk.history()[-2:] == [OFF, GREEN]


def test_fresh_snapshot_keeps_finished_calls(desk):
    desk.start()
    desk.call('1')
    desk.done('1')
    desk.call('2')
    desk.snapshot('a', busy=True, usage=(100, 800))
    assert desk.history()[-1] == GREEN


# --- side, top and pin overlay ------------------------------------------------

def test_side_colors(desk):
    for name in 'abcdefg':
        desk.start(name, conn=2 if name == 'g' else 1)
    desk.finish('a', 'failure')
    desk.send('waiting', 'b', waiting=True)
    desk.finish('d')
    desk.send('working', 'e', busy=False)
    desk.finish('f')
    desk.send('focus', 'f', visible=True)
    desk.send('disconnect', None, 2)
    assert desk.frame().side == (RED, flashing(AMBER), flashing(GREEN), YELLOW, AMBER, DIM_GREEN, OFF, OFF)


def test_top_shows_view_and_available_pages(desk):
    for name in 'abcdefghijklmnopq':
        desk.start(name)
    assert desk.frame(View.HISTORY, 0).top == (OFF, GREEN, OFF, OFF, DIM_GREEN, OFF, OFF, OFF)
    assert desk.frame(View.LIMITS, 1).top == (OFF, OFF, GREEN, DIM_GREEN, DIM_GREEN, OFF, OFF, OFF)
    assert desk.frame(View.HOME, 2).top[3:5] == (DIM_GREEN, OFF)


def test_page_buttons_flash_for_attention_elsewhere(desk):
    for name in 'abcdefghijklmnopq':
        desk.start(name)
    desk.finish('b')
    assert desk.frame(page=1).top[3:5] == (DIM_GREEN, DIM_GREEN)
    desk.send('waiting', 'a', waiting=True)
    desk.finish('q', 'failure')
    assert desk.frame(page=1).top[3:5] == (flashing(AMBER), flashing(RED))
    desk.finish('c', 'failure')
    assert desk.frame(page=1).top[3] == flashing(RED)
    assert desk.frame(page=0).top[3] is OFF


@pytest.mark.parametrize('view', View)
def test_pin_overlay_replaces_the_grid_only(desk, view):
    desk.start('a')
    desk.start('b')
    desk.roster.toggle_pin(0, 1)
    before, held = desk.frame(view), desk.frame(view, pin_held=True)
    assert held.grid == ((OFF,) * 8, (AMBER,) * 8, *((OFF,) * 8,) * 6)
    assert held.side == before.side
    assert held.top == (*before.top[:5], AMBER, OFF, OFF)


def test_offline_pin_is_visible_in_the_overlay(desk):
    desk.start('a')
    desk.roster.toggle_pin(0, 0)
    desk.send('disconnect', None)
    assert desk.frame(pin_held=True).grid[0] == (AMBER,) * 8


def test_remove_overlay_marks_only_removable_rows(desk):
    desk.start('a')
    desk.start('b')
    desk.finish('b')
    before = desk.frame()
    held = render(desk.roster, desk.activity, 0, View.HOME, False, True)
    assert held.grid == ((OFF,) * 8, (RED,) * 8, *((OFF,) * 8,) * 6)
    assert held.side == before.side
    assert held.top == (*before.top[:6], RED, OFF)
    both = render(desk.roster, desk.activity, 0, View.HOME, True, True)
    assert both.grid == desk.frame(pin_held=True).grid
