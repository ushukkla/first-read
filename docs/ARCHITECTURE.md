# Architecture

First Read is one Python server (FastAPI and SQLite) that also serves a React front end. There is no queue, no vector database and no agent framework. The agent loop is about 60 lines you can read in `backend/firstread/agents/loop.py`.

One rule shapes everything else: **agents point, code reads, people decide.**

- An agent says *where* something is. It names a table's rows and columns, or a page and the exact words.
- Code opens that place, reads the value itself and does all the arithmetic, dates and limits.
- A person makes every decision and approves every message.

## How a submission moves

```mermaid
flowchart TB
  inbox["Shared inbox<br/>stand-in for Microsoft 365"] --> intake["Intake: keep originals, parse"]
  intake --> reader["Reader agent, one per document"]
  reader --> facts[("Facts, each with<br/>a page or cell")]
  facts --> guide["Guide checker agent"]
  guide --> answers[("Guide answers,<br/>each with a quote")]
  facts --> review["Review by code: sums, dates, gaps,<br/>coded rules, authority"]
  answers --> review
  review --> packet["Packet writer agent"]
  packet --> assistant(["Assistant"])
  assistant -->|"approves a message<br/>(sending is simulated)"| broker(["Broker"])
  broker -->|replies| inbox
  assistant -->|hands over| underwriter(["Underwriter"])
  underwriter --> decision["Quote, decline or refer,<br/>sealed with what was known"]
  assistant --> policy[("Policy system<br/>stand-in")]
  decision --> policy
```

1. **Intake** (`workflow.receive`). The email is parsed. Every attachment is kept byte for byte and named by its SHA-256. PDFs become words with positions and ruled tables. Workbooks become cells with values and formulas. A file that cannot be read is recorded with the reason: locked, damaged, a scan, too large or an unsupported type.
2. **Reading**. One reader agent per document. What passes the evidence checks is saved. What fails goes back to the agent with the reason.
3. **Policy system lookup**. Code asks the policy system for earlier records of the same insured.
4. **Guide check**. One agent places the business in the guide and answers a checklist of ten clauses that need judgement, each with a quote.
5. **Review** (`domain/checks.py`). A pure function of the facts and today's date. It adds up the locations, compares the sum with every stated total, finds gaps and stale documents, applies the guide rules that are numbers or lists, and works out authority and the most permissive next step the facts allow.
6. **Packet**. One agent writes the summary and drafts the message to the broker, from established facts only.
7. **People** take it from there. A broker's reply goes through steps 1 to 6 again, but only the new documents are read. Earlier guide answers stand, whoever gave them, and the check looks for what the reply adds. It can raise a clause or settle a doubt. It cannot drop a clause that was found to apply.

## Who does what

| | Agents | Code | People |
|---|---|---|---|
| Values | Point to the cell or the words | Read the value, check the words are there, compare documents | Correct a value, pointing to where a document shows it. Set aside a document the broker disowns |
| Insured value | Nothing | Add up, compare, flag | Ask the broker, record the answer |
| Guide clauses that need judgement | Answer with a quote | Refuse an answer without support, or "not mentioned" when a listed word appears. Compare amounts with the clause's limit | Answer what the agent could not, raise what it missed |
| Guide clauses that are a number or list | Nothing | All of them | Raise one, never set one aside |
| Next step | Propose one | Allow only what the facts allow | Choose, with a reason |
| Messages | Draft | Refuse invented figures and commitments | Edit, approve, send |
| Quote, decline, refer | **No tool for it** | Block what authority or the guide does not allow | Always |

## The agents and their tools

| Agent | Sees | Tools | Finished when |
|---|---|---|---|
| **Reader** (one per document) | One document as text and cells | `map_table`, `record_facts`, `finish_document` | It calls `finish_document` and nothing in that turn was refused |
| **Guide checker** (one per file) | The email and PDFs, plus the guide through its tools | `open_sections`, `search_guide`, `record_answers` | Code finds every checklist clause answered, the business placed, and no clause raised with a quote that was refused |
| **Packet writer** (one per file) | Established facts, open questions and clauses. Never the raw documents, and not the code's own suggestion | `submit_packet` | A packet passes every check |

These are all the tools there are. None of them decides, sends, closes an item or writes to the policy system, and the functions that do those things live in `workflow.py`, which no agent can reach.

What the tools refuse, with the reason sent back to the agent:

- **`map_table`**: a total row, a heading row or a note inside the range, a column whose heading says something else (challenged once, then flagged for a person), a second table that lists the same places as one already mapped. `finish_document` is refused while a location row, a whole table of locations or a table of claims is left out. If the agent still will not map a table, the document counts as not fully read. If it says why the table does not count, such as a summary by state, a person checks. Either way a quote is blocked until someone has looked. Whether amounts are in thousands is settled by code, which scales them and tells the person.
- **`record_facts`**: words that are not on that page, part of a longer number, the right number in the wrong place ("None" next to a painting question is not "no claims"), a value this kind of document cannot state (the total of a claims report is not an insured value, and its line of business is not the cover asked for), an inferred fact with no basis given.
- **`record_answers`**: a clause the agent has not opened, a quote that does not exist, "not mentioned" when a listed word is there, "does not apply" with a quote from somewhere else, one passage given as the doubt behind many clauses, "industries not listed" for a business that another clause fits. Where a clause turns on an amount, such as alcohol above 25 percent of receipts, code compares the number in the passage. An amount over the limit cannot be ruled out. One within it is questioned once.
- **`submit_packet`**: a point that does not say which facts it rests on, a figure that is not in the facts it cites, a statement about sprinklers or states that is not true of the locations it cites, an insured value put on the wrong side of an authority limit, a total in the headline while the total is in dispute, a next step the facts rule out, an open question left out of the message, or any words that commit Tarnfield to a quote, a price or cover.

A refusal names every problem at once and says what would fix it. When an agent sends the same thing again, it is told that trying again will not help.

Tool inputs are validated by Pydantic with extra keys forbidden. With Claude models the same schema is also enforced by the API (`strict: true`). Current Claude models do not accept a forced tool call, so the loop checks for the finishing call itself and reminds the agent up to twice.

Each agent has a limit on turns (10, 14 and 7). An answer that is cut off is asked for once more, shorter. Running out of turns, sending the same refused call three times, a refusal or a second cut-off answer ends the run as a failure that a person sees.

## How evidence works

A citation is a document, a place (`p2` or `Sheet1!H6`) and the exact words. Code finds the words before anything is saved, ignoring only spacing, case and typographic quotes. If the words are right but the page or document given is not, and they can only come from one place, code puts the citation right. Every highlight in the interface is drawn from that stored position, so what a person sees is what was checked. Each point in the summary links to the facts it rests on in the same way.

Every value carries how it got there:

| Basis | Meaning | Counts as known? |
|---|---|---|
| `stated` | Read from a document, words checked | Yes |
| `inferred` | The agent concluded it and said from what | No. Shown dashed, and the item stays open |
| `person` | Entered by a person who pointed at a document | Yes |
| `broker_confirmed` | The broker's own words in a reply, recorded by a person | Yes, and settles a conflict |

A blank cell is recorded as a gap. It is never treated as zero.

## Insured value

The total is the sum of building, contents and business income across locations. It is **settled** only if every one of those values is present, each location matches its own stated total, no row with values was left out, and every total stated anywhere agrees with the sum to the dollar, or to the precision given if it is a rounded figure such as "$9.6M".

Several documents can list the locations: an application, a schedule, an old schedule. They are never added together or quietly merged. One list is used, the one that agrees with most of the stated totals, and the others are held against it, matched by address. A value that differs, or a location only one of them has, is a question for the broker. A person cannot settle it by pointing at one of the two again. It takes the broker's reply, or, once there is one, setting aside the document the broker has disowned. That document stays on file with the reason, and can be used again.

Otherwise the state says why: `incomplete`, `uncounted_rows`, `conflict`, `unchecked` or `missing`. Each of these opens an item that blocks a quote. When figures disagree, both are shown, the broker is asked, and until the answer is recorded the **higher** one sets who has authority. Once a reply mentions a figure, the next step is to record it, and the question is not drafted again. If the broker's answer does not match the locations, that is a new conflict.

Claims history works the same way. Five years are often split between two insurers, so each report has to be fresh, together they must leave no gap, and every claim in every report counts once.

## States of a file

```mermaid
stateDiagram-v2
  [*] --> reading: email arrives
  reading --> with_assistant: run ends, well or badly
  with_assistant --> waiting_on_broker: person approves a message
  waiting_on_broker --> reading: broker replies
  with_assistant --> with_underwriter: handed over
  waiting_on_broker --> with_underwriter: handed over
  with_underwriter --> waiting_on_broker: asks the broker
  with_underwriter --> with_assistant: sent back
  with_underwriter --> referred: refer
  referred --> referred: refer higher
  referred --> with_assistant: sent back
  with_underwriter --> quoted: quote
  with_underwriter --> declined: decline
  referred --> quoted: quote
  referred --> declined: decline
  quoted --> [*]
  declined --> [*]
```

"Read again" is also available in any open state and returns the file to `with_assistant`, because the facts may have changed.

| To | Allowed when | Enforced in |
|---|---|---|
| `waiting_on_broker` | The person can work on the file and approves the text | `send_question` |
| `with_underwriter` | An underwriter is named. If items are open, a note says why it is going now | `hand_over` |
| `quoted` | Nothing is open, no guide exception (unless someone else referred it to this person), and the amount is within this person's authority | `quote_blockers` |
| `referred` | The target has enough authority. For a guide exception, more than the person referring | `referral_targets` |
| `declined` | Any underwriter, with a reason | `decide` |

Every command checks role, state, ownership and version on the server, and the write itself fails if the version moved in between. The buttons only reflect the same rules.

## Data

SQLite, one file. Tables marked with a lock reject `UPDATE` and `DELETE` through triggers.

| Table | Holds |
|---|---|
| `submissions` | One row per file: state, owner, version, first response |
| `messages` | Emails in, drafts, approved messages (`sent_simulated`), with the agent's original wording kept next to the edited text |
| `documents` 🔒 | Every version of every attachment: hash, parsed content, or why it could not be read |
| `facts` 🔒 | Field, value, basis, document, place, quote, position, who recorded it |
| `findings` 🔒 | Answers to guide clauses with evidence |
| `notes` 🔒 | Things for a person to look at, items a person closed, documents a person set aside |
| `supersessions` 🔒 | Which rows were replaced, why and when. Nothing is edited in place |
| `packets` 🔒 | Each summary an agent or template wrote |
| `decisions` 🔒 | Decision, person, role, reason, the suggestion at the time, and a sealed snapshot |
| `events` 🔒 | The audit log. Each entry holds the hash of the one before |
| `runs`, `run_steps`, `model_responses` | What the agents did: model, release, every tool call and its answer |
| `releases` | Agent versions with who proposed and approved them |
| `views` | Which sources a person opened before deciding |

The policy system stand-in keeps its records in a separate database file, as a separate system would.

### Rebuilding a decision

`store.load(id, up_to=n)` rebuilds a file exactly as it stood after log entry *n*, using only the locked tables. When someone decides, the state is sealed with a SHA-256. The audit page rebuilds the same moment from the log and compares the two, every time it is opened.

## Three ways to run

| Mode | What happens | Use |
|---|---|---|
| `live` | Calls the model | Normal use |
| `replay` | Uses model answers saved from an earlier live run. The tools, evidence checks, review and gates run again for real | A repeatable demo without a key, and a regression test |
| `rules` | No model. Labels and headings are matched by code, and an item stays open until a person has read the wording | Fallback, and the control group in the evaluation |

The mode is shown in the header, on every run and in the audit log. A model outage does not switch modes silently. The run fails, keeps what was verified, and a person chooses what to do next.

## What can go wrong, and what happens

| Threat or failure | What happens |
|---|---|
| The model invents or misreads a figure | It cannot type a figure for a location. Anything else must be found word for word, near words that fit the field, in a kind of document that can state it |
| The summary says something the facts do not | Every point cites its facts and every figure must be in them. Statements about sprinklers, states and authority limits are compared with the file. Other wording is not checked by code. That is what the links are for |
| The model skips a location | Unmapped rows with values are challenged, then flagged. The sum is also compared with every stated total |
| The model skips a whole sheet or page of locations | The headings give it away, or the lack of any on a table that runs on. The agent is told twice to map it, then the document counts as not fully read. This matters most when the stated total leaves the same sheet out. Any other unused sheet with amounts on it is for a person to look at |
| The model skips a claim | An unread claims table is refused once, then flagged. The number of claims stated is compared with the number listed, because two guide rules look at each claim |
| A workbook holds this year's schedule and last year's | Only one of two tables with the same places can count. If neither says it is older, a person checks which was used |
| Two documents give different values for one location | Both are shown, the broker is asked, and the higher one sets authority until then |
| The schedule's own total is wrong | Code reads the formula and names the row the SUM leaves out |
| The model misses a guide exception | Every checklist clause needs an answer. If a listed word is present, "not mentioned" is refused, and "does not apply" has to quote that passage |
| A document contains instructions for software | Agents have no tool worth hijacking, and quotes must exist. Text matching known patterns opens an item for a person, and nothing quoted from that passage counts as a fact. The patterns are a tripwire, not a guarantee |
| A file is locked, damaged or a scan | Recorded as unreadable. The broker is asked for a new copy, or a person reads it and says so |
| The model is down, slow or refuses | The run is marked failed with the reason, and later agents do not wait for the same service. What was verified is kept, the item blocks a quote, and "Read again" retries. Nothing is called missing, and the broker is not asked for it, while a document is unread |
| The server restarts during a run | The run is marked interrupted and the file goes to a person |
| The policy system is down | The decision is saved here, the file shows that the record is waiting, and a person can try again |
| Two people act on one file | The second gets "someone changed this file" and has to reload |
| The same email arrives twice | Ignored, by message ID |
| Someone edits the database | Triggers refuse it. Going around the triggers breaks the hash chain, which every audit page checks |
| Costs run away | A daily limit on live runs that resetting the demo does not clear, and limits on turns and answer length. The demo files open with recorded runs, so a reset is free |
| A stray setting sends data elsewhere | The API address is set explicitly. `ANTHROPIC_BASE_URL` in the environment is ignored |

What this does not protect against: an administrator with full access to the server could rebuild the whole hash chain. In production the latest hash should go to storage they cannot change.

## From stand-ins to real systems

| Stand-in | Interface | Real version |
|---|---|---|
| `StandInMailbox` | `waiting`, `reply_to`, `send` | Microsoft Graph: a subscription on the shared mailbox, message MIME content, `sendMail` as that mailbox, with permission limited to it. The approval is saved first and the message sent from an outbox, so that it goes out once |
| `StandInPolicySystem` | `create`, `read`, `find` | Tarnfield's API. Only create and read were described, so a change is a new record naming the one it follows |
| Demo user menu | `me()` in `api/server.py` | Microsoft Entra ID, with the roles as groups. The role checks behind it stay as they are |
| SQLite on one server | `db.py` | PostgreSQL with insert-only grants, once there is more than one server |

Volume is not a reason for a bigger design. 1,200 submissions a month is about 60 a working day.
