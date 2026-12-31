import { useState } from "react";
import { call, count, day, LEVEL, money, stamp, useData, type Chain, type Decision, type Doc, type Event, type OpenItem, type Packet, type PolicyRecord, type QueueRow, type Review, type Run, type Suggestion } from "./api";
import { CommandError, Empty, go, Icon, Link, Loading, Problem, Scroll, Section, useCommand } from "./ui";

type Sealed = {
  known_up_to: number; as_of: string; documents: (Doc & { replaced: boolean })[]; review: Review; packet: Packet | null; last_run: { mode: string; model: string; release_id: string } | null;
  suggestion?: Suggestion; guide: { version: string }; sources_opened: { document_id: string; place: string | null }[];
};
type AuditData = {
  file: QueueRow; documents: Doc[]; decisions: (Decision & { sealed: Sealed; rebuilt_matches: boolean; same_guide: boolean; seal_intact: boolean })[]; events: Event[]; chain: Chain; runs: Run[]; policy_records: PolicyRecord[];
};

/** Answers a random reviewer: what was known, what was suggested, who decided and why, and where the figures came from. */
export function Audit({ id }: { id: string }) {
  const { data, error, reload } = useData<AuditData>(`/api/files/${id}/audit`);
  const [at, setAt] = useState<number | null>(null);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading what="the audit trail" />;
  const d = data.decisions.find((x) => x.id === at) ?? data.decisions.at(-1);
  return (
    <div className="audit">
      <div className={`banner ${data.chain.ok ? "banner--plain" : "banner--bad"}`}>
        <Icon name={data.chain.ok ? "ok" : "stop"} />
        <span>{data.chain.ok ? `The log is intact. All ${data.chain.entries} entries were checked just now, each against the one before it.` : `The log has been changed. Entry ${data.chain.broken_at} does not match.`}</span>
        <a className="btn" href={`/api/files/${id}/audit/export`} download>Export this file's record</a>
      </div>
      {data.decisions.length > 1 && (
        <div className="tabs tabs--small" role="group" aria-label="Decisions">
          {data.decisions.map((x) => <button key={x.id} aria-pressed={x === d} onClick={() => setAt(x.id)}>{x.decision === "refer" ? `Referred by ${x.by}` : `${x.decision === "quote" ? "Quoted" : "Declined"} by ${x.by}`}</button>)}
        </div>
      )}
      {d ? <AtDecision d={d} /> : <div className="sheet"><Empty title="No decision on this file yet">The timeline below shows everything that has happened so far.</Empty></div>}
      <Timeline events={data.events} cut={d?.sealed.known_up_to} />
      {data.policy_records.length > 0 && <Section title="In the policy system" note="Stand-in"><ul className="notices">{data.policy_records.map((r) => <li key={r.id}>{r.id}, {r.kind} record, created {stamp(r.created_at)} by {r.created_by}. Insured value {money(r.payload.total_insured_value as number)}{r.payload.decision ? `, decision ${r.payload.decision}` : ""}{r.payload.replaces ? `, follows ${r.payload.replaces}` : ""}.</li>)}</ul></Section>}
    </div>
  );
}

function AtDecision({ d }: { d: AuditData["decisions"][0] }) {
  const s = d.sealed, r = s.review, t = r.tiv, docs = s.documents.filter((x) => !x.replaced && !x.set_aside);
  const applied = r.guide.filter((g) => g.result === "applies"), suggested: Suggestion = s.suggestion ?? r.suggestion, byPeople = r.notices.filter((n) => /^(cleared|aside)\./.test(n.key));
  return (
    <>
      <Section title="Who decided, and why" note={stamp(d.at)}>
        <p className="headline">{d.decision === "quote" ? "Quote" : d.decision === "decline" ? "Decline" : `Refer to ${d.refer_to}`}</p>
        <p><strong>{d.by}, {d.role.toLowerCase()}.</strong> "{d.rationale}"</p>
        <p className="muted">Needed: {r.authority.level ? LEVEL[r.authority.level].toLowerCase() : "not known"}, for {money(r.authority.amount)}. {d.followed_suggestion == null ? "Decided on referral, with no agent suggestion." : d.followed_suggestion ? "In line with the first read's suggestion." : "Different from the first read's suggestion."} Opened {count(s.sources_opened.length, "source")} before deciding.</p>
      </Section>
      <Section title="What was known at that moment" note={<Proof d={d} />}>
        <ul className="docs">{docs.map((x) => <li key={x.id}><span>{x.filename}</span><span className="muted">version {x.version}, SHA-256 {x.sha256.slice(0, 16)}{x.readable ? "" : ", could not be read"}</span></li>)}</ul>
        {r.items.length ? <><h3>Still open</h3><ul className="notices">{r.items.map((i: OpenItem) => <li key={i.key}>{i.title}. {i.detail}</li>)}</ul></> : <p>Nothing was open. {r.essentials.filter((e) => e.status === "ok").length} of {r.essentials.length} essentials were on file.</p>}
        {byPeople.length > 0 && <><h3>Closed or set aside by a person</h3><ul className="notices">{byPeople.map((n) => <li key={n.key}>{n.text}</li>)}</ul></>}
      </Section>
      <Section title="Where the insured value came from" note={money(t.sum)}>
        {t.sum == null ? <p>No insured value was known.</p> : <Scroll label="Every amount with its source"><table className="figures figures--text">
          <thead><tr><th scope="col">Location</th><th scope="col">Value</th><th scope="col" className="num">Amount</th><th scope="col">Source</th><th scope="col">How</th></tr></thead>
          <tbody>{t.rows.flatMap((row) => Object.entries(row.values).map(([k, v]) => <tr key={row.no + k}><th scope="row">{row.name}</th><td>{NAMES[k]}</td><td className="num">{v?.value == null ? "missing" : v.display}</td><td>{v ? `${v.document}, ${place(v.place)}` : "none"}</td><td>{v ? HOW(v.basis, v.actor) : ""}{v?.basis === "person" && v.reason ? `. ${v.reason}` : ""}</td></tr>))}</tbody>
          <tfoot><tr><th scope="row" colSpan={2}>Sum</th><td className="num">{money(t.sum)}</td><td colSpan={2}>{t.confirmed ? `Confirmed by the broker: "${t.confirmed.quote}"` : t.stated.length ? `${count(t.stated.filter((c) => c.agrees).length, "stated total")} agreed, ${t.stated.filter((c) => !c.agrees).length} did not` : ""}</td></tr></tfoot>
        </table></Scroll>}
      </Section>
      <Section title="What was suggested" note={s.last_run ? `${s.last_run.mode === "rules" ? "Rules only, no AI" : s.last_run.model}, release ${s.last_run.release_id}, guide ${s.guide.version}` : undefined}>
        <p><strong>{suggested.label}.</strong> {suggested.why}</p>
        {s.packet && <details><summary>The summary as {s.packet.author === "agent" ? "the agent wrote it" : "the template gave it"}</summary><p>{s.packet.headline}</p><ul className="notices">{s.packet.points.map((p) => <li key={p.text}>{p.text}{p.sources.length > 0 && <span className="muted"> Based on {p.sources.map((x) => x.label).join(", ")}.</span>}</li>)}</ul></details>}
        <ul className="notices">{applied.map((g) => <li key={g.clause_id + g.source}>Clause {g.clause_id}, {g.title}: {g.outcome.toLowerCase()}. {g.reason}{g.evidence[0]?.quote && g.source !== "rule" ? ` "${g.evidence[0].quote}"` : ""}</li>)}</ul>
      </Section>
    </>
  );
}

const NAMES: Record<string, string> = { building_value: "Building", contents_value: "Contents", business_income_value: "Business income" };
const place = (p: string | null) => (p ? (p.includes("!") ? `cell ${p.split("!")[1]}` : `page ${p.slice(1)}`) : "");
const HOW = (b?: string, actor?: string | null) => (b === "person" ? `Entered by ${actor}` : b === "broker_confirmed" ? "Broker's answer" : b === "inferred" ? "Inferred" : "Read from document");

function Proof({ d }: { d: AuditData["decisions"][0] }) {
  const ok = d.rebuilt_matches && d.seal_intact;
  return <span className={ok ? "good" : "bad"}><Icon name={ok ? "ok" : "stop"} />{ok ? "Rebuilt from the log and identical to the sealed copy" : !d.seal_intact ? "The sealed copy has been changed" : d.same_guide ? "The rebuild differs from the sealed copy" : "The guide has changed since. The sealed copy stands"}</span>;
}

function Timeline({ events, cut }: { events: Event[]; cut?: number }) {
  const [who, setWho] = useState<"all" | "person" | "agent" | "system">("all");
  const shown = events.filter((e) => who === "all" || e.actor_kind === who);
  return (
    <Section title="Everything that happened" note={
      <span className="tabs tabs--small" role="group" aria-label="Show">{([["all", "Everything"], ["person", "People"], ["agent", "Agents"], ["system", "System"]] as const).map(([k, l]) => <button key={k} aria-pressed={who === k} onClick={() => setWho(k)}>{l}</button>)}</span>}>
      <ol className="timeline">
        {shown.map((e, i) => (
          <li key={e.seq} className={`timeline__${e.actor_kind}`}>
            {cut != null && e.seq > cut && (i === 0 || shown[i - 1].seq <= cut) && <p className="timeline__cut">The decision was made here. Nothing below was known at the time.</p>}
            <details>
              <summary><time dateTime={e.at}>{stamp(e.at)}</time><span><strong>{e.actor_name}</strong> {e.summary}</span></summary>
              {e.payload.reason && <p>{String(e.payload.reason)}</p>}{e.payload.rationale && <p>{String(e.payload.rationale)}</p>}
              <pre>{JSON.stringify(e.payload, null, 1)}</pre>
              <p className="muted">Entry {e.seq}. System clock {e.recorded_at}. Hash {e.hash.slice(0, 24)}</p>
            </details>
          </li>
        ))}
      </ol>
    </Section>
  );
}

export function AuditIndex() {
  const { data, error, reload } = useData<{ files: QueueRow[] }>("/api/files");
  const cmd = useCommand();
  return (
    <main className="wrap">
      <div className="titlebar"><div><h1>Audit</h1><p>Pick any file to see what was known, what was suggested, who decided and why.</p></div>
        <button className="btn btn--main" disabled={cmd.busy} onClick={() => cmd.run(async () => { const r = await call<{ file: string | null }>("/api/audit/random"); if (r.file) go(`/files/${r.file}/audit`); })}>Pick a file at random</button></div>
      <CommandError error={cmd.error} />
      {error && !data ? <Problem error={error} retry={reload} /> : !data ? <Loading what="files" /> : (
        <div className="sheet"><Scroll label="All files"><table className="list"><thead><tr><th scope="col">File</th><th scope="col">Insured</th><th scope="col">Broker</th><th scope="col">Received</th><th scope="col">State</th></tr></thead>
          <tbody>{[...data.files].sort((a, b) => Number(b.lane === "done") - Number(a.lane === "done")).map((f) => <tr key={f.id}><td><Link to={`/files/${f.id}/audit`}>{f.id}</Link></td><td>{f.insured ?? "Not known"}</td><td>{f.broker}</td><td>{day(f.received_at)}</td><td>{f.status_label[0].toUpperCase() + f.status_label.slice(1)}</td></tr>)}</tbody></table></Scroll></div>
      )}
    </main>
  );
}
