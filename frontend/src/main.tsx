import "@fontsource-variable/atkinson-hyperlegible-next/wght.css";
import "./styles.css";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { call, setToday, time, useData, type Session } from "./api";
import { AuditIndex } from "./audit";
import { Controls } from "./controls";
import { FilePage } from "./file";
import { Queue } from "./queue";
import { Inbox, PolicySystem } from "./standins";
import { go, Guard, Link, Loading, Problem, SessionContext, usePath } from "./ui";

const NAV: [string, string][] = [["/", "Queue"], ["/inbox", "Inbox"], ["/policy-system", "Policy system"], ["/audit", "Audit"], ["/controls", "Controls"]];

function App() {
  const { data: session, error, reload, setData } = useData<Session>("/api/session", 15000);
  const path = usePath();
  if (!session) return error ? <main className="wrap"><Problem error={error} retry={reload} /></main> : <main className="wrap"><Loading what="First Read" /></main>;
  setToday(session.now);
  const file = /^\/files\/([\w-]+)(?:\/(prepare|review|agents|audit))?$/.exec(path);
  const signIn = async (id: string) => {
    await call("/api/session", { user_id: id });
    if (file?.[2] === "prepare" || file?.[2] === "review") go(`/files/${file[1]}`);        // open the side of the file that is this person's job
    setData({ ...session, user: session.users.find((u) => u.id === id)! });
  };
  const page = file ? <FilePage key={file[1]} id={file[1]} view={(file[2] as "prepare") ?? null} />
    : path === "/" ? <Queue key={session.user.id} /> : path === "/inbox" ? <Inbox /> : path === "/policy-system" ? <PolicySystem /> : path === "/audit" ? <AuditIndex /> : path === "/controls" ? <Controls refresh={reload} />
    : <main className="wrap"><h1>There is nothing at this address</h1><p><Link to="/" className="link">Go to the queue</Link></p></main>;
  return (
    <SessionContext.Provider value={session}>
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <Link to="/" className="top__name">First Read</Link>
        <nav aria-label="Main">{NAV.map(([to, label]) => <Link key={to} to={to} current={path === to || (to === "/" && !!file)}>{label}{to === "/inbox" && session.waiting_mail > 0 && <span className="count" aria-label={`${session.waiting_mail} not delivered`}>{session.waiting_mail}</span>}</Link>)}</nav>
        <div className="top__right">
          <Agents s={session} />
          <label className="who"><span className="sr">Demo user</span><select value={session.user.id} onChange={(e) => void signIn(e.target.value)}>{session.users.map((u) => <option key={u.id} value={u.id}>{u.name}, {u.role_name.toLowerCase()}</option>)}</select></label>
        </div>
      </header>
      <aside className="notice" aria-label="About this demonstration">Demonstration for a fictional insurer, with synthetic data. The inbox and policy system are stand-ins, and no message is ever sent.{session.demo_clock && <> Demo clock: <Clock now={session.now} />.</>}</aside>
      <div id="main" tabIndex={-1}><Guard key={path}>{page}</Guard></div>
    </SessionContext.Provider>
  );
}

function Agents({ s }: { s: Session }) {
  if (!s.agents.approved) return <Link to="/controls" className="agents-state agents-state--bad">Agents paused, not approved</Link>;
  return <Link to="/controls" className={`agents-state agents-state--${s.agents.mode}`}>{s.agents.mode === "live" ? `Live agents, ${s.agents.model}` : s.agents.mode === "replay" ? "Recorded agent runs" : "No AI, rules only"}</Link>;
}

function Clock({ now }: { now: string }) {
  const [t, setT] = useState(now);
  useEffect(() => { const start = Date.now(), base = Date.parse(now); setT(now); const i = setInterval(() => setT(new Date(base + Date.now() - start).toISOString()), 10000); return () => clearInterval(i); }, [now]);
  const d = new Date(t);
  return <time dateTime={t}>{d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric", timeZone: "America/Chicago" })}, {time(t)}</time>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
