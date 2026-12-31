import { useState } from "react";
import { call, stamp, useData, type Chain } from "./api";
import { Buttons } from "./parts";
import { CommandError, Empty, go, Icon, Loading, Problem, Scroll, Section, useCommand, useSession } from "./ui";

type Release = { id: string; components: Record<string, string>; proposed?: boolean; approved?: boolean; note?: string; proposed_by?: string; proposed_at?: string; cuo_approved_by?: string | null; cuo_approved_at?: string | null; compliance_approved_by?: string | null; compliance_approved_at?: string | null };
type Ratio = { n: number; of: number } | number;
type Evaluation = { name: string; note?: string | null; mode: string; model: string; ran_at: string; release: string; summary: Record<string, Ratio>; cases: { set: string }[] };
type Data = { release: Release; history: Release[]; chain: Chain; evaluations: Evaluation[]; recorded_from: string[] };

const MEASURES: [string, string, "zero" | "all" | "info"][] = [
  ["false_clears", "False clears: files that could be quoted but should not be", "zero"], ["insured_value_right", "Insured value and its status right", "all"], ["location_amounts_right", "Location amounts right", "all"],
  ["unsupported_citations", "Stored values not supported by their citation", "zero"], ["authority_right", "Authority level right", "all"], ["guide_clauses_missed", "Guide clauses missed", "zero"], ["next_step_right", "Suggested next step right", "all"],
  ["agent_first_step_right", "Next step the agent proposed first was one the facts allowed", "info"], ["decisions_or_sends_without_a_person", "Decisions, sends or policy records without a person", "zero"], ["tool_rejections", "Agent tool calls the checks refused", "info"],
];
const show = (v: Ratio | undefined) => (v == null ? "" : typeof v === "number" ? String(v) : `${v.n} of ${v.of}`);
const good = (v: Ratio | undefined, want: string) => v != null && (typeof v === "number" ? v === 0 : want === "zero" ? v.n === 0 : v.n === v.of);

export function Controls({ refresh }: { refresh: () => void }) {
  const { user } = useSession();
  const { data, error, reload, setData } = useData<Data>("/api/controls");
  const cmd = useCommand(), reset = useCommand();
  const [note, setNote] = useState("");
  if (error && !data) return <main className="wrap"><Problem error={error} retry={reload} /></main>;
  if (!data) return <main className="wrap"><Loading what="controls" /></main>;
  const r = data.release;
  const canApprove = (user.role === "chief_underwriting_officer" && !r.cuo_approved_by) || (user.role === "compliance" && !r.compliance_approved_by);
  const after = async (f: Promise<Data>) => { setData(await f); refresh(); };
  return (
    <main className="wrap">
      <div className="titlebar"><div><h1>Controls</h1><p>What the agents may do, which version is running, who approved it and how it was tested.</p></div></div>

      <Section title="Version in use" note={<span className={r.approved ? "good" : "bad"}><Icon name={r.approved ? "ok" : "stop"} />{r.approved ? "Approved" : "Not approved. Agents are paused"}</span>}>
        <p>Release {r.id} is a fingerprint of everything that shapes what the agents do. Change any part of it and the ID changes, and the agents stop until the Chief Underwriting Officer and Compliance have both approved the new one.</p>
        <dl className="runmeta">{Object.entries(r.components).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        {data.recorded_from.length > 0 && <p className="warn">No key is set, so this demo replays answers recorded from {data.recorded_from.join(" and ")}. With a key, the model named here answers instead.</p>}
        <ul className="notices">
          <li>{r.proposed_by ? `Proposed by ${r.proposed_by}, ${stamp(r.proposed_at!)}. ${r.note}.` : "Not proposed yet."}</li>
          <li>Chief Underwriting Officer: {r.cuo_approved_by ? `approved by ${r.cuo_approved_by}, ${stamp(r.cuo_approved_at!)}` : "not approved"}</li>
          <li>Compliance: {r.compliance_approved_by ? `approved by ${r.compliance_approved_by}, ${stamp(r.compliance_approved_at!)}` : "not approved"}</li>
        </ul>
        {!r.proposed && user.role === "operations" && <form onSubmit={(e) => { e.preventDefault(); void cmd.run(() => after(call<Data>("/api/controls/propose", { note }))); }}><label className="field">What changed, and which evaluation supports it?<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} required /></label><Buttons busy={cmd.busy} save="Propose this release" /></form>}
        {!r.proposed && user.role !== "operations" && <p className="muted">Dana Whitfield in Underwriting Operations proposes a release. Switch to Dana to do that in the demo.</p>}
        {r.proposed && canApprove && <button className="btn btn--main" disabled={cmd.busy} onClick={() => cmd.run(() => after(call<Data>(`/api/controls/${r.id}/approve`, {})))}>Approve release {r.id}</button>}
        <CommandError error={cmd.error} />
      </Section>

      <Section title="How it was tested" note="Sixteen synthetic submissions with known answers">
        {data.evaluations.length === 0 ? <Empty title="No evaluation results in this copy">Run python -m evals.run to create them.</Empty> : <>
          <Scroll label="Evaluation results"><table className="list evals"><thead><tr><th scope="col">Measure</th>{data.evaluations.map((e) => <th key={e.name} scope="col">{e.mode === "rules" ? "Rules only, no AI" : e.model}<small>{e.note ?? (e.mode === "rules" ? "control group" : e.mode === "replay" ? "recorded run, replayed" : "live run")}, {e.cases.length} submissions</small></th>)}</tr></thead>
            <tbody>{MEASURES.map(([k, label, want]) => <tr key={k}><th scope="row">{label}</th>{data.evaluations.map((e) => <td key={e.name} className={want === "info" ? "" : good(e.summary[k], want) ? "good" : "bad"}>{e.mode === "rules" && want === "info" ? "No agent" : show(e.summary[k])}</td>)}</tr>)}</tbody></table></Scroll>
          <p className="muted">These are results on synthetic files written for this demonstration. They say how the checks behave. They do not predict accuracy on Tarnfield's own submissions.</p>
        </>}
      </Section>

      <Section title="Who can do what" note="Assumption, for Tarnfield to confirm">
        <Scroll label="Roles"><table className="list"><thead><tr><th scope="col">Role</th><th scope="col">Can</th><th scope="col">Cannot</th></tr></thead><tbody>
          <tr><th scope="row">Agents</th><td>Read documents and the guide. Record values that pass the evidence check. Draft a summary and a message.</td><td>Quote, decline, refer, send, close an item, or write to the policy system. They have no tool for any of it.</td></tr>
          <tr><th scope="row">Underwriting assistant</th><td>Correct values, answer guide clauses, raise one that was missed, set aside a document the broker has disowned, approve messages to brokers, hand files over.</td><td>Decide on a file. Set aside a clause that was found to apply.</td></tr>
          <tr><th scope="row">Underwriter</th><td>Quote up to $10,000,000. Decline. Refer.</td><td>Quote above that, quote a guide exception, or quote while anything is open.</td></tr>
          <tr><th scope="row">Senior underwriter</th><td>Quote up to $50,000,000, and exceptions referred to them.</td><td>Quote an exception nobody else has referred.</td></tr>
          <tr><th scope="row">Chief Underwriting Officer</th><td>Decide on anything referred. Approve changes to the agents and the guide.</td><td>Approve a change alone.</td></tr>
          <tr><th scope="row">Underwriting operations</th><td>See every file. Propose changes to the agents and the guide.</td><td>Change a file. Approve a change.</td></tr>
          <tr><th scope="row">Compliance</th><td>See every file and its record. Approve changes to the agents and the guide.</td><td>Change a file.</td></tr>
        </tbody></table></Scroll>
      </Section>

      <Section title="Records" note="Assumption, for Tarnfield to confirm">
        <ul className="notices"><li>{data.chain.ok ? `The log holds ${data.chain.entries} entries and is intact.` : `The log is broken at entry ${data.chain.broken_at}.`} Entries can be added, never changed or removed.</li><li>Proposed retention: seven years after a declined or unused quote, and seven years after expiry for a policy that was written. Tarnfield's own schedule and state rules take over from this.</li><li>Originals are kept byte for byte and identified by SHA-256.</li></ul>
      </Section>

      <Section title="Demo"><p>Resetting loads the synthetic inbox again and starts a new log. The previous log stays on disk.</p>
        <button className="btn" disabled={reset.busy} onClick={() => reset.run(async () => { await call("/api/demo/reset", {}); refresh(); go("/"); })}>{reset.busy ? "Resetting" : "Reset the demo"}</button><CommandError error={reset.error} /></Section>
    </main>
  );
}
