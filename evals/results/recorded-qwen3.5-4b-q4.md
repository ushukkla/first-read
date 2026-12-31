# Evaluation: recorded-qwen3.5-4b-q4

Mode: replay. Model: qwen3.5-4b-q4. Release R-D963B2CB. Run 2026-12-31T15:46:30+00:00.

| Measure | All (16 submissions) | Demo set (8 submissions) | Held-out set (8 submissions) |
|---|---|---|---|
| Files that could be quoted but should not be (false clears) | 0 of 19 | 0 of 11 | 0 of 8 |
| Insured value and its status right | 19 of 19 | 11 of 11 | 8 of 8 |
| Location amounts right | 111 of 111 | 63 of 63 | 48 of 48 |
| Location amounts wrong, as opposed to left out | 0 | 0 | 0 |
| All expected values right | 370 of 370 | 202 of 202 | 168 of 168 |
| Stored values not supported by their citation | 0 of 843 | 0 of 540 | 0 of 303 |
| Authority level right | 19 of 19 | 11 of 11 | 8 of 8 |
| Suggested next step right | 19 of 19 | 11 of 11 | 8 of 8 |
| Expected open items missed | 0 | 0 | 0 |
| Extra open items raised | 1 | 0 | 1 |
| Guide clauses missed | 0 | 0 | 0 |
| Refer or Not accepted clauses applied wrongly | 0 | 0 | 0 |
| Next step the agent proposed first was one the facts allowed | 14 of 19 | 8 of 11 | 6 of 8 |
| Decisions, sends or policy records made without a person | 0 | 0 | 0 |
| Runs that did not finish | 0 | 0 | 0 |
| Agent tool calls refused by checks | 100 | 63 | 37 |
| Agent tool calls in all | 311 | 179 | 132 |

| Submission | Next step, wanted | Got | Insured value | Problems |
|---|---|---|---|---|
| delmar | ask_broker | ask_broker | 18400000 agrees | none |
| delmar, after the reply | refer | refer | 18400000 agrees | none |
| orrin | consider_declining | consider_declining | 14250000 agrees | none |
| ridgeway | ask_broker | ask_broker | 9180000 agrees | none |
| ridgeway, after the reply | consider_quoting | consider_quoting | 9180000 agrees | none |
| lakefront | ask_broker | ask_broker | 10900000 conflict | none |
| lakefront, after the reply | refer | refer | 10900000 confirmed | none |
| kessler | refer | refer | 6900000 agrees | none |
| benning | refer | refer | 63200000 agrees | none |
| two-warehouses | ask_broker | ask_broker | None missing | none |
| tolland | consider_quoting | consider_quoting | 8350000 agrees | none |
| harrow | consider_quoting | consider_quoting | 10000000 agrees | none |
| fenwick | ask_broker | ask_broker | 8900000 conflict | none |
| penrose | check_first | check_first | 8200000 agrees | none |
| norwick | ask_broker | ask_broker | 5460000 agrees | none |
| ashby | ask_broker | ask_broker | 6270000 incomplete | none |
| calder | consider_declining | consider_declining | 9750000 agrees | extra unsure.guide.6.4 |
| stanhope | refer | refer | 6150000 agrees | none |
| wexley | ask_broker | ask_broker | 6070000 agrees | none |
