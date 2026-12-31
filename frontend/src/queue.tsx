import { useMemo, useState } from "react";
import { count, day, money, useData, type QueueRow } from "./api";
import { Empty, go, Icon, Link, Loading, Problem, Scroll, useSession } from "./ui";
import { TIV_WORDS } from "./values";

type Tab = "all" | "prepare" | "broker" | "decide" | "done";
const TABS: [Tab, string][] = [["all", "All open"], ["prepare", "To prepare"], ["broker", "Waiting on broker"], ["decide", "To decide"], ["done", "Done"]];
const inTab = (f: QueueRow, t: Tab) => (t === "all" ? f.lane !== "done" : t === "prepare" ? f.lane === "prepare" || f.lane === "reading" : f.lane === t);

export function Queue() {
  const { user } = useSession();
  const { data, error, reload } = useData<{ files: QueueRow[] }>("/api/files", 4000);
  const [tab, setTab] = useState<Tab>(user.can_decide ? "decide" : user.role === "assistant" ? "prepare" : "all");
  const [q, setQ] = useState(""), [broker, setBroker] = useState(""), [flag, setFlag] = useState(""), [mine, setMine] = useState(false), [sort, setSort] = useState<"received" | "start">("received");

  const files = data?.files ?? [];
  const brokers = useMemo(() => [...new Set(files.map((f) => f.broker))].sort(), [files]);
  const inThisTab = files.filter((f) => inTab(f, tab));
  const shown = inThisTab.filter((f) => (!broker || f.broker === broker) && (!mine || f.owner?.id === user.id) && FLAGS[flag](f) &&
    (!q || `${f.insured} ${f.subject} ${f.broker} ${f.id} ${f.contact}`.toLowerCase().includes(q.toLowerCase())));
  shown.sort((a, b) => (sort === "start" ? (a.policy_start?.value ?? "0").localeCompare(b.policy_start?.value ?? "0") : a.received_at.localeCompare(b.received_at)));
  const hidden = inThisTab.filter((f) => !shown.includes(f)), risky = hidden.filter((f) => f.items.length > 0 || f.outcome === "Not accepted" || f.outcome === "Refer");
  const clear = () => { setQ(""); setBroker(""); setFlag(""); setMine(false); };
  const grouped = tab === "decide";
  const fits = shown.filter((f) => f.outcome !== "Not accepted"), outside = shown.filter((f) => f.outcome === "Not accepted");

  return (
    <main className="wrap">
      <div className="titlebar"><div><h1>Queue</h1><p>{data ? `${count(files.filter((f) => f.lane !== "done").length, "open file")}, ${sort === "received" ? "oldest first" : "earliest policy start first"}` : "Submissions from the shared inbox"}</p></div></div>
      <div className="tabs" role="group" aria-label="Stage">
        {TABS.map(([k, label]) => <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}>{label} <span className="count">{files.filter((f) => inTab(f, k)).length}</span></button>)}
      </div>
      <div className="filters">
        <label className="field"><span className="sr">Search</span><input type="search" placeholder="Search insured, broker or file" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <label className="field"><span className="sr">Broker</span><select value={broker} onChange={(e) => setBroker(e.target.value)}><option value="">All brokers</option>{brokers.map((b) => <option key={b}>{b}</option>)}</select></label>
        <label className="field"><span className="sr">Show</span><select value={flag} onChange={(e) => setFlag(e.target.value)}><option value="">Any condition</option><option value="value">Insured value not settled</option><option value="outside">Outside the guide</option><option value="refer">Guide exception</option><option value="senior">Above $10M</option><option value="clean">Nothing open</option></select></label>
        <label className="field"><span className="sr">Order</span><select value={sort} onChange={(e) => setSort(e.target.value as "received" | "start")}><option value="received">Oldest first</option><option value="start">Earliest policy start</option></select></label>
        <label className="check"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Mine only</label>
      </div>
      {hidden.length > 0 && <p className="hidden-note">{count(hidden.length, "file")} hidden by these filters{risky.length ? `, ${risky.length} with something open or outside the guide` : ""}. <button className="link" onClick={clear}>Show everything</button></p>}
      {error && <Problem error={error} retry={reload} />}
      {!data ? !error && <Loading what="the queue" /> : shown.length === 0 ? (
        <div className="sheet"><Empty title={inThisTab.length ? "No file matches these filters" : EMPTY[tab]}>{inThisTab.length ? <button className="btn" onClick={clear}>Show everything</button> : tab === "decide" ? "Files appear here when an assistant hands them over." : null}</Empty></div>
      ) : grouped && outside.length > 0 ? (
        <><Table rows={fits} caption="Business that fits the guide" /><Table rows={outside} caption="Outside the guide, for a quick decision" /></>
      ) : <Table rows={shown} />}
    </main>
  );
}

const FLAGS: Record<string, (f: QueueRow) => boolean> = {
  "": () => true, value: (f) => !f.tiv.settled, outside: (f) => f.outcome === "Not accepted", refer: (f) => f.outcome === "Refer", senior: (f) => (f.tiv.highest ?? 0) > 10_000_000, clean: (f) => f.items.length === 0,
};
const EMPTY: Record<Tab, string> = { all: "The queue is empty", prepare: "Nothing to prepare", broker: "No file is waiting on a broker", decide: "Nothing to decide", done: "Nothing decided yet" };

function Table({ rows, caption }: { rows: QueueRow[]; caption?: string }) {
  if (caption && !rows.length) return null;
  return (
    <Scroll label={caption ?? "Files"} className="sheet sheet--flush">
      <table className="queue">
        {caption && <caption>{caption}</caption>}
        <thead><tr><th scope="col">Received</th><th scope="col">Insured and broker</th><th scope="col">Policy start</th><th scope="col">Insured value</th><th scope="col">Open items</th><th scope="col">Appetite guide</th><th scope="col">With</th></tr></thead>
        <tbody>{rows.map((f) => <Row key={f.id} f={f} />)}</tbody>
      </table>
    </Scroll>
  );
}

function Row({ f }: { f: QueueRow }) {
  const reading = f.lane === "reading", unsure = f.items.filter((i) => i.key.startsWith("unsure.")).length;
  const kinds = [...f.items].sort((a, b) => RANK.indexOf(a.kind) - RANK.indexOf(b.kind));
  return (
    <tr onClick={(e) => { if (!(e.target as HTMLElement).closest("a, button") && !getSelection()?.toString()) go(`/files/${f.id}`); }}>
      <td><span className="nowrap">{day(f.received_at)}</span><small className={!f.first_response_at && f.waiting_days >= 1 && f.lane !== "done" ? "bad" : ""}>{f.first_response_at ? `answered ${day(f.first_response_at)}` : f.waiting_days === 0 ? "today, no reply yet" : `${count(f.waiting_days, "working day")}, no reply yet`}</small></td>
      <th scope="row"><Link to={`/files/${f.id}`}>{f.insured ?? f.subject}</Link><small>{f.broker}</small></th>
      <td>{f.policy_start ? <><span className="nowrap">{f.policy_start.display}</span><small className={f.policy_start.days_away <= 21 ? "warn" : ""}>{f.policy_start.days_away >= 0 ? `in ${count(f.policy_start.days_away, "day")}` : "already passed"}</small></> : <span className="muted">{reading ? "" : "Not known"}</span>}</td>
      <td className="num">{f.tiv.sum != null ? <>{money(f.tiv.sum)}<small className={f.tiv.settled ? "" : "bad"}>{TIV_WORDS[f.tiv.state]}</small></> : <span className="muted">{reading ? "" : "Not known"}</span>}</td>
      <td className="queue__items">{reading ? <span className="muted">Being read</span> : kinds.length === 0 ? <span className="good"><Icon name="ok" />Nothing open</span> : <>{kinds.slice(0, 2).map((i) => <div key={i.key} className={i.kind === "conflict" ? "bad" : ""}>{i.title}</div>)}{kinds.length > 2 && <small>and {kinds.length - 2} more</small>}</>}</td>
      <td>{f.outcome === "Not accepted" ? <span className="bad">Outside</span> : f.outcome === "Refer" ? <span className="warn">Refer</span> : f.outcome === "Accepted" ? (unsure ? "Not settled" : f.items.length ? "Fits so far" : "Fits") : <span className="muted">{reading ? "" : "Not checked"}</span>}{f.flags.length > 0 ? <small>{f.flags.map((x) => x.clause_id).join(", ")}</small> : unsure > 0 && <small>{count(unsure, "point")} to check</small>}</td>
      <td>{f.owner?.name ?? <span className="muted">Nobody yet</span>}<small>{f.status_label}</small></td>
    </tr>
  );
}
const RANK = ["conflict", "suspicious", "unreadable", "missing", "stale", "unsure"];
