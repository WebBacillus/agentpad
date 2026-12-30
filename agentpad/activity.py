"""Tool calls and context usage per chat, exactly as adapters reported them.

Nothing here survives the connection that reported it. Several windows can
report the same chat, so calls are kept per connection and counted once.
"""
from collections import deque
from dataclasses import dataclass, field

from .protocol import Event, SessionKey

HISTORY = 8
REMEMBERED = 64  # finished call ids kept to recognize a second window's report

KINDS = {
    'read': ('read_file', 'search_files', 'session_search', 'skill_view', 'skills_list', 'vision_analyze',
             'video_analyze', 'read_terminal', 'read_window_below'),
    'write': ('write_file', 'patch', 'skill_manage', 'memory'),
    'terminal': ('terminal', 'execute_code', 'process_manage'),
    'web': ('web_search', 'web_extract', 'drive_preview'),
    'subagents': ('delegate_task',),
}
_KIND_OF = {name: kind for kind, names in KINDS.items() for name in names}
_WEB_PREFIXES = ('browser_', 'mcp__playwright__')


def kind_of(tool: str) -> str | None:
    return _KIND_OF.get(tool) or ('web' if tool.startswith(_WEB_PREFIXES) else None)


@dataclass(slots=True)
class _Chat:
    calls: dict[int, dict[str, str]] = field(default_factory=dict)  # connection -> running id -> tool
    usage: dict[int, tuple[int, int]] = field(default_factory=dict)  # connection -> used, max; latest last
    done: dict[str, int] = field(default_factory=dict)  # finished id -> connection that reported it
    history: deque[str] = field(default_factory=lambda: deque(maxlen=HISTORY))


class Activity:
    def __init__(self):
        self._chats: dict[SessionKey, _Chat] = {}

    def running(self, key: SessionKey) -> list[str]:
        """Names of the tools running now."""
        chat = self._chats.get(key)
        return [name for calls in chat.calls.values() for name in calls.values()] if chat else []

    def history(self, key: SessionKey) -> list[str]:
        """Outcomes of up to eight finished calls, newest last."""
        chat = self._chats.get(key)
        return list(chat.history) if chat else []

    def usage(self, key: SessionKey) -> tuple[int, int] | None:
        """Latest measured context tokens in use and the window size."""
        chat = self._chats.get(key)
        return next(reversed(chat.usage.values()), None) if chat else None

    def apply(self, event: Event) -> None:
        connection, data = event.connection, event.data
        if event.type == 'disconnect':
            self._keep_only(connection, ())
            return
        if event.type == 'snapshot':
            rows = {event.key_for(row['storedId']): row for row in data['sessions']}
            self._keep_only(connection, rows)
            for key, row in rows.items():
                chat = self._chats.setdefault(key, _Chat())
                chat.calls[connection] = {}  # calls may have ended unseen
                self._measure(chat, connection, row)
            return
        if event.key is None:
            return
        chat = self._chats.setdefault(event.key, _Chat())
        calls = chat.calls.setdefault(connection, {})
        match event.type:
            case 'message.start' | 'message.complete':
                calls.clear()
            case 'working' if not data['busy']:
                calls.clear()
            case 'usage':
                self._measure(chat, connection, data)
            case 'tool.start':
                if chat.done.get(data['toolId'], connection) == connection:
                    chat.done.pop(data['toolId'], None)  # some models reuse ids
                    calls[data['toolId']] = data['name']
            case 'tool.complete':
                self._finish(chat, connection, data['toolId'], data['outcome'])

    def _finish(self, chat, connection, tool_id, outcome):
        for calls in chat.calls.values():
            calls.pop(tool_id, None)
        if tool_id in chat.done:
            return
        chat.done[tool_id] = connection
        if len(chat.done) > REMEMBERED:
            del chat.done[next(iter(chat.done))]
        chat.history.append(outcome)

    def _measure(self, chat, connection, data):
        chat.usage.pop(connection, None)
        if data['max'] is not None:
            chat.usage[connection] = data['used'], data['max']

    def _keep_only(self, connection, keys):
        for key, chat in list(self._chats.items()):
            if key in keys or connection not in chat.calls:
                continue
            del chat.calls[connection]
            chat.usage.pop(connection, None)
            if not chat.calls:
                del self._chats[key]
