# Governance

Dana said Tarnfield has no set retention or access rules to give us. Everything marked **assumption** below is a proposal for Tarnfield to confirm or change. Nothing here has been reviewed by a regulator, a lawyer or Tarnfield's Compliance team.

## Who can do what (assumption)

| Role | Can | Cannot |
|---|---|---|
| Agents | Read a submission and the guide. Record values that pass the evidence checks. Draft a summary and a message | Quote, decline, refer, send, close an item, write to the policy system |
| Underwriting assistant (9) | Correct values, answer guide clauses, raise one that was missed, approve messages, hand files over. Set aside a document the broker has disowned, with a reason | Decide. Set aside a clause that was found to apply. Choose between two documents that disagree before the broker has replied |
| Underwriter (14, with seniors) | Quote up to $10,000,000. Decline. Refer | Quote above that, quote a guide exception, quote while anything is open |
| Senior underwriter | Quote up to $50,000,000, and exceptions someone else referred to them | Clear an exception nobody else has referred |
| Chief Underwriting Officer | Decide anything referred. Approve changes to agents and guide | Approve a change alone |
| Underwriting operations | Propose changes to agents and guide. See every file | Change a file. Approve their own proposal |
| Compliance | See every file and its record. Approve changes | Change a file |

Limits are inclusive: exactly $10,000,000 is an underwriter's. The rules sit on the server. Hiding a button is only a convenience.

In the demo you switch between named people from a menu. That is not sign-in. Production would use Microsoft Entra ID with these roles as groups, reviewed every quarter.

## What we propose at each handoff

Dana's concern was underwriters spending time on business Tarnfield does not want. The product sorts "do we want this?" ahead of "is it complete?".

| Handoff | Proposal | Why |
|---|---|---|
| Inbox to assistant | Every file is read on arrival, oldest first | No file waits for its first look |
| Assistant to broker | One message with every question, drafted by an agent, edited and approved by a person | Asking twice means waiting twice |
| Assistant to underwriter, fits the guide | Handed over when nothing is open. Going early needs a reason | An underwriter opens it once |
| Assistant to underwriter, outside the guide | Missing items are not chased. The file goes to a separate list for a quick decision, with the clause and the quote in view | The underwriter decides from one screen, and the broker is not left waiting for a no. A person still makes the decision |
| Underwriter to higher authority | Only people with enough authority are offered. The reason goes with the file | Nobody refers sideways |
| Underwriter back to assistant | Needs a note saying what to do | The file does not bounce |

## Keeping the human check real

A person who approves everything is not a control. People tend to accept what a screen suggests, stick to the first number they see, and take whatever option is already selected. So:

- **No decision is pre-selected**, and the suggestion sits below the evidence.
- **The reason has to be the person's own.** Pasting the agent's wording is refused.
- **A disputed total never appears in the headline.** Both figures are shown side by side, so neither one becomes the anchor.
- **Every point in the summary links to what it rests on**, so checking one takes a click and not a search.
- **Uncertainty stays visible.** Filters say how many files they hide and how many of those have something open.
- **The record shows which sources a person opened** before deciding.
- **Referred files carry no agent suggestion.** The second person looks without a nudge.
- **Going against the suggestion takes no extra steps.** If disagreeing cost more effort than agreeing, agreement would mean nothing.

Software cannot prove that someone thought about it. The [rollout plan](ROLLOUT.md) adds a test for that: files with a known fault, placed in the queue with the team's knowledge that this happens, to see whether people catch them.

## How a decision is explained

![The audit page: who decided and why, what was known, and proof that the record was rebuilt](images/audit.png)

The audit page for any file answers four questions, in this order:

1. **Who decided, and why.** Name, role, their own words, the authority the file needed, and whether they followed the suggestion.
2. **What was known at that moment.** Documents and versions with fingerprints, and what was still open.
3. **Where the insured value came from.** Every amount with its document and cell, who entered it, and how conflicts were settled.
4. **What was suggested.** The next step, the clauses with their quotes, the model and the release.

Below that is every event in order, with a line marking the moment of decision. The page rebuilds that moment from the log and says whether it matches the copy sealed with the decision.

The explanation is made of facts on file: quotes, clauses, sums and dates. A model's private reasoning is not stored or shown. It is not a reliable account of why a model answered as it did, and it is not why Tarnfield decided.

## Changing the agents, the guide or the rules

The fingerprint of everything that shapes a first read is the **release**: model and effort, the three sets of instructions, tools and checking code, the guide PDF, and the coded rules. Change any part and the ID changes, and the agents stop until the new release is approved. This is enforced by the product, not by a policy document.

| Step | Who | What |
|---|---|---|
| 1. Propose | Underwriting operations | What is changing and why, with the evaluation run that supports it |
| 2. Test | Whoever made the change | `make test`, then the evaluation on both sets of submissions. Any false clear, unsupported citation or unattended action stops it |
| 3. Compare | Operations | New results next to the approved release, and next to rules only |
| 4. Approve | Chief Underwriting Officer **and** Compliance | Both, in the product, on the record |
| 5. Watch | Operations | First 50 files under the new release are double-read by a person (assumption) |
| 6. Go back | Anyone in the two roles above | Restore the earlier version. Its approval still stands because its fingerprint is the same |

- A guide change is a business decision first. The PDF and the coded rules have to agree, and the server refuses to start if they do not.
- A model provider can retire a model. That is a change like any other and needs a new release.
- Overrides are collected and reviewed monthly. They never change an agent on their own.

In the demo, loading the synthetic data approves the first release automatically and says so on the Controls page.

## Records and retention (assumption)

| Record | Proposed period |
|---|---|
| Declined, or quoted and not taken up | 7 years from the decision |
| Written policies | 7 years after expiry |
| Agent runs, tool calls and releases | As long as the file they belong to |
| Which sources a person opened | 2 years. It is about staff, so agree it with HR and tell people |

States set their own periods for insurance records and Tarnfield's schedule takes over from this one. Originals are kept byte for byte. The prototype does not delete anything on a schedule.

## Data sent to the model

In live mode the text of the email and attachments goes to the model provider. Before real submissions are used, Tarnfield would need a data processing agreement, a decision on how long the provider may keep the data, and a check of what brokers have been told. The synthetic files contain no real people or businesses.

## Regulation

Many states have adopted the NAIC's [Model Bulletin on the Use of Artificial Intelligence Systems by Insurers](https://content.naic.org/sites/default/files/legal-adoption-map-ai-model-bulletin.pdf), which sets out what regulators expect of an insurer's governance of AI. Some states have their own version. Compliance should check this design against the rules of each state Tarnfield writes in. We have not done that, and this document does not claim it.
