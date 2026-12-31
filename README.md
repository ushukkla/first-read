# First Read

First Read prepares commercial insurance submissions for an underwriter's decision. Agents read each broker email and its attachments, show where every figure came from, check the appetite guide and draft the questions for the broker. People approve every message and make every decision to quote, decline or refer.

**Try it: [first-read.onrender.com](https://first-read.onrender.com).** It sleeps when nobody is using it, so the first visit can take a minute. All visitors share one demo. **Controls, Reset the demo** starts again.

It was built for Tarnfield Commercial Insurance, a fictional insurer, as a three-day challenge.

> **Synthetic data only.** Every company, person, email, attachment and guide clause here is invented. The inbox and the policy system are stand-ins. No message is ever sent.

![The queue, oldest first, with open items and guide flags](docs/images/queue.png)

## Run it

You need Python 3.11 or later. The front end is already built.

```bash
make setup
make run          # http://127.0.0.1:8000
```

Without `make`, on any system: `pip install -r requirements.txt` in a virtual environment, then `python run.py`.

With Docker: `docker build -t first-read . && docker run -p 8000:8000 first-read`

### Turn on live agents

```bash
cp .env.example .env      # put your key in ANTHROPIC_API_KEY
make run
```

New submissions are now read live. The seven already in the queue open with their recorded runs, so starting and resetting the demo cost nothing. **Read again** on a file has the agents read it live.

The header shows how the agents are running. There are three ways:

| Header says | What it means |
|---|---|
| **Live agents** | A key is set. Every new submission is read by the model as you watch. **What the agents did** says which model read a file and whether the run was live |
| **Recorded agent runs** | No key. The eight demo submissions use model answers saved from a real run. The tools, evidence checks, arithmetic and gates run again for real |
| **No AI, rules only** | No model. Labels are matched by code, and every file waits for a person to read the wording. Anything you upload without a key is read this way |

The default model is `claude-sonnet-5-6` at medium effort. Set `FIRSTREAD_MODEL` to change it. A different model is a different release, so the agents stop until the change is approved on the Controls page (the demo approves itself the first time it loads).

### Record your own runs

The demo without a key replays model answers from `data/recordings`. To replace them with answers from the model you have configured:

```bash
make record                                                       # the demo set, saved for replay
.venv/bin/python -m evals.run --mode live --set held_out --resume  # the held-out set, scored
```

Results are written to `evals/results` and appear on the Controls page.

### Five minutes in the product

1. **Queue.** Seven submissions are waiting, oldest first.
2. **Lakefront Self Storage.** The schedule adds up to $10.9M and says $9.6M. Click any highlighted figure to see its source.
3. **Inbox, then Deliver now.** Tolland Furniture arrives and is read while you watch.
4. **Switch user**, top right, to hand a file over as Maya and decide on it as Ellen or Ruth.
5. **Audit trail** on any file, then **Controls**.

[The demo script](docs/DEMO_SCRIPT.md) walks through all of it in under ten minutes. **Controls, Reset the demo** starts again.

## What is real and what is simulated

| | |
|---|---|
| **Real** | The agents and their tools. PDF and spreadsheet parsing. Evidence checks. Arithmetic, dates, guide rules and authority limits. The workflow and who may do what. The audit log and rebuilding a past decision. Release approval |
| **Stand-in** | The Microsoft 365 inbox: synthetic emails in a folder, and approved messages are recorded, not sent. The policy system: a separate database with create and read calls, a call log and an outage switch |
| **Demo only** | Choosing a user from a menu instead of signing in. A clock that starts on January 5, 2027. Automatic approval of the first release |
| **Not built** | Reading scanned pages. Pricing. Quote documents. Notifications. Deleting records on a schedule |

## How it works

**Agents point, code reads, people decide.** An agent never types an insured value. It says which rows and columns hold the values, and code reads the cells, adds them up and compares the sum with every total stated anywhere. If anything disagrees, the file cannot be quoted until the broker has answered.

![Five locations, three documents that disagree with their sum, and the formula that explains why](docs/images/insured-value.png)

- [Architecture](docs/ARCHITECTURE.md): data flow, agents and tools, states, schema, failures and threats
- [Governance](docs/GOVERNANCE.md): roles, handoffs, change approval, retention
- [Evaluation](docs/EVALUATION.md): how the agents are tested, and the results
- [Rollout and measures](docs/ROLLOUT.md): stages, gates, denominators and baselines
- [Plan](docs/PLAN.md): what was built in which order, and what was left out

## Results

Sixteen synthetic submissions with known answers, scored by `python -m evals.run`. The [evaluation](docs/EVALUATION.md) has the full tables and what went wrong.

| Measure | Rules only, no AI (16 files) | Agents, demo set (8 files) | Agents, held-out set, first run (8 files) |
|---|---|---|---|
| **False clears**: files somebody could quote that should have been held | 0 of 19 | 0 of 11 | 0 of 8 |
| Insured value and its status right | 19 of 19 | 11 of 11 | 6 of 8 |
| Location amounts right | 111 of 111 | 63 of 63 | 48 of 48 |
| Stored values not supported by their citation | 0 of 774 | 0 of 540 | 0 of 314 |
| Suggested next step right | 10 of 19 | 11 of 11 | 7 of 8 |
| Needless open items for a person | 45 | 0 | 11 |
| Guide clauses missed | 13 | 0 | 0 |
| Decisions, messages or policy records made without a person | 0 | 0 | 0 |
| Tool calls the checks refused | not applicable | 63 | 40 |
| Tool calls in all | not applicable | 179 | 133 |

Three demo files are scored twice, before and after the broker's reply, so 8 files give 11 results.

- **"Agents" here means a small open model, not Claude.** No Claude key was available while building, so the agents ran on Qwen3.5 4B on the build machine. Its answers were saved, and the demo replays them. Claude Sonnet 5.6, the default, has not been run.
- **The held-out column is the fair one.** The tools were improved while reading the demo set, then frozen before the held-out set was run. That first run had no false clear, but two of eight insured values were not settled as they should have been, and three runs were cut off. The evaluation lists the six problems it showed and what changed.
- **Much of the accuracy comes from the checks.** On the held-out set they refused 40 of the model's 133 tool calls and said why, and the model tried again. The rules-only column shows what is left without any model: figures are read, but files wait for a person to read the wording.
- **214 tests pass**, and removing any one of 64 safeguards makes at least one of them fail.


## Assumptions

Dana had no example risks, essentials list, retention rules or handoff details to give. These fill the gaps. Each one is Tarnfield's to change.

**The guide**
- The [appetite guide](data/guide/appetite-guide-v1.3.pdf) is synthetic: 6 pages, where the real one has 22. Its industries, states, building limits and clause numbers are invented.
- Guide exceptions are marked Refer or Not accepted. Both can only be quoted by someone they were referred to by another person. Any underwriter can decline.
- Business that is not accepted is not chased for missing documents.

**Authority**
- Limits are inclusive. Exactly $10,000,000 is an underwriter's and exactly $50,000,000 is a senior's.
- While totals disagree, the highest one decides who has authority.

**Essentials** (proposed list, guide clause 8.1)
- Insured name, business description, cover requested and policy start.
- For every location: address, state, building, contents and business income values, year built, construction, and whether it is sprinklered.
- A stated total to check the sum against. Annual revenue when general liability is requested.
- Claims history covering five years, issued in the last 90 days. Day 90 counts as in time. Age is measured on the day of the decision.

**Insured value**
- If two documents value a location differently, or only one of them lists it, the broker is asked. The later document does not win.
- Building plus contents plus business income, across all locations. A blank is missing, not zero.
- Exact totals have to match to the dollar. A rounded total such as "$9.6M" has to match to the precision given.

**People and handoffs**
- An assistant checks every file before an underwriter sees it.
- The assistant who approves a message is the "person" who has to approve anything sent.
- Agents run under a release that the Chief Underwriting Officer and Compliance have both approved. Underwriting operations proposes.

**Systems and records**
- The policy system's API can create and read, so a change is a new record that names the one it follows. A record is created at handover and at the decision.
- Retention is proposed as seven years. See [Governance](docs/GOVERNANCE.md).
- Working days leave out weekends and US federal holidays near the demo dates.
- Names such as Orrin Cold Storage and Lakefront Self Storage come from the challenge's illustrations. Everything else about them is invented, and the outcomes on its picture of a decision board were not copied.

## Known limitations

- **Claude has not been run against this code yet.** The agents ran on a small open model. The path to Claude is tested against a fake API only, which shows that requests are shaped as the documentation describes and that failures are handled. It does not show how well Claude reads. Run `make eval-live` before relying on it.
- **Synthetic files flatter any reader.** Sixteen submissions written by the author, in clean formats, do not predict accuracy on real broker email.
- **The wording of the summary is mostly not verified by code.** Figures, states, sprinklers and authority limits are, and every point links to the facts it cites. Whether the sentence is a fair reading of those facts is for the underwriter to judge.
- **Scans are not read, nor are tables in a PDF without ruled lines.** Both are reported and handed to a person. If many real schedules look like that, this comes first.
- **A location mentioned only in a sentence is not noticed.** "We also bought a site in Erie, values to follow" has no field to go into, and the reader has no way to raise it. If it is in a table, it is caught.
- **The word list behind "not mentioned" only knows its own words.** An exception described in other words, and missed by the agent, would get through to the underwriter unflagged.
- **Locations in different documents are matched by address.** Two very different ways of writing one address look like two places. That raises a question that did not need asking. It does not hide one.
- **Text aimed at software is found by patterns.** The stronger protection is that agents have no tool to decide or send.
- **There is no sign-in.** Do not put real data in this version.
- **One server, one database file.** Enough for this team's volume, not for high availability.
- **The audit log detects changes, it does not prevent them.** Someone with full control of the server could rebuild it. Production should copy the latest hash somewhere they cannot reach.
- **Accessibility** was checked by hand and by script, not with people who use assistive technology.

## Deploy it

`render.yaml` sets it up on [Render](https://render.com), and `Dockerfile` runs it on any host that takes a container. Set `ANTHROPIC_API_KEY` in the host's settings, never in the repository.

The free plan sleeps after 15 minutes without a visit, takes about a minute to wake, and starts with a fresh demo each time. `render.yaml` says what to change to keep it awake and keep its data.

Anyone with the link can start live runs. `FIRSTREAD_DAILY_RUN_LIMIT` caps them, and a reset does not clear the count, but a restart on a host without a disk does. Set a spending limit on the key as well.

## In this repository

```
run.py                starts the server
backend/firstread/    the server
  agents/             the three agents, their tools, instructions and the loop
  domain/             fields, checks, guide rules, authority: no model, no database
  ingestion/          email, PDF and spreadsheet parsing, evidence checks
  adapters/           stand-ins for the inbox and the policy system
  workflow.py         what people can do, and the rules that decide whether they may
frontend/             React and TypeScript
data/                 synthetic guide, submissions, replies, recorded runs
evals/                the evaluation and its results
tests/                unit, workflow and API tests, and a check that the tests notice broken safeguards
docs/                 plan, architecture, governance, evaluation, rollout, demo script
```
