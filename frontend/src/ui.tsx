import { Component, createContext, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { ApiError, Evidence, Session } from "./api";

/* ---------- routing: plain paths, no library ---------- */

export function go(path: string) {
  history.pushState(null, "", path);
  dispatchEvent(new PopStateEvent("popstate"));
}

export function usePath() {
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    const f = () => setPath(location.pathname);
    addEventListener("popstate", f);
    return () => removeEventListener("popstate", f);
  }, []);
  return path;
}

export function Link({ to, children, className, current }: { to: string; children: ReactNode; className?: string; current?: boolean }) {
  return (
    <a href={to} className={className} aria-current={current ? "page" : undefined}
      onClick={(e) => { if (!e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) { e.preventDefault(); go(to); window.scrollTo(0, 0); } }}>
      {children}
    </a>
  );
}

/* ---------- session and source viewer, shared by every screen ---------- */

export const SessionContext = createContext<Session | null>(null);
export const useSession = () => useContext(SessionContext)!;

export type Target = { kind: "document"; document_id: string; place: string | null; evidence: Evidence | null } | { kind: "guide"; clause_id: string };
export const SourceContext = createContext<(t: Target) => void>(() => {});
export const useOpenSource = () => useContext(SourceContext);

/* ---------- marks: how a figure got onto the file ---------- */

const HOW: Record<string, string> = { stated: "Read from", person: "Entered by a person from", broker_confirmed: "Broker's answer in", inferred: "Inferred from" };

export function where(e: Evidence): string {
  if (!e.place) return "";
  if (/^p\d+$/.test(e.place)) return e.document === "Covering email" || e.document === "Broker's reply" ? "" : `page ${e.place.slice(1)}`;
  const table = /^p(\d+)t(\d+)!(\w+)$/.exec(e.place);              // a table found on a PDF page
  return table ? `page ${table[1]}, table ${table[2]}, cell ${table[3]}` : e.place.replace("!", ", cell ");
}

/** A value with the mark that says where it came from. Click it to see the source. */
export function Mark({ e, children, big }: { e: Evidence | null | undefined; children?: ReactNode; big?: boolean }) {
  const open = useOpenSource();
  if (!e) return <span className="blank">Not in the file</span>;
  const empty = e.value === null;
  const label = `${HOW[e.basis ?? "stated"]} ${e.document}${where(e) ? `, ${where(e)}` : ""}`;
  return (
    <button type="button" className={`mark mark--${empty ? "empty" : e.basis}${big ? " mark--big" : ""}`} title={label}
      onClick={() => e.document_id && open({ kind: "document", document_id: e.document_id, place: e.place, evidence: e })}>
      <span className="mark__text">{children ?? (empty ? (e.display === "blank" ? "Blank" : e.display) : e.display)}</span>
      <span className="sr">. {label}. Show source</span>
    </button>
  );
}

/** A quotation from a document, marked the same way. */
export function Quote({ e }: { e: Evidence }) {
  const open = useOpenSource();
  const text = e.quote ?? e.display ?? "";
  return (
    <button type="button" className="quote" onClick={() => e.document_id && open({ kind: "document", document_id: e.document_id, place: e.place, evidence: e })}>
      {text && <span className="quote__text">{text}</span>}
      <span className="quote__from">{e.document}{where(e) ? `, ${where(e)}` : ""}<span className="sr">. Show source</span></span>
    </button>
  );
}

export function ClauseLink({ id, children }: { id: string; children?: ReactNode }) {
  const open = useOpenSource();
  return <button type="button" className="link" onClick={() => open({ kind: "guide", clause_id: id })}>{children ?? `Clause ${id}`}<span className="sr">. Show in the appetite guide</span></button>;
}

/* ---------- small parts ---------- */

export function Icon({ name }: { name: "ok" | "ask" | "conflict" | "stale" | "unreadable" | "person" | "stop" }) {
  const p: Record<string, ReactNode> = {
    ok: <path d="M3 8.5l3.2 3.2L13 4.8" />, ask: <><circle cx="8" cy="8" r="6" /><path d="M6.2 6.3a1.9 1.9 0 113 1.6c-.8.5-1.2.8-1.2 1.6M8 11.6v.1" /></>,
    conflict: <><path d="M2.5 5.5h8M8 3l2.5 2.5L8 8M13.5 10.5h-8M8 8l-2.5 2.5L8 13" /></>, stale: <><circle cx="8" cy="8" r="6" /><path d="M8 4.6V8l2.3 1.6" /></>,
    unreadable: <><path d="M4 2h5.5L12.5 5v9h-8.5zM6 7.5l4 4M10 7.5l-4 4" /></>, person: <><circle cx="8" cy="5.4" r="2.6" /><path d="M3 13.6c.5-2.6 2.4-4 5-4s4.500 1.400 5 4" /></>,
    stop: <><circle cx="8" cy="8" r="6" /><path d="M3.900 12.100l8.200-8.200" /></>,
  };
  return <svg className={`icon icon--${name}`} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">{p[name]}</svg>;
}

export function Loading({ what }: { what: string }) {
  return <div className="state" role="status"><span className="dots" aria-hidden="true"><i /><i /><i /></span> Loading {what}</div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="state state--empty"><strong>{title}</strong>{children && <div>{children}</div>}</div>;
}

export function Problem({ error, retry }: { error: ApiError; retry?: () => void }) {
  return (
    <div className="state state--error" role="alert">
      <span>{error.message}</span>
      {retry && <button type="button" className="btn" onClick={retry}>Try again</button>}
    </div>
  );
}

/** If a screen fails to draw, say so and keep the rest of the page. Everything saved is on the server. */
export class Guard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <main className="wrap"><div className="sheet"><div className="state state--error" role="alert"><span>This screen could not be shown. Nothing you saved is lost.</span><button type="button" className="btn" onClick={() => location.reload()}>Reload</button></div></div></main>
      : this.props.children;
  }
}

/** A wide table. When it does not fit, it scrolls on its own and can be reached with the keyboard. */
export function Scroll({ label, className = "", children }: { label: string; className?: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const el = ref.current!;
    const watch = new ResizeObserver(() => setWide(el.scrollWidth > el.clientWidth + 1));
    watch.observe(el);
    if (el.firstElementChild) watch.observe(el.firstElementChild);
    return () => watch.disconnect();
  }, []);
  return <div ref={ref} className={`scroll ${className}`} {...(wide ? { tabIndex: 0, role: "region", "aria-label": label } : {})}>{children}</div>;
}

export function Section({ title, note, children, id }: { title: string; note?: ReactNode; children: ReactNode; id?: string }) {
  const h = useId();
  return (
    <section className="sheet" aria-labelledby={h} id={id}>
      <header className="sheet__head"><h2 id={h}>{title}</h2>{note && <div className="sheet__note">{note}</div>}</header>
      {children}
    </section>
  );
}

/** Runs a command, shows its error next to the button, and blocks double clicks. */
export function useCommand() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const run = async (f: () => Promise<unknown>) => {
    setBusy(true); setError(null);
    try { await f(); return true; } catch (e) { if (live.current) setError((e as Error).message); return false; } finally { if (live.current) setBusy(false); }
  };
  return { busy, error, run, clear: () => setError(null) };
}

export function CommandError({ error }: { error: string | null }) {
  return error ? <p className="cmd-error" role="alert">{error}</p> : null;
}

/** A form that opens in place, under the thing it changes. */
export function Drawer({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) ref.current?.querySelector<HTMLElement>("input, select, textarea, button")?.focus(); }, [open]);
  if (!open) return null;
  return (
    <div className="drawer" ref={ref} role="group" aria-label={title} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      {children}
    </div>
  );
}
