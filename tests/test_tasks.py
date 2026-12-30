"""Blocked kanban tasks: reading boards, and what counts as seen."""
import asyncio
import json
import sqlite3

import pytest

from agentpad.tasks import Summary, Tasks, find_boards, read_board, watch

DAY = 86400
NOW = 1_800_000_000


def board(home, slug='default'):
    path = home / 'kanban.db' if slug == 'default' else home / 'kanban/boards' / slug / 'kanban.db'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT);
        CREATE TABLE IF NOT EXISTS task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, kind TEXT, created_at INTEGER);''')
    return db


def put(db, task, status, *kinds, at=NOW):
    with db:
        db.execute('INSERT OR REPLACE INTO tasks VALUES (?, ?, ?)', (task, f'Task {task}', status))
        for kind in kinds:
            db.execute('INSERT INTO task_events (task_id, kind, created_at) VALUES (?, ?, ?)', (task, kind, at))


@pytest.fixture
def home(tmp_path):
    return tmp_path / 'hermes'


def load(tasks, home, now=NOW):
    boards = find_boards(home)
    for name, path in boards.items():
        tasks.update(name, *read_board(name, path), now)
    tasks.keep(boards)


def titles(tasks):
    return [f'{t.board}:{t.title}' for t in tasks.waiting]


def test_only_stuck_tasks_count(home):
    db = board(home)
    put(db, 'blocked', 'blocked', 'created', 'blocked')
    put(db, 'gave-up', 'blocked', 'created', 'gave_up')
    put(db, 'looping', 'triage', 'created', 'blocked', 'unblocked', 'block_loop_detected', 'commented')
    put(db, 'new-idea', 'triage', 'created')
    put(db, 'moved-back', 'triage', 'block_loop_detected', 'status')
    for status in ('todo', 'ready', 'running', 'review', 'scheduled', 'done', 'archived'):
        put(db, status, status, 'created', 'blocked')
    _, found = read_board('default', home / 'kanban.db')
    assert {t.title for t in found} == {'Task blocked', 'Task gave-up', 'Task looping'}


def test_all_boards_are_found_but_not_archived_ones(home):
    for slug in ('default', 'work', '_archived/old'):
        board(home, slug)
    assert find_boards(home).keys() == {'default', 'work'}
    assert find_boards(home / 'missing') == {}


def test_reading_never_writes_or_creates(home, tmp_path):
    put(board(home), 'a', 'blocked', 'blocked')
    with pytest.raises(sqlite3.Error):
        read_board('x', tmp_path / 'missing.db')
    assert not (tmp_path / 'missing.db').exists()


def test_new_block_is_unseen_until_shown_and_again_when_it_repeats(home):
    db, tasks = board(home), Tasks()
    load(tasks, home)
    assert not tasks.waiting and not tasks.unseen and tasks.summary() == Summary(0, (), {})
    put(db, 'a', 'blocked', 'blocked')
    load(tasks, home)
    assert tasks.unseen
    tasks.shown(tasks.summary())
    assert titles(tasks) == ['default:Task a'] and not tasks.unseen
    put(db, 'a', 'blocked', 'commented')
    load(tasks, home)
    assert not tasks.unseen
    put(db, 'a', 'ready', 'unblocked')
    load(tasks, home)
    assert not tasks.waiting
    put(db, 'a', 'triage', 'block_loop_detected')
    load(tasks, home)
    assert tasks.unseen


def test_block_that_arrives_after_the_press_stays_unseen(home):
    db, tasks = board(home), Tasks()
    put(db, 'a', 'blocked', 'blocked')
    load(tasks, home)
    pressed = tasks.summary()
    put(db, 'b', 'blocked', 'blocked')
    load(tasks, home)
    tasks.shown(pressed)
    assert tasks.unseen


def test_first_run_flashes_only_for_the_last_day(home):
    put(board(home, 'old'), 'a', 'blocked', 'blocked', at=NOW - DAY - 1)
    tasks = Tasks()
    load(tasks, home)
    assert tasks.waiting and not tasks.unseen
    put(board(home, 'new'), 'b', 'blocked', 'blocked', at=NOW - DAY + 1)
    load(tasks, home)
    assert tasks.unseen


def test_unseen_block_does_not_become_seen_with_age_or_a_restart(home, tmp_path):
    path = tmp_path / 'state/tasks.json'
    put(board(home), 'a', 'blocked', 'blocked')
    load(Tasks(path), home)
    later = Tasks(path)
    load(later, home, NOW + 3 * DAY)
    assert later.unseen
    later.shown(later.summary())
    again = Tasks(path)
    load(again, home, NOW + 3 * DAY)
    assert again.waiting and not again.unseen
    assert 'Task' not in path.read_text()


def test_recreated_board_starts_over(home):
    tasks = Tasks()
    db = board(home)
    put(db, 'a', 'blocked', *['commented'] * 9, 'blocked')
    load(tasks, home)
    tasks.shown(tasks.summary())
    db.close()
    for file in home.glob('kanban.db*'):
        file.unlink()
    put(board(home), 'b', 'blocked', 'blocked')
    load(tasks, home)
    assert tasks.unseen


def test_removed_board_stops_waiting(home):
    put(board(home, 'gone'), 'a', 'blocked', 'blocked')
    tasks = Tasks()
    load(tasks, home)
    tasks.keep({})
    assert not tasks.waiting


@pytest.mark.parametrize('text', ['', '[]', '{"v": 2, "seen": {}}', '{"v": 1, "seen": {"a": "1"}}', '{"v": 1, "seen": 3}'])
def test_damaged_state_starts_over(tmp_path, text):
    path = tmp_path / 'tasks.json'
    path.write_text(text)
    assert Tasks(path).waiting == []


def test_failed_save_is_logged_and_still_counts_as_seen(home, tmp_path, caplog):
    put(board(home), 'a', 'blocked', 'blocked')
    (tmp_path / 'file').write_text('')
    tasks = Tasks(tmp_path / 'file/tasks.json')
    load(tasks, home)
    tasks.shown(tasks.summary())
    assert not tasks.unseen and 'save' in caplog.text


def test_summary_lists_the_newest_few(home):
    db, tasks = board(home), Tasks()
    for i in range(7):
        put(db, str(i), 'blocked', 'blocked', at=NOW + i)
    put(db, 'long', 'blocked', 'blocked', at=NOW + 9)
    with db:
        db.execute("UPDATE tasks SET title = ? WHERE id = 'long'", ('x' * 5000,))
    load(tasks, home)
    summary = tasks.summary()
    assert summary.total == 8 and len(summary.rows) == 5
    assert len(summary.rows[0]['title']) == 200
    assert summary.rows[1] == {'board': 'default', 'title': 'Task 6'}


def test_unreadable_board_keeps_its_last_state_and_is_logged_once(home, caplog):
    async def main():
        db, tasks, rounds = board(home, 'bad'), Tasks(), []
        put(db, 'secret-name', 'blocked', 'blocked')
        db.close()

        async def sleep(_):
            rounds.append(titles(tasks))
            if len(rounds) == 1:
                for file in (home / 'kanban/boards/bad').glob('kanban.db*'):
                    file.write_bytes(b'not a database' * 100)
                put(board(home, 'good'), 'b', 'blocked', 'blocked')
            if len(rounds) == 3:
                raise asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await watch(tasks, lambda: None, home, now=lambda: NOW, sleep=sleep)
        assert rounds[0] == ['bad:Task secret-name']
        assert sorted(rounds[2]) == ['bad:Task secret-name', 'good:Task b']
    asyncio.run(main())
    assert caplog.text.count('bad') == 1 and 'secret-name' not in caplog.text


def test_state_file_holds_only_positions(home, tmp_path):
    put(board(home), 'a', 'blocked', 'blocked')
    tasks = Tasks(tmp_path / 'tasks.json')
    load(tasks, home)
    tasks.shown(tasks.summary())
    assert json.loads((tmp_path / 'tasks.json').read_text()) == {'v': 1, 'seen': {'default': 1}}


def test_deleted_board_stops_counting_while_running(home):
    async def main():
        put(board(home, 'gone'), 'a', 'blocked', 'blocked')
        tasks, rounds = Tasks(), []

        async def sleep(_):
            rounds.append(titles(tasks))
            if len(rounds) == 2:
                raise asyncio.CancelledError
            (home / 'kanban/boards/gone').rename(home / 'archived')
        with pytest.raises(asyncio.CancelledError):
            await watch(tasks, lambda: None, home, now=lambda: NOW, sleep=sleep)
        assert rounds == [['gone:Task a'], []]
    asyncio.run(main())
