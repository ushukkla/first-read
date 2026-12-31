import { useEffect, useMemo, useRef, useState } from "react";
import { call, count, DOC_TYPE, type Box, type Doc, type FileView, type Source, type GuideClause } from "./api";
import { Empty, Loading, Problem, where, type Target } from "./ui";
import type { ApiError } from "./api";


/** The right-hand pane: the document a figure came from, with the same highlight on the same words. */
export function SourcePane({ file, target, onPick }: { file: FileView; target: Target | null; onPick: (t: Target) => void }) {
  const docs = file.documents;
  const shown = target?.kind === "document" ? docs.find((d) => d.id === target.document_id) : null;
  return (
    <aside className="source" aria-label="Source documents">
      <div className="source__bar">
        <label>
          <span className="sr">Document</span>
          <select value={shown?.id ?? (target?.kind === "guide" ? "guide" : "")} onChange={(e) => e.target.value && e.target.value !== "guide" && onPick({ kind: "document", document_id: e.target.value, place: null, evidence: null })}>
            {!shown && target?.kind !== "guide" && <option value="">Choose a document</option>}
            {target?.kind === "guide" && <option value="guide">Appetite guide</option>}
            {docs.map((d) => <option key={d.id} value={d.id}>{d.filename}{d.version > 1 || d.replaced ? `, version ${d.version}` : ""}{d.replaced ? " (replaced)" : d.set_aside ? " (set aside)" : ""}{d.readable ? "" : " (not readable)"}</option>)}
          </select>
        </label>
        {shown && <a className="link" href={`/api/documents/${shown.id}/original`} download>Download original</a>}
      </div>
      <div className="source__body">
        {target?.kind === "guide" ? <GuideClauseView id={target.clause_id} />
          : shown ? <DocumentView key={shown.id} doc={shown} target={target as Extract<Target, { kind: "document" }>} />
          : <Empty title="See where any figure came from">Click a highlighted value and its source opens here, marked in the same place.</Empty>}
      </div>
    </aside>
  );
}

function DocumentView({ doc, target }: { doc: Doc; target: Extract<Target, { kind: "document" }> }) {
  const [src, setSrc] = useState<Source | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const load = () => { setError(null); call<Source>(`/api/documents/${doc.id}`).then(setSrc, setError); };
  useEffect(load, [doc.id]);
  if (error) return <Problem error={error} retry={load} />;
  if (!src) return <Loading what={doc.filename} />;
  const e = target.evidence;
  return (
    <>
      {doc.set_aside && <p className="source__warn">This document was set aside, so nothing in it counts. It is kept with the reason.</p>}
      {doc.replaced && <p className="source__warn">This version was replaced by a newer one. It is kept because earlier decisions may have relied on it.</p>}
      {e && target.place && <p className="source__at">{e.basis === "person" ? `Entered by ${e.actor}` : e.basis === "broker_confirmed" ? "Broker's answer" : where(e) ? "Showing" : "Showing the marked words"}{where(e) ? ` ${e.basis === "person" ? "from " : ""}${where(e)}` : ""}{e.reason ? `. ${e.reason}` : ""}</p>}
      {src.kind === "unreadable" && <Empty title={`${doc.filename} could not be read`}>{doc.problem_detail} The original is kept and can be downloaded.</Empty>}
      {src.kind === "scan" && <p className="source__warn">{doc.problem_detail} You can read it here yourself.</p>}
      {src.kind === "text" && <TextPage text={src.pages[0].text ?? ""} boxes={e?.boxes ?? (e?.span ? [{ span: e.span }] : null)} quote={e?.quote ?? null} />}
      {(src.kind === "pdf" || src.kind === "scan") && src.pages.map((p) => (
        <PdfPage key={p.no} doc={doc} page={p} boxes={onPage(target.place, p.no) ? (e?.boxes ?? null) : null} basis={e?.basis} />
      ))}
      {src.kind === "xlsx" && <Workbook src={src} place={target.place} />}
      <p className="source__meta">{doc.type ? `${DOC_TYPE[doc.type] ?? doc.type}. ` : ""}Version {doc.version}. SHA-256 {doc.sha256.slice(0, 16)}</p>
    </>
  );
}

/** Bring the marked place to the middle of the pane. The page stays where the reader left it, except on a narrow screen, where the pane is part of the page. */
function reveal(el: HTMLElement | null) {
  const pane = el?.closest<HTMLElement>(".source");
  if (!el || !pane) return;
  const behavior = matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  if (getComputedStyle(pane).position !== "sticky") { el.scrollIntoView({ block: "center", inline: "center", behavior }); return; }
  const within = (n: number, most: number) => Math.max(0, Math.min(n, most));
  let dx = 0, dy = 0;                                 // how far the boxes inside this one are about to move the mark
  for (let box = el.parentElement; box && box !== pane; box = box.parentElement) {
    if (!/auto|scroll/.test(getComputedStyle(box).overflow)) continue;
    const a = el.getBoundingClientRect(), b = box.getBoundingClientRect();
    const top = within(box.scrollTop + a.top - dy - b.top - (box.clientHeight - a.height) / 2, box.scrollHeight - box.clientHeight);
    const left = within(box.scrollLeft + a.left - dx - b.left - (box.clientWidth - a.width) / 2, box.scrollWidth - box.clientWidth);
    dy += top - box.scrollTop; dx += left - box.scrollLeft;
    box.scrollTo({ top, left, behavior });
  }
}

const onPage = (place: string | null, no: number) => !!place && (place === `p${no}` || place.startsWith(`p${no}t`));

function PdfPage({ doc, page, boxes, basis }: { doc: Doc; page: Source["pages"][0]; boxes: Box[] | null; basis?: string }) {
  const first = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);
  const w = page.width ?? 612, h = page.height ?? 792;
  const rects = (boxes ?? []).filter((b): b is [number, number, number, number] => Array.isArray(b));
  useEffect(() => { if (ready) reveal(first.current); }, [ready, boxes]);
  return (
    <div className="page" style={{ aspectRatio: `${w} / ${h}` }}>
      <img src={`/api/documents/${doc.id}/pages/${page.no}.png`} alt={`${doc.filename}, page ${page.no}`} onLoad={() => setReady(true)} />
      {rects.map(([x0, y0, x1, y1], i) => (
        <div key={i} ref={i === 0 ? first : undefined} className={`page__hit${basis === "person" || basis === "broker_confirmed" ? " page__hit--pen" : ""}`}
          style={{ left: `${((x0 - 2) / w) * 100}%`, top: `${((y0 - 2) / h) * 100}%`, width: `${((x1 - x0 + 4) / w) * 100}%`, height: `${((y1 - y0 + 4) / h) * 100}%` }} />
      ))}
    </div>
  );
}

function TextPage({ text, boxes, quote }: { text: string; boxes: Box[] | null; quote: string | null }) {
  const ref = useRef<HTMLElement>(null);
  const span = useMemo<[number, number] | null>(() => {
    const b = boxes?.find((x): x is { span: [number, number] } => !Array.isArray(x));
    if (b) return b.span;
    if (!quote) return null;
    const words = quote.split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    const m = new RegExp(words).exec(text);
    return m ? [m.index, m.index + m[0].length] : null;
  }, [boxes, quote, text]);
  useEffect(() => { reveal(ref.current); }, [span]);
  return (
    <div className="mail">
      {span ? <>{text.slice(0, span[0])}<mark ref={ref}>{text.slice(span[0], span[1])}</mark>{text.slice(span[1])}</> : text}
    </div>
  );
}

const letter = (i: number): string => (i > 26 ? letter(Math.floor((i - 1) / 26)) : "") + String.fromCharCode(65 + ((i - 1) % 26));

function Workbook({ src, place }: { src: Source; place: string | null }) {
  const at = place?.includes("!") ? { sheet: place.slice(0, place.lastIndexOf("!")), ref: place.slice(place.lastIndexOf("!") + 1) } : null;
  const [name, setName] = useState(at?.sheet ?? src.sheets.find((s) => !s.hidden)?.name ?? src.sheets[0]?.name);
  useEffect(() => { if (at) setName(at.sheet); }, [place]);
  const hit = useRef<HTMLTableCellElement>(null);
  useEffect(() => { reveal(hit.current); }, [place, name]);
  const sheet = src.sheets.find((s) => s.name === name);
  if (!sheet) return null;
  const columns = Array.from({ length: sheet.columns }, (_, i) => letter(i + 1));
  const rowOnly = at && /^\d+$/.test(at.ref) ? Number(at.ref) : null;
  const cell = at?.sheet === name && !rowOnly ? sheet.rows.find((r) => at.ref.replace(/[A-Z]+/, "") === String(r.no))?.cells[at.ref.replace(/\d+/, "")] : null;
  return (
    <>
      {src.sheets.length > 1 && (
        <div className="tabs tabs--small" role="group" aria-label="Sheets">
          {src.sheets.map((s) => <button key={s.name} aria-pressed={s.name === name} onClick={() => setName(s.name)}>{s.name}{s.hidden ? " (hidden)" : ""}</button>)}
        </div>
      )}
      {cell?.f && <p className="formula"><strong>{at!.ref}</strong> {cell.f}</p>}
      <div className="grid" tabIndex={0} role="region" aria-label={`Sheet ${name}`}>
        <table>
          <thead><tr><th scope="col"><span className="sr">Row</span></th>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
          <tbody>
            {sheet.rows.map((r) => (
              <tr key={r.no} className={rowOnly === r.no && at?.sheet === name ? "grid__row" : undefined}>
                <th scope="row">{r.no}</th>
                {columns.map((c) => {
                  const on = at?.sheet === name && at.ref === `${c}${r.no}`;
                  const v = r.cells[c];
                  return <td key={c} ref={on ? hit : undefined} className={`${on ? "grid__hit" : ""}${v?.n ? " num" : ""}`}>{v?.t ?? (on ? <span className="blank">Blank</span> : "")}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="source__meta">{count(sheet.rows.length, "row")} in this sheet.</p>
    </>
  );
}

let guideCache: Promise<{ version: string; clauses: GuideClause[] }> | null = null;
export const loadGuide = () => (guideCache ??= call<{ version: string; clauses: GuideClause[] }>("/api/guide").catch((e) => { guideCache = null; throw e; }));

function GuideClauseView({ id }: { id: string }) {
  const [c, setC] = useState<GuideClause | null>(null);
  const [version, setVersion] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => { loadGuide().then((g) => { setC(g.clauses.find((x) => x.id === id) ?? null); setVersion(g.version); }, setError); }, [id]);
  if (error) return <Problem error={error} />;
  if (!c) return <Loading what="the guide" />;
  return (
    <>
      <div className="clause">
        <p className="clause__outcome">Outcome: {c.outcome}</p>
        <h3>{c.id} {c.title}</h3>
        <p>{c.text}</p>
      </div>
      <div className="page" style={{ aspectRatio: "612 / 792" }}><img src={`/api/guide/pages/${c.page}.png`} alt={`Appetite guide, page ${c.page}`} /></div>
      <p className="source__meta">Synthetic appetite guide, version {version}, page {c.page}</p>
    </>
  );
}
