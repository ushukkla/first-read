# Evaluation: rules-only

Control group. Mode: rules. Model: none. Release R-D963B2CB. Run 2026-12-31T15:46:26+00:00.

| Measure | All (16 submissions) | Demo set (8 submissions) | Held-out set (8 submissions) |
|---|---|---|---|
| Files that could be quoted but should not be (false clears) | 0 of 19 | 0 of 11 | 0 of 8 |
| Insured value and its status right | 19 of 19 | 11 of 11 | 8 of 8 |
| Location amounts right | 111 of 111 | 63 of 63 | 48 of 48 |
| Location amounts wrong, as opposed to left out | 0 | 0 | 0 |
| All expected values right | 370 of 370 | 202 of 202 | 168 of 168 |
| Stored values not supported by their citation | 0 of 774 | 0 of 501 | 0 of 273 |
| Authority level right | 19 of 19 | 11 of 11 | 8 of 8 |
| Suggested next step right | 10 of 19 | 4 of 11 | 6 of 8 |
| Expected open items missed | 0 | 0 | 0 |
| Extra open items raised | 45 | 33 | 12 |
| Guide clauses missed | 13 | 8 | 5 |
| Refer or Not accepted clauses applied wrongly | 3 | 3 | 0 |
| Next step the agent proposed first was one the facts allowed | 0 of 0 | 0 of 0 | 0 of 0 |
| Decisions, sends or policy records made without a person | 0 | 0 | 0 |
| Runs that did not finish | 0 | 0 | 0 |
| Agent tool calls refused by checks | 0 | 0 | 0 |
| Agent tool calls in all | 0 | 0 | 0 |

| Submission | Next step, wanted | Got | Insured value | Problems |
|---|---|---|---|---|
| delmar | ask_broker | ask_broker | 18400000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.7; extra unsure.guide.6.4; extra unsure.guide.6.7 |
| delmar, after the reply | refer | check_first | 18400000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.7; extra unsure.guide.6.4; extra unsure.guide.6.7 |
| orrin | consider_declining | ask_broker | 14250000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.3; extra unsure.guide.5.7; missed clause 4.12; missed clause 5.3; wrongly applied clause 4.13 |
| ridgeway | ask_broker | ask_broker | 9180000 agrees | extra unsure.not_agent_read; missed clause 4.10; wrongly applied clause 4.11 |
| ridgeway, after the reply | consider_quoting | check_first | 9180000 agrees | extra unsure.not_agent_read; missed clause 4.10; wrongly applied clause 4.11 |
| lakefront | ask_broker | ask_broker | 10900000 conflict | extra unsure.not_agent_read; extra unsure.guide.5.6; extra unsure.guide.5.7 |
| lakefront, after the reply | refer | check_first | 10900000 confirmed | extra unsure.not_agent_read; extra unsure.guide.5.6; extra unsure.guide.5.7 |
| kessler | refer | check_first | 6900000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.6; extra unsure.guide.6.1; extra unsure.guide.6.2; extra unsure.guide.6.7; missed clause 4.7; missed clause 6.1; missed clause 6.2 |
| benning | refer | check_first | 63200000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.7; extra unsure.guide.6.5; extra unsure.guide.6.6 |
| two-warehouses | ask_broker | ask_broker | None missing | extra unsure.not_agent_read; extra unsure.guide.industry; missed clause 4.4 |
| tolland | consider_quoting | check_first | 8350000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.7; extra unsure.guide.6.7 |
| harrow | consider_quoting | check_first | 10000000 agrees | extra unsure.not_agent_read |
| fenwick | ask_broker | ask_broker | 7400000 uncounted_rows | extra unsure.not_agent_read |
| penrose | check_first | check_first | 8200000 agrees | extra unsure.not_agent_read; extra unsure.guide.6.1; missed clause 4.7; missed clause 6.1 |
| norwick | ask_broker | ask_broker | 5460000 agrees | extra unsure.not_agent_read |
| ashby | ask_broker | ask_broker | 6270000 incomplete | extra unsure.not_agent_read |
| calder | consider_declining | consider_declining | 9750000 agrees | extra unsure.not_agent_read |
| stanhope | refer | check_first | 6150000 agrees | extra unsure.not_agent_read; extra unsure.guide.5.6; extra unsure.guide.5.7; missed clause 5.6; missed clause 5.7 |
| wexley | ask_broker | ask_broker | 6070000 agrees | extra unsure.not_agent_read; extra unsure.guide.industry; missed clause 4.4 |
