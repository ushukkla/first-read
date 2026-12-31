import { Fragment, useState } from "react";
import { count, LEVEL, money, stamp, type Decision, type FileView, type BasedOn } from "./api";
import { RunWarning, type Act } from "./file";
import { Buildings, Claims, Documents, Essentials, Facts, Guide, ItemList, Notices } from "./parts";
import { ClauseLink, CommandError, go, Icon, Link, Mark, Section, useCommand } from "./ui";
import { Values } from "./values";

/** The underwriter's desk. Evidence first, then the suggestion, then a decision that starts blank. */
export function Review({ file, act }: { file: FileView; act: Act }) {
  const p = file.packet, items = file.review.items, last = file.decisions.at(-1);
  return (
    <>
      <RunWarning file={file} act={act} />
      {file.policy_pending && <PolicyPending act={act} />}
      {last && last.decision !== "refer" && <Decided d={last} file={file} />}
      {file.referral && file.status === "referred" && <div className="banner"><Icon name="person" /><span><strong>Referred by {file.referral.by_name}.</strong> {file.referral.reason}</span></div>}
      {file.handover?.note && file.status === "with_underwriter" && <div className="banner"><Icon name="person" /><span><strong>Note from {file.handover.by}.</strong> {file.handover.note}</span></div>}

      <Section title="First read" note={p ? (p.author === "agent" ? `Written by the packet writer agent, ${stamp(p.created_at)}` : "Written from a template, no AI") : undefined}>
        {p ? <><p className="headline">{p.headline}</p><ul className="points">{p.points.map((x) => <li key={x.text}>{x.text}{x.sources.length > 0 && <Sources of={x.sources} />}</li>)}</ul></> : <p className="muted">The summary appears when the first read is done.</p>}
        {file.since_packet.length > 0 && <div className="since"><p>Since this was written:</p><ul>{file.since_packet.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
        <Essentials file={file} />
        <Notices file={file} />
      </Section>
      <Section title="Insured value"><Values file={file} /></Section>
      <Section title="Appetite guide"><Guide file={file} act={act} canAnswer={file.me.work} /></Section>
      <Section title="Claims history"><Claims file={file} /></Section>
      <Section title="Submission and buildings"><Facts file={file} /><Buildings file={file} /><details><summary>Documents</summary><Documents file={file} /></details></Section>
      {items.length > 0 && <Section title="Still open" note={count(items.length, "item")}><ItemList file={file} act={act} working={file.me.work} /></Section>}
      {file.lane !== "done" && <Decide file={file} act={act} />}
    </>
  );
}

/** The facts a point rests on, one click from where each was read. */
function Sources({ of }: { of: BasedOn[] }) {
  return (
    <span className="points__on">Based on {of.map((s, i) => (
      <Fragment key={s.label + i}>{i > 0 && ", "}{s.clause_id ? <><ClauseLink id={s.clause_id}>{s.label}</ClauseLink>{s.evidence?.quote && <> (<Mark e={s.evidence}>the passage</Mark>)</>}</> : s.evidence ? <Mark e={s.evidence}>{s.label}</Mark> : s.label}</Fragment>
    ))}</span>
  );
}

function PolicyPending({ act }: { act: Act }) {
  const cmd = useCommand();
  return (
    <div className="banner banner--bad" role="alert"><Icon name="stop" /><span><strong>Not in the policy system yet.</strong> It did not answer. Nothing is lost here.</span>
      <button className="btn" disabled={cmd.busy} onClick={() => cmd.run(() => act("policy-retry", {}))}>Try again</button><CommandError error={cmd.error} /></div>
  );
}

const DONE = { quote: "Quote", decline: "Decline", refer: "Refer" };

function Decided({ d, file }: { d: Decision; file: FileView }) {
  return (
    <Section title={d.decision === "quote" ? "Decided: quote" : "Decided: decline"} note={stamp(d.at)}>
      <p><strong>{d.by}, {d.role.toLowerCase()}.</strong> {d.rationale}</p>
      <p className="muted">Sealed with everything known at the time, SHA-256 {d.snapshot_hash.slice(0, 16)}. {file.policy_record_id && !file.policy_pending ? `Policy system record ${file.policy_record_id}.` : ""}</p>
      <Link className="btn" to={`/files/${file.id}/audit`}>See the audit trail</Link>
    </Section>
  );
}

function Decide({ file, act }: { file: FileView; act: Act }) {
  const me = file.me, s = me.suggestion, p = file.packet;
  const [choice, setChoice] = useState<"" | "quote" | "decline" | "refer">(""), [why, setWhy] = useState(""), [to, setTo] = useState("");
  const [back, setBack] = useState(false), [note, setNote] = useState("");
  const cmd = useCommand(), send = useCommand();
  const target = me.refer_to.find((u) => u.id === to), blocked = me.quote_blockers;
  const referred = file.status === "referred";
  const verb = choice === "quote" ? "Record decision to quote" : choice === "decline" ? "Record decision to decline" : choice === "refer" ? (target ? `Refer to ${target.name}` : "Refer") : "Choose a decision";
  return (
    <Section title="Next step" id="decide">
      {referred ? <div className="suggest"><p>This file was referred to a person. The agents do not suggest an outcome for referrals.</p></div> : (
        <div className="suggest">
          <p><span className="suggest__label">The first read suggests:</span> <strong>{s.label}</strong></p>
          <p>{p && p.author === "agent" && p.next_step === s.step ? p.why : s.why}</p>
          {p && p.author === "agent" && !p.agreed_with_checks && <p className="muted">The agent had proposed "{p.next_step.replace(/_/g, " ")}". The checks changed that.</p>}
        </div>
      )}
      {!me.decide ? (
        <p className="muted">{file.lane === "decide" ? (file.me.take ? "Take this file to decide on it." : `Only ${file.owner?.name ?? "the person holding it"} can decide on this file.`) : "An assistant hands this file over before anyone decides on it."}</p>
      ) : (
        <form className="decide" onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { await act("decide", { decision: choice, rationale: why, refer_to: to || null }); setChoice(""); setWhy(""); window.scrollTo({ top: 0, behavior: "smooth" }); }); }}>
          <fieldset className="choices choices--big">
            <legend>Your decision</legend>
            {(["quote", "decline", "refer"] as const).map((k) => (
              <label key={k} className={k === "quote" && blocked.length ? "off" : ""}>
                <input type="radio" name="decision" checked={choice === k} disabled={k === "quote" && blocked.length > 0} onChange={() => setChoice(k)} aria-describedby={k === "quote" && blocked.length ? "why-not" : undefined} /> {DONE[k]}
              </label>
            ))}
          </fieldset>
          {blocked.length > 0 && <div id="why-not" className="whynot"><p>You cannot quote this yet:</p><ul>{blocked.map((b) => <li key={b.key}>{b.why}</li>)}</ul></div>}
          {choice === "refer" && (me.refer_to.length
            ? <label className="field field--narrow">Refer to<select value={to} onChange={(e) => setTo(e.target.value)} required><option value="">Choose a person</option>{me.refer_to.map((u) => <option key={u.id} value={u.id}>{u.name}, {u.role.toLowerCase()}</option>)}</select></label>
            : <p className="warn">Nobody has more authority than you. Send it back so another underwriter can refer it.</p>)}
          <label className="field">Why, in your own words<textarea rows={3} value={why} onChange={(e) => setWhy(e.target.value)} required minLength={20} /><small>An auditor will read this next to the evidence.</small></label>
          <div className="buttons">
            <button className="btn btn--main" disabled={!choice || cmd.busy || (choice === "refer" && !to)}>{cmd.busy ? "Saving" : verb}</button>
            <button type="button" className="btn" onClick={() => setBack(!back)}>Send back to the assistants</button>
          </div>
          <CommandError error={cmd.error} />
        </form>
      )}
      {back && me.send_back && (
        <form className="drawer" onSubmit={(e) => { e.preventDefault(); void send.run(async () => { await act("send-back", { note }); go("/"); }); }}>
          <label className="field">What should they do?<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} required /></label>
          <div className="buttons"><button className="btn btn--main" disabled={send.busy}>Send back</button></div><CommandError error={send.error} />
        </form>
      )}
      {me.decide && me.limit != null && <p className="muted">Your authority: up to {money(me.limit)}. This file needs: {file.authority.level ? LEVEL[file.authority.level].toLowerCase() : "not known"}.</p>}
    </Section>
  );
}

