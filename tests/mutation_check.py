"""Break the safeguards on purpose and check that the tests notice.

    python tests/mutation_check.py

Works on a temporary copy. Each change below removes one protection the product relies on. If the test suite still
passes with the protection gone, the tests are not testing it. Takes about ten minutes.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CHANGES = [
    ("authority limit exclusive instead of inclusive","backend/firstread/domain/authority.py","if amount <= limits[level]:","if amount < limits[level]:"),
    ("quote limit not enforced","backend/firstread/workflow.py","    elif amount > limit:\n","    elif False:\n"),
    ("exceptions not gated","backend/firstread/workflow.py","    if review.outcome in (\"Refer\", \"Not accepted\"):\n        ids","    if False:\n        ids"),
    ("own exception can be cleared","backend/firstread/workflow.py","referral[\"to\"] == user.id and referral[\"by\"] != user.id","referral[\"to\"] == user.id"),
    ("open items do not block","backend/firstread/workflow.py","for i in review.items]\n    if review.outcome","for i in []]\n    if review.outcome"),
    ("blank read as zero","backend/firstread/domain/checks.py","    return f is not None and f.value is not None and f.basis != \"inferred\"","    return f is not None"),
    ("inferred counts as stated","backend/firstread/domain/checks.py","f.value is not None and f.basis != \"inferred\"","f.value is not None"),
    ("$1 tolerance","backend/firstread/domain/checks.py","if stated.rounding > 1 else stated.value == total","if stated.rounding > 1 else abs(stated.value - total) <= 1"),
    ("lowest figure sets authority","backend/firstread/domain/checks.py","highest = max(in_play)","highest = min(in_play)"),
    ("later document wins quietly","backend/firstread/domain/checks.py","        elif f.field in COMPARED and f.value != used.value and not (answer(used) and f.seq < used.seq):","        elif False:"),
    ("a person can pick a side without the broker","backend/firstread/domain/checks.py","    answer = lambda f: f.basis == \"person\" and f.document_id in replies","    answer = lambda f: f.basis == \"person\""),
    ("location only one document lists is passed over","backend/firstread/domain/checks.py","    elif uncounted or listed.elsewhere:","    elif uncounted:"),
    ("two versions of a schedule added together","backend/firstread/agents/reader.py","            if not twice:","            if True:"),
    ("a second claims report hides the first","backend/firstread/agents/orchestrator.py","    new = {no: next(free) if no in taken else no for no in sorted(own)}","    new = {no: no for no in sorted(own)}"),
    ("document set aside before the broker replies","backend/firstread/workflow.py","        if not any(d.from_reply for d in file.docs):","        if False:"),
    ("missing value hides a wrong total","backend/firstread/domain/checks.py","    if bad and (partial or tiv[\"state\"] == \"conflict\"):","    if bad and tiv[\"state\"] == \"conflict\":"),
    ("planted figure counts as stated","backend/firstread/agents/reader.py","            if aimed_at_software(self._passage(int(where.place[1:]), where.text)):","            if False:"),
    ("note row read as a location","backend/firstread/agents/reader.py","            if not any(col in rows[r] for f, col in columns.items() if f != \"location_no\"):","            if False:"),
    ("staleness off by one","backend/firstread/domain/checks.py","[f for f in issued if age(f) > max_age]","[f for f in issued if age(f) > max_age + 1]"),
    ("part of a number accepted","backend/firstread/ingestion/evidence.py","        if _boundary_ok(squashed, owner, at, at + len(needle)):","        if True:"),
    ("cue check off","backend/firstread/agents/reader.py","        if spec.cue and not re.search(spec.cue, around, re.I):","        if False:"),
    ("word list off","backend/firstread/agents/guide_checker.py","        hits = self.word_hits(clause_id)\n        if hits:","        hits = []\n        if hits:"),
    ("unrelated quote rules a clause out","backend/firstread/agents/guide_checker.py","            self._must_face_what_is_there(x.clause_id, evidence)","            pass"),
    ("misquoted exception is dropped","backend/firstread/agents/guide_checker.py","                    self.raised.add(clause_id)","                    pass"),
    ("business both listed and unlisted","backend/firstread/agents/guide_checker.py","rules[\"catch_all_clause\"] and self._placed():","rules[\"catch_all_clause\"] and False:"),
    ("reset clears the live run limit","backend/firstread/api/server.py",', live_runs=self.settings.data_dir / "live-runs.json")',")"),
    ("reset reads the demo files live","backend/firstread/api/server.py","mode=self._first_mode(w.email.message_id)","mode=None"),
    ("amount over the limit ruled out","backend/firstread/agents/guide_checker.py","        if x.result == \"does_not_apply\" and over:","        if False:"),
    ("exception left out of the summary","backend/firstread/agents/packet_writer.py","        if unseen:","        if False:"),
    ("blanket sprinkler claim not checked","backend/firstread/agents/packet_writer.py","        if not wrong:","        if True:"),
    ("limit the wrong way round","backend/firstread/agents/packet_writer.py","            if says_above != (amount > limit):","            if False:"),
    ("wrong states in the summary","backend/firstread/agents/packet_writer.py","        if not there or said == there:","        if True:"),
    ("failed check of a reply not shown","backend/firstread/agents/orchestrator.py","            elif follow_up and failure:","            elif False:"),
    ("second list of locations passed over","backend/firstread/agents/reader.py","for grid, where, twin in self._other_lists():","for grid, where, twin in []:"),
    ("unused sheet only noted in passing","backend/firstread/domain/checks.py",'elif n.kind == "sheet_doubt":','elif n.kind == "nothing":'),
    ("schedule nobody read called empty","backend/firstread/agents/reader.py",'unread.append("It is a schedule','str("It is a schedule'),
    ("unread list not passed on","backend/firstread/agents/orchestrator.py",'failure = failure or " ".join(reading.unread) or None',"failure = failure or None"),
    ("unread claims table passed over","backend/firstread/agents/reader.py","        if claims:\n","        if False:\n"),
    ("missing claims not noticed","backend/firstread/domain/checks.py","    if off and not items:","    if False:"),
    ("writer may suggest quoting an exception","backend/firstread/agents/packet_writer.py","        if step == \"consider_quoting\" and refer:","        if False:"),
    ("coded clause can be set aside by hand","backend/firstread/workflow.py","            if result == \"does_not_apply\" and before is None:","            if False:"),
    ("total row accepted","backend/firstread/agents/reader.py","            if TOTAL_WORDS.search(label) and not numbered:","            if False:"),
    ("thousands read as dollars","backend/firstread/agents/reader.py","        scale = 1000 if says else 1\n","        scale = 1\n"),
    ("location without values passed over","backend/firstread/agents/reader.py","if (len(amounts) >= 2 or r in places)","if (len(amounts) >= 2)"),
    ("stray rows dropped quietly","backend/firstread/agents/reader.py","                notes.append((\"uncounted_row\"","                [].append((\"uncounted_row\""),
    ("left out for a reason nobody checks","backend/firstread/agents/reader.py","                notes.append(self._unused(grid, why))\n",""),
    ("cut-off answer ends the run at once","backend/firstread/agents/loop.py","        if r.stop_reason == \"max_tokens\" and not cut_off:","        if False:"),
    ("finish allowed after a refusal","backend/firstread/agents/loop.py","            if call[\"name\"] == finish and not all_ok:","            if False:"),
    ("invented figure in the summary","backend/firstread/agents/packet_writer.py","for token, value in _numbers(text) if value not in self._known]","for token, value in _numbers(text) if False]"),
    ("figure from a line that is not cited","backend/firstread/agents/packet_writer.py","            elif value not in given:","            elif False:"),
    ("point without a source","backend/firstread/agents/packet_writer.py","        if not codes:","        if False:"),
    ("commitments allowed","backend/firstread/agents/packet_writer.py","        if promised:","        if False:"),
    ("release gate off","backend/firstread/agents/orchestrator.py","        if not release[\"approved\"]:","        if False:"),
    ("one approval is enough","backend/firstread/controls.py","row[\"cuo_approved_by\"] and row[\"compliance_approved_by\"]","row[\"cuo_approved_by\"]"),
    ("log can be edited","backend/firstread/db.py","INSERT_ONLY = (\"events\", ","INSERT_ONLY = ("),
    ("hash chain not linked","backend/firstread/audit.py","if e[\"prev_hash\"] != prev or e[\"hash\"] != _digest(prev, body):","if e[\"prev_hash\"] != prev:"),
    ("version clash ignored","backend/firstread/workflow.py","        if version is not None and version != row[\"version\"]:","        if False:"),
    ("assistant can decide","backend/firstread/workflow.py","        if not user.can_decide:\n            raise Refused(\"Only an underwriter can quote","        if False:\n            raise Refused(\"Only an underwriter can quote"),
    ("correction needs no source","backend/firstread/workflow.py","            if says.value != reading.value and not","            if False and not"),
    ("answer from any document","backend/firstread/workflow.py","        if doc is None or doc[\"message_id\"] == original or document_id not in file.contents:","        if doc is None:"),
    ("claims total read as an insured value","backend/firstread/agents/reader.py","        if f.field in self.ruled_out:","        if False:"),
    ("unread documents called missing","backend/firstread/domain/checks.py","    _allow_for_unread(items)\n",""),
    ("answered question is asked again","backend/firstread/domain/checks.py","                              ask=None if replied else f\"","                              ask=f\""),
    ("a second write can overtake the first","backend/firstread/workflow.py","WHERE id = ? AND version = ?\", (*args, sid, seen)).rowcount != 1","WHERE id = ?\", (*args, sid)).rowcount != 1"),
]


def main() -> int:
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(source, copy, ignore=shutil.ignore_patterns("node_modules", "dist", "var", "__pycache__", ".git", ".venv"))
        missed = 0
        for name, file, old, new in CHANGES:
            path = copy / file
            original = path.read_text()
            if old not in original:
                print(f"OUT OF DATE  {name}: the code it changes has moved")
                missed += 1
                continue
            path.write_text(original.replace(old, new, 1))
            run = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "tests"], cwd=copy, capture_output=True, text=True)
            path.write_text(original)
            failed = next((line.split("::")[1].split(" ")[0] for line in run.stdout.splitlines() if line.startswith("FAILED")), "")
            print(f"{'caught' if run.returncode else 'MISSED'}  {name}" + (f"  ({failed})" if failed else ""), flush=True)
            missed += run.returncode == 0
        print(f"{len(CHANGES) - missed} of {len(CHANGES)} caught")
        return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
