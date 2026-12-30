import pytest

from agentpad.activity import Activity
from agentpad.protocol import Event
from agentpad.roster import Roster
from agentpad.views import AMBER, DIM_GREEN, GREEN, OFF, RED, YELLOW, View, flashing, render

LIVE = ['generation', 'read', 'write', 'terminal', 'web', 'subagents', 'attention', 'error']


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

    def frame(self, view=View.LIVE, page=0, pin_held=False):
        return render(self.roster, self.activity, page, view, pin_held)

    def live(self, row=0):
        lights = self.frame().grid[row]
        return {name: light for name, light in zip(LIVE, lights, strict=True) if light is not OFF}

    def history(self, row=0):
        return list(self.frame(View.HISTORY).grid[row])

    def context(self, row=0):
        return list(self.frame(View.CONTEXT).grid[row])


@pytest.fixture
def desk():
    return Desk()


def test_empty_frame_is_complete_and_dark(desk):
    frame = desk.frame()
    assert frame.grid == ((OFF,) * 8,) * 8
    assert frame.side == (OFF,) * 8
    assert frame.top == (GREEN, *(OFF,) * 7)


# --- Live -------------------------------------------------------------------

@pytest.mark.parametrize('tool, column', [
    ('read_file', 'read'), ('search_files', 'read'), ('patch', 'write'), ('write_file', 'write'),
    ('terminal', 'terminal'), ('execute_code', 'terminal'), ('web_search', 'web'), ('browser_exec', 'web'),
    ('mcp__playwright__browser_click', 'web'), ('delegate_task', 'subagents'),
])
def test_running_tool_lights_its_column(desk, tool, column):
    desk.start()
    assert desk.live() == {'generation': GREEN}
    desk.call('1', tool)
    assert desk.live() == {column: GREEN}
    desk.done('1')
    assert desk.live() == {'generation': GREEN}


def test_overlapping_calls_may_end_in_any_order(desk):
    desk.start()
    desk.call('1', 'terminal')
    desk.call('2', 'terminal')
    desk.call('3', 'read_file')
    desk.done('1')
    assert desk.live() == {'terminal': GREEN, 'read': GREEN}
    desk.done('3')
    desk.done('2')
    assert desk.live() == {'generation': GREEN}


def test_unknown_tool_lights_no_column_but_counts_in_history(desk):
    desk.start()
    desk.call('1', 'something_new')
    assert desk.live() == {}
    desk.done('1')
    assert desk.history()[-1] == GREEN


def test_attention_and_error(desk):
    desk.start()
    desk.send('waiting', waiting=True)
    assert desk.live()['attention'] == flashing(AMBER)
    desk.finish(outcome='failure')
    desk.send('waiting', waiting=False)
    assert desk.live() == {'error': RED}


def test_failed_tool_is_not_a_failed_chat(desk):
    desk.start()
    desk.call('1')
    desk.done('1', 'failure')
    assert 'error' not in desk.live()
    assert desk.frame().side[0] == flashing(GREEN)


@pytest.mark.parametrize('end', [
    lambda d: d.finish(), lambda d: d.send('working', busy=False), lambda d: d.send('message.start')])
def test_turn_boundary_clears_calls_that_never_reported(desk, end):
    desk.start()
    desk.call('1', 'terminal')
    end(desk)
    assert 'terminal' not in desk.live()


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
    assert desk.live() == {'generation': GREEN}


def test_reused_call_id_counts_again(desk):
    desk.start()
    for _ in range(2):
        desk.call('call_0')
        desk.done('call_0')
    assert desk.history()[-3:] == [OFF, GREEN, GREEN]


# --- Context ----------------------------------------------------------------

@pytest.mark.parametrize('used, limit, lit', [
    (0, 800, 0), (1, 800, 1), (100, 800, 1), (101, 800, 2), (400, 800, 4), (600, 800, 6), (800, 800, 8), (999, 800, 8)])
def test_context_rounds_partial_cells_up(desk, used, limit, lit):
    desk.start()
    desk.send('usage', used=used, max=limit)
    colors = [GREEN] * 4 + [AMBER] * 2 + [RED] * 2
    assert desk.context() == colors[:lit] + [OFF] * (8 - lit)


def test_usage_stays_with_its_own_chat(desk):
    desk.start('a')
    desk.start('b')
    desk.send('usage', 'a', used=400, max=800)
    desk.send('focus', 'b', visible=True)
    assert desk.context(1) == [OFF] * 8
    desk.send('usage', 'a', used=None, max=None)
    assert desk.context(0) == [OFF] * 8


def test_window_without_a_measurement_does_not_erase_one(desk):
    desk.start()
    desk.send('usage', used=400, max=800)
    desk.snapshot('a', conn=2)
    assert desk.context().count(GREEN) == 4


def test_latest_window_measurement_wins_and_leaves_with_its_window(desk):
    for conn, used in ((1, 100), (2, 400)):
        desk.start(conn=conn)
        desk.send('usage', 'a', conn, used=used, max=800)
    assert desk.context().count(GREEN) == 4
    desk.send('disconnect', None, 2)
    assert desk.context().count(GREEN) == 1


# --- losing the connection ----------------------------------------------------

def test_disconnect_leaves_nothing_stale(desk):
    desk.start()
    desk.call('1')
    desk.done('1')
    desk.call('2')
    desk.send('usage', used=400, max=800)
    desk.send('disconnect', None)
    for view in View:
        assert desk.frame(view).grid[0] == (OFF,) * 8
    assert desk.frame().side[0] is OFF
    desk.snapshot('a', conn=2, busy=True)
    assert desk.live() == {'generation': GREEN}
    assert desk.history() == desk.context() == [OFF] * 8


def test_losing_one_window_keeps_what_the_other_reported(desk):
    for conn in (1, 2):
        desk.start(conn=conn)
        desk.call('1', conn=conn)
    desk.send('disconnect', None, 2)
    assert desk.live() == {'terminal': GREEN}


def test_fresh_snapshot_drops_calls_it_cannot_confirm(desk):
    desk.start()
    desk.call('1')
    desk.done('1')
    desk.call('2')
    desk.snapshot('a', busy=True, usage=(100, 800))
    assert desk.live() == {'generation': GREEN}
    assert desk.history()[-1] == GREEN
    assert desk.context()[0] == GREEN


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
    assert desk.frame(View.CONTEXT, 1).top == (OFF, OFF, GREEN, DIM_GREEN, DIM_GREEN, OFF, OFF, OFF)
    assert desk.frame(View.LIVE, 2).top[3:5] == (DIM_GREEN, OFF)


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
    held = render(desk.roster, desk.activity, 0, View.LIVE, False, True)
    assert held.grid == ((OFF,) * 8, (RED,) * 8, *((OFF,) * 8,) * 6)
    assert held.side == before.side
    assert held.top == (*before.top[:6], RED, OFF)
    both = render(desk.roster, desk.activity, 0, View.LIVE, True, True)
    assert both.grid == desk.frame(pin_held=True).grid
