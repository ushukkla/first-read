import { useState } from "react";
import { count, stamp, useData, type FileView, type Run, type Step } from "./api";
import type { Act } from "./file";
import { CommandError, Empty, Icon, Loading, Problem, useCommand, useSession } from "./ui";

const TOOL: Record<string, string> = {
  map_table: "Mapped a table", record_facts: "Recorded facts", finish_document: "Finished the document", open_sections: "Opened the guide", search_guide: "Searched the guide", record_answers: "Answered guide clauses",
  submit_packet: "Submitted the packet", match_labels: "Matched labels, no AI", word_list: "Checked the word list, no AI", review: "Checked arithmetic, dates and authority", find_earlier_records: "Read the policy system", not_started: "Not started",
};

/** Every model call and tool call of a run, as it happens. */
export function RunLog({ file, act, reload }: { file: FileView; act: Act; reload: () => Promise<void> }) {
  const { agents } = useSession();
  const [chosen, setChosen] = useState<string | null>(null);
  const run = file.runs.find((r) => r.id === chosen) ?? file.runs[0];
  const cmd = useCommand();
  const again = (mode: string | null) => cmd.run(async () => { await act("read-again", { mode }); await reload(); });
  return (
    <div className="sheet">
      <header className="sheet__head"><h2>What the agents did</h2>
        {file.me.read_again && <div className="buttons">
          <button className="btn" disabled={cmd.busy} onClick={() => again(null)}>Read again</button>
          {agents.mode !== "rules" && <button className="btn" disabled={cmd.busy} onClick={() => again("rules")}>Read with rules only, no AI</button>}
        </div>}
      </header>
      <CommandError error={cmd.error} />
      {!run ? <Empty title="No run yet" /> : <>
        {file.runs.length > 1 && <label className="field field--narrow">Run<select value={run.id} onChange={(e) => setChosen(e.target.value)}>{file.runs.map((r) => <option key={r.id} value={r.id}>{stamp(r.started_at)}, {r.mode_label.toLowerCase()}, {r.kind === "reply" ? "after the broker's reply" : r.kind === "again" ? "read again" : "first read"}</option>)}</select></label>}
        <RunSteps key={run.id} file={file} run={run} />
      </>}
    </div>
  );
}

function RunSteps({ file, run }: { file: FileView; run: Run }) {
  const live = run.status === "running";
  const { data, error, reload } = useData<Run & { steps: Step[] }>(`/api/files/${file.id}/runs/${run.id}`, live ? 1200 : null);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading what="the run" />;
  const groups: { key: string; agent: string; subject: string | null; steps: Step[] }[] = [];
  for (const s of data.steps) {
    const key = `${s.agent}|${s.subject}`;
    const g = groups.find((x) => x.key === key);
    if (g) g.steps.push(s); else groups.push({ key, agent: s.agent, subject: s.subject, steps: [s] });
  }
  const secs = data.finished_at ? (Date.parse(data.finished_at) - Date.parse(data.started_at)) / 1000 : null;
  return (
    <>
      <dl className="runmeta">
        <div><dt>How</dt><dd>{data.mode_label}{data.mode === "replay" && <small>Answers were saved from an earlier live run. The tools and checks around them ran again just now.</small>}</dd></div>
        <div><dt>Model</dt><dd>{data.model === "none" ? "None" : data.model}</dd></div>
        <div><dt>Release</dt><dd>{data.release_id}, guide {data.guide_version}</dd></div>
        <div><dt>Status</dt><dd className={data.status === "failed" || data.status === "interrupted" ? "bad" : ""}>{live ? "Running now" : data.status[0].toUpperCase() + data.status.slice(1)}{data.error && <small>{data.error}</small>}</dd></div>
        <div><dt>Work</dt><dd>{count(data.steps.filter((s) => s.kind === "model").length, "model call")}, {count(data.steps.filter((s) => s.kind === "tool").length, "tool call")}{secs != null && data.mode === "live" && <small>{secs < 90 ? `${Math.round(secs)} seconds` : `${Math.round(secs / 60)} minutes`}, {(data.input_tokens + data.output_tokens).toLocaleString("en-US")} tokens</small>}</dd></div>
      </dl>
      <div aria-live="polite" className="sr">{live ? `${data.steps.length} steps so far` : ""}</div>
      <ol className="agents">
        {groups.map((g) => {
          const refused = g.steps.filter((s) => s.kind === "tool" && !s.ok).length;
          return (
            <li key={g.key}>
              <h3>{g.agent}{g.subject && <span className="muted"> {g.subject}</span>}</h3>
              {refused > 0 && <p className="warn">{count(refused, "attempt")} refused by the checks and sent back to the agent.</p>}
              <ul>{g.steps.filter((s) => s.kind !== "model" || !s.ok).map((s) => <StepRow key={s.id} s={s} label={(f) => file.fields[f]?.label ?? f} />)}</ul>
            </li>
          );
        })}
        {live && <li><span className="dots" aria-hidden="true"><i /><i /><i /></span> Working</li>}
      </ol>
      <p className="muted">This shows what each agent did and what the checks said. A model's private reasoning is not kept, and it is not offered as an explanation. The reasons that count are the quotes, clauses and sums on the file.</p>
    </>
  );
}

const RESULTS: Record<string, string> = { applies: "Applies", cannot_tell: "Cannot tell", does_not_apply: "Does not apply", not_mentioned: "Not mentioned" };

/** One line that says what came of a step: what was refused and why, then what was kept. */
function gist(s: Step, label: (field: string) => string): string {
  const lines = s.output_text.split("\n");
  const parts = lines.flatMap((l) => { const m = /^(?:\d+\. )?([\w.]+): (REJECTED(?: again)?\. |recorded as )(.*)$/.exec(l); return m ? [{ what: m[1], ok: m[2].startsWith("recorded"), said: m[3] }] : []; });
  if (!parts.length) return lines[0];
  const refused = parts.filter((p) => !p.ok).map((p) => `${label(p.what)}: ${p.said}`);
  if (s.name === "record_facts") {
    const kept = parts.filter((p) => p.ok).map((p) => label(p.what).toLowerCase());
    return [...refused, kept.length ? `${refused.length ? "Kept" : "Recorded"}: ${kept.join(", ")}.` : ""].join(" ").trim();
  }
  const answers = Object.entries(RESULTS).map(([k, name]) => [name, parts.filter((p) => p.ok && p.said === k).map((p) => p.what)] as const).filter(([, ids]) => ids.length);
  return [...refused, ...answers.map(([name, ids]) => `${name}: ${ids.join(", ")}.`)].join(" ");
}

function StepRow({ s, label }: { s: Step; label: (field: string) => string }) {
  const partly = !s.ok && /: recorded as /.test(s.output_text);
  return (
    <li className={s.ok ? "" : "step--no"}>
      <details>
        <summary><Icon name={s.ok ? "ok" : "stop"} /><span>{TOOL[s.name] ?? (s.kind === "model" ? "Model call failed" : s.name)}{s.ok || s.kind !== "tool" ? "" : partly ? ", partly refused" : ", refused"}</span><span className="muted">{gist(s, label).slice(0, 220)}</span></summary>
        {s.input != null && <><h4>Sent by the agent</h4><pre>{JSON.stringify(s.input, null, 1)}</pre></>}
        <h4>Answer from the tool</h4><pre>{s.output_text}</pre>
      </details>
    </li>
  );
}
