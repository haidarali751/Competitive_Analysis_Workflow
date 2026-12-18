"""StateMachine: legal transitions declared once, refused in one place.

The predecessor project assigned statuses ad hoc and grew a race where a slow
trigger overwrote a finished run. A transition table makes the illegal move
impossible to write by accident, and gives a single place to explain why each
edge exists.
"""
from __future__ import annotations

from foundation.errors import Conflict


class IllegalTransition(Conflict):
    default_code = "ILLEGAL_TRANSITION"


class StateMachine:
    """Subclasses set `transitions: dict[str, set[str]]`."""

    transitions: dict[str, set[str]] = {}

    @classmethod
    def can(cls, current: str, target: str) -> bool:
        return target in cls.transitions.get(current, set())

    @classmethod
    def is_final(cls, state: str) -> bool:
        return not cls.transitions.get(state)

    @classmethod
    def check(cls, current: str, target: str) -> None:
        if not cls.can(current, target):
            raise IllegalTransition(
                f"Cannot move from {current} to {target}",
                details={"from": current, "to": target,
                         "allowed": sorted(cls.transitions.get(current, set()))},
            )
