"""Pure-Python call session, voting, and cooldown state management."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

CHOICES: list[tuple[str, str]] = [
    ("now", "① 今すぐ(15分以内)"),
    ("later", "② 15分〜1時間後"),
    ("much_later", "③ 1〜3時間後"),
    ("long_later", "④ 3時間以上後 / 厳しい"),
]

VALID_CHOICE_KEYS: frozenset[str] = frozenset(key for key, _ in CHOICES)


def _empty_votes() -> dict[str, set[str]]:
    return {key: set() for key, _ in CHOICES}


@dataclass
class CallSession:
    guild_id: int
    vc_id: int
    text_channel_id: int
    message_id: int
    started_by_name: str
    started_at: float
    votes: dict[str, set[str]] = field(default_factory=_empty_votes)
    ended: bool = False


class CallManager:
    """Manages active VC call sessions isolated by (guild_id, vc_id)."""

    def __init__(self) -> None:
        self.active_calls: dict[tuple[int, int], CallSession] = {}
        self.sessions_by_message: dict[int, CallSession] = {}
        self.last_notified: dict[tuple[int, int], float] = {}

    def is_on_cooldown(
        self,
        guild_id: int,
        vc_id: int,
        cooldown_seconds: int,
        now: float | None = None,
    ) -> bool:
        if cooldown_seconds <= 0:
            return False
        current = time.time() if now is None else now
        last = self.last_notified.get((guild_id, vc_id))
        if last is None:
            return False
        return (current - last) < cooldown_seconds

    def mark_notified(
        self,
        guild_id: int,
        vc_id: int,
        now: float | None = None,
    ) -> None:
        current = time.time() if now is None else now
        self.last_notified[(guild_id, vc_id)] = current

    def start_session(
        self,
        guild_id: int,
        vc_id: int,
        text_channel_id: int,
        message_id: int,
        started_by_name: str,
        started_at: float | None = None,
    ) -> CallSession:
        key = (guild_id, vc_id)
        old = self.active_calls.pop(key, None)
        if old is not None:
            old.ended = True
            self.sessions_by_message.pop(old.message_id, None)

        ts = time.time() if started_at is None else started_at
        session = CallSession(
            guild_id=guild_id,
            vc_id=vc_id,
            text_channel_id=text_channel_id,
            message_id=message_id,
            started_by_name=started_by_name,
            started_at=ts,
        )
        self.active_calls[key] = session
        self.sessions_by_message[message_id] = session
        return session

    def get_session_by_message(self, message_id: int) -> CallSession | None:
        return self.sessions_by_message.get(message_id)

    def get_active_session(self, guild_id: int, vc_id: int) -> CallSession | None:
        return self.active_calls.get((guild_id, vc_id))

    def register_vote(
        self,
        message_id: int,
        user_mention: str,
        choice_key: str,
    ) -> CallSession | None:
        if choice_key not in VALID_CHOICE_KEYS:
            raise ValueError(f"Unknown choice key: {choice_key}")
        session = self.sessions_by_message.get(message_id)
        if session is None or session.ended:
            return None
        for voters in session.votes.values():
            voters.discard(user_mention)
        session.votes.setdefault(choice_key, set()).add(user_mention)
        return session

    def cancel_vote(
        self,
        message_id: int,
        user_mention: str,
    ) -> CallSession | None:
        session = self.sessions_by_message.get(message_id)
        if session is None or session.ended:
            return None
        for voters in session.votes.values():
            voters.discard(user_mention)
        return session

    def end_session(self, guild_id: int, vc_id: int) -> CallSession | None:
        session = self.active_calls.pop((guild_id, vc_id), None)
        if session is None:
            return None
        session.ended = True
        self.sessions_by_message.pop(session.message_id, None)
        return session
