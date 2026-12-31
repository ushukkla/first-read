"""The deterministic review: arithmetic, dates, authority and coded guide rules, at their exact edges."""
from datetime import date, timedelta

import pytest
from conftest import ELLEN, RUTH, VICTOR

from firstread.domain.authority import level_for
from firstread.domain.checks import Doc, Fact, Finding, Note, review
from firstread.workflow import quote_blockers, suggestion_for

TODAY = date(2027, 1, 5)
_ids = iter(range(1, 1_000_000))


def fact(field, value, no=None, kind=None, doc="app", **kw):
    return Fact(id=next(_ids), field=field, value=value, display=kw.pop("display", str(value)), item_no=no, item_kind=kind or ("location" if no else None), document_id=doc, document=f"{doc}.pdf", place="p1", quote=str(value), **kw)


def complete(guide, amounts=((4_000_000, 1_000_000, 500_000),), total=None, **change):
    """Facts for a file with nothing wrong with it. Keyword arguments replace a field for location 1 or the file."""
    facts = [fact("insured_name", "Acme Offices LLC"), fact("business_description", "Office building owner"), fact("coverage_requested", ["property"]), fact("policy_start", "2027-03-01"),
             fact("stated_total", total if total is not None else sum(map(sum, amounts))), fact("claims_issued", "2026-12-20", doc="loss"), fact("claims_from", "2022-03-01", doc="loss"), fact("claims_to", "2027-03-01", doc="loss")]
    for i, (b, c, bi) in enumerate(amounts, start=1):
        no = str(i)
        facts += [fact(k, v, no, doc="sov") for k, v in dict(address=f"{i} Main Street", state="OH", building_value=b, contents_value=c, business_income_value=bi, year_built=1990, construction="fire_resistive", sprinklered=True).items()]
    for name, value in change.items():
        for f in facts:
            if f.field == name and f.item_no in (None, "1"):
                f.value = value
    return facts


def findings(guide, **answers):
    out = [Finding("4.1", "applies", "Offices", [{}])]
    out += [Finding(c, answers.get(c.replace(".", "_"), "not_mentioned"), "reason") for c in guide.rules["judgement_clauses"]]
    return out


def run(guide, facts, notes=(), found=None, today=TODAY, docs=(Doc("app", "D1", "app.pdf"),)):
    return review(list(docs), facts, findings(guide) if found is None else found, list(notes), guide, today)


def keys(r):
    return [i.key for i in r.items]


def test_a_complete_file_is_clear(guide):
    r = run(guide, complete(guide))
    assert keys(r) == [] and r.suggestion["step"] == "consider_quoting" and r.tiv["state"] == "agrees" and all(e["status"] == "ok" for e in r.essentials)


# --- authority, inclusive at both limits


@pytest.mark.parametrize("total, level, may_quote", [
    (9_999_999, "underwriter", (True, True, True)), (10_000_000, "underwriter", (True, True, True)), (10_000_001, "senior_underwriter", (False, True, True)),
    (50_000_000, "senior_underwriter", (False, True, True)), (50_000_001, "chief_underwriting_officer", (False, False, True)),
])
def test_authority_at_the_exact_limits(guide, total, level, may_quote):
    r = run(guide, complete(guide, ((total - 2, 1, 1),)))
    assert r.authority["level"] == level
    assert tuple(not quote_blockers(r, u, None, guide.rules["authority"]) for u in (ELLEN, RUTH, VICTOR)) == may_quote
    assert r.suggestion["step"] == ("consider_quoting" if level == "underwriter" else "refer")


def test_the_suggestion_fits_the_person_deciding(guide):
    """A senior who quotes what a senior may quote is not departing from the first read. The override rate would be wrong if they were."""
    limits, big = guide.rules["authority"], complete(guide, ((17_000_000, 500_000, 500_000),))
    r = run(guide, big)
    assert suggestion_for(r, ELLEN, limits)["step"] == "refer" and "above an underwriter's authority" in r.suggestion["why"]
    assert suggestion_for(r, RUTH, limits)["step"] == "consider_quoting" and "$18,000,000 is within a senior underwriter's authority" in suggestion_for(r, RUTH, limits)["why"]
    exception = run(guide, big, found=findings(guide, **{"6_1": "applies"}))
    assert suggestion_for(exception, RUTH, limits)["step"] == "refer"


def test_no_insured_value_means_nobody_can_quote(guide):
    assert level_for(None, guide.rules["authority"]) is None
    r = run(guide, [f for f in complete(guide) if f.item_no is None and f.field != "stated_total"])
    assert all(quote_blockers(r, u, None, guide.rules["authority"]) for u in (ELLEN, RUTH, VICTOR))


# --- insured value


def test_one_dollar_of_disagreement_is_a_conflict(guide):
    r = run(guide, complete(guide, total=5_500_001))
    assert r.tiv["state"] == "conflict" and "tiv.conflict" in keys(r) and r.suggestion["step"] == "ask_broker"


def test_the_higher_figure_sets_authority_while_in_dispute(guide):
    r = run(guide, complete(guide, ((9_000_000, 400_000, 200_000),), total=10_900_000))
    assert r.authority == {"level": "senior_underwriter", "amount": 10_900_000, "provisional": True}


def test_rounded_figures_agree_only_to_their_precision(guide):
    def with_note(value, rounding, amounts):
        return run(guide, complete(guide, amounts) + [fact("stated_total", value, doc="email", rounding=rounding)])
    assert with_note(9_600_000, 100_000, ((9_000_000, 500_000, 120_000),)).tiv["state"] == "agrees"       # 9.62M, said as $9.6M
    assert with_note(9_600_000, 100_000, ((9_000_000, 500_000, 160_000),)).tiv["state"] == "conflict"     # 9.66M would round to $9.7M


@pytest.mark.parametrize("field", ["building_value", "contents_value", "business_income_value"])
def test_a_blank_is_missing_and_a_zero_is_not(guide, field):
    blank = run(guide, complete(guide, **{field: None}))
    assert blank.tiv["state"] == "incomplete" and f"missing.{field}" in keys(blank) and not blank.tiv["settled"]
    zero = run(guide, complete(guide, ((4_000_000, 0, 0),)))
    assert keys(zero) == []


def test_a_missing_value_does_not_hide_a_total_that_is_already_too_low(guide):
    """The locations known so far are worth more than the total stated, so the total is wrong whatever the missing value is."""
    low = run(guide, complete(guide, ((4_000_000, None, 500_000),), total=4_000_000))
    assert {"missing.contents_value", "tiv.conflict"} <= set(keys(low)) and low.tiv["state"] == "incomplete"
    item = next(i for i in low.items if i.key == "tiv.conflict")
    assert "add up to $4,500,000 with some values still to come, but app.pdf says" in item.detail and "already add up to $4,500,000" in item.ask
    assert "tiv.conflict" not in keys(run(guide, complete(guide, ((4_000_000, None, 500_000),), total=9_000_000)))       # the rest may be the missing value


def test_a_location_that_does_not_add_up(guide):
    r = run(guide, complete(guide) + [fact("location_total", 5_400_000, "1", doc="sov")])
    assert "tiv.row.1" in keys(r) and r.tiv["state"] == "conflict"


def test_rows_outside_the_total_block_even_when_every_total_agrees(guide):
    note = Note("uncounted_row", "k", {"document": "sov.xlsx", "place": "S!9", "text": "3 Terminal Road", "amount": 6_000_000}, "sov")
    r = run(guide, complete(guide), [note])
    assert "tiv.uncounted_rows" in keys(r) and r.authority["amount"] == 11_500_000 and r.authority["level"] == "senior_underwriter"
    note.payload["amount"] = 0
    item = next(i for i in run(guide, complete(guide), [note]).items if i.key == "tiv.uncounted_rows")
    assert "a location that is not in the total" in item.title and "lists 3 Terminal Road (no values given) outside the total" in item.ask


def test_only_the_brokers_answer_settles_a_conflict_and_only_if_it_matches(guide):
    facts = complete(guide, total=5_000_000)
    right = run(guide, facts + [fact("stated_total", 5_500_000, doc="reply", basis="broker_confirmed", seq=9)])
    assert right.tiv["state"] == "confirmed" and keys(right) == []
    wrong = run(guide, facts + [fact("stated_total", 5_200_000, doc="reply", basis="broker_confirmed", seq=9)])
    assert wrong.tiv["state"] == "conflict" and "tiv.conflict" in keys(wrong)
    later = run(guide, facts + [fact("stated_total", 5_500_000, doc="reply", basis="broker_confirmed", seq=9), fact("stated_total", 6_000_000, doc="new", seq=12)])
    assert later.tiv["state"] == "conflict"


def test_an_inferred_value_does_not_count_as_stated(guide):
    facts = complete(guide)
    next(f for f in facts if f.field == "year_built").basis = "inferred"
    next(f for f in facts if f.field == "policy_start").basis = "inferred"
    assert {"missing.year_built", "missing.policy_start"} <= set(keys(run(guide, facts)))


# --- claims history


@pytest.mark.parametrize("age, stale", [(0, False), (90, False), (91, True)])
def test_claims_history_age(guide, age, stale):
    r = run(guide, complete(guide, claims_issued=(TODAY - timedelta(days=age)).isoformat()))
    assert ("stale.claims_history" in keys(r)) == stale


def test_a_file_goes_stale_while_it_waits(guide):
    facts = complete(guide, claims_issued="2026-12-20")
    assert keys(run(guide, facts, today=date(2027, 3, 20))) == [] and "stale.claims_history" in keys(run(guide, facts, today=date(2027, 3, 21)))


@pytest.mark.parametrize("start, short", [("2022-03-01", False), ("2022-03-02", True)])
def test_claims_history_length(guide, start, short):
    assert ("short.claims_history" in keys(run(guide, complete(guide, claims_from=start)))) == short


def test_missing_claims_history(guide):
    r = run(guide, [f for f in complete(guide) if not f.field.startswith("claims_")])
    assert "missing.claims_history" in keys(r) and r.suggestion["step"] == "ask_broker"


# --- coded guide rules


def outcome(guide, facts):
    r = run(guide, facts)
    return r.outcome, {g["clause_id"] for g in r.guide if g["result"] == "applies"}


@pytest.mark.parametrize("change, amounts, clause, applies", [
    (dict(year_built=1959), None, "5.5", True), (dict(year_built=1960), None, "5.5", False),
    (dict(construction="frame"), ((2_500_000, 1, 1),), "5.2", False), (dict(construction="frame"), ((2_500_001, 1, 1),), "5.2", True),
    (dict(sprinklered=False), ((5_000_000, 1, 1),), "5.4", False), (dict(sprinklered=False), ((5_000_001, 1, 1),), "5.4", True),
    (dict(state="TX"), None, "3.2", True), (dict(state="FL"), None, "3.3", True), (dict(state="PR"), None, "3.3", True), (dict(state="OH"), None, "3.3", False),
])
def test_coded_rules_at_their_edges(guide, change, amounts, clause, applies):
    _, ids = outcome(guide, complete(guide, amounts or ((4_000_000, 1_000_000, 500_000),), **change))
    assert (clause in ids) == applies


def claim(no, day, amount):
    return [fact("claim_date", day, no, "claim", "loss"), fact("claim_amount", amount, no, "claim", "loss")]


def test_claims_that_are_stated_but_not_listed_need_a_person(guide):
    """Clauses 7.2 and 7.3 look at each claim. If the list is short, they would pass without having seen everything."""
    count = lambda n: fact("claims_count", n, doc="loss")
    claim = lambda no: [fact("claim_date", "2025-03-01", no=no, kind="claim", doc="loss"), fact("claim_amount", 9_000, no=no, kind="claim", doc="loss")]
    short = run(guide, complete(guide) + [count(3), *claim("1")])
    item = next(i for i in short.items if i.key == "unsure.claims_listed")
    assert item.clearable and "gives 3 claims. 1 is listed" in item.detail and short.suggestion["step"] == "check_first"
    for facts in ([count(1), *claim("1")], [count(0)]):
        assert not run(guide, complete(guide) + facts).items


def test_claims_rules(guide):
    two = complete(guide) + claim("1", "2024-01-01", 250_000) + claim("2", "2025-01-01", 10)
    assert outcome(guide, two)[0] == "Accepted"
    assert "7.2" in outcome(guide, two + claim("3", "2026-01-01", 10))[1]
    assert "7.2" not in outcome(guide, two + claim("3", "2021-12-31", 10))[1]          # more than five years ago
    assert "7.3" in outcome(guide, complete(guide) + claim("1", "2024-01-01", 250_001))[1]


def test_hotels_above_six_stories_move_to_the_refer_clause(guide):
    found = [Finding("4.8", "applies", "Hotel", [{}]), *findings(guide)[1:]]
    for stories, refer in ((6, False), (7, True)):
        r = run(guide, complete(guide) + [fact("stories", stories, "1", doc="sov")], found=found)
        assert ("4.9" in {g["clause_id"] for g in r.guide}) == refer


def test_the_strictest_clause_wins_and_missing_items_are_not_chased_outside_the_guide(guide):
    facts = [f for f in complete(guide, state="FL", year_built=1900) if not f.field.startswith("claims_")]
    r = run(guide, facts)
    assert r.outcome == "Not accepted" and r.suggestion["step"] == "consider_declining" and "missing.claims_history" in keys(r)


def test_a_guide_exception_is_never_a_quote(guide):
    r = run(guide, complete(guide), found=findings(guide, **{"6_1": "applies"}))
    assert r.suggestion["step"] == "refer"
    for u in (ELLEN, RUTH, VICTOR):
        assert [b["key"] for b in quote_blockers(r, u, None, guide.rules["authority"])] == ["exception"]
    referred = {"by": "ellen", "to": "ruth"}
    assert not quote_blockers(r, RUTH, referred, guide.rules["authority"])
    assert quote_blockers(r, RUTH, {"by": "ruth", "to": "ruth"}, guide.rules["authority"])        # nobody clears their own exception


@pytest.mark.parametrize("found", ["cannot_tell", "unanswered", "no industry"])
def test_an_open_guide_question_blocks(guide, found):
    f = {"cannot_tell": findings(guide, **{"5_6": "cannot_tell"}), "unanswered": findings(guide)[:-1], "no industry": findings(guide)[1:]}[found]
    r = run(guide, complete(guide), found=f)
    assert r.items and r.suggestion["step"] != "consider_quoting" and quote_blockers(r, VICTOR, None, guide.rules["authority"])


def test_documents_that_disagree_on_who_is_insured(guide):
    r = run(guide, complete(guide) + [fact("insured_name", "Acme Trucking, Inc.", doc="loss")])
    assert "conflict.insured_name" in keys(r)
    assert keys(run(guide, complete(guide) + [fact("insured_name", "ACME OFFICES", doc="loss")])) == []


def test_a_person_can_close_an_unreadable_document_but_not_a_value_conflict(guide):
    docs = [Doc("app", "D1", "app.pdf"), Doc("x", "D2", "scan.pdf", readable=False, problem="no_text", problem_detail="A scan")]
    note = lambda k: Note("cleared", k, {"title": "t", "reason": "r"}, actor="Maya Ortiz")
    assert "unreadable.D2" in keys(run(guide, complete(guide), docs=docs)) and "unreadable.D2" not in keys(run(guide, complete(guide), [note("unreadable.D2")], docs=docs))
    assert "tiv.conflict" in keys(run(guide, complete(guide, total=1), [note("tiv.conflict")]))


@pytest.mark.parametrize("kind", ["read_failed", "suspicious_text", "column_doubt", "version_doubt", "sheet_doubt", "claims_unmapped", "not_agent_read", "guide_unfinished"])
def test_every_doubt_blocks_until_a_person_has_looked(guide, kind):
    doubt = Note(kind, f"doubt.{kind}", {"document": "sov.xlsx", "place": "SOV!A1", "text": "Something is off", "detail": "Something is off", "reason": "Something is off"}, "sov")
    clean, r = run(guide, complete(guide)), run(guide, complete(guide), [doubt])
    item = next(i for i in r.items if i.key == doubt.key)
    assert not clean.items and item.clearable and r.suggestion["step"] == "check_first"
    assert not run(guide, complete(guide), [doubt, Note("cleared", doubt.key, {"title": "t", "reason": "r"}, actor="Maya Ortiz")]).items


# --- several documents about the same thing. Nothing may be overwritten quietly


SOV = (Doc("app", "D1", "app.pdf", type="application"), Doc("sov", "D2", "sov.pdf", type="schedule_of_values"))


def listing(doc, *rows, seq=0):
    """A list of locations as one document gives it. Each row is (address, building value) with the usual rest."""
    return [fact(k, v, str(i), doc=doc, seq=seq) for i, (address, building) in enumerate(rows, start=1)
            for k, v in dict(address=address, building_value=building, contents_value=1_000_000, business_income_value=500_000).items()]


def test_two_documents_that_value_a_location_differently_are_a_question(guide):
    """The most serious error is a wrong insured value, so the later document must not simply win."""
    base = complete(guide)
    same = run(guide, base + listing("other", ("1 Main St.", 4_000_000)), docs=SOV)
    assert keys(same) == [] and same.tiv["state"] == "agrees" and same.tiv["sum"] == 5_500_000
    r = run(guide, base + listing("other", ("1 Main St.", 9_000_000), seq=5), docs=SOV)
    item = next(i for i in r.items if i.key == "conflict.building_value")
    assert "sov.pdf says 4000000 and other.pdf says 9000000" in item.detail and item.ask.endswith("Which is correct?") and len(item.evidence) == 2
    assert r.tiv["sum"] == 5_500_000 and r.tiv["state"] == "conflict" and not r.tiv["settled"] and r.tiv["rows"][0]["rivals"]["building_value"]["value"] == 9_000_000
    assert r.authority == {"level": "senior_underwriter", "amount": 10_500_000, "provisional": True} and r.suggestion["step"] == "ask_broker"
    assert next(e for e in r.essentials if e["label"] == "Building")["status"] == "conflict"
    year = run(guide, base + [fact("address", "1 Main Street", "1", doc="other"), fact("year_built", 1950, "1", doc="other")], docs=SOV)
    assert keys(year) == ["conflict.year_built"] and year.tiv["state"] == "agrees"


def test_a_second_list_is_matched_by_address_not_by_its_numbering(guide):
    two = complete(guide, ((4_000_000, 1_000_000, 500_000), (2_000_000, 1_000_000, 500_000)))
    assert keys(run(guide, two + listing("other", ("2 Main St", 2_000_000), ("1 Main St", 4_000_000)))) == []
    r = run(guide, two + listing("other", ("2 Main St", 2_000_000), ("77 Elm Road", 3_000_000)))
    item = next(i for i in r.items if i.key.startswith("tiv.elsewhere."))
    assert "other.pdf also lists 77 Elm Road at $4,500,000" in item.detail.replace("Other.pdf", "other.pdf") and item.clearable
    assert r.tiv["state"] == "uncounted_rows" and r.tiv["sum"] == 9_000_000 and r.authority["amount"] == 13_500_000
    closed = Note("cleared", item.key, {"title": item.title, "reason": "Sold in November, says the broker"}, actor="Maya Ortiz")
    done = run(guide, two + listing("other", ("2 Main St", 2_000_000), ("77 Elm Road", 3_000_000)), [closed])
    assert keys(done) == [] and done.tiv["state"] == "agrees" and done.authority["amount"] == 9_000_000


def test_a_gap_in_one_list_is_filled_from_another(guide):
    facts = complete(guide, year_built=None)
    assert keys(run(guide, facts)) == ["missing.year_built"]
    assert keys(run(guide, facts + [fact("address", "1 Main Street", "1", doc="other"), fact("year_built", 1990, "1", doc="other")])) == []


def test_a_correction_says_what_a_document_says_and_only_the_broker_settles_it(guide):
    """Pointing at one of two documents that disagree is not an answer. Pointing at the broker's reply is."""
    sov = [f for f in complete(guide) if not (f.field == "building_value" and f.document_id == "sov")]
    other, mine = listing("other", ("1 Main St", 4_200_000), seq=2), lambda value, doc, seq=5: fact("building_value", value, "1", doc=doc, basis="person", actor="Maya Ortiz", seq=seq)
    misread = run(guide, complete(guide) + [f for f in other if f.field != "building_value"] + [mine(4_000_000, "other")], docs=SOV)
    assert keys(misread) == []                                                       # the other document was read wrongly, and now they agree
    sided = run(guide, sov + [mine(4_000_000, "sov")] + other, docs=SOV)
    assert keys(sided) == ["conflict.building_value"]                                # saying again what the schedule says settles nothing
    email = run(guide, complete(guide) + [mine(4_500_000, "email")], docs=SOV)
    assert keys(email) == ["conflict.building_value"] and email.tiv["sum"] == 5_500_000
    replied = [*SOV, Doc("reply", "D4", "Broker's reply", is_email=True, seq=4, from_reply=True)]
    settled = run(guide, complete(guide) + other + [mine(4_000_000, "reply")], docs=replied)
    assert keys(settled) == [] and settled.tiv["rows"][0]["values"]["building_value"]["basis"] == "person"
    changed = run(guide, complete(guide) + other + [mine(4_200_000, "reply")], docs=replied)
    assert changed.tiv["sum"] == 5_700_000 and keys(changed) == ["tiv.conflict"]     # the broker's figure is used, and now the stated total is off
    later = run(guide, complete(guide) + other + [mine(4_000_000, "reply")] + listing("newer", ("1 Main St", 4_300_000), seq=9), docs=replied)
    assert keys(later) == ["conflict.building_value"] and "newer.pdf says 4300000" in later.items[0].detail


def test_the_broker_is_not_asked_twice_about_a_location(guide):
    facts = complete(guide) + listing("other", ("1 Main St", 4_200_000), seq=2)
    r = run(guide, facts, docs=[*SOV, Doc("reply", "D4", "Broker's reply", is_email=True, seq=7, from_reply=True)])
    assert keys(r) == ["conflict.building_value"]
    assert r.items[0].ask is None and "Read the reply, then enter what it says" in r.items[0].detail and r.suggestion["step"] == "check_first"


def claim_in(no, day, amount, doc):
    return [fact("claim_date", day, no, "claim", doc=doc), fact("claim_amount", amount, no, "claim", doc=doc)]


def test_claims_split_between_two_insurers(guide):
    """Five years are often two reports. Each has to be fresh, and together they must leave no gap."""
    base = [f for f in complete(guide) if not f.field.startswith("claims_")]
    report = lambda doc, issued, start, end: [fact("claims_issued", issued, doc=doc), fact("claims_from", start, doc=doc), fact("claims_to", end, doc=doc)]
    new, old = report("new", "2026-12-20", "2024-03-01", "2027-03-01"), report("old", "2026-12-01", "2022-03-01", "2024-03-01")
    assert keys(run(guide, base + new + old)) == [] == keys(run(guide, base + old + new))
    assert keys(run(guide, base + new)) == ["short.claims_history"]
    assert keys(run(guide, base + new + report("old", "2026-12-01", "2022-03-01", "2024-02-01"))) == ["short.claims_history"]     # a month is missing
    assert keys(run(guide, base + new + report("old", "2026-06-01", "2022-03-01", "2024-03-01"))) == ["stale.claims_history"]
    whole = report("fresh", "2027-01-02", "2022-03-01", "2027-03-01")
    assert keys(run(guide, base + report("stale", "2026-06-01", "2022-03-01", "2027-03-01") + whole)) == []                      # the fresh one covers it
    counted = [fact("claims_count", 2, doc="new"), fact("claims_count", 1, doc="old")]
    claims = claim_in("1", "2025-01-01", 10_000, "new") + claim_in("2", "2026-01-01", 20_000, "new") + claim_in("3", "2023-01-01", 30_000, "old")
    r = run(guide, base + new + old + counted + claims)
    assert keys(r) == [] and any(g["clause_id"] == "7.2" for g in r.guide)                                                      # three claims in all
    assert keys(run(guide, base + new + old + counted + claims[:-2])) == ["unsure.claims_listed"]


def test_a_claim_repeated_in_a_newer_report_counts_once(guide):
    twice = complete(guide) + claim_in("1", "2025-01-01", 10_000, "loss") + claim_in("2", "2025-01-01", 10_000, "newer")
    assert len(run(guide, twice).claims) == 1
    assert len(run(guide, complete(guide) + claim_in("1", "2025-01-01", 10_000, "loss") + claim_in("2", "2025-01-01", 10_000, "loss")).claims) == 2    # one report, so two claims
