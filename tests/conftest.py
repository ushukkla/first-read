import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from firstread import store  # noqa: E402
from firstread.app_state import App, build  # noqa: E402
from firstread.audit import SYSTEM  # noqa: E402
from firstread.config import load_settings  # noqa: E402
from firstread.domain.authority import USERS  # noqa: E402
from firstread.domain.guide import Guide  # noqa: E402
from firstread.ingestion.email_parser import parse_email  # noqa: E402

GUIDE = ROOT / "data" / "guide" / "appetite-guide-v1.3.pdf"
MAYA, TOM, ELLEN, RAJ, RUTH, VICTOR, DANA, NADIA = (USERS[u] for u in ("maya", "tom", "ellen", "raj", "ruth", "victor", "dana", "nadia"))


def eml(name: str) -> bytes:
    return next(p for d in ("inbox", "held_out", "replies") for p in sorted((ROOT / "data" / d).glob("*.eml")) if name in p.stem).read_bytes()


def attachment(case: str, part: str) -> tuple[str, bytes]:
    a = next(a for a in parse_email(eml(case)).attachments if part in a.filename)
    return a.filename, a.data


@pytest.fixture(scope="session")
def guide() -> Guide:
    return Guide(GUIDE)


@pytest.fixture
def settings(tmp_path):
    return replace(load_settings(), data_dir=tmp_path / "data", mode="rules", api_key=None, guide_path=GUIDE, demo_clock="2027-01-05T09:00:00-06:00", daily_run_limit=100)


@pytest.fixture
def app(settings) -> App:
    return build(settings, approve_release=True)


class Files:
    """Shorthand for driving one file through the workflow as different people."""

    def __init__(self, app: App):
        self.app, self.desk = app, app.desk

    def receive(self, name: str) -> str:
        return self.desk.accept(eml(name), SYSTEM, background=False)

    def version(self, sid: str) -> int:
        return self.app.db.one("SELECT version FROM submissions WHERE id = ?", sid)["version"]

    def status(self, sid: str) -> str:
        return self.app.db.one("SELECT status FROM submissions WHERE id = ?", sid)["status"]

    def load(self, sid: str):
        f = store.load(self.app.db, sid)
        return f, self.desk.review(f)

    def settle(self, sid: str, user=MAYA, applies: dict | None = None) -> None:
        """Do by hand what the agents would have done: read the wording and answer each open clause."""
        for clause, reason in (applies or {}).items():
            self.desk.answer_clause(user, sid, self.version(sid), clause, "applies", reason)
        while True:
            _, r = self.load(sid)
            item = next((i for i in r.items if i.clearable or (i.key.startswith("unsure.guide.") and i.key[-1].isdigit())), None)
            if item is None:
                return
            if item.clearable:
                self.desk.close_item(user, sid, self.version(sid), item.key, "Read the email and the application")
            else:
                self.desk.answer_clause(user, sid, self.version(sid), item.key.removeprefix("unsure.guide."), "does_not_apply", "The document rules it out")

    def hand_over(self, sid: str, to=ELLEN, note: str = "", by=MAYA) -> None:
        self.desk.hand_over(by, sid, self.version(sid), to.id, note)

    def decide(self, sid: str, user, decision: str, to=None, why: str = "Good spread of risk and a clean record") -> None:
        self.desk.decide(user, sid, self.version(sid), decision, why, to.id if to else None)


@pytest.fixture
def files(app) -> Files:
    return Files(app)
