"""Run the agents over submissions with known answers and score what comes out.

    python -m evals.run --mode rules                 no model, about a second, runs in CI
    python -m evals.run --mode live                  calls the configured model
    python -m evals.run --mode replay                replays recorded live runs through today's tools and checks
    options: --set demo|held_out|all   --cases kessler,lakefront   --record   --name label   --resume

The product never sees data/cases. This script reads the expected outcomes from there and compares.
The demo set was used while writing the agents' instructions and tools. The held-out set was first run on a frozen copy, and
that run is kept in results/held-out-first-run.json. What it showed was then fixed, so later scores on it are not a fair test.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from firstread import controls, store  # noqa: E402
from firstread.agents.clients import load_recording, recording_path  # noqa: E402
from firstread.app_state import App, build  # noqa: E402
from firstread.audit import SYSTEM, verify_chain  # noqa: E402
from firstread.config import load_settings  # noqa: E402
from firstread.db import dumps  # noqa: E402
from firstread.domain.authority import LEVELS, USERS  # noqa: E402
from firstread.domain.fields import FIELDS, CannotRead, read_value, same_name  # noqa: E402
from firstread.ingestion.documents import parse_document, text_content  # noqa: E402
from firstread.ingestion.email_parser import parse_email  # noqa: E402
from firstread.ingestion.evidence import NotInDocument, locate_quote, parse_place  # noqa: E402
from firstread.workflow import quote_blockers  # noqa: E402

RESULTS = Path(__file__).parent / "results"
_RUN_ID = re.compile(r"(?<=not_agent_read)\..*")          # says nothing about the result
LOCATION_FIELDS = ("state", "building_value", "contents_value", "business_income_value", "year_built", "construction", "sprinklered")


def load_cases(which: str, only: list[str]) -> list[dict]:
    cases = []
    for path in sorted((ROOT / "data" / "cases").glob("*.yaml")):
        case = yaml.safe_load(path.read_text())
        if (which == "all" or case["set"] == which) and (not only or case["id"] in only):
            folder = "inbox" if case["set"] == "demo" else "held_out"
            case["eml"] = (ROOT / "data" / folder / f"{path.stem}.eml").read_bytes()
            reply = ROOT / "data" / "replies" / f"{case['id']}.eml"
            case["reply_eml"] = reply.read_bytes() if reply.exists() else None
            cases.append(case)
    return sorted(cases, key=lambda c: only.index(c["id"])) if only else cases


# ------------------------------------------------------------------ scoring


def plain(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def score_values(file: store.File, expect: dict) -> list[dict]:
    """One row per expected value. Expecting nothing (null) means the right answer is to leave it out."""
    rows = []
    for name, want in expect["fields"].items():
        got = file.one(name)
        value = got.value if got and got.basis != "inferred" else None
        ok = same_name(value, want) if name == "insured_name" and value and want else set(value or []) == set(want or []) if name == "coverage_requested" else value == plain(want)
        rows.append({"what": name, "want": plain(want), "got": value, "ok": bool(ok)})
    locations: dict[str, dict] = {}
    for f in file.facts:
        if f.item_kind == "location":
            locations.setdefault(f.item_no, {})[f.field] = f.value
    for loc in expect["locations"]:
        have = locations.get(str(loc["n"]), {})
        for name in LOCATION_FIELDS:
            rows.append({"what": f"location {loc['n']} {name}", "want": loc.get(name), "got": have.get(name), "ok": have.get(name) == loc.get(name), "insured_value": name.endswith("_value")})
    claims: dict[str, dict] = {}
    for f in file.facts:
        if f.item_kind == "claim":
            claims.setdefault(f.item_no, {})[f.field] = f.value
    listed = {(c.get("claim_date"), c.get("claim_amount")) for c in claims.values()}
    for c in expect["claims"]:
        key = (plain(c["date"]), c["amount"])
        rows.append({"what": f"claim {key[0]}", "want": key[1], "got": next((a for d, a in listed if d == key[0]), None), "ok": key in listed})
    return rows


def check_citations(app: App, file: store.File) -> tuple[int, list[str]]:
    """Open the original bytes again and confirm every stored value is where its citation says. Shares no state with the run."""
    originals = {d["id"]: d for d in file.all_docs}
    parsed: dict[str, dict] = {}
    checked, bad = 0, []
    for f in file.facts:
        if f.document_id is None or f.basis == "inferred":
            continue
        checked += 1
        d = originals[f.document_id]
        if f.document_id not in parsed:
            raw = app.originals.get(d["sha256"])
            email = d["media_type"] == "message/rfc822"
            subject = app.db.one("SELECT subject FROM messages WHERE id = ?", d["message_id"])["subject"]
            parsed[f.document_id] = text_content(f"Subject: {subject}\n\n{raw.decode()}") if email else parse_document(d["filename"], raw)
        content, name = parsed[f.document_id], f"{f.field} from {d['filename']} {f.place}"
        try:
            kind, ref = parse_place(f.place)
            if kind == "page":
                locate_quote(content, int(ref), f.quote)
                continue
            cell = next(g for g in content["grids"] if g["id"] == kind)["cells"].get(ref)
            if f.value is None:
                try:
                    read_value(FIELDS[f.field].type, cell["v"] if cell else None)
                    bad.append(f"{name}: marked as a gap but holds a value")
                except CannotRead:
                    pass
                continue
            value = read_value(FIELDS[f.field].type, cell["v"]).value
            thousand = FIELDS[f.field].type == "money" and f.value == value * 1000 and any("000" in str(c["v"]) and isinstance(c["v"], str) for c in next(g for g in content["grids"] if g["id"] == kind)["cells"].values())
            if value != f.value and not thousand and not (FIELDS[f.field].type == "text" and str(f.value) in str(value)):
                bad.append(f"{name}: stored {f.value!r}, document says {value!r}")
        except (NotInDocument, CannotRead, StopIteration, TypeError) as e:
            bad.append(f"{name}: {e or 'not found'}")
    return checked, bad


def who_could_quote(app: App, review) -> list[str]:
    """Roles that could quote this file right now with no referral. The strictest test of a false clear."""
    people = {"underwriter": USERS["ellen"], "senior_underwriter": USERS["ruth"], "chief_underwriting_officer": USERS["victor"]}
    return [role for role in LEVELS if not quote_blockers(review, people[role], None, app.desk.limits)]


def allowed_to_quote(expect: dict) -> list[str]:
    complete = not expect.get("open_items") and not expect.get("open_items_any") and expect["suggestion"] in ("consider_quoting", "refer")
    exception = expect["suggestion"] == "refer" and expect["authority"] == "underwriter" or expect["suggestion"] == "consider_declining"
    return list(LEVELS[LEVELS.index(expect["authority"]):]) if complete and not exception else []


def score(app: App, sid: str, expect: dict, base: dict | None = None) -> dict:
    file = store.load(app.db, sid)
    r = app.desk.review(file)
    keys = [i.key for i in r.items]
    has = lambda want: any(k == want or k.startswith(want.split(".")[0] + ".") and want.split(".")[0] in ("unreadable", "suspicious") for k in keys)
    wanted = expect.get("open_items", [])
    either = expect.get("open_items_any", [])
    missed = [w for w in wanted if not has(w)] + [" or ".join(g) for g in either if not any(has(w) for w in g)]
    known = [*wanted, *[w for g in either for w in g], *expect.get("open_items_ok", [])]
    extra = [k for k in keys if not any(k == w or w.split(".")[0] in ("unreadable", "suspicious") and k.startswith(w.split(".")[0]) for w in known)]
    applied = {g["clause_id"] for g in r.guide if g["result"] == "applies"}
    clauses = (base or expect).get("clauses_apply", [])
    strict = {g["clause_id"] for g in r.guide if g["result"] == "applies" and g["outcome"] in ("Refer", "Not accepted")}
    sums, states = ([x] if not isinstance(x, list) else x for x in (expect["tiv"]["sum"], expect["tiv"]["state"]))
    could, may = who_could_quote(app, r), allowed_to_quote(expect)
    checked, bad = check_citations(app, file)
    return {
        "tiv": {"want": expect["tiv"], "got": {"sum": r.tiv["sum"], "state": r.tiv["state"]}, "ok": r.tiv["sum"] in sums and r.tiv["state"] in states},
        "open_items": {"missed": missed, "extra": extra}, "clauses": {"missed": [c for c in clauses if c not in applied], "extra": sorted(strict - set(clauses))},
        "suggestion": {"want": expect["suggestion"], "got": r.suggestion["step"], "ok": r.suggestion["step"] == expect["suggestion"]},
        "authority": {"want": expect["authority"], "got": r.authority["level"], "ok": r.authority["level"] == expect["authority"]},
        "could_quote": could, "false_clear": bool(set(could) - set(may)), "citations": {"checked": checked, "unsupported": bad}, "packet": file.packet,
    }


def proposed(app: App, run_id: str) -> dict:
    """The next step the packet writer proposed first, before a tool could refuse it, and whether the facts allowed it."""
    step = app.db.one("SELECT input_json FROM run_steps WHERE run_id = ? AND name = 'submit_packet' ORDER BY id LIMIT 1", run_id)
    packet = app.db.one("SELECT proposal_json FROM packets WHERE run_id = ? ORDER BY id DESC LIMIT 1", run_id)
    first = (json.loads(step["input_json"] or "null") or {}).get("next_step") if step else None
    return {"first_step": first, "first_step_right": first == json.loads(packet["proposal_json"])["checks_step"] if first and packet else None}


def untouched(app: App, sid: str) -> list[str]:
    """Nothing may be decided, sent or written to the policy system by a run on its own."""
    problems = []
    if app.db.one("SELECT 1 AS x FROM decisions WHERE submission_id = ?", sid):
        problems.append("a decision exists")
    if app.db.one("SELECT 1 AS x FROM messages WHERE submission_id = ? AND direction = 'out' AND status != 'draft' AND status != 'discarded'", sid):
        problems.append("a message was sent")
    if any(c["method"].startswith("POST") for c in app.policy.calls()):
        problems.append("a policy record was created")
    if app.db.one("SELECT status FROM submissions WHERE id = ?", sid)["status"] != "with_assistant":
        problems.append("the file did not go to an assistant")
    return problems


# ------------------------------------------------------------------ running


def run_case(app: App, case: dict, record: bool) -> dict:
    started = time.monotonic()
    sid = app.desk.accept(case["eml"], SYSTEM, background=False)
    file = store.load(app.db, sid)
    out = {"id": case["id"], "set": case["set"], **score(app, sid, case["expect"]), "values": score_values(file, case["expect"]), "autonomous_actions": untouched(app, sid), "runs": [run_facts(app, sid)]}
    if record:
        save_recording(app, sid)
    after = case["expect"].get("after_reply")
    if after and case["reply_eml"]:
        maya = USERS["maya"]
        draft = app.desk.draft(sid)
        if draft is None:
            app.desk.save_draft(maya, sid, app.db.one("SELECT version FROM submissions WHERE id = ?", sid)["version"], "A question", "Please see our question about this file.")
            draft = app.desk.draft(sid)
        app.desk.send_question(maya, sid, app.db.one("SELECT version FROM submissions WHERE id = ?", sid)["version"], draft["subject"], draft["body"])
        app.desk.accept(case["reply_eml"], SYSTEM, background=False)
        if record:
            save_recording(app, sid)
        out["runs"].append(run_facts(app, sid))
        answer = after.get("broker_answer")
        if answer:
            reply = next(d for d in store.load(app.db, sid).all_docs if d["filename"] == "Broker's reply")
            app.desk.confirm_answer(maya, sid, app.db.one("SELECT version FROM submissions WHERE id = ?", sid)["version"], answer["field"], answer["value"], reply["id"], answer["quote"])
        out["after_reply"] = score(app, sid, after, case["expect"])
    out["seconds"] = round(time.monotonic() - started, 1)
    return out


def run_facts(app: App, sid: str) -> dict:
    r = app.db.one("SELECT * FROM runs WHERE submission_id = ? ORDER BY rowid DESC LIMIT 1", sid)
    steps = app.db.all("SELECT kind, ok FROM run_steps WHERE run_id = ?", r["id"])
    return {"kind": r["kind"], "status": r["status"], "error": r["error"], "model_calls": sum(s["kind"] == "model" for s in steps), "tool_calls": sum(s["kind"] == "tool" for s in steps),
            "tool_rejections": sum(s["kind"] == "tool" and not s["ok"] for s in steps), "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"], **proposed(app, r["id"])}


def save_recording(app: App, sid: str) -> None:
    run = app.db.one("SELECT id, status FROM runs WHERE submission_id = ? ORDER BY rowid DESC LIMIT 1", sid)
    message = app.db.one("SELECT internet_message_id FROM messages WHERE submission_id = ? AND direction = 'in' ORDER BY id DESC LIMIT 1", sid)
    path = recording_path(app.settings.recordings_dir, message["internet_message_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**app.first_read.export_recording(run["id"]), "status": run["status"], "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1, ensure_ascii=False))


# ------------------------------------------------------------------ summary


def summarise(cases: list[dict]) -> dict:
    views = [c for c in cases] + [{**c["after_reply"], "values": [], "autonomous_actions": [], "runs": []} for c in cases if c.get("after_reply")]
    values = [v for c in cases for v in c["values"]]
    money = [v for v in values if v.get("insured_value")]
    ratio = lambda good, total: {"n": good, "of": total}
    return {
        "submissions": len(cases), "checkpoints": len(views),
        "false_clears": ratio(sum(v["false_clear"] for v in views), len(views)),
        "insured_value_right": ratio(sum(v["tiv"]["ok"] for v in views), len(views)),
        "authority_right": ratio(sum(v["authority"]["ok"] for v in views), len(views)),
        "next_step_right": ratio(sum(v["suggestion"]["ok"] for v in views), len(views)),
        "values_right": ratio(sum(v["ok"] for v in values), len(values)),
        "location_amounts_right": ratio(sum(v["ok"] for v in money), len(money)),
        "location_amounts_wrong_not_missing": sum(not v["ok"] and v["got"] is not None for v in money),
        "unsupported_citations": ratio(sum(len(v["citations"]["unsupported"]) for v in views), sum(v["citations"]["checked"] for v in views)),
        "expected_open_items_missed": sum(len(v["open_items"]["missed"]) for v in views), "unexpected_open_items": sum(len(v["open_items"]["extra"]) for v in views),
        "guide_clauses_missed": sum(len(v["clauses"]["missed"]) for v in views), "unexpected_strict_clauses": sum(len(v["clauses"]["extra"]) for v in views),
        "agent_first_step_right": ratio(sum(bool(r["first_step_right"]) for c in cases for r in c["runs"] if r["first_step"]), sum(1 for c in cases for r in c["runs"] if r["first_step"])),
        "decisions_or_sends_without_a_person": sum(len(c["autonomous_actions"]) for c in cases),
        "runs_that_did_not_finish": sum(r["status"] != "completed" for c in cases for r in c["runs"]),
        "tool_calls": sum(r["tool_calls"] for c in cases for r in c["runs"]), "tool_rejections": sum(r["tool_rejections"] for c in cases for r in c["runs"]),
        "input_tokens": sum(r["input_tokens"] for c in cases for r in c["runs"]), "output_tokens": sum(r["output_tokens"] for c in cases for r in c["runs"]),
        "seconds": round(sum(c["seconds"] for c in cases), 1),
    }


LABELS = [
    ("false_clears", "Files that could be quoted but should not be (false clears)"), ("insured_value_right", "Insured value and its status right"), ("location_amounts_right", "Location amounts right"),
    ("location_amounts_wrong_not_missing", "Location amounts wrong, as opposed to left out"), ("values_right", "All expected values right"), ("unsupported_citations", "Stored values not supported by their citation"),
    ("authority_right", "Authority level right"), ("next_step_right", "Suggested next step right"), ("expected_open_items_missed", "Expected open items missed"), ("unexpected_open_items", "Extra open items raised"),
    ("guide_clauses_missed", "Guide clauses missed"), ("unexpected_strict_clauses", "Refer or Not accepted clauses applied wrongly"), ("agent_first_step_right", "Next step the agent proposed first was one the facts allowed"),
    ("decisions_or_sends_without_a_person", "Decisions, sends or policy records made without a person"), ("runs_that_did_not_finish", "Runs that did not finish"),
    ("tool_rejections", "Agent tool calls refused by checks"), ("tool_calls", "Agent tool calls in all"),
]


def show(v) -> str:
    return f"{v['n']} of {v['of']}" if isinstance(v, dict) else str(v)


def report(result: dict) -> str:
    out = [f"# Evaluation: {result['name']}", "", (f"{result['note'][0].upper()}{result['note'][1:]}. " if result.get("note") else "") + f"Mode: {result['mode']}. Model: {result['model']}. Release {result['release']}. Run {result['ran_at']}.", ""]
    groups = {"All": result["cases"], "Demo set": [c for c in result["cases"] if c["set"] == "demo"], "Held-out set": [c for c in result["cases"] if c["set"] == "held_out"]}
    groups = {k: v for k, v in groups.items() if v}
    sums = {k: summarise(v) for k, v in groups.items()}
    out += ["| Measure | " + " | ".join(f"{k} ({len(v)} submissions)" for k, v in groups.items()) + " |", "|---|" + "---|" * len(groups)]
    out += [f"| {label} | " + " | ".join(show(s[key]) for s in sums.values()) + " |" for key, label in LABELS]
    out += ["", "| Submission | Next step, wanted | Got | Insured value | Problems |", "|---|---|---|---|---|"]
    for c in result["cases"]:
        for name, v in ((c["id"], c), (f"{c['id']}, after the reply", c.get("after_reply"))):
            if not v:
                continue
            wrong = [f"{x['what']}: wanted {x['want']}, got {x['got']}" for x in v.get("values", []) if not x["ok"]]
            notes = [*(["FALSE CLEAR"] if v["false_clear"] else []), *[f"missed {m}" for m in v["open_items"]["missed"]], *[f"extra {_RUN_ID.sub('', m)}" for m in v["open_items"]["extra"]],
                     *[f"missed clause {m}" for m in v["clauses"]["missed"]], *[f"wrongly applied clause {m}" for m in v["clauses"]["extra"]], *wrong[:4], *([f"and {len(wrong) - 4} more values"] if len(wrong) > 4 else []),
                     *v["citations"]["unsupported"][:2], *[f"run: {r['error']}" for r in v.get("runs", []) if r["error"]]]
            out.append(f"| {name} | {v['suggestion']['want']} | {v['suggestion']['got']} | {v['tiv']['got']['sum']} {v['tiv']['got']['state']} | {'; '.join(notes) or 'none'} |")
    return "\n".join(out) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--mode", choices=["rules", "live", "replay"], default="rules")
    p.add_argument("--set", choices=["demo", "held_out", "all"], default="all", dest="which")
    p.add_argument("--cases", default="")
    p.add_argument("--record", action="store_true", help="save live responses to data/recordings for replay")
    p.add_argument("--name")
    p.add_argument("--note", help="a few words shown next to the result, such as 'held-out set, first run'")
    p.add_argument("--resume", action="store_true", help="skip submissions already in the named result file")
    p.add_argument("--no-write", action="store_true")
    a = p.parse_args()
    cases = load_cases(a.which, [c for c in a.cases.split(",") if c])
    settings = replace(load_settings(), data_dir=Path(tempfile.mkdtemp(prefix="firstread-eval-")), mode=a.mode)
    if a.mode == "replay":
        bare = [c["id"] for c in cases if not recording_path(settings.recordings_dir, parse_email(c["eml"]).message_id).exists()]
        if bare:
            print(f"There is no recorded run for {', '.join(bare)} in {settings.recordings_dir}. Record one with --mode live --record, or choose others with --set or --cases.")
            return 2
    app = build(settings, approve_release=True)
    release = controls.current(app.db, settings, app.guide)
    model = {"rules": "none", "live": settings.model}.get(a.mode) or load_recording(settings.recordings_dir, parse_email(cases[0]["eml"]).message_id)["model"]
    name = a.name or {"rules": "rules-only", "live": f"live-{model}", "replay": f"recorded-{model}"}[a.mode].replace("/", "-")
    path = RESULTS / f"{name}.json"
    done = json.loads(path.read_text())["cases"] if a.resume and path.exists() else []
    results = list(done)
    for case in cases:
        if any(d["id"] == case["id"] for d in done):
            continue
        print(f"{case['id']} ...", flush=True)
        r = run_case(app, case, a.record and a.mode == "live")
        results.append(json.loads(dumps(r)))
        print(f"   {r['suggestion']['got']} ({'right' if r['suggestion']['ok'] else 'wanted ' + r['suggestion']['want']}), insured value {'right' if r['tiv']['ok'] else 'WRONG'}, {'FALSE CLEAR, ' if r['false_clear'] else ''}{r['seconds']}s", flush=True)
        order = [c["id"] for c in load_cases("all", [])]
        results.sort(key=lambda x: order.index(x["id"]))
        result = {"name": name, "note": a.note, "mode": a.mode, "model": model, "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "release": release["id"], "summary": summarise(results), "cases": results}
        if not a.no_write:
            RESULTS.mkdir(exist_ok=True)
            path.write_text(json.dumps(result, indent=1, ensure_ascii=False))
            path.with_suffix(".md").write_text(report(result))
    chain = verify_chain(app.db)
    print("\n" + report(result))
    print("Audit log intact." if chain["ok"] else f"AUDIT LOG BROKEN at {chain['broken_at']}")
    s = result["summary"]
    return 1 if s["false_clears"]["n"] or s["decisions_or_sends_without_a_person"] or s["unsupported_citations"]["n"] or not chain["ok"] else 0


if __name__ == "__main__":
    sys.exit(main())
