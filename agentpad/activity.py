"""Finished tool calls per chat, exactly as adapters reported them.

Nothing here outlives the last connection that reported the chat. Several
windows can report the same call; it counts once.
"""
from collections import deque
from dataclasses import dataclass, field

from .protocol import Event, SessionKey

HISTORY = 8
REMEMBERED = 64  # finished call ids kept to recognize a second window's report


@dataclass(slots=True)
class _Chat:
    connections: set[int] = field(default_factory=set)
    done: dict[str, int] = field(default_factory=dict)  # finished id -> connection that reported it
    history: deque[str] = field(default_factory=lambda: deque(maxlen=HISTORY))


class Activity:
    def __init__(self):
        self._chats: dict[SessionKey, _Chat] = {}

    def history(self, key: SessionKey) -> list[str]:
        """Outcomes of up to eight finished calls, newest last."""
        chat = self._chats.get(key)
        return list(chat.history) if chat else []

    def apply(self, event: Event) -> None:
        connection, data = event.connection, event.data
        if event.type == 'disconnect':
            self._keep_only(connection, ())
            return
        if event.type == 'snapshot':
            keys = {event.key_for(row['storedId']) for row in data['sessions']}
            self._keep_only(connection, keys)
            for key in keys:
                self._chats.setdefault(key, _Chat()).connections.add(connection)
            return
        if event.key is None:
            return
        chat = self._chats.setdefault(event.key, _Chat())
        chat.connections.add(connection)
        if event.type == 'tool.start' and chat.done.get(data['toolId']) == connection:
            del chat.done[data['toolId']]  # some models reuse ids
        elif event.type == 'tool.complete':
            self._finish(chat, connection, data['toolId'], data['outcome'])

    def _finish(self, chat, connection, tool_id, outcome):
        if tool_id in chat.done:
            return
        chat.done[tool_id] = connection
        if len(chat.done) > REMEMBERED:
            del chat.done[next(iter(chat.done))]
        chat.history.append(outcome)

    def _keep_only(self, connection, keys):
        for key, chat in list(self._chats.items()):
            if key in keys or connection not in chat.connections:
                continue
            chat.connections.remove(connection)
            if not chat.connections:
                del self._chats[key]
