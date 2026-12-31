# Implementation plan

Written before the build. The last section records what changed on the way.

## The bet

This is our reading of the problem, to be checked in the baseline stage of the [rollout](ROLLOUT.md). Three different costs are hidden inside one three-day queue:

1. **Files wait for a first look**, so brokers who sent the same business elsewhere hear from someone else first.
2. **Files that Tarnfield does not want get the same effort as files it does.** Missing documents are chased for risks that will be declined.
3. **A wrong insured value is cheap to miss and expensive to have missed.** Price and authority both hang on it.

So the product does three things and refuses to do a fourth:

- reads every submission on arrival and shows where each figure came from;
- sorts "do we want this?" ahead of "is it complete?";
- treats every insured-value disagreement as a question for the broker, never as something to pick;
- does **not** decide. No agent holds a tool that can quote, decline, refer or send.

## Priorities

| | What | Why it is at this level |
|---|---|---|
| **P0** | One submission, end to end: email in, agents read, values reconciled, guide checked, question drafted, person approves, broker replies, underwriter decides, audit rebuilds it | If this slice does not work, nothing else matters |
| **P0** | Evidence on every material figure: page or cell, exact words, checked by code | Asked for by underwriters, needed by audit, and the only real defence against a confident wrong number |
| **P0** | Authority and guide gates enforced on the server, with exact boundary tests | The rule that cannot bend |
| **P0** | Append-only audit log and a "what did we know at the time" view | The compliance lead's question |
| **P1** | Eight demo submissions covering clean, missing, stale, conflicting, exception, senior, CUO and unreadable | The demo and the evaluation share them |
| **P1** | Evaluation suite with expected outcomes, run in more than one mode | Compliance will ask how the agents are tested |
| **P1** | Queue, assistant desk and underwriter review as separate workspaces | Two different jobs, two different screens |
| **P1** | Change approval: agents stop if the model, prompts, tools or guide differ from the approved set | Small to build, answers "who approves changes" with a control instead of a policy |
| **P2** | Upload your own synthetic submission | Lets a reviewer check the agents are not canned |
| **P2** | Recorded replay of real runs | Stable presentation without hiding what is live |

## Deliberately not built

- Microsoft 365 and policy-system integrations. Both are stand-ins behind small interfaces, labelled in the product.
- Reading scanned images. A scan is reported as unreadable and handed to a person.
- Pricing, rating, quote documents, broker portal, auto-assignment, notifications.
- Single sign-on. The demo uses named demo users; the role checks behind them are real.
- Learning from overrides. Overrides are recorded; changing an agent because of them goes through change approval.

## Order of work

1. Synthetic guide and submissions, with expected outcomes written down first.
2. Parsing, evidence checks, deterministic checks, audit log.
3. Agent loop and the three agents, against a real model.
4. Workflow commands and gates; stand-in inbox and policy system.
5. Screens.
6. Tests, evaluation, documentation, demo script.

## What changed on the way

Everything in P0, P1 and P2 was built. The order held. These things turned out differently.

**Running a small model early paid off.** No Claude key was available while building, so the agents were run against a small open model on the build machine. It makes more mistakes than a large one, which made it a good way to find holes in the checks. Reading its answers line by line led to these changes:

| What the small model did | What changed |
|---|---|
| Read the total of a claims report as the total insured value. "Total" was next to the figure, so the check let it through | Each kind of document can only be the source of what it covers. The same rule stops a date on an application from passing for a claims history that nobody sent, and a past policy's line of business from passing for the cover asked for |
| Left Dunkirk, the location the whole Lakefront case turns on, out of the table | Nothing. The check for unmapped rows had already sent it back |
| Ruled a guide clause out by quoting an unrelated sentence. The word list only challenged "not mentioned", so this was a way around it | The passage that mentions the subject has to be quoted |
| Raised the alcohol clause for a hotel because bars bring in 6 percent of receipts, "which is below the 25 percent threshold" | Where a clause turns on an amount, code compares it |
| Quoted the right words from the wrong document | If the words can only come from one place, code puts the citation right |
| Mapped this year's schedule and last year's from one workbook. The insured value nearly doubled, to $17.8M | The conflict with the stated total had already blocked it. Now a second table with the same places is refused |
| Added up business income in its head and got it wrong. The figure was refused, but wrong sentences without a figure passed | Every point in the summary cites its facts, and the underwriter can open them |
| Wrote that no location had sprinklers, citing one that does, and "five locations in OH and PA", citing one in New York | Statements about sprinklers and states are compared with the locations they cite |
| Finished a claims report without reading its table, after its first try was refused | An unread claims table is refused, then flagged. The number of claims stated is compared with the number listed |
| Suggested quoting a guide exception, because the value was under $10M | The checks had already overruled it. The tool now refuses a step the facts rule out, so the written reason is right too |
| Drafted the same question again after the broker had answered it | Once a reply mentions a figure, the next step is to record it |
| Reopened ten settled guide clauses because a broker sent a two-line reply | A reply is checked for what it adds. Earlier answers stand |
| Kept guessing whether amounts were in thousands | Code already knew. The question was taken away from the agent |
| Sent the same refused answer again and again | Refusals name every problem at once and say when a second try cannot help |

**One document could quietly overwrite another.** The two schedules in one workbook made us ask what happens with two in different files. The answer was in our own code: the later one won, and claims in a second insurer's report replaced those in the first. No test file had either, so nothing failed. Now documents are compared, not merged, and only the broker's reply settles a difference.

**Clicking through the product found what the tests did not.** The audit page crashed after a spreadsheet cell had been opened, because of a recent change in how Chrome scrolls. After a model outage, the product said values were missing from documents nobody had read, and drafted questions to the broker about them.

**Two decisions could have been saved at the same moment.** Checking the version and writing the change were two steps. They are now one, with a test that makes both requests arrive together.

**People had no way to add what an agent missed.** They could correct a value and change an answer, but not raise a guide clause that nobody had listed. Now they can.

**The held-out set found six more problems.** We froze the tools, thinking they were done, and ran the eight submissions the agents had never seen. Nothing unsafe got through, but one file asked the broker eight needless questions, and another picked up a figure planted for software to read. Asking the affected questions again found three more, and behind one of them a gap in our own code: a second sheet of locations could be passed over with only a note to say so. The [evaluation](EVALUATION.md) lists each one and what changed.

**Rules only became a control group.** It began as a fallback for when no model is available. Scoring it next to the agents turned out to be the clearest way to say what the agents add.

## What we would do next

1. Run the evaluation with Claude, record it, and compare it with the results here.
2. Give the reader a way to raise what has no field, such as a location mentioned only in the covering email.
3. Read scanned pages, if the baseline shows that many real schedules are scans.
4. Connect the real mailbox, read only, for the side-by-side stage of the [rollout](ROLLOUT.md).
5. Ask the underwriters which of the open items they would stop raising. Every needless question costs trust in the ones that matter.
