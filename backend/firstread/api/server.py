"""The web server: a JSON API over the workflow, plus the built front end."""
from __future__ import annotations

import io
import json
import random
import re
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .. import controls, store
from ..agents.clients import load_recording
from ..agents.orchestrator import MODE_LABELS, RunRefused
from ..app_state import App, build, data_folder_is_empty
from ..audit import SYSTEM as INBOX, verify_chain
from ..config import ROOT, Settings, load_settings
from ..domain.authority import USERS, User
from ..ingestion.email_parser import EmailProblem
from ..workflow import Desk, Refused, person
from . import views

HTTP_CODES = {"forbidden": 403, "not_found": 404, "stale": 409, "not_yours": 409, "blocked": 422, "refused": 422, "unavailable": 503}
LEFT_IN_INBOX = "08-tolland-furniture"         # arrives live during the demonstration
MAX_UPLOAD = 12 * 1024 * 1024
CSP = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


# ------------------------------------------------------------ request bodies


class SignIn(BaseModel):
    user_id: str


class Versioned(BaseModel):
    version: int


class Correction(Versioned):
    field: str
    item_no: str | None = None
    value: str = Field(max_length=300)
    document_id: str
    place: str = Field(max_length=80)
    reason: str = Field(max_length=1000)


class Answer(Versioned):
    field: str
    value: str = Field(max_length=300)
    document_id: str
    quote: str = Field(max_length=600)


class ClauseAnswer(Versioned):
    clause_id: str
    result: str
    reason: str = Field(max_length=1000)


class ItemClosure(Versioned):
    key: str
    reason: str = Field(max_length=1000)


class SetAside(Versioned):
    document_id: str
    reason: str = Field(max_length=1000)


class UseAgain(Versioned):
    document_id: str


class Message(Versioned):
    subject: str = Field(max_length=200)
    body: str = Field(max_length=6000)


class Handover(Versioned):
    to: str
    note: str = Field(default="", max_length=2000)


class NoteOnly(Versioned):
    note: str = Field(max_length=2000)


class Decision(Versioned):
    decision: str
    rationale: str = Field(max_length=4000)
    refer_to: str | None = None


class ReadAgain(BaseModel):
    mode: str | None = None


class View(BaseModel):
    document_id: str
    place: str | None = None


class Switch(BaseModel):
    available: bool


class ReleaseNote(BaseModel):
    note: str = Field(max_length=500)


class Holder:
    """The running application. Resetting the demo swaps in a fresh one and keeps the old data on disk."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.Lock()
        self.pointer = settings.data_dir / "current"
        folder = settings.data_dir / (self.pointer.read_text().strip() if self.pointer.exists() else "demo-1")
        self.app = self._open(folder)

    def _open(self, folder: Path) -> App:
        fresh = data_folder_is_empty(folder)
        app = build(replace(self.settings, data_dir=folder), approve_release=fresh, live_runs=self.settings.data_dir / "live-runs.json")
        self.pointer.parent.mkdir(parents=True, exist_ok=True)
        self.pointer.write_text(folder.name)
        if fresh:
            for w in app.mailbox.waiting(set()):
                if w.key != LEFT_IN_INBOX:
                    app.desk.accept(w.raw, INBOX, mode=self._first_mode(w.email.message_id))
        return app

    def _first_mode(self, message_id: str) -> str | None:
        """The demo files open with their recorded runs even when there is a key, so starting or resetting never costs
        anything. New emails are read live, and any file can be read again."""
        return "replay" if self.settings.mode == "auto" and load_recording(self.settings.recordings_dir, message_id) else None

    def reset(self) -> None:
        with self.lock:
            self.app.first_read.pool.shutdown(wait=False, cancel_futures=True)
            n = int(re.sub(r"\D", "", self.pointer.read_text()) or 1) + 1
            self.app = self._open(self.settings.data_dir / f"demo-{n}")
            for old in self.settings.data_dir.glob("demo-*"):
                if int(old.name.split("-")[1]) < n - 1:
                    shutil.rmtree(old, ignore_errors=True)


def create_server(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    holder: dict[str, Holder] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        holder["it"] = Holder(settings)
        yield
        holder["it"].app.first_read.pool.shutdown(wait=False, cancel_futures=True)

    api = FastAPI(title="First Read", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

    def app() -> App:
        return holder["it"].app

    def me(fr_user: str = Cookie(default="maya")) -> User:
        # Demo sign-in: a cookie names one of eight invented people. It is not authentication.
        return USERS.get(fr_user) or USERS["maya"]

    @api.middleware("http")
    async def headers(request: Request, call_next):
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_UPLOAD + 100_000:
            return JSONResponse({"error": "That upload is too large. The limit is 12 MB in all."}, 413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if not request.url.path.startswith("/api/docs"):          # the API reference page loads its viewer from a CDN
            response.headers["Content-Security-Policy"] = CSP
        return response

    @api.exception_handler(Refused)
    async def refused(_: Request, e: Refused):
        return JSONResponse({"error": str(e), "code": e.code}, HTTP_CODES.get(e.code, 422))

    @api.exception_handler(RunRefused)
    async def run_refused(_: Request, e: RunRefused):
        return JSONResponse({"error": str(e), "code": "run_refused"}, 409)

    # ---------------------------------------------------------- session

    @api.get("/api/session")
    def session(user: User = Depends(me)):
        a = app()
        release = controls.current(a.db, a.settings, a.guide)
        mode = a.settings.usual_mode
        return {"user": views.user_view(user), "users": [views.user_view(u) for u in USERS.values()], "now": a.clock.now().isoformat(), "demo_clock": a.clock.is_demo, "today": a.clock.today().isoformat(),
                "agents": {"mode": mode, "label": MODE_LABELS[mode], "model": a.settings.model if mode == "live" else None, "live_available": a.settings.live_available, "release": release["id"], "approved": release["approved"]},
                "guide_version": a.guide.version, "waiting_mail": len(a.mailbox.waiting(a.desk._delivered()))}

    @api.post("/api/session")
    def sign_in(body: SignIn, response: Response):
        if body.user_id not in USERS:
            raise HTTPException(404)
        response.set_cookie("fr_user", body.user_id, max_age=30 * 86400, samesite="lax", httponly=True)
        return views.user_view(USERS[body.user_id])

    # ------------------------------------------------------------ queue

    def reviewed(a: App, sid: str, with_contents: bool = False):
        try:
            f = store.load(a.db, sid, with_contents=with_contents)
        except KeyError:
            raise Refused("There is no such file.", "not_found") from None
        return f, a.desk.review(f)

    @api.get("/api/files")
    def files():
        a = app()
        rows = [views.queue_row(a, *reviewed(a, r["id"])) for r in a.db.all("SELECT id FROM submissions ORDER BY received_at, id")]
        return {"files": rows}

    @api.get("/api/files/{sid}")
    def file(sid: str, user: User = Depends(me)):
        a = app()
        return views.file_view(a, *reviewed(a, sid), user)

    @api.get("/api/files/{sid}/runs/{run_id}")
    def run_steps(sid: str, run_id: str):
        a = app()
        run = a.db.one("SELECT * FROM runs WHERE id = ? AND submission_id = ?", run_id, sid)
        if run is None:
            raise HTTPException(404)
        steps = a.db.all("SELECT * FROM run_steps WHERE run_id = ? ORDER BY id", run_id)
        for s in steps:
            s["input"] = json.loads(s.pop("input_json") or "null")
        return {**views.run_view(run), "steps": steps}

    # -------------------------------------------------------- commands

    def desk() -> Desk:
        return app().desk

    def fresh(sid: str, user: User) -> dict:
        a = app()
        return views.file_view(a, *reviewed(a, sid), user)

    @api.post("/api/files/{sid}/take")
    def take(sid: str, user: User = Depends(me)):
        desk().take(user, sid)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/correct")
    def correct(sid: str, b: Correction, user: User = Depends(me)):
        desk().correct(user, sid, b.version, b.field, b.item_no, b.value, b.document_id, b.place, b.reason)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/broker-answer")
    def broker_answer(sid: str, b: Answer, user: User = Depends(me)):
        desk().confirm_answer(user, sid, b.version, b.field, b.value, b.document_id, b.quote)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/clause")
    def clause(sid: str, b: ClauseAnswer, user: User = Depends(me)):
        desk().answer_clause(user, sid, b.version, b.clause_id, b.result, b.reason)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/close-item")
    def close_item(sid: str, b: ItemClosure, user: User = Depends(me)):
        desk().close_item(user, sid, b.version, b.key, b.reason)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/set-aside")
    def set_aside(sid: str, b: SetAside, user: User = Depends(me)):
        desk().set_aside(user, sid, b.version, b.document_id, b.reason)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/use-again")
    def use_again(sid: str, b: UseAgain, user: User = Depends(me)):
        desk().use_again(user, sid, b.version, b.document_id)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/draft")
    def save_draft(sid: str, b: Message, user: User = Depends(me)):
        desk().save_draft(user, sid, b.version, b.subject, b.body)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/send")
    def send(sid: str, b: Message, user: User = Depends(me)):
        desk().send_question(user, sid, b.version, b.subject, b.body)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/hand-over")
    def hand_over(sid: str, b: Handover, user: User = Depends(me)):
        desk().hand_over(user, sid, b.version, b.to, b.note)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/send-back")
    def send_back(sid: str, b: NoteOnly, user: User = Depends(me)):
        desk().send_back(user, sid, b.version, b.note)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/decide")
    def decide(sid: str, b: Decision, user: User = Depends(me)):
        desk().decide(user, sid, b.version, b.decision, b.rationale, b.refer_to)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/read-again")
    def read_again(sid: str, b: ReadAgain, user: User = Depends(me)):
        a = app()
        f, r = reviewed(a, sid)
        if not a.desk.permissions(user, f, r)["read_again"]:
            raise Refused("You cannot start a read on this file.", "forbidden")
        if b.mode not in (None, "live", "rules", "replay"):
            raise Refused("Unknown way to read.")
        a.first_read.start(sid, person(user), "again", b.mode)
        return fresh(sid, user)

    @api.post("/api/files/{sid}/viewed")
    def viewed(sid: str, b: View, user: User = Depends(me)):
        a = app()
        if a.db.one("SELECT 1 AS x FROM documents WHERE id = ? AND submission_id = ?", b.document_id, sid) is None:
            raise HTTPException(404)
        a.desk.record_view(user, sid, b.document_id, b.place)
        return {"ok": True}

    @api.post("/api/files/{sid}/policy-retry")
    def policy_retry(sid: str, user: User = Depends(me)):
        if not user.can_prepare:
            raise Refused("You cannot save to the policy system.", "forbidden")
        desk().retry_policy(user, sid)
        return fresh(sid, user)

    # -------------------------------------------------------- documents

    def document(doc_id: str) -> dict:
        d = app().db.one("SELECT * FROM documents WHERE id = ?", doc_id)
        if d is None:
            raise Refused("There is no such document.", "not_found")
        return d

    @api.get("/api/documents/{doc_id}")
    def source(doc_id: str):
        return views.source_view(app(), document(doc_id))

    @api.get("/api/documents/{doc_id}/original")
    def original(doc_id: str):
        d = document(doc_id)
        name = re.sub(r'[^\w .()-]', "_", d["filename"]) + (".txt" if d["media_type"] == "message/rfc822" else "")
        return Response(app().originals.get(d["sha256"]), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api.get("/api/documents/{doc_id}/pages/{no}.png")
    def page_image(doc_id: str, no: int):
        a, d = app(), document(doc_id)
        cached = a.settings.data_dir / "pages" / f"{d['sha256'][:24]}-{no}.png"
        if not cached.exists():
            png = _render(a.originals.get(d["sha256"]), no)
            if png is None:
                raise HTTPException(404)
            cached.parent.mkdir(exist_ok=True)
            cached.write_bytes(png)
        return FileResponse(cached, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @api.get("/api/guide")
    def guide():
        g = app().guide
        return {"version": g.version, "sha256": g.sha256, "clauses": [c.as_dict() for c in g.clauses.values()], "judgement": g.rules["judgement_clauses"]}

    @api.get("/api/guide/pages/{no}.png")
    def guide_page(no: int):
        png = _render(app().guide.path.read_bytes(), no)
        if png is None:
            raise HTTPException(404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    # -------------------------------------------------------- stand-ins

    @api.get("/api/mailbox")
    def mailbox():
        a = app()
        delivered = a.db.all("SELECT m.*, s.id AS file FROM messages m JOIN submissions s ON s.id = m.submission_id WHERE m.status IN ('received','sent_simulated') ORDER BY m.at DESC, m.id DESC")
        return {"label": a.mailbox.label, "waiting": [{"key": w.key, "from": w.email.from_name, "firm": w.email.firm, "subject": w.email.subject, "at": w.email.sent_at.isoformat(), "attachments": [x.filename for x in w.email.attachments]}
                                                       for w in a.mailbox.waiting(a.desk._delivered())],
                "messages": [{k: m[k] for k in ("id", "file", "direction", "status", "from_name", "to_address", "subject", "body", "at", "approved_by")} for m in delivered]}

    @api.post("/api/mailbox/{key}/deliver")
    def deliver(key: str, user: User = Depends(me)):
        return {"file": app().desk.deliver(key, INBOX)}

    @api.post("/api/files/{sid}/broker-reply")
    def broker_reply(sid: str, user: User = Depends(me)):
        return {"file": app().desk.deliver_reply(sid, INBOX)}

    @api.post("/api/mailbox/upload")
    async def upload(firm: str = Form(max_length=80), contact: str = Form(max_length=80), subject: str = Form(max_length=160), body: str = Form(max_length=8000),
                     files: list[UploadFile] = File(default=[]), user: User = Depends(me)):
        if len(files) > 8:
            raise Refused("Attach at most eight files.")
        msg = EmailMessage()
        clean = lambda t: " ".join(t.split())
        sender = re.sub(r"[^\w .-]", "", clean(contact)) or "Test Broker"
        msg["From"] = f"{sender} <broker@upload.example>"
        msg["Organization"], msg["Subject"], msg["Date"] = clean(firm) or "Uploaded", clean(subject) or "Uploaded submission", format_datetime(app().clock.now())
        msg["Message-ID"] = f"<upload-{uuid.uuid4().hex}@upload.example>"
        msg.set_content(body)
        total = 0
        for f in files:
            data = await f.read()
            total += len(data)
            if total > MAX_UPLOAD:
                raise Refused("That is more than 12 MB in all.")
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=f.filename or "attachment")
        try:
            return {"file": app().desk.accept(msg.as_bytes(), INBOX)}
        except EmailProblem as e:
            raise Refused(str(e)) from None

    @api.get("/api/policy-system")
    def policy_system():
        p = app().policy
        return {"label": p.label, "available": p.available, "records": p.records(), "calls": p.calls()}

    @api.post("/api/policy-system/available")
    def policy_available(b: Switch):
        app().policy.set_available(b.available)
        return policy_system()

    # ------------------------------------------------- audit and controls

    @api.get("/api/files/{sid}/audit")
    def audit(sid: str):
        reviewed(app(), sid)
        return views.audit_view(app(), sid)

    @api.get("/api/files/{sid}/audit/export")
    def audit_export(sid: str):
        reviewed(app(), sid)
        data = json.dumps(views.audit_view(app(), sid), indent=1, ensure_ascii=False, default=str)
        return Response(data, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{sid}-audit.json"'})

    @api.get("/api/audit/random")
    def random_file():
        decided = app().db.all("SELECT DISTINCT submission_id AS id FROM decisions")
        pool = decided or app().db.all("SELECT id FROM submissions")
        return {"file": random.choice(pool)["id"] if pool else None, "decided": bool(decided)}

    @api.get("/api/controls")
    def controls_view():
        a = app()
        results = []
        for path in sorted((ROOT / "evals" / "results").glob("*.json")):          # the held-out first run comes first, the control group last
            r = json.loads(path.read_text())
            results.append({k: r.get(k) for k in ("name", "note", "mode", "model", "ran_at", "release", "summary", "cases")})
        recorded = sorted({json.loads(p.read_text())["model"] for p in a.settings.recordings_dir.glob("*.json")}) if a.settings.usual_mode == "replay" else []
        return {"release": controls.current(a.db, a.settings, a.guide), "history": controls.history(a.db), "chain": verify_chain(a.db), "evaluations": results, "recorded_from": recorded}

    @api.post("/api/controls/propose")
    def propose(b: ReleaseNote, user: User = Depends(me)):
        if user.role != "operations":
            raise Refused("Underwriting Operations proposes changes to the agents.", "forbidden")
        controls.propose(app().db, app().clock, app().settings, app().guide, user, b.note.strip() or "No note given")
        return controls_view()

    @api.post("/api/controls/{rid}/approve")
    def approve(rid: str, user: User = Depends(me)):
        try:
            controls.approve(app().db, app().clock, rid, user)
        except PermissionError as e:
            raise Refused(str(e), "forbidden") from None
        except KeyError:
            raise Refused("There is no such release.", "not_found") from None
        return controls_view()

    @api.post("/api/demo/reset")
    def reset():
        holder["it"].reset()
        return {"ok": True}

    # ------------------------------------------------------- front end

    @api.get("/{path:path}", include_in_schema=False)
    def front_end(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        root = settings.static_dir.resolve()
        target = (root / path).resolve()
        if path and target.is_file() and root in target.parents:
            return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in f"/{path}" else None)
        index = root / "index.html"
        if not index.exists():
            return Response("The front end has not been built. Run: cd frontend && npm install && npm run build", 503, media_type="text/plain")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return api


def _render(pdf: bytes, no: int) -> bytes | None:
    import pypdfium2

    with _RENDER_LOCK:                          # PDFium is not thread-safe
        doc = pypdfium2.PdfDocument(pdf)
        try:
            if not 1 <= no <= len(doc):
                return None
            out = io.BytesIO()
            doc[no - 1].render(scale=1.7).to_pil().save(out, "PNG", optimize=True)
            return out.getvalue()
        finally:
            doc.close()


_RENDER_LOCK = threading.Lock()
