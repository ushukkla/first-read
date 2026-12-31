import { useCallback, useEffect, useRef, useState } from "react";

export type Person = { id: string; name: string; role: string; role_name: string; can_decide: boolean; can_prepare: boolean };

export type Session = {
  user: Person; users: Person[]; now: string; today: string; demo_clock: boolean; guide_version: string; waiting_mail: number;
  agents: { mode: Mode; label: string; model: string | null; live_available: boolean; release: string; approved: boolean };
};
export type Mode = "live" | "replay" | "rules";

export type Box = [number, number, number, number] | { span: [number, number] };
export type Evidence = {
  fact_id?: number; field?: string; item_no?: string | null; value?: unknown; display?: string; basis?: Basis; document_id: string | null; document: string | null; place: string | null;
  quote?: string | null; boxes?: Box[] | null; actor?: string | null; reason?: string | null; span?: [number, number] | null;
};
export type Basis = "stated" | "inferred" | "person" | "broker_confirmed";
export type Single = Evidence & { label: string; display: string; also: Evidence[] };
export type OpenItem = { key: string; kind: string; title: string; detail: string; ask: string | null; clearable: boolean; evidence: Evidence[] };
export type Clause = {
  clause_id: string; title: string; outcome: "Accepted" | "Refer" | "Not accepted" | "Procedure"; text: string; page: number;
  result: "applies" | "does_not_apply" | "not_mentioned" | "cannot_tell"; reason: string; evidence: Evidence[]; source: "agent" | "person" | "rule"; actor: string | null;
};
export type GuideClause = Pick<Clause, "title" | "outcome" | "text" | "page"> & { id: string; section_title: string };
export type Location = { no: string; name: string } & Record<string, Evidence | string>;
export type TivRow = { no: string; name: string; values: Record<string, Evidence | null>; rivals?: Record<string, Evidence>; sum: number; complete: boolean; stated_total: Evidence | null; differs: boolean };
export type Stated = Evidence & { value: number; display: string; difference: number; rounded: boolean; agrees: boolean; settled_by_broker: boolean };
export type Tiv = { rows: TivRow[]; sum: number | null; state: string; settled: boolean; stated: Stated[]; confirmed: Evidence | null; highest: number | null };
export type Suggestion = { step: string; label: string; why: string };
export type Review = {
  as_of: string; locations: Location[]; claims: ({ no: string } & Record<string, Evidence | string>)[]; claims_reports?: Partial<Record<"issued" | "from" | "to", Evidence>>[]; tiv: Tiv; essentials: { label: string; status: string; count?: string | null }[];
  items: OpenItem[]; notices: { key: string; text: string; document_id: string | null }[]; guide: Clause[]; outcome: string | null;
  authority: { level: string | null; amount: number | null; provisional: boolean }; suggestion: Suggestion;
};

export type QueueRow = {
  id: string; insured: string | null; subject: string; broker: string; contact: string; received_at: string; waiting_days: number; first_response_at: string | null;
  policy_start: { value: string; display: string; days_away: number } | null; status: string; status_label: string; lane: "reading" | "prepare" | "broker" | "decide" | "done"; owner: Person | null;
  tiv: { sum: number | null; state: string; highest: number | null; settled: boolean }; items: { key: string; kind: string; title: string }[]; outcome: string | null;
  flags: { clause_id: string; title: string; outcome: string }[]; authority: Review["authority"]; suggestion: Suggestion; version: number; updated_at: string;
};

export type Doc = {
  id: string; label: string; filename: string; version: number; sha256: string; size_bytes: number; readable: number; problem: string | null; problem_detail: string | null; replaced: boolean; set_aside?: boolean;
  replaces_id: string | null; type: string | null; is_email: boolean; created_at: string;
};
export type Run = {
  id: string; kind: string; mode: Mode; mode_label: string; model: string; release_id: string; guide_version: string; status: "running" | "completed" | "failed" | "interrupted"; error: string | null;
  started_by: string; started_at: string; finished_at: string | null; input_tokens: number; output_tokens: number;
};
export type Step = { id: number; agent: string; subject: string | null; kind: "model" | "tool" | "check"; name: string; input: unknown; output_text: string; ok: number; ms: number; input_tokens: number | null; output_tokens: number | null; at: string };
export type Decision = {
  id: number; decision: "quote" | "decline" | "refer"; by: string; role: string; rationale: string; suggestion: string; followed_suggestion: boolean | null; refer_to: string | null; at: string;
  snapshot_hash: string; event_seq: number;
};
/** What a point in the summary rests on. The sum of locations has no single place to open. */
export type BasedOn = { label: string; evidence: Evidence | null; clause_id: string | null };
export type Packet = {
  headline: string; points: { text: string; sources: BasedOn[] }[]; next_step: string; why: string; author: "agent" | "rules"; checks_step: string; agreed_with_checks: boolean; run_id: string; seq: number; created_at: string;
};
export type Mail = {
  id: number; direction: "in" | "out"; status: "received" | "draft" | "sent_simulated"; from_name: string | null; from_address: string | null; to_address: string; subject: string; body: string;
  agent_body: string | null; drafted_by: string | null; approved_by: string | null; at: string; covers: string[];
};
export type FileView = QueueRow & {
  contact_email: string; documents: Doc[]; singles: Record<string, Single>; review: Review; packet: Packet | null; since_packet: string[]; messages: Mail[]; runs: Run[]; decisions: Decision[];
  handover: { by: string; at: string; note?: string; to?: string; open_items?: string[] } | null;
  referral: { by: string; by_name: string; by_role: string; to: string; reason: string; at: string } | null;
  earlier_records: PolicyRecord[] | null; policy_record_id: string | null; policy_pending: boolean; claims_fresh_for: number | null; reply_ready: boolean;
  me: { take: boolean; work: boolean; send_question: boolean; read_again: boolean; hand_over: boolean; send_back: boolean; decide: boolean; quote_blockers: { key: string; why: string }[]; refer_to: { id: string; name: string; role: string }[]; limit: number | null; suggestion: Suggestion };
  fields: Record<string, { label: string; type: string; item: string | null }>; answerable_clauses: string[];
};
export type PolicyRecord = { id: string; kind: string; insured: string | null; created_by: string; created_at: string; payload: Record<string, unknown> };
export type Source = Doc & {
  kind: "pdf" | "xlsx" | "text" | "scan" | "unreadable"; pages: { no: number; width?: number; height?: number; text?: string | null }[];
  sheets: { name: string; hidden: boolean; columns: number; rows: { no: number; cells: Record<string, { t: string; f: string | null; n: boolean }> }[] }[];
};
export type Event = { seq: number; at: string; recorded_at: string; actor_kind: "person" | "agent" | "system"; actor_name: string; actor_role: string | null; type: string; summary: string; payload: Record<string, any>; hash: string };
export type Chain = { ok: boolean; entries: number; broken_at: number | null };

export class ApiError extends Error {
  constructor(message: string, readonly code: string, readonly status: number) { super(message); }
}

export async function call<T>(path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path, body === undefined ? undefined : body instanceof FormData ? { method: "POST", body } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new ApiError("First Read cannot reach its server. Check your connection and try again.", "offline", 0);
  }
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    throw new ApiError(typeof e.error === "string" ? e.error : `The server could not do that (${r.status}).`, e.code ?? "error", r.status);
  }
  return r.json();
}

/** Loads a path, reloads it on demand, and polls while `every` is set. Keeps the last good data if a refresh fails. */
export function useData<T>(path: string | null, every?: number | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const current = useRef(path);
  const load = useCallback(async () => {
    if (!path) return;
    try {
      const d = await call<T>(path);
      if (current.current === path) { setData(d); setError(null); }
    } catch (e) {
      if (current.current === path) setError(e as ApiError);
    }
  }, [path]);
  useEffect(() => { current.current = path; setData(null); setError(null); void load(); }, [path, load]);
  useEffect(() => {
    if (!every) return;
    const t = setInterval(() => { if (!document.hidden) void load(); }, every);
    return () => clearInterval(t);
  }, [every, load]);
  return { data, error, reload: load, setData };
}

const DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "America/Chicago" });
const DAY_YEAR = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "America/Chicago" });
const TIME = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" });
/** A date with no time is that day everywhere, so it must not shift with the time zone. */
const moment = (iso: string) => new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T12:00:00Z` : iso);
export const day = (iso: string) => DAY.format(moment(iso));
export const dayYear = (iso: string) => DAY_YEAR.format(moment(iso));
export const time = (iso: string) => TIME.format(new Date(iso));
let today = Date.now();
export const setToday = (iso: string) => { today = Date.parse(iso); };
/** Day and time. The year is added when the date is more than half a year from today. */
export const stamp = (iso: string) => `${Math.abs(Date.parse(iso) - today) > 183 * 86400e3 ? dayYear(iso) : day(iso)}, ${time(iso)}`;
export const money = (n: number | null | undefined) => (n == null ? "Not known" : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: Number.isInteger(n) ? 0 : 2 }));
export const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const LEVEL: Record<string, string> = { underwriter: "Underwriter", senior_underwriter: "Senior underwriter", chief_underwriting_officer: "Chief Underwriting Officer" };
export const DOC_TYPE: Record<string, string> = { application: "Application", schedule_of_values: "Schedule of values", claims_history: "Claims history", covering_note: "Email", other: "Other" };
