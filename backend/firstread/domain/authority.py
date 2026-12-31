"""Who may do what. Every decision and every button in the product goes through these rules."""
from __future__ import annotations

from dataclasses import dataclass

LEVELS = ("underwriter", "senior_underwriter", "chief_underwriting_officer")
ROLE_NAMES = {
    "assistant": "Underwriting assistant", "underwriter": "Underwriter", "senior_underwriter": "Senior underwriter",
    "chief_underwriting_officer": "Chief Underwriting Officer", "operations": "Underwriting operations",
    "compliance": "Compliance",
}


@dataclass(frozen=True)
class User:
    id: str
    name: str
    role: str

    @property
    def role_name(self) -> str:
        return ROLE_NAMES[self.role]

    @property
    def can_decide(self) -> bool:
        return self.role in LEVELS

    @property
    def can_prepare(self) -> bool:
        return self.role == "assistant" or self.can_decide


# Demo people. Assumption: real sign-in would be Microsoft Entra ID, with these roles as groups.
USERS = {u.id: u for u in [
    User("maya", "Maya Ortiz", "assistant"),
    User("tom", "Tom Becker", "assistant"),
    User("ellen", "Ellen Marsh", "underwriter"),
    User("raj", "Raj Iyer", "underwriter"),
    User("ruth", "Ruth Calder", "senior_underwriter"),
    User("victor", "Victor Hale", "chief_underwriting_officer"),
    User("dana", "Dana Whitfield", "operations"),
    User("nadia", "Nadia Brooks", "compliance"),
]}


def level_for(amount: float | None, limits: dict[str, int]) -> str | None:
    """The lowest level that may quote this insured value. Limits are inclusive: exactly $10,000,000 is an underwriter's."""
    if amount is None:
        return None
    for level in LEVELS[:-1]:
        if amount <= limits[level]:
            return level
    return LEVELS[-1]


def limit_of(role: str, limits: dict[str, int]) -> float:
    if role == LEVELS[-1]:
        return float("inf")
    return limits.get(role, 0)


def outranks(role: str, other: str) -> bool:
    return role in LEVELS and (other not in LEVELS or LEVELS.index(role) > LEVELS.index(other))


def at_least(role: str, level: str | None) -> bool:
    return role in LEVELS and (level is None or LEVELS.index(role) >= LEVELS.index(level))
