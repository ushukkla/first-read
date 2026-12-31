import { useState } from "react";
import { call, count, stamp, useData, type PolicyRecord } from "./api";
import { Buttons } from "./parts";
import { CommandError, Empty, go, Icon, Link, Loading, Problem, Scroll, Section, useCommand } from "./ui";

type Box = { label: string; waiting: { key: string; from: string; firm: string; subject: string; at: string; attachments: string[] }[]; messages: { id: number; file: string; direction: "in" | "out"; from_name: string | null; to_address: string; subject: string; body: string; at: string; approved_by: string | null }[] };

export function Inbox() {
  const { data, error, reload } = useData<Box>("/api/mailbox", 5000);
  const cmd = useCommand();
  const deliver = (key: string) => cmd.run(async () => { const r = await call<{ file: string }>(`/api/mailbox/${key}/deliver`, {}); go(`/files/${r.file}/agents`); });
  return (
    <main className="wrap">
      <div className="titlebar"><div><h1>Shared inbox</h1><p>A stand-in for Tarnfield's Microsoft 365 mailbox. The emails are synthetic and nothing here is ever sent.</p></div></div>
      {error && <Problem error={error} retry={reload} />}
      {!data ? !error && <Loading what="the inbox" /> : <>
        <Section title="Not delivered yet" note="In real use, new mail arrives by itself">
          {data.waiting.length === 0 ? <Empty title="Every synthetic email has been delivered">Reset the demo from Controls to start again, or send your own below.</Empty> : (
            <ul className="mails">{data.waiting.map((w) => <li key={w.key}><div><strong>{w.subject}</strong><small>{w.from}, {w.firm}. {count(w.attachments.length, "attachment")}: {w.attachments.join(", ")}</small></div><button className="btn btn--main" disabled={cmd.busy} onClick={() => deliver(w.key)}>Deliver now</button></li>)}</ul>
          )}
          <CommandError error={cmd.error} />
        </Section>
        <Upload />
        <Section title="Delivered and sent">
          <ul className="mails">{data.messages.map((m) => <li key={m.id}><details><summary><strong>{m.subject}</strong><small>{m.direction === "in" ? `From ${m.from_name}` : `To ${m.to_address}. Approved by ${m.approved_by}. Simulated, not sent`}, {stamp(m.at)}</small></summary><div className="mail">{m.body}</div></details><Link to={`/files/${m.file}`} className="link">{m.file}</Link></li>)}</ul>
        </Section>
      </>}
    </main>
  );
}

function Upload() {
  const cmd = useCommand();
  const [firm, setFirm] = useState("Your test brokerage"), [contact, setContact] = useState(""), [subject, setSubject] = useState(""), [body, setBody] = useState(""), [files, setFiles] = useState<FileList | null>(null);
  return (
    <Section title="Try your own submission" note="Synthetic files only">
      <form onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { const f = new FormData(); f.set("firm", firm); f.set("contact", contact); f.set("subject", subject); f.set("body", body); for (const x of files ?? []) f.append("files", x); const r = await call<{ file: string }>("/api/mailbox/upload", f); go(`/files/${r.file}/agents`); }); }}>
        <p className="muted">Write a covering email and attach PDFs or spreadsheets. The agents read them the same way. Do not use real customer data.</p>
        <div className="formrow">
          <label className="field">Brokerage<input value={firm} onChange={(e) => setFirm(e.target.value)} required maxLength={80} /></label>
          <label className="field">Contact name<input value={contact} onChange={(e) => setContact(e.target.value)} required maxLength={80} /></label>
          <label className="field">Subject<input value={subject} onChange={(e) => setSubject(e.target.value)} required maxLength={160} /></label>
        </div>
        <label className="field">Email<textarea rows={5} value={body} onChange={(e) => setBody(e.target.value)} required maxLength={8000} /></label>
        <label className="field">Attachments, up to 8 files and 12 MB<input type="file" multiple accept=".pdf,.xlsx,.txt" onChange={(e) => setFiles(e.target.files)} /></label>
        <Buttons busy={cmd.busy} save="Send to the stand-in inbox" /><CommandError error={cmd.error} />
      </form>
    </Section>
  );
}

type Policy = { label: string; available: boolean; records: PolicyRecord[]; calls: { id: number; at: string; method: string; what: string; caller: string; ok: number }[] };

export function PolicySystem() {
  const { data, error, reload, setData } = useData<Policy>("/api/policy-system", 5000);
  const cmd = useCommand();
  return (
    <main className="wrap">
      <div className="titlebar"><div><h1>Policy system</h1><p>A stand-in for Tarnfield's policy system. Its API creates and reads records. It does not update them, so a change is a new record that names the old one.</p></div>
        {data && <button className="btn" disabled={cmd.busy} onClick={() => cmd.run(async () => setData(await call<Policy>("/api/policy-system/available", { available: !data.available })))}>{data.available ? "Simulate an outage" : "End the outage"}</button>}</div>
      <CommandError error={cmd.error} />
      {error && <Problem error={error} retry={reload} />}
      {!data ? !error && <Loading what="the policy system" /> : <>
        {!data.available && <div className="banner banner--bad"><Icon name="stop" /><span><strong>Not answering.</strong> Work on files goes on. Records wait, and each file offers to try again.</span></div>}
        <Section title="Records">
          <Scroll label="Policy system records"><table className="list"><thead><tr><th scope="col">Record</th><th scope="col">Insured</th><th scope="col">Kind</th><th scope="col">Decision</th><th scope="col">Created</th><th scope="col">By</th></tr></thead>
            <tbody>{data.records.map((r) => <tr key={r.id}><td>{r.payload.first_read_file ? <Link to={`/files/${r.payload.first_read_file}/audit`}>{r.id}</Link> : r.id}</td><td>{r.insured}</td><td>{r.kind}</td><td>{String(r.payload.decision ?? "")}</td><td>{stamp(r.created_at)}</td><td>{r.created_by === "history" ? "Before First Read" : r.created_by}</td></tr>)}</tbody></table></Scroll>
        </Section>
        <Section title="Every call made to it">
          {data.calls.length === 0 ? <Empty title="No calls yet" /> : <Scroll label="Calls to the policy system"><table className="list"><thead><tr><th scope="col">When</th><th scope="col">Call</th><th scope="col">Result</th><th scope="col">For</th></tr></thead>
            <tbody>{data.calls.map((c) => <tr key={c.id} className={c.ok ? "" : "bad"}><td>{stamp(c.at)}</td><td>{c.method.startsWith("POST") ? "Create" : "Read"} <span className="muted">{c.method}</span></td><td>{c.ok ? c.what : "No answer"}</td><td>{c.caller}</td></tr>)}</tbody></table></Scroll>}
        </Section>
      </>}
    </main>
  );
}
