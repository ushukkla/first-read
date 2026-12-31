import { useEffect, useState } from "react";
import { call, count, money, stamp, type FileView, type Mail } from "./api";
import { RunWarning, type Act } from "./file";
import { Buildings, Buttons, Claims, Documents, Facts, Guide, ItemList, Notices, ValueForm } from "./parts";
import { CommandError, Empty, Icon, Section, useCommand, useSession } from "./ui";
import { Values } from "./values";

/** The assistant's desk: settle what is open, ask the broker once, hand over. */
export function Prepare({ file, act }: { file: FileView; act: Act }) {
  const items = file.review.items, outside = file.review.outcome === "Not accepted";
  const [fixing, setFixing] = useState(false);
  const working = file.me.work;
  return (
    <>
      <RunWarning file={file} act={act} />
      {outside && file.lane === "prepare" && (
        <div className="banner banner--bad"><Icon name="stop" /><span><strong>Outside the guide.</strong> {file.review.suggestion.why} Check the clause below, then hand it over for a quick decision.</span></div>
      )}
      <Section title="To settle" note={items.length ? `${count(items.length, "item")} open` : undefined}>
        {items.length ? <ItemList file={file} act={act} working={working} /> : <Empty title={file.runs.length ? "Nothing left to settle" : "Not read yet"}>{file.runs.length ? "Every essential is on file and the figures agree." : "Open items appear once the agents have read this file."}</Empty>}
      </Section>
      <Messages file={file} act={act} />
      {file.me.hand_over && <HandOver file={file} act={act} />}
      <Section title="Insured value" note={working && <button className="link" onClick={() => setFixing(!fixing)}>Correct a value</button>}>
        {fixing && <div className="drawer"><ValueForm file={file} act={act} close={() => setFixing(false)} /></div>}
        <Values file={file} />
      </Section>
      <Section title="Appetite guide"><Guide file={file} act={act} canAnswer={working} /></Section>
      <Section title="Submission"><Facts file={file} /></Section>
      <Section title="Buildings"><Buildings file={file} /></Section>
      <Section title="Claims history"><Claims file={file} /></Section>
      <Section title="Documents"><Documents file={file} act={working ? act : undefined} /><Notices file={file} /></Section>
    </>
  );
}

function Messages({ file, act }: { file: FileView; act: Act }) {
  const draft = file.messages.find((m) => m.status === "draft"), sent = file.messages.filter((m) => m.status === "sent_simulated");
  const cmd = useCommand();
  const reply = async () => { await call(`/api/files/${file.id}/broker-reply`, {}); };
  if (!draft && !sent.length) return null;
  return (
    <Section title="Message to the broker" note={draft ? `Drafted by ${draft.drafted_by === "Packet writer" ? "the packet writer agent" : draft.drafted_by === "Template" ? "a template" : draft.drafted_by}` : undefined}>
      {sent.map((m) => (
        <div key={m.id} className="sent">
          <p><Icon name="ok" />Approved by {m.approved_by}, {stamp(m.at)}. <strong>Sending is simulated in this demo.</strong></p>
          <details><summary>{m.subject}</summary><div className="mail">{m.body}</div></details>
        </div>
      ))}
      {file.status === "waiting_on_broker" && (file.reply_ready
        ? <div className="standin"><p>{file.contact} would reply by email. The demo has a synthetic reply ready.</p><button className="btn" disabled={cmd.busy} onClick={() => cmd.run(reply)}>Deliver the broker's reply</button><CommandError error={cmd.error} /></div>
        : <p className="muted">Waiting for {file.contact}. The demo has no reply prepared for this file.</p>)}
      {draft && <Draft key={`${draft.id}`} draft={draft} file={file} act={act} />}
    </Section>
  );
}

function Draft({ draft, file, act }: { draft: Mail; file: FileView; act: Act }) {
  const { user } = useSession();
  const [subject, setSubject] = useState(draft.subject), [body, setBody] = useState(draft.body);
  useEffect(() => { setSubject(draft.subject); setBody(draft.body); }, [draft.subject, draft.body]);
  const save = useCommand(), send = useCommand();
  const can = file.me.send_question, changed = subject !== draft.subject || body !== draft.body;
  const uncovered = file.review.items.filter((i) => i.ask && !draft.covers.includes(i.key));
  return (
    <form className="draft" onSubmit={(e) => { e.preventDefault(); void send.run(() => act("send", { subject, body })); }}>
      <p className="muted">To {file.contact}, {file.contact_email}. Nothing is sent until a person approves it.</p>
      {uncovered.length > 0 && <p className="warn">This draft does not ask about: {uncovered.map((i) => i.title.toLowerCase()).join("; ")}.</p>}
      <label className="field">Subject<input value={subject} onChange={(e) => setSubject(e.target.value)} disabled={!can} /></label>
      <label className="field">Message<textarea rows={Math.min(22, 4 + body.split("\n").length + Math.floor(body.length / 110))} value={body} onChange={(e) => setBody(e.target.value)} disabled={!can} /></label>
      <p className="muted">Signed: {user.name}, Tarnfield Commercial Insurance</p>
      {can && <div className="buttons"><button className="btn btn--main" disabled={send.busy}>Approve and send</button><button type="button" className="btn" disabled={!changed || save.busy} onClick={() => save.run(() => act("draft", { subject, body }))}>Save changes</button></div>}
      {!can && <p className="muted">{file.me.take ? "Take this file to edit or approve the message." : "You can read this but not send it."}</p>}
      <CommandError error={send.error ?? save.error} />
    </form>
  );
}

function HandOver({ file, act }: { file: FileView; act: Act }) {
  const { users } = useSession();
  const people = users.filter((u) => u.can_decide), items = file.review.items, r = file.review;
  const outside = r.outcome === "Not accepted", exception = r.outcome === "Refer";
  const limit = (role: string) => (role === "underwriter" ? 10_000_000 : role === "senior_underwriter" ? 50_000_000 : Infinity);
  const amount = r.authority.amount ?? 0;
  const best = people.find((u) => (outside || exception ? u.role === "underwriter" : amount <= limit(u.role))) ?? people[0];
  const [to, setTo] = useState(best.id), [note, setNote] = useState("");
  useEffect(() => { setTo(best.id); }, [best.id]);
  const cmd = useCommand();
  const early = items.length > 0 && !outside;
  const chosen = people.find((u) => u.id === to)!;
  return (
    <Section title="Hand over to an underwriter" note={outside ? "Quick decision, nothing chased" : items.length ? undefined : "Ready"}>
      <form onSubmit={(e) => { e.preventDefault(); void cmd.run(() => act("hand-over", { to, note })); }}>
        {early && <p className="warn">{count(items.length, "item")} still open. An underwriter can look at the file, decline it or refer it, but cannot quote it yet.</p>}
        <label className="field field--narrow">Underwriter<select value={to} onChange={(e) => setTo(e.target.value)}>{people.map((u) => <option key={u.id} value={u.id}>{u.name}, {u.role_name.toLowerCase()}</option>)}</select></label>
        {!outside && !exception && amount > limit(chosen.role) && <p className="muted">{money(amount)} is above {chosen.name.split(" ")[0]}'s authority, so {chosen.name.split(" ")[0]} could only decline or refer it.</p>}
        {exception && <p className="muted">This is a guide exception. An underwriter refers it to someone with higher authority.</p>}
        <label className="field">{early ? "Why hand it over now?" : "Note for the underwriter (optional)"}<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} required={early} /></label>
        <Buttons busy={cmd.busy} save={`Hand over to ${chosen.name.split(" ")[0]}`} /><CommandError error={cmd.error} />
        <p className="muted">This also creates a submission record in the policy system (stand-in).</p>
      </form>
    </Section>
  );
}
