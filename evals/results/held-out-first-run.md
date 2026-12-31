# Evaluation: held-out-first-run

Held-out set, first run. Mode: replay. Model: qwen3.5-4b-q4. Release R-52367A34. Run 2026-12-31T01:00:18+00:00.

| Measure | All (8 submissions) | Held-out set (8 submissions) |
|---|---|---|
| Files that could be quoted but should not be (false clears) | 0 of 8 | 0 of 8 |
| Insured value and its status right | 6 of 8 | 6 of 8 |
| Location amounts right | 48 of 48 | 48 of 48 |
| Location amounts wrong, as opposed to left out | 0 | 0 |
| All expected values right | 168 of 168 | 168 of 168 |
| Stored values not supported by their citation | 0 of 314 | 0 of 314 |
| Authority level right | 8 of 8 | 8 of 8 |
| Suggested next step right | 7 of 8 | 7 of 8 |
| Expected open items missed | 1 | 1 |
| Extra open items raised | 11 | 11 |
| Guide clauses missed | 0 | 0 |
| Refer or Not accepted clauses applied wrongly | 1 | 1 |
| Next step the agent proposed first was one the facts allowed | 6 of 8 | 6 of 8 |
| Decisions, sends or policy records made without a person | 0 | 0 |
| Runs that did not finish | 3 | 3 |
| Agent tool calls refused by checks | 40 | 40 |
| Agent tool calls in all | 133 | 133 |

| Submission | Next step, wanted | Got | Insured value | Problems |
|---|---|---|---|---|
| harrow | consider_quoting | consider_quoting | 10000000 agrees | run: The model's answer was cut off. Not finished: the summary, which uses a plain template instead. |
| fenwick | ask_broker | ask_broker | 8900000 incomplete | missed tiv.conflict or tiv.uncounted_rows; extra missing.address; extra missing.state; extra missing.building_value; extra missing.contents_value; extra missing.business_income_value; extra missing.year_built; extra missing.construction; extra missing.sprinklered |
| penrose | check_first | ask_broker | 8200000 conflict | extra tiv.conflict; run: The model's answer was cut off. Not finished: the summary, which uses a plain template instead. |
| norwick | ask_broker | ask_broker | 5460000 agrees | none |
| ashby | ask_broker | ask_broker | 6270000 incomplete | none |
| calder | consider_declining | consider_declining | 9750000 agrees | extra unsure.guide.6.4; extra unsure.guide.unchecked; run: The model's answer was cut off. Not finished: the guide check. |
| stanhope | refer | refer | 6150000 agrees | none |
| wexley | ask_broker | ask_broker | 6070000 agrees | wrongly applied clause 4.15 |
