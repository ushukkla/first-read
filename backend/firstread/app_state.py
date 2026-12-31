"""Builds the whole application from settings. The server, the seeder and the evaluation all start here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import controls, store
from .adapters.mailbox import StandInMailbox
from .adapters.policy_system import StandInPolicySystem
from .agents.orchestrator import FirstRead, LiveRuns
from .clock import Clock, utcnow
from .config import ROOT, Settings
from .db import Database
from .domain.authority import USERS
from .domain.guide import Guide
from .workflow import Desk


@dataclass
class App:
    settings: Settings
    db: Database
    clock: Clock
    guide: Guide
    originals: store.Originals
    mailbox: StandInMailbox
    policy: StandInPolicySystem
    first_read: FirstRead
    desk: Desk


def build(settings: Settings, approve_release: bool = False, live_runs: Path | None = None) -> App:
    folder = settings.data_dir
    folder.mkdir(parents=True, exist_ok=True)
    db = Database(folder / "firstread.sqlite")
    clock = _clock(db, settings)
    guide = Guide(settings.guide_path)
    originals = store.Originals(folder / "originals")
    policy = StandInPolicySystem(folder / "policy_system.sqlite", clock.now)
    mailbox = StandInMailbox(ROOT / "data")
    first_read = FirstRead(db, clock, settings, guide, policy, LiveRuns(live_runs or folder / "live-runs.json", settings.daily_run_limit))
    app = App(settings, db, clock, guide, originals, mailbox, policy, first_read, Desk(db, clock, guide, originals, mailbox, policy, first_read))
    if approve_release:
        approve_current(app, "Approved automatically when the demo data was loaded")
    return app


def _clock(db: Database, settings: Settings) -> Clock:
    if settings.demo_clock == "system":
        return Clock()
    row = db.one("SELECT value FROM meta WHERE key = 'clock_started'")
    if row is None:
        with db.tx() as c:
            c.execute("INSERT INTO meta VALUES ('clock_started', ?)", (utcnow().isoformat(),))
        row = db.one("SELECT value FROM meta WHERE key = 'clock_started'")
    return Clock(datetime.fromisoformat(settings.demo_clock), datetime.fromisoformat(row["value"]))


def approve_current(app: App, note: str) -> str:
    """Demo and evaluation only: stands in for the two people who would approve a release."""
    rid = controls.propose(app.db, app.clock, app.settings, app.guide, USERS["dana"], note)
    controls.approve(app.db, app.clock, rid, USERS["victor"])
    controls.approve(app.db, app.clock, rid, USERS["nadia"])
    return rid


def data_folder_is_empty(path: Path) -> bool:
    return not (path / "firstread.sqlite").exists()
