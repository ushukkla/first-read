import { useEffect, useState, type ReactNode } from "react";
import { count, day, dayYear, DOC_TYPE, type Clause, type Doc, type Evidence, type FileView, type GuideClause, type OpenItem } from "./api";
import type { Act } from "./file";
import { loadGuide } from "./source";
import { ClauseLink, CommandError, Drawer, Icon, Mark, Quote, Scroll, useCommand, useOpenSource } from "./ui";

export const KIND_ICON = { missing: "ask", conflict: "conflict", stale: "stale", unreadable: "unreadable", unsure: "person", suspicious: "stop" } as const;

/* ---------- facts ---------- */

export function Facts({ file }: { file: FileView }) {
  const order = ["insured_name", "business_description", "coverage_requested", "policy_start", "annual_revenue"];
  const disputed = (k: string) => file.review.items.some((i) => i.key === `conflict.${k}`);
  return (
    <dl className="facts">
      {order.map((k) => (
        <div key={k}>
          <dt>{file.fields[k].label}</dt>
          <dd><Mark e={file.singles[k]} />{(disputed(k) || k === "business_description") && file.singles[k]?.also.filter((a) => a.display !== file.singles[k].display).map((a, i) => <span key={i} className={disputed(k) ? "facts__also facts__also--bad" : "facts__also"}><Mark e={a} /></span>)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Buildings({ file }: { file: FileView }) {
  const L = file.review.locations;
  if (!L.length) return <p className="muted">No readable schedule of locations.</p>;
  const cols = ["address", "state", "occupancy", "year_built", "construction", "sprinklered", "stories"].filter((c) => ["address", "state", "year_built", "construction", "sprinklered"].includes(c) || L.some((l) => l[c]));
  return (
    <Scroll label="Buildings by location">
      <table className="figures figures--text">
        <thead><tr><th scope="col">Location</th>{cols.map((c) => <th key={c} scope="col">{file.fields[c].label}</th>)}</tr></thead>
        <tbody>{L.map((l) => <tr key={l.no}><th scope="row"><span className="figures__no">{l.no}</span> {l.name}</th>{cols.map((c) => <td key={c}><Mark e={l[c] as Evidence} /></td>)}</tr>)}</tbody>
      </table>
    </Scroll>
  );
}

export function Claims({ file }: { file: FileView }) {
  const c = file.review.claims, s = file.singles, left = file.claims_fresh_for;
  const reports = file.review.claims_reports ?? [];
  if (!reports.length) return <p className="bad">No claims history on this file.</p>;
  return (
    <>
      {reports.map((r, i) => <p key={i}>{reports.length > 1 && <>{(r.issued ?? r.from ?? r.to)?.document}. </>}Covers <Mark e={r.from} /> to <Mark e={r.to} />. Issued <Mark e={r.issued} />.</p>)}
      {left != null && <p className={left < 0 ? "bad" : left < 15 ? "warn" : "muted"}>{left < 0 ? `${count(-left, "day")} past the limit.` : `Good for ${count(left, "more day", "more days")}.`}</p>}
      {c.length === 0 ? <p>{s.claims_count?.value === 0 ? <Mark e={s.claims_count}>No claims reported</Mark> : "No claims listed."}</p> : (
        <Scroll label="Claims"><table className="figures figures--text">
          <thead><tr><th scope="col">Date</th><th scope="col">What happened</th><th scope="col">Status</th><th scope="col" className="num">Amount</th></tr></thead>
          <tbody>{c.map((x) => <tr key={x.no}><td><Mark e={x.claim_date as Evidence} /></td><td><Mark e={x.claim_cause as Evidence} /></td><td><Mark e={x.claim_status as Evidence} /></td><td className="num"><Mark e={x.claim_amount as Evidence} /></td></tr>)}</tbody>
        </table></Scroll>
      )}
    </>
  );
}

/* ---------- guide ---------- */

const RESULT = { applies: "Applies", does_not_apply: "Does not apply", not_mentioned: "Not mentioned", cannot_tell: "A person must say" };
const BY = { agent: "Guide checker agent", rule: "Checked by code", person: "" };

export function Guide({ file, act, canAnswer }: { file: FileView; act: Act; canAnswer: boolean }) {
  const g = file.review.guide;
  const first = g.filter((c) => c.result === "applies" || c.result === "cannot_tell"), rest = g.filter((c) => c.result === "does_not_apply" || c.result === "not_mentioned");
  const o = file.review.outcome, unsure = file.review.items.filter((i) => i.key.startsWith("unsure.")).length;
  return (
    <>
      <p className={`verdict verdict--${o === "Accepted" ? (unsure ? "warn" : "ok") : o === "Refer" ? "warn" : "bad"}`}>
        <Icon name={o === "Accepted" && !unsure ? "ok" : o === "Accepted" ? "person" : o ? "stop" : "ask"} />
        {o === "Accepted" ? (unsure ? `Nothing outside the guide so far, but ${count(unsure, "point")} still ${unsure === 1 ? "needs" : "need"} a person.` : "Nothing found that falls outside the guide.") : o === "Refer" ? "Guide exception. It has to be referred before anyone can quote it." : o === "Not accepted" ? "Outside the guide. An underwriter may decline it. Quoting it would need a referral." : "Not checked yet."}
      </p>
      <ul className="clauses">{first.map((c) => <ClauseRow key={`${c.clause_id}${c.source}${c.reason}`} c={c} file={file} act={act} canAnswer={canAnswer} />)}</ul>
      {rest.length > 0 && (
        <details>
          <summary>{count(rest.length, "clause")} checked that {rest.length === 1 ? "does" : "do"} not apply</summary>
          <ul className="clauses clauses--quiet">{rest.map((c) => <ClauseRow key={c.clause_id} c={c} file={file} act={act} canAnswer={canAnswer} />)}</ul>
        </details>
      )}
      {canAnswer && <RaiseClause applied={g.filter((c) => c.result === "applies").map((c) => c.clause_id)} act={act} />}
    </>
  );
}

function ClauseRow({ c, file, act, canAnswer }: { c: Clause; file: FileView; act: Act; canAnswer: boolean }) {
  const [open, setOpen] = useState(false);
  const answerable = canAnswer && c.source !== "rule" && (c.source === "person" || file.answerable_clauses.includes(c.clause_id) || c.clause_id.startsWith("4."));
  return (
    <li className={`clauserow clauserow--${c.result === "applies" ? c.outcome.replace(" ", "-").toLowerCase() : c.result}`}>
      <div className="clauserow__head">
        <ClauseLink id={c.clause_id}>{c.clause_id} {c.title}</ClauseLink>
        <span className="clauserow__out">{c.result === "applies" ? c.outcome : RESULT[c.result]}</span>
      </div>
      <p>{c.reason} <span className="muted">{c.source === "person" ? `Answered by ${c.actor}` : BY[c.source]}.</span></p>
      {c.source === "rule" ? (c.outcome !== "Accepted" && <p>{c.evidence.map((e, i) => <span key={i}>{i > 0 && ", "}<Mark e={e} /></span>)}</p>) : c.evidence.map((e, i) => <Quote key={i} e={e} />)}
      {answerable && !open && <button className="link" onClick={() => setOpen(true)}>{c.result === "cannot_tell" ? "Answer this clause" : "Change this answer"}</button>}
      <Drawer open={open} onClose={() => setOpen(false)} title={`Answer clause ${c.clause_id}`}><ClauseForm id={c.clause_id} act={act} close={() => setOpen(false)} /></Drawer>
    </li>
  );
}

/** For what the first read missed. Any industry clause, or anything the guide refers or does not accept. */
function RaiseClause({ applied, act }: { applied: string[]; act: Act }) {
  const [open, setOpen] = useState(false), [id, setId] = useState(""), [reason, setReason] = useState(""), [clauses, setClauses] = useState<GuideClause[]>([]);
  const cmd = useCommand();
  useEffect(() => { if (open) loadGuide().then((g) => setClauses(g.clauses), () => {}); }, [open]);
  const close = () => { setOpen(false); setId(""); setReason(""); };
  const choices = clauses.filter((c) => !applied.includes(c.id) && (c.id.startsWith("4.") || c.outcome === "Refer" || c.outcome === "Not accepted"));
  return (
    <>
      {!open && <p><button className="link" onClick={() => setOpen(true)}>Raise a clause that was missed</button></p>}
      <Drawer open={open} onClose={close} title="Raise a clause that was missed">
        <form onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { await act("clause", { clause_id: id, result: "applies", reason }); close(); }); }}>
          <label className="field">Clause<select value={id} onChange={(e) => setId(e.target.value)} required><option value="">Choose a clause</option>{choices.map((c) => <option key={c.id} value={c.id}>{c.id} {c.title} ({c.outcome.toLowerCase()})</option>)}</select></label>
          <label className="field">Why it applies, and where you saw it<textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
          <Buttons busy={cmd.busy} disabled={!id} save="Raise it" close={close} /><CommandError error={cmd.error} />
        </form>
      </Drawer>
    </>
  );
}

export function ClauseForm({ id, act, close }: { id: string; act: Act; close: () => void }) {
  const [result, setResult] = useState(""), [reason, setReason] = useState("");
  const cmd = useCommand();
  return (
    <form onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { await act("clause", { clause_id: id, result, reason }); close(); }); }}>
      <fieldset className="choices"><legend>Does clause {id} apply to this submission?</legend>
        <label><input type="radio" name={`r${id}`} checked={result === "applies"} onChange={() => setResult("applies")} /> It applies</label>
        <label><input type="radio" name={`r${id}`} checked={result === "does_not_apply"} onChange={() => setResult("does_not_apply")} /> It does not apply</label>
      </fieldset>
      <label className="field">Why<textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
      <Buttons busy={cmd.busy} disabled={!result} save="Save answer" close={close} /><CommandError error={cmd.error} />
    </form>
  );
}

/* ---------- open items ---------- */

export function ItemList({ file, act, working }: { file: FileView; act: Act; working: boolean }) {
  const covered = new Set(file.messages.filter((m) => m.direction === "out" && m.status === "draft").flatMap((m) => m.covers));
  return <ul className="items">{file.review.items.map((i) => <Item key={i.key} i={i} file={file} act={act} working={working} covered={covered.has(i.key)} />)}</ul>;
}

function Item({ i, file, act, working, covered }: { i: OpenItem; file: FileView; act: Act; working: boolean; covered: boolean }) {
  const [form, setForm] = useState<"" | "value" | "clear" | "clause" | "answer">("");
  const close = () => setForm("");
  const field = i.key.startsWith("missing.") ? i.key.slice(8) : null;
  const canEnter = field && file.fields[field] && !["stated_total"].includes(field);
  const clause = i.key.startsWith("unsure.guide.") && /\d$/.test(i.key) ? i.key.slice(13) : null;
  const disputed = i.key === "tiv.conflict" ? "stated_total" : i.key.startsWith("conflict.") ? i.key.slice(9) : null;
  const ofLocation = disputed && file.fields[disputed]?.item ? disputed : null, conflictField = ofLocation ? null : disputed;
  const reply = [...file.documents].reverse().find((d) => d.filename === "Broker's reply");
  return (
    <li className={`item item--${i.kind}`}>
      <Icon name={KIND_ICON[i.kind as keyof typeof KIND_ICON] ?? "ask"} />
      <div>
        <h3>{i.title}</h3>
        {i.detail && <p>{i.detail}</p>}
        {i.kind !== "missing" && i.evidence.slice(0, 4).map((e, n) => (e.place || e.quote) && <Quote key={n} e={e} />)}
        {working && (
          <div className="item__acts">
            {covered && <span className="muted">Asked in the message below.</span>}
            {canEnter && form !== "value" && <button className="link" onClick={() => setForm("value")}>I can see it in a document</button>}
            {i.clearable && form !== "clear" && <button className="link" onClick={() => setForm("clear")}>{i.kind === "unreadable" ? "I have read it myself" : i.kind === "suspicious" ? "I have looked at it" : "Close this item"}</button>}
            {clause && form !== "clause" && <button className="link" onClick={() => setForm("clause")}>Answer this clause</button>}
            {ofLocation && (reply ? form !== "value" && <button className="btn" onClick={() => setForm("value")}>Enter what the broker said</button> : !covered && <span className="muted">Only the broker can settle this.</span>)}
            {conflictField && (reply ? form !== "answer" && <button className="btn" onClick={() => setForm("answer")}>Record the broker's answer</button> : !covered && <span className="muted">Only the broker can settle this.</span>)}
          </div>
        )}
        <Drawer open={form === "value"} onClose={close} title={ofLocation ? "Enter what the broker said" : `Enter ${i.title}`}>
          {canEnter && <ValueForm file={file} field={field} act={act} close={close} />}
          {ofLocation && reply && <ValueForm file={file} field={ofLocation} item={i.evidence[0]?.item_no ?? undefined} doc={reply.id} act={act} close={close} />}
        </Drawer>
        <Drawer open={form === "clear"} onClose={close} title="Close this item"><ClearForm item={i} act={act} close={close} /></Drawer>
        <Drawer open={form === "clause"} onClose={close} title="Answer clause">{clause && <ClauseForm id={clause} act={act} close={close} />}</Drawer>
        <Drawer open={form === "answer"} onClose={close} title="Record the broker's answer">{conflictField && reply && <AnswerForm file={file} field={conflictField} reply={reply} act={act} close={close} />}</Drawer>
      </div>
    </li>
  );
}

export function Buttons({ busy, disabled, save, close }: { busy: boolean; disabled?: boolean; save: string; close?: () => void }) {
  return <div className="buttons"><button className="btn btn--main" disabled={busy || disabled}>{busy ? "Saving" : save}</button>{close && <button type="button" className="btn" onClick={close}>Cancel</button>}</div>;
}

function ClearForm({ item, act, close }: { item: OpenItem; act: Act; close: () => void }) {
  const [reason, setReason] = useState("");
  const cmd = useCommand();
  return (
    <form onSubmit={(e) => { e.preventDefault(); void cmd.run(() => act("close-item", { key: item.key, reason })); }}>
      <label className="field">What did you check?<textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
      <Buttons busy={cmd.busy} save="Close item" close={close} /><CommandError error={cmd.error} />
    </form>
  );
}

/** Correct or add a value. The person points at the document, and the server checks the words are there. */
export function ValueForm({ file, field: start, item: startItem, doc: startDoc, act, close }: { file: FileView; field?: string; item?: string; doc?: string; act: Act; close: () => void }) {
  const [field, setField] = useState(start ?? "building_value"), [item, setItem] = useState(startItem ?? file.review.locations[0]?.no ?? "1");
  const spec = file.fields[field], docs = file.documents.filter((d) => !d.replaced && !d.set_aside);
  const [doc, setDoc] = useState(startDoc ?? docs.find((d) => (spec.item ? d.type === "schedule_of_values" : d.type === "application"))?.id ?? docs[0]?.id ?? "");
  const [place, setPlace] = useState(""), [value, setValue] = useState(""), [reason, setReason] = useState("");
  const cmd = useCommand();
  const isBook = docs.find((d) => d.id === doc)?.filename.toLowerCase().endsWith(".xlsx");
  return (
    <form onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { await act("correct", { field, item_no: spec.item ? item : null, value, document_id: doc, place: place || "p1", reason }); close(); }); }}>
      <div className="formrow">
        <label className="field">Which value<select value={field} onChange={(e) => setField(e.target.value)}>{Object.entries(file.fields).filter(([k]) => k !== "location_total").map(([k, f]) => <option key={k} value={k}>{f.label}</option>)}</select></label>
        {spec.item && <label className="field">Location<select value={item} onChange={(e) => setItem(e.target.value)}>{(file.review.locations.length ? file.review.locations : [{ no: "1", name: "New location" }]).map((l) => <option key={l.no} value={l.no}>{l.no} {l.name as string}</option>)}</select></label>}
        <label className="field">What it should be<input value={value} onChange={(e) => setValue(e.target.value)} required /></label>
      </div>
      <div className="formrow">
        <label className="field">Where it says so<select value={doc} onChange={(e) => setDoc(e.target.value)}>{docs.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}</select></label>
        <label className="field">{isBook ? "Cell, such as Sheet1!H6" : "Page, such as p1"}<input value={place} onChange={(e) => setPlace(e.target.value)} placeholder={isBook ? "Sheet1!H6" : "p1"} required={isBook} /></label>
      </div>
      <label className="field">Why are you changing it?<textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
      <Buttons busy={cmd.busy} save="Save value" close={close} /><CommandError error={cmd.error} />
    </form>
  );
}

function AnswerForm({ file, field, reply, act, close }: { file: FileView; field: string; reply: Doc; act: Act; close: () => void }) {
  const f = file.singles[field];
  const found = [f, ...(f?.also ?? [])].find((x) => x && x.document_id === reply.id);
  const said = file.messages.filter((m) => m.direction === "in").at(-1)?.body.split(/(?<=[.!?])\s+|\n+/).find((x) => found?.quote && x.includes(found.quote));      // the whole sentence, not only the figure
  const [value, setValue] = useState(found?.quote ? (/\$[\d.,]+\d/.exec(found.quote)?.[0] ?? found.display ?? "") : ""), [quote, setQuote] = useState(said ?? found?.quote ?? "");
  const open = useOpenSource(), cmd = useCommand();
  const show = () => open({ kind: "document", document_id: reply.id, place: "p1", evidence: found ?? null });
  useEffect(show, [reply.id]);                                    // the reply opens next to the form
  return (
    <form onSubmit={(e) => { e.preventDefault(); void cmd.run(() => act("broker-answer", { field, value, document_id: reply.id, quote })); }}>
      <p>Read the reply, then copy the words where the broker answers. <button type="button" className="link" onClick={show}>Show the reply</button></p>
      <label className="field">The broker's words<textarea rows={2} value={quote} onChange={(e) => setQuote(e.target.value)} required /></label>
      <label className="field">The figure or name in those words<input value={value} onChange={(e) => setValue(e.target.value)} required /></label>
      <Buttons busy={cmd.busy} save="Record answer" close={close} /><CommandError error={cmd.error} />
    </form>
  );
}

/* ---------- documents, notices, checklist ---------- */

const aboutDocument = (d: FileView["documents"][number]) => {
  const s = [d.type && (DOC_TYPE[d.type] ?? d.type), d.version > 1 && `version ${d.version}`, d.replaced ? "replaced" : d.set_aside && "set aside", `stored ${day(d.created_at)}`].filter(Boolean).join(", ");
  return s[0].toUpperCase() + s.slice(1);
};

/** With `act`, documents can be set aside once the broker has replied, and used again. */
export function Documents({ file, act }: { file: FileView; act?: Act }) {
  const open = useOpenSource(), again = useCommand();
  const [aside, setAside] = useState<string | null>(null);
  const replied = file.documents.some((d) => d.filename === "Broker's reply");
  return (
    <>
      <ul className="docs">
        {file.documents.map((d) => (
          <li key={d.id} className={d.replaced || d.set_aside ? "docs__old" : ""}>
            <button className="link" onClick={() => open({ kind: "document", document_id: d.id, place: null, evidence: null })}>{d.filename}</button>
            <span className="muted">{aboutDocument(d)}</span>
            {!d.readable && <span className="bad">Could not be read</span>}
            {act && replied && !d.is_email && !d.replaced && (d.set_aside
              ? <button className="link" disabled={again.busy} onClick={() => again.run(() => act("use-again", { document_id: d.id }))}>Use it again</button>
              : aside !== d.id && <button className="link" onClick={() => setAside(d.id)}>Set aside</button>)}
            <Drawer open={aside === d.id} onClose={() => setAside(null)} title={`Set aside ${d.filename}`}><AsideForm doc={d} act={act!} close={() => setAside(null)} /></Drawer>
          </li>
        ))}
      </ul>
      <CommandError error={again.error} />
    </>
  );
}

function AsideForm({ doc, act, close }: { doc: Doc; act: Act; close: () => void }) {
  const [reason, setReason] = useState("");
  const cmd = useCommand();
  return (
    <form onSubmit={(e) => { e.preventDefault(); void cmd.run(async () => { await act("set-aside", { document_id: doc.id, reason }); close(); }); }}>
      <p>For a document the broker says is out of date or sent by mistake. Nothing in it will count. It stays on the file with your reason.</p>
      <label className="field">What did the broker say?<textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required /></label>
      <Buttons busy={cmd.busy} save="Set aside" close={close} /><CommandError error={cmd.error} />
    </form>
  );
}

export function Notices({ file }: { file: FileView }) {
  const n: ReactNode[] = file.review.notices.map((x) => <li key={x.key}>{x.text}</li>);
  file.earlier_records?.forEach((r) => n.push(<li key={r.id}>The policy system has an earlier record for this insured: {r.id}, {String(r.payload.decision ?? r.kind)}{r.payload.decided ? `, ${dayYear(String(r.payload.decided))}` : ""}{r.payload.note ? `. ${r.payload.note}` : ""}.</li>));
  return n.length ? <ul className="notices">{n}</ul> : null;
}

const WORD: Record<string, string> = { ok: "On file", missing: "Missing", conflict: "Conflict", stale: "Out of date", unsure: "Unsure" };
export function Essentials({ file }: { file: FileView }) {
  const e = file.review.essentials, ok = e.filter((x) => x.status === "ok").length;
  return (
    <details className="essentials" open={ok < e.length}>
      <summary><strong>{ok} of {e.length}</strong> essentials on file <span className="muted">(proposed list, guide clause 8.1)</span></summary>
      <ul>{e.map((x) => <li key={x.label} className={`essentials__${x.status}`}><Icon name={x.status === "ok" ? "ok" : x.status === "conflict" ? "conflict" : x.status === "stale" ? "stale" : "ask"} />{x.label}{x.status !== "ok" && <span>{WORD[x.status] ?? x.status}{x.count ? `, ${x.count}` : ""}</span>}</li>)}</ul>
    </details>
  );
}
