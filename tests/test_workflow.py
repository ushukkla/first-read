"""People, handoffs, authority and the record they leave."""
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from email.message import EmailMessage
from io import BytesIO

import pytest
from conftest import DANA, ELLEN, MAYA, NADIA, RAJ, RUTH, TOM, VICTOR, eml

from data.generate import build_email
from firstread import store
from firstread.agents.clients import ModelError
from firstread.agents.orchestrator import _number_claims
from firstread.agents.reader import Reading
from firstread.audit import SYSTEM, events_for, verify_chain
from firstread.workflow import Refused


def types(app, sid):
    return [e["type"] for e in events_for(app.db, sid)]


def test_reading_a_file_decides_and_sends_nothing(app, files):
    for w in app.mailbox.waiting(set()):
        sid = app.desk.accept(w.raw, SYSTEM, background=False)
        assert files.status(sid) == "with_assistant"
    assert app.db.all("SELECT * FROM decisions") == []
    assert {m["status"] for m in app.db.all("SELECT status FROM messages WHERE direction = 'out'")} <= {"draft", "discarded"}
    assert not [c for c in app.policy.calls() if c["method"].startswith("POST")]
    assert not {"message.approved", "decision.made", "file.handed_over"} & {e["type"] for e in app.db.all("SELECT type FROM events")}


def test_the_conflict_from_first_read_to_audit(app, files):
    """The whole demo path: conflict, question, answer, authority shift, referral, quote, reconstruction."""
    sid = files.receive("lakefront")
    files.settle(sid)
    _, r = files.load(sid)
    assert [i.key for i in r.items] == ["tiv.conflict"] and r.authority["level"] == "senior_underwriter"
    with pytest.raises(Refused, match="cannot be closed by hand"):
        app.desk.close_item(MAYA, sid, files.version(sid), "tiv.conflict", "It is obviously the higher one")

    d = app.desk.draft(sid)
    assert "$10,900,000" in d["body"] and "$9,600,000" in d["body"]
    app.desk.send_question(MAYA, sid, files.version(sid), d["subject"], d["body"] + "\n\nCould you reply today?")
    sent = next(e for e in events_for(app.db, sid) if e["type"] == "message.approved")
    assert sent["actor_id"] == "maya" and sent["payload"]["edited"] and sent["payload"]["delivery"] == "simulated" and sent["payload"]["body"].endswith("Maya Ortiz\nTarnfield Commercial Insurance")
    assert files.status(sid) == "waiting_on_broker"

    app.desk.deliver_reply(sid, SYSTEM, background=False)
    f, r = files.load(sid)
    assert [d["version"] for d in f.all_docs if d["filename"] == "Lakefront_SOV_2027.xlsx"] == [1, 2]
    assert r.tiv["state"] == "conflict", "the application still says $9.6M, so a person has to record the answer"
    item = next(i for i in r.items if i.key == "tiv.conflict")
    assert item.ask is None and "The broker has replied and mentions $10,900,000" in item.detail and app.desk.draft(sid) is None, "an answered question is not drafted again"
    assert r.suggestion["step"] == "check_first" and "record the answer" in r.suggestion["why"]
    files.settle(sid)
    reply = next(d for d in f.all_docs if d["filename"] == "Broker's reply")
    app.desk.confirm_answer(MAYA, sid, files.version(sid), "stated_total", "$10,900,000", reply["id"], "the correct total insured value is $10,900,000")
    _, r = files.load(sid)
    assert r.items == [] and r.tiv["state"] == "confirmed" and r.suggestion["step"] == "refer"

    files.hand_over(sid, ELLEN)
    with pytest.raises(Refused, match="above your authority of \\$10,000,000"):
        files.decide(sid, ELLEN, "quote")
    files.decide(sid, ELLEN, "refer", RUTH, "Clean storage risk, but above my authority")
    with pytest.raises(Refused, match="Ruth Calder is working on this file"):
        files.decide(sid, ELLEN, "decline")
    files.decide(sid, RUTH, "quote")
    assert files.status(sid) == "quoted"

    decisions = app.db.all("SELECT * FROM decisions WHERE submission_id = ? ORDER BY id", sid)
    for row in decisions:
        sealed = json.loads(row["snapshot_json"])
        then = store.load(app.db, sid, up_to=sealed["known_up_to"])
        assert json.loads(json.dumps(store.review_of(then, app.guide, app.clock.today()).as_dict())) == sealed["review"], "the log alone must rebuild what was known"
        assert sealed["review"]["tiv"]["sum"] == 10_900_000
    assert [d["followed_suggestion"] for d in decisions] == [1, None]
    kinds = [x["kind"] for x in app.policy.records() if x["payload"].get("first_read_file") == sid]
    assert sorted(kinds) == ["decision", "submission"] and verify_chain(app.db)["ok"]


def test_a_guide_exception_needs_two_people(app, files):
    sid = files.receive("kessler")
    files.settle(sid, applies={"6.1": "The email describes a new paint booth", "6.2": "The email describes an oil-quench line"})
    files.hand_over(sid, RUTH)
    with pytest.raises(Refused, match="Guide exception, clauses 6.1, 6.2"):
        files.decide(sid, RUTH, "quote")                                # senior, within her limit, but nobody referred it to her
    with pytest.raises(Refused, match="Choose someone with enough authority"):
        files.decide(sid, RUTH, "refer", ELLEN)
    files.decide(sid, RUTH, "refer", VICTOR, "New finishing line, wants a second view")
    files.decide(sid, VICTOR, "quote", why="Booth is small and sprinklered, with a surcharge")
    assert files.status(sid) == "quoted"


def test_above_fifty_million_only_the_cuo(app, files):
    sid = files.receive("benning")
    files.settle(sid)
    files.hand_over(sid, RUTH)
    with pytest.raises(Refused, match="\\$63,200,000 is above your authority of \\$50,000,000"):
        files.decide(sid, RUTH, "quote")
    with pytest.raises(Refused, match="enough authority"):
        files.decide(sid, RUTH, "refer", RAJ)
    files.decide(sid, RUTH, "refer", VICTOR, "Above fifty million, needs the CUO")
    files.decide(sid, VICTOR, "decline", why="More hotel value in one flood zone than we want")
    assert files.status(sid) == "declined"


def test_the_clean_file_and_what_a_rationale_must_be(app, files):
    sid = files.receive("tolland")
    files.settle(sid)
    files.hand_over(sid, ELLEN)
    for why, message in [("ok", "at least 20 characters"), (files.load(sid)[0].packet["why"], "agent's wording")]:
        with pytest.raises(Refused, match=message):
            files.decide(sid, ELLEN, "quote", why=why)
    files.decide(sid, ELLEN, "quote")
    with pytest.raises(Refused, match="quoted"):
        files.decide(sid, ELLEN, "decline")


def test_departing_from_the_suggestion_is_allowed_and_recorded(app, files):
    sid = files.receive("tolland")
    files.settle(sid)
    files.hand_over(sid, ELLEN)
    files.decide(sid, ELLEN, "decline", why="Too much furniture stock on one street already")
    assert app.db.one("SELECT followed_suggestion AS f FROM decisions")["f"] == 0


def test_a_quote_is_blocked_while_anything_is_open_and_when_claims_go_stale(app, files):
    sid = files.receive("tolland")
    files.hand_over(sid, ELLEN, note="Broker needs an answer today, please look")
    with pytest.raises(Refused, match="cannot be quoted yet"):
        files.decide(sid, ELLEN, "quote")
    files.settle(sid, ELLEN)
    app.clock.base += timedelta(days=60)                                # issued December 1, so 95 days old by then
    with pytest.raises(Refused, match="Claims history is too old"):
        files.decide(sid, ELLEN, "quote")


def test_roles(app, files):
    sid = files.receive("tolland")
    for user in (DANA, NADIA):
        with pytest.raises(Refused, match="can look at files but not change them"):
            app.desk.close_item(user, sid, files.version(sid), "x", "reason")
    with pytest.raises(Refused, match="Only an underwriter"):
        files.decide(sid, MAYA, "quote")
    files.settle(sid)
    with pytest.raises(Refused, match="Maya Ortiz is working on this file"):
        files.hand_over(sid, ELLEN, by=TOM)
    app.desk.take(TOM, sid)
    files.hand_over(sid, ELLEN, by=TOM)
    with pytest.raises(Refused, match="with the underwriters"):
        app.desk.take(MAYA, sid)
    app.desk.take(RAJ, sid)
    with pytest.raises(Refused, match="Raj Iyer is working on this file"):
        files.decide(sid, ELLEN, "quote")


def test_an_assistant_cannot_set_aside_a_clause_that_applies(app, files):
    sid = files.receive("kessler")
    app.desk.answer_clause(MAYA, sid, files.version(sid), "6.1", "applies", "Paint booth in the email")
    with pytest.raises(Refused, match="Only an underwriter can set aside"):
        app.desk.answer_clause(MAYA, sid, files.version(sid), "6.1", "does_not_apply", "It is only small")


def test_a_person_can_raise_what_the_agent_missed(app, files):
    sid = files.receive("tolland")
    files.settle(sid)
    raise_it = lambda clause, result="applies": app.desk.answer_clause(MAYA, sid, files.version(sid), clause, result, "The report shows a fourth claim that is not listed")
    with pytest.raises(Refused, match="A person can raise it, but not set it aside"):
        raise_it("7.2", "does_not_apply")
    raise_it("7.2")
    assert files.load(sid)[1].outcome == "Refer" and files.load(sid)[1].suggestion["step"] == "refer"
    files.hand_over(sid, ELLEN)
    with pytest.raises(Refused, match="Guide exception, clause 7.2"):
        files.decide(sid, ELLEN, "quote")
    app.desk.answer_clause(ELLEN, sid, files.version(sid), "7.2", "does_not_apply", "Checked, it is the same claim twice")      # what a person raised, an underwriter can withdraw
    assert files.load(sid)[1].outcome == "Accepted"
    with pytest.raises(Refused, match="not one a person answers"):
        app.desk.answer_clause(ELLEN, sid, files.version(sid), "8.1", "applies", "Just trying")


def test_handing_over_with_open_items_needs_a_reason(app, files):
    sid = files.receive("ridgeway")
    with pytest.raises(Refused, match="Say why it should go to an underwriter now"):
        files.hand_over(sid, ELLEN)
    orrin = files.receive("orrin")
    app.desk.answer_clause(MAYA, orrin, files.version(orrin), "5.3", "applies", "EPS core panels in the email")
    files.hand_over(orrin, ELLEN)                                       # outside the guide: straight through, nothing chased
    files.decide(orrin, ELLEN, "decline", why="Combustible panels and ammonia, outside the guide")


def test_two_people_cannot_overwrite_each_other(app, files):
    sid = files.receive("tolland")
    seen = files.version(sid)
    app.desk.save_draft(MAYA, sid, seen, "Hello", "A message long enough to be saved")
    with pytest.raises(Refused, match="Someone changed this file"):
        app.desk.save_draft(MAYA, sid, seen, "Hello", "Another message long enough to be saved")


def test_corrections_must_point_at_the_document(app, files):
    sid = files.receive("tolland")
    sov = next(d for d in files.load(sid)[0].all_docs if d["filename"].endswith(".xlsx"))
    fix = lambda value, place, field="building_value": app.desk.correct(MAYA, sid, files.version(sid), field, "1", value, sov["id"], place, "Read from the wrong column")
    with pytest.raises(Refused, match="says \\$2,400,000, not \\$2,500,000"):
        fix("$2,500,000", "Locations!G4")
    with pytest.raises(Refused, match="not a usable building"):
        fix("about two million", "Locations!G4")
    fix("$900,000", "Locations!H4")
    f, r = files.load(sid)
    changed = [x for x in f.facts if x.field == "building_value" and x.item_no == "1"]
    assert [(x.value, x.basis, x.actor, x.place) for x in changed] == [(900_000, "person", "Maya Ortiz", "Locations!H4")]
    assert r.tiv["state"] == "conflict", "a wrong correction shows up at once"
    event = next(e for e in events_for(app.db, sid) if e["type"] == "value.corrected")
    assert event["payload"]["before"][0]["value"] == 2_400_000 and event["payload"]["reason"] == "Read from the wrong column"


def test_the_brokers_answer_must_come_from_the_broker(app, files):
    sid = files.receive("lakefront")
    application = next(d for d in files.load(sid)[0].all_docs if "Application" in d["filename"])
    with pytest.raises(Refused, match="has to come from the broker's reply"):
        app.desk.confirm_answer(MAYA, sid, files.version(sid), "stated_total", "$9,600,000", application["id"], "$9,600,000")


def test_a_policy_system_outage_loses_nothing(app, files):
    sid = files.receive("tolland")
    files.settle(sid)
    app.policy.set_available(False)
    files.hand_over(sid, ELLEN)
    assert files.status(sid) == "with_underwriter" and app.desk.pending_policy(sid)
    with pytest.raises(Refused, match="still not answering"):
        app.desk.retry_policy(MAYA, sid)
    app.policy.set_available(True)
    app.desk.retry_policy(MAYA, sid)
    assert app.desk.pending_policy(sid) is None and "policy.created" in types(app, sid)


def test_the_same_email_twice_makes_one_file(app, files):
    assert files.receive("tolland") == files.receive("tolland")
    assert app.db.one("SELECT COUNT(*) AS n FROM submissions")["n"] == 1


def test_unreadable_files_never_look_ready(app, files):
    sid = files.receive("two-warehouses")
    _, r = files.load(sid)
    assert {"unreadable.D2", "unreadable.D3", "missing.locations"} <= {i.key for i in r.items} and r.tiv["sum"] is None and r.authority["level"] is None


def test_a_failed_model_leaves_the_file_with_a_person(app, files, monkeypatch):
    from firstread.agents import orchestrator

    class Down:
        mode, model, calls = "live", "down", 0
        def create(self, **_):
            Down.calls += 1
            raise ModelError("The model service could not be reached.")
    monkeypatch.setattr(orchestrator.FirstRead, "_client", lambda self, mode, sid: Down())
    sid, _ = app.desk.receive(eml("tolland"))
    app.first_read.start(sid, SYSTEM, mode="live", background=False)
    _, r = files.load(sid)
    run = app.db.one("SELECT status, error FROM runs")
    assert run["status"] == "failed" and "could not be reached" in run["error"] and files.status(sid) == "with_assistant"
    assert {"unread.D1", "unread.D2", "unread.D3", "unread.D4", "unsure.guide.unchecked"} <= {i.key for i in r.items}
    assert Down.calls <= 4, "after the documents failed, the guide check and the packet do not wait for the same service"
    assert run["error"].count("could not be reached") == 1 and "the guide check" in run["error"], "one cause is reported once"
    # Nobody has read the documents, so nothing is known to be missing and the broker is not asked for it.
    missing = [i for i in r.items if i.kind == "missing"]
    assert missing and all(i.ask is None and "Not fully read" in i.detail for i in missing) and app.desk.draft(sid) is None
    assert r.suggestion["step"] == "check_first" and "Read the file again" in r.suggestion["why"]


class Puppet:
    """Stands in for the model. Readers finish at once, the packet writer gives up, and the guide checker says what it is told to."""
    mode, model = "live", "puppet"

    def __init__(self):
        self.guide, self.shown = [], []

    def create(self, *, conversation, turn, messages, **_):
        from firstread.agents.clients import ModelResponse
        call = lambda name, **i: {"type": "tool_use", "id": f"{name}{turn}", "name": name, "input": i}
        if conversation == "packet":
            return ModelResponse([{"type": "text", "text": "I would rather not."}], "end_turn", 1, 1, 1)
        if conversation == "guide":
            self.shown.append(messages[0]["content"])
            return ModelResponse([call("open_sections", sections=[4, 5, 6]), call("record_answers", **self.guide.pop(0))], "tool_use", 1, 1, 1)
        return ModelResponse([call("finish_document", document_type="other", rows_left_out=[])], "tool_use", 1, 1, 1)


def test_a_reply_adds_to_the_guide_check_and_cannot_undo_it(app, files, monkeypatch, guide):
    from firstread.agents import orchestrator
    puppet = Puppet()
    monkeypatch.setattr(orchestrator.FirstRead, "_client", lambda self, mode, sid: puppet)
    app.first_read.settings = replace(app.first_read.settings, mode="live")
    says = lambda clause, result, doc, quote: {"clause_id": clause, "result": result, "reason": "As quoted", "evidence": [{"document": doc, "place": "p1", "quote": quote}]}
    rest = lambda *used: [c for c in guide.rules["judgement_clauses"] if c not in used]
    puppet.guide = [{"answers": [says("4.5", "applies", "D2", "climate-controlled self storage"), says("5.6", "does_not_apply", "D2", "Vacant buildings None"), says("5.7", "does_not_apply", "D2", "Renovation or construction None")],
                     "not_mentioned": rest("5.6", "5.7")}]
    sid = files.receive("lakefront")
    answers = lambda: {f.clause_id: (f.result, f.source) for f in files.load(sid)[0].findings}
    first = answers()
    assert first["4.5"] == ("applies", "agent") and first["6.1"][0] == "not_mentioned"
    app.desk.answer_clause(MAYA, sid, files.version(sid), "6.1", "does_not_apply", "I asked, there is no spraying")

    def reply(text):
        m = EmailMessage()
        m["From"], m["Subject"], m["Date"], m["Message-ID"], m["In-Reply-To"] = "Joan Abery <joan@westmere-insurance.example>", "RE: Lakefront", "Tue, 05 Jan 2027 09:30:00 -0600", f"<{abs(hash(text))}@x.example>", app.db.one("SELECT source_message_id AS m FROM submissions")["m"]
        m.set_content(text)
        app.desk.accept(m.as_bytes(), SYSTEM, background=False)

    nothing = {"answers": [], "not_mentioned": []}
    puppet.guide = [nothing]
    reply("Thank you, all noted.")
    assert "was checked before" in puppet.shown[-1] and "climate-controlled" not in puppet.shown[-1], "only the new document is sent"
    assert answers() == {**first, "6.1": ("does_not_apply", "person")}, "nothing in the reply touches the guide, so every answer stands"

    puppet.guide = [nothing, {"answers": [says("6.1", "applies", "D6", "they put in a small paint booth at Erie")], "not_mentioned": []}]      # the word list does not accept "nothing"
    reply("One more thing, they put in a small paint booth at Erie.")
    _, r = files.load(sid)
    assert r.outcome == "Refer" and any(g["clause_id"] == "6.1" and g["result"] == "applies" for g in r.guide), "new evidence is raised even where a person had answered"

    monkeypatch.setattr(Puppet, "create", lambda self, **_: (_ for _ in ()).throw(ModelError("The model service could not be reached.")))
    reply("And a last note.")
    _, r = files.load(sid)
    assert any(i.key.startswith("unsure.guide_unfinished") for i in r.items), "earlier answers look complete, so the gap has to be said out loud"


def test_a_schedule_that_was_not_fully_read_holds_the_file(app, files):
    """The totals agree with the part that was read, so nothing else on the file would say that a location is missing."""
    from openpyxl import Workbook
    book, out = Workbook(), BytesIO()
    book.active.append(["No.", "Address", "Town", "State", "Building", "Contents", "Business income", "Total"])
    book.active.append([1, "12 Mill Road", "Dayton", "OH", 900_000, 100_000, 50_000, 1_050_000])
    book.active.append(["", "Total", "", "", 900_000, 100_000, 50_000, 1_050_000])
    book.create_sheet("Added").append([2, "40 Canal Street", "Toledo", "OH", 2_000_000, 300_000, 100_000, 2_400_000])      # no headings, so rules alone cannot read it
    book.save(out)
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"], m["Message-ID"] = "Joan Abery <joan@westmere-insurance.example>", "Two sites", "Tue, 05 Jan 2027 08:30:00 -0600", "<two-sites@x.example>"
    m.set_content("Schedule attached.")
    m.add_attachment(out.getvalue(), maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="Sites.xlsx")
    sid = app.desk.accept(m.as_bytes(), SYSTEM, background=False)
    _, r = files.load(sid)
    item = next(i for i in r.items if i.key.startswith("unread."))
    assert r.tiv["sum"] == 1_050_000 and r.tiv["state"] == "agrees" and item.title == "Sites.xlsx was not fully read" and "'Added' (row 1)" in item.detail
    assert r.suggestion["step"] == "check_first" and not any(i.ask for i in r.items if i.kind == "missing" and not i.evidence)
    assert app.db.one("SELECT status FROM runs WHERE submission_id = ?", sid)["status"] == "failed"


# --- the log itself


def marrow(part: str) -> bytes:
    """Two schedules that disagree, and five years of claims split between two insurers."""
    who = {"name": "Grace Ito", "firm": "Halden Brokerage", "address": "g.ito@halden-brokerage.example"}
    if part == "reply":
        return build_email("marrow", "reply", who, "RE: Marrow Paper Goods", "The Toledo building is $3,600,000. The lender's list is out of date, and Lorain was sold last spring.\n\nGrace",
                           datetime.fromisoformat("2027-01-05T13:30:00-06:00"), [], in_reply_to="<marrow-submission@halden-brokerage.example>")
    schedule = lambda file, rows: {"kind": "schedule", "pdf_table": True, "file": file, "title": "Schedule of values", "insured": "Marrow Paper Goods, Inc.", "money_columns": [5, 6, 7, 8], "rows": rows[:-1], "total": rows[-1],
                                   "header": ["Loc", "Address", "City", "State", "Year built", "Building", "Contents", "Business income", "Total"]}
    losses = lambda file, issued, period, claims: {"kind": "claims", "file": file, "insurer": "An insurer", "insured": "Marrow Paper Goods, Inc.", "issued": issued, "period": period, "claims": claims}
    return build_email("marrow", "submission", who, "Marrow Paper Goods, two Ohio warehouses", "Paper goods, stored and distributed from Toledo and Akron.\n\nGrace", datetime.fromisoformat("2027-01-04T10:00:00-06:00"), [
        {"kind": "application", "file": "Application.pdf", "heading": "Halden Brokerage", "sections": [{"title": "Applicant", "rows": [["Named insured", "Marrow Paper Goods, Inc."], ["Business description", "Warehousing and distribution of paper goods"],
                                                                                                                                      ["Lines of cover", "Property"], ["Proposed policy start", "03/01/2027"], ["Total insured value", "$9,000,000"]]}]},
        schedule("SOV.pdf", [["1", "915 Matzinger Road", "Toledo", "OH", "1987", "$3,600,000", "$1,800,000", "$700,000", "$6,100,000"], ["2", "40 Canal Street", "Akron", "OH", "1999", "$1,900,000", "$700,000", "$300,000", "$2,900,000"],
                             ["", "Total", "", "", "", "$5,500,000", "$2,500,000", "$1,000,000", "$9,000,000"]]),
        schedule("Lender.pdf", [["1", "40 Canal St.", "Akron", "OH", "1999", "$1,900,000", "$700,000", "$300,000", "$2,900,000"], ["2", "915 Matzinger Rd.", "Toledo", "OH", "1987", "$4,900,000", "$1,800,000", "$700,000", "$7,400,000"],
                                ["3", "8 Pier Lane", "Lorain", "OH", "2004", "$800,000", "$150,000", "$50,000", "$1,000,000"], ["", "Total", "", "", "", "$7,600,000", "$2,650,000", "$1,050,000", "$11,300,000"]]),
        losses("Losses_new.pdf", "12/20/2026", ["03/01/2024", "03/01/2027"], [["02/11/2025", "Property", "Water damage, Toledo", "Closed", 20000, 0], ["06/02/2026", "Property", "Hail, Akron roof", "Closed", 31000, 0]]),
        losses("Losses_old.pdf", "12/02/2026", ["03/01/2022", "03/01/2024"], [["09/14/2022", "Property", "Break-in, Akron", "Closed", 9000, 0]])])


def test_two_schedules_that_disagree_from_email_to_a_settled_value(app, files):
    """Until this was tested, the later schedule quietly won, and claims in a second report replaced those in the first."""
    sid = app.desk.accept(marrow("submission"), SYSTEM, background=False)
    file, r = files.load(sid)
    open_now = {i.key for i in r.items}
    assert r.tiv["sum"] == 9_000_000 and r.tiv["state"] == "uncounted_rows" and r.authority["amount"] == 11_300_000              # the schedule that agrees with the application is used
    assert {"conflict.building_value", "tiv.elsewhere.Lender.pdf.Lorain"} <= open_now and "conflict.year_built" not in open_now
    assert not open_now & {"short.claims_history", "stale.claims_history", "unsure.claims_listed"} and len(r.claims) == 3 and any(g["clause_id"] == "7.2" for g in r.guide)
    assert "Toledo: SOV.pdf says $3,600,000 and Lender.pdf says $4,900,000" in app.desk.draft(sid)["body"]

    lender, sov = (next(d["id"] for d in file.all_docs if d["filename"] == f) for f in ("Lender.pdf", "SOV.pdf"))
    with pytest.raises(Refused, match="Ask the broker first"):
        app.desk.set_aside(MAYA, sid, files.version(sid), lender, "I think this one is old")
    app.desk.correct(MAYA, sid, files.version(sid), "building_value", "1", "$3,600,000", sov, "p1t1!F2", "The schedule says so")
    assert "conflict.building_value" in {i.key for i in files.load(sid)[1].items}                                              # pointing at one side again settles nothing

    app.desk.send_question(MAYA, sid, files.version(sid), app.desk.draft(sid)["subject"], app.desk.draft(sid)["body"])
    app.desk.accept(marrow("reply"), SYSTEM, background=False)
    reply = next(d["id"] for d in files.load(sid)[0].all_docs if d["filename"] == "Broker's reply")
    app.desk.correct(MAYA, sid, files.version(sid), "building_value", "1", "$3,600,000", reply, "p1", "The broker's answer")
    assert "conflict.building_value" not in {i.key for i in files.load(sid)[1].items}
    app.desk.set_aside(MAYA, sid, files.version(sid), lender, "The broker says the lender's list is out of date")
    file, r = files.load(sid)
    assert r.tiv["state"] == "agrees" and r.authority["amount"] == 9_000_000 and not {i.key for i in r.items} & {"tiv.conflict", "tiv.elsewhere.Lender.pdf.Lorain"}
    assert any("Maya Ortiz set aside Lender.pdf" in n["text"] for n in r.notices) and types(app, sid)[-1] == "document.set_aside"
    app.desk.use_again(MAYA, sid, files.version(sid), lender)
    assert "tiv.elsewhere.Lender.pdf.Lorain" in {i.key for i in files.load(sid)[1].items}


def test_claims_from_two_reports_do_not_hide_each_other(app, files):
    """Every report counts its claims from 1. Three or more claims are a guide exception, so none may go missing."""
    sid = files.receive("benning")
    file, before = files.load(sid)
    assert len(before.claims) == 2
    second = Reading("Older_Loss_Run.pdf", {"pages": [], "grids": [], "kind": "pdf"})
    second.facts = [{"field": f, "item_kind": "claim", "item_no": "1", "value": v, "display": str(v), "place": "p1", "quote": str(v), "basis": "stated"} for f, v in (("claim_date", "2023-05-02"), ("claim_amount", 9_000))]
    with app.db.tx() as c:
        _number_claims(c, sid, "another-document", second)
        for f in second.facts:
            store.add_fact(c, sid, f, 10_000, "2027-01-05T09:00:00-06:00", None)
    after = files.load(sid)[1]
    assert {f["item_no"] for f in second.facts} == {"3"} and len(after.claims) == 3 and any(g["clause_id"] == "7.2" for g in after.guide)


def test_the_log_cannot_be_edited_through_the_database(app, files):
    files.receive("tolland")
    for table in ("events", "facts", "findings", "documents", "decisions", "packets", "notes", "supersessions"):
        for sql in (f"UPDATE {table} SET rowid = rowid", f"DELETE FROM {table}"):
            if app.db.one(f"SELECT 1 AS x FROM {table}"):
                with pytest.raises(sqlite3.IntegrityError, match="append-only"), app.db.tx() as c:
                    c.execute(sql)


def test_tampering_behind_the_triggers_is_detected(app, files):
    files.receive("tolland")
    assert verify_chain(app.db)["ok"]
    with app.db.tx() as c:
        c.execute("DROP TRIGGER events_no_update")
        c.execute("UPDATE events SET summary = 'nothing happened' WHERE seq = 5")
    assert verify_chain(app.db) == {"ok": False, "entries": 4, "broken_at": 5}


def test_a_changed_original_is_detected(app, files):
    sid = files.receive("tolland")
    sha = files.load(sid)[0].all_docs[1]["sha256"]
    (app.originals.folder / sha).write_bytes(b"something else")
    with pytest.raises(RuntimeError, match="has changed on disk"):
        app.originals.get(sha)


def test_two_decisions_at_the_same_moment_leave_one(app, files, monkeypatch):
    """Both requests pass every check before either writes. The second write has to fail as a whole."""
    sid = files.receive("orrin")
    files.hand_over(sid, ELLEN, "Ammonia plant, please look now")
    version, together, seal = files.version(sid), threading.Barrier(2, timeout=20), app.desk.snapshot
    monkeypatch.setattr(app.desk, "snapshot", lambda *a: (together.wait(), seal(*a))[1])

    def decide(what):
        try:
            app.desk.decide(ELLEN, sid, version, what, "Ammonia refrigeration is outside the guide", VICTOR.id if what == "refer" else None)
            return "saved"
        except Refused as e:
            return e.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(decide, ["decline", "refer"])) == ["saved", "stale"]
    assert len(app.db.all("SELECT id FROM decisions WHERE submission_id = ?", sid)) == 1
    assert len(app.db.all("SELECT seq FROM events WHERE submission_id = ? AND type = 'decision.made'", sid)) == 1
    assert verify_chain(app.db)["ok"]
