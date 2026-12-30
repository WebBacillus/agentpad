"""Account limits: reading them, ageing them, and drawing two rows for each."""
import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from agentpad.activity import Activity
from agentpad.limits import Limits, Reading, fetch, parse, watch
from agentpad.roster import Roster
from agentpad.views import AMBER, GREEN, OFF, RED, YELLOW, View, flashing, render

NOW = datetime(2026, 12, 30, 9, 45, tzinfo=UTC)
CLAUDE = {'Current session': (14.0, '2026-12-30T14:00:00+00:00'), 'Current week': (6.0, '2026-12-31T15:00:00+00:00')}
CODEX = {'Session': (72.0, '2026-12-30T12:41:30+00:00'), 'Weekly': (27.0, '2027-01-06T02:40:19+00:00')}


def report(windows):
    return json.dumps({'windows': [{'label': label, 'used_percent': used, 'resets_at': resets}
                                   for label, (used, resets) in windows.items()]})


def grid(readings):
    return render(Roster(), Activity(), 0, View.LIMITS, False, limits=readings).grid


def bar(color, lit):
    return (color,) * lit + (OFF,) * (8 - lit)


def loaded():
    limits = Limits()
    limits.update('anthropic', parse('anthropic', report(CLAUDE)), NOW)
    limits.update('openai-codex', parse('openai-codex', report(CODEX)), NOW)
    return limits


def test_agreed_layout():
    assert grid(loaded().current(NOW)) == (
        bar(GREEN, 7), bar(YELLOW, 5), bar(GREEN, 8), bar(YELLOW, 2),
        bar(AMBER, 3), bar(YELLOW, 3), bar(GREEN, 6), bar(YELLOW, 7))


@pytest.mark.parametrize('left, expected', [
    (100, bar(GREEN, 8)), (50.1, bar(GREEN, 5)), (50, bar(AMBER, 4)), (20, bar(AMBER, 2)),
    (19.9, bar(RED, 2)), (0.1, bar(RED, 1)), (0, bar(flashing(RED), 1))])
def test_left_bar(left, expected):
    assert grid((Reading(left, None), None, None, None))[:2] == (expected, bar(OFF, 0))


def test_reset_bar_counts_down():
    limits = loaded()
    assert grid(limits.current(NOW + timedelta(minutes=10)))[4 + 1] == bar(YELLOW, 3)
    for hour, minute, squares in ((12, 59, 2), (13, 0, 1), (13, 59, 1)):
        at = datetime(2026, 12, 30, hour, minute, tzinfo=UTC)
        limits.update('anthropic', parse('anthropic', report(CLAUDE)), at)
        assert grid(limits.current(at))[1] == bar(YELLOW, squares)
    assert Reading(50, 9).squares == 8


def test_old_reading_goes_dark_after_one_missed_update():
    limits = loaded()
    assert limits.current(NOW + timedelta(minutes=10))[0]
    assert limits.current(NOW + timedelta(minutes=12)) == (None,) * 4


def test_reading_from_before_a_reset_goes_dark_alone():
    limits = Limits()
    windows = {**CLAUDE, 'Current session': (90.0, (NOW + timedelta(minutes=2)).isoformat())}
    limits.update('anthropic', parse('anthropic', report(windows)), NOW)
    assert limits.current(NOW)[0]
    after = limits.current(NOW + timedelta(minutes=2))
    assert after[0] is None and after[1]


def test_one_account_never_fills_the_other():
    limits = Limits()
    limits.update('openai-codex', parse('openai-codex', report(CODEX)), NOW)
    assert grid(limits.current(NOW))[:4] == ((OFF,) * 8,) * 4


def test_missing_pieces_stay_dark():
    first, second = parse('anthropic', report({'Current session': (0.0, None), 'Opus week': (90.0, None)}))
    assert (first.left, first.resets_at, second) == (100, None, None)
    assert parse('anthropic', report({'Current session': (None, None)})) == (None, None)
    assert parse('anthropic', report({'Current session': (130.0, None)}))[0].left == 0


@pytest.mark.parametrize('text', [
    '', '[]', '{}', '{"windows": [1]}', '{"windows": 3}', report({'Current session': ('x', None)}),
    report({'Current session': (True, None)}), report({'Current session': (float('nan'), None)}),
    report({'Current session': (1.0, 'soon')}), report({'Current session': (1.0, '2026-12-30T14:00:00')}),
    report({'Current session': (1.0, 5)})])
def test_unreadable_report_is_rejected(text):
    with pytest.raises(ValueError):
        parse('anthropic', text)


def hermes(tmp_path, monkeypatch, script):
    path = tmp_path / 'hermes'
    path.write_text('#!/bin/sh\n' + script)
    path.chmod(0o700)
    monkeypatch.setenv('PATH', f'{tmp_path}:/usr/bin:/bin')


def test_fetch_asks_hermes_for_one_provider(tmp_path, monkeypatch):
    hermes(tmp_path, monkeypatch, 'echo "$@"')
    assert asyncio.run(fetch('anthropic')).split() == ['usage', '--provider', 'anthropic', '--json']


def test_fetch_failure_and_missing_hermes_are_os_errors(tmp_path, monkeypatch):
    hermes(tmp_path, monkeypatch, 'exit 1')
    with pytest.raises(OSError):
        asyncio.run(fetch('anthropic'))
    monkeypatch.setenv('PATH', '/nonexistent')
    monkeypatch.setenv('HOME', str(tmp_path / 'nobody'))
    with pytest.raises(OSError):
        asyncio.run(fetch('anthropic'))


def test_slow_hermes_is_stopped(tmp_path, monkeypatch):
    hermes(tmp_path, monkeypatch, f'echo $$ > {tmp_path}/pid; exec sleep 30')
    with pytest.raises(TimeoutError):
        asyncio.run(fetch('anthropic', timeout=0.3))
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / 'pid').read_text()), 0)


def test_watch_refreshes_on_schedule_and_survives_failures():
    async def main():
        limits, asked, painted, clock = Limits(), [], [], [NOW]

        async def read(provider):
            asked.append(provider)
            if provider == 'anthropic':
                raise OSError('no')
            return report(CODEX)

        async def tick(seconds):
            clock[0] += timedelta(seconds=seconds)
            if clock[0] >= NOW + timedelta(minutes=6):
                raise asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await watch(limits, lambda: painted.append(clock[0]), read, now=lambda: clock[0], sleep=tick)
        assert asked == ['anthropic', 'openai-codex'] * 2
        assert len(set(painted)) == 6  # every minute
        assert limits.current(clock[0])[0] is None and limits.current(clock[0])[2].left == 28
    asyncio.run(main())
