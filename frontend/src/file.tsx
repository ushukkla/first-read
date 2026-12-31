import { useCallback, useEffect, useState } from "react";
import { call, day, LEVEL, money, stamp, useData, type FileView } from "./api";
import { Audit } from "./audit";
import { Prepare } from "./prepare";
import { Review } from "./review";
import { RunLog } from "./run";
import { SourcePane } from "./source";
import { CommandError, go, Icon, Link, Loading, Problem, SourceContext, useCommand, useSession, type Target } from "./ui";
import { TIV_WORDS } from "./values";

export type Act = (path: string, body: Record<string, unknown>) => Promise<void>;
type View = "prepare" | "review" | "agents" | "audit";

export function FilePage({ id, view }: { id: string; view: View | null }) {
  const { user } = useSession();
  const [reading, setReading] = useState(false);
  const { data: file, error, reload, setData } = useData<FileView>(`/api/files/${id}`, reading ? 1500 : 6000);
  const [target, setTarget] = useState<Target | null>(null);
  useEffect(() => { void reload(); }, [user.id, reload]);
  useEffect(() => { setReading(file?.lane === "reading"); }, [file?.lane]);
  useEffect(() => { document.title = file ? `${file.insured ?? file.subject} | First Read` : "First Read"; }, [file]);

  const open = useCallback((t: Target) => {
    setTarget(t);
    if (t.kind === "document") void call(`/api/files/${id}/viewed`, { document_id: t.document_id, place: t.place }).catch(() => {});
  }, [id]);

  if (error && !file) return <main className="wrap"><Problem error={error} retry={reload} /></main>;
  if (!file) return <main className="wrap"><Loading what="the file" /></main>;

  const shown: View = view ?? (file.lane === "decide" || file.lane === "done" || user.can_decide ? "review" : "prepare");
  const act: Act = async (path, body) => { setData(await call<FileView>(`/api/files/${id}/${path}`, { version: file.version, ...body })); };
  const wide = shown === "prepare" || shown === "review";

  return (
    <SourceContext.Provider value={open}>
      <main className="wrap wrap--file">
        <Header file={file} act={act} />
        <nav className="tabs" aria-label="Views of this file">
          <Link to={`/files/${id}/prepare`} current={shown === "prepare"}>Prepare</Link>
          <Link to={`/files/${id}/review`} current={shown === "review"}>Review and decide</Link>
          <Link to={`/files/${id}/agents`} current={shown === "agents"}>What the agents did</Link>
          <Link to={`/files/${id}/audit`} current={shown === "audit"}>Audit trail</Link>
          {shown === "review" && file.me.decide && <button type="button" className="tabs__jump" onClick={() => document.getElementById("decide")?.scrollIntoView({ behavior: "smooth" })}>Go to your decision</button>}
        </nav>
        {file.lane === "reading" && shown !== "agents" && <Reading file={file} />}
        {wide ? (
          <div className="desk">
            <div className="desk__main">
              {shown === "prepare" ? <Prepare file={file} act={act} /> : <Review file={file} act={act} />}
            </div>
            <SourcePane file={file} target={target} onPick={open} />
          </div>
        ) : shown === "agents" ? <RunLog file={file} act={act} reload={reload} /> : <Audit id={id} />}
      </main>
    </SourceContext.Provider>
  );
}

function Header({ file, act }: { file: FileView; act: Act }) {
  const { user } = useSession();
  const cmd = useCommand();
  const t = file.tiv;
  return (
    <header className="file">
      <div className="file__name">
        <h1>{file.insured ?? <span className="muted">Insured not known yet</span>}</h1>
        <p>{file.broker}, {file.contact}. <span className="muted">{file.id}, received {day(file.received_at)}</span></p>
      </div>
      <dl className="file__facts">
        <div><dt>Policy start</dt><dd>{file.policy_start ? <>{file.policy_start.display}<small>{file.policy_start.days_away >= 0 ? `in ${file.policy_start.days_away} days` : "already passed"}</small></> : <>Not known</>}</dd></div>
        <div><dt>Insured value</dt><dd className={t.settled ? "" : "bad"}>{t.sum == null ? "Not known" : money(t.sum)}{t.sum != null && <small>{TIV_WORDS[t.state]}</small>}</dd></div>
        <div><dt>Authority</dt><dd>{file.authority.level ? LEVEL[file.authority.level] : "Not known"}{file.authority.provisional && file.authority.level && <small>until the value is settled</small>}</dd></div>
        <div><dt>First response</dt><dd>{file.first_response_at ? stamp(file.first_response_at) : <span className={file.waiting_days > 0 ? "bad" : ""}>None yet<small>{file.waiting_days === 0 ? "received today" : `${file.waiting_days} working day${file.waiting_days === 1 ? "" : "s"}`}</small></span>}</dd></div>
        <div><dt>With</dt><dd>{file.owner ? (file.owner.id === user.id ? "You" : file.owner.name) : file.lane === "done" ? "Closed" : "Nobody yet"}<small>{file.status_label[0].toUpperCase() + file.status_label.slice(1)}</small></dd></div>
      </dl>
      {file.me.take && (
        <div className="file__take">
          <button className="btn" disabled={cmd.busy} onClick={() => cmd.run(() => act("take", {}))}>{file.owner ? `Take over from ${file.owner.name.split(" ")[0]}` : "Take this file"}</button>
          <CommandError error={cmd.error} />
        </div>
      )}
    </header>
  );
}

function Reading({ file }: { file: FileView }) {
  return (
    <div className="banner" role="status">
      <span className="dots" aria-hidden="true"><i /><i /><i /></span>
      <span>{file.runs[0] ? `${file.runs[0].mode_label} reading this file now.` : "Waiting to be read."} What has been checked appears as it arrives.</span>
      <button className="link" onClick={() => go(`/files/${file.id}/agents`)}>Watch</button>
    </div>
  );
}

export function RunWarning({ file, act }: { file: FileView; act: Act }) {
  const cmd = useCommand();
  const run = file.runs[0];
  if (!run || file.lane === "reading" || (run.status === "completed" && run.mode !== "rules")) return null;
  const rules = run.mode === "rules";
  return (
    <div className={`banner ${rules ? "banner--plain" : "banner--bad"}`} role={rules ? undefined : "alert"}>
      <Icon name={rules ? "person" : "stop"} />
      <span>{rules ? "No AI read this file. Labels and headings were matched by rules, so a person has to read the wording." : `The first read did not finish. ${run.error ?? ""} What was verified has been kept.`}</span>
      {file.me.read_again && <button className="btn" disabled={cmd.busy} onClick={() => cmd.run(() => act("read-again", {}))}>Read again</button>}
      <CommandError error={cmd.error} />
    </div>
  );
}
