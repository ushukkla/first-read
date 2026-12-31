import { LEVEL, money, type Evidence, type FileView, type Tiv } from "./api";
import { Icon, Mark, Scroll, where } from "./ui";

const STATE: Record<string, { text: string; tone: string }> = {
  agrees: { text: "Every stated total agrees with the sum of the locations.", tone: "ok" }, confirmed: { text: "The broker confirmed this figure and it matches the sum of the locations.", tone: "ok" },
  conflict: { text: "The figures do not agree. The broker has to say which is right.", tone: "bad" }, incomplete: { text: "Some values are missing, so this sum is not the total insured value.", tone: "bad" },
  uncounted_rows: { text: "Some values on file are not in this sum.", tone: "bad" }, unchecked: { text: "No document states a total to check this against.", tone: "warn" },
  missing: { text: "There is no readable schedule of locations.", tone: "bad" },
};
export const TIV_WORDS: Record<string, string> = { agrees: "Agrees", confirmed: "Confirmed by broker", conflict: "Figures disagree", incomplete: "Values missing", uncounted_rows: "Location left out", unchecked: "Nothing to check against", missing: "Not known" };

/** Total insured value: every location, the arithmetic, and every total anyone has stated. */
export function Values({ file }: { file: FileView }) {
  const t = file.review.tiv, s = STATE[t.state];
  const cols: [string, string][] = [["building_value", "Building"], ["contents_value", "Contents"], ["business_income_value", "Business income"]];
  if (t.sum == null) return <p className={`verdict verdict--${s.tone}`}><Icon name="stop" />{s.text}</p>;
  const columnSum = (f: string) => t.rows.reduce((n, r) => n + (typeof r.values[f]?.value === "number" ? (r.values[f]!.value as number) : 0), 0);
  return (
    <>
      <p className={`verdict verdict--${s.tone}`}><Icon name={s.tone === "ok" ? "ok" : "conflict"} />{s.text}</p>
      <Scroll label="Insured value by location">
        <table className="figures">
          <thead><tr><th scope="col">Location</th>{cols.map(([k, l]) => <th key={k} scope="col" className="num">{l}</th>)}<th scope="col" className="num">Sum</th></tr></thead>
          <tbody>
            {t.rows.map((r) => (
              <tr key={r.no}>
                <th scope="row"><span className="figures__no">{r.no}</span> {r.name}</th>
                {cols.map(([k]) => <td key={k} className="num"><Mark e={r.values[k]} />{r.rivals?.[k] && <div className="bad">or <Mark e={r.rivals[k]} /></div>}</td>)}
                <td className="num">{r.complete ? money(r.sum) : <span className="muted">{money(r.sum)} so far</span>}{r.differs && r.stated_total && <div className="bad">Schedule says <Mark e={r.stated_total} /></div>}</td>
              </tr>
            ))}
          </tbody>
          <tfoot><tr><th scope="row">Sum of locations</th>{cols.map(([k]) => <td key={k} className="num">{money(columnSum(k))}</td>)}<td className="num figures__total">{money(t.sum)}</td></tr></tfoot>
        </table>
      </Scroll>
      <Stated t={t} />
      <Ruler file={file} />
    </>
  );
}

function Stated({ t }: { t: Tiv }) {
  if (!t.stated.length && !t.confirmed) return null;
  return (
    <div className="stated">
      <h3>Totals stated in the documents</h3>
      <ul>
        {t.confirmed && <li><Icon name="ok" /><Mark e={t.confirmed} /><span>{t.confirmed.document}. The broker's answer, recorded by {t.confirmed.actor}</span></li>}
        {t.stated.map((c, i) => (
          <li key={i} className={c.agrees ? "" : c.settled_by_broker ? "settled" : "bad"}>
            <Icon name={c.agrees ? "ok" : c.settled_by_broker ? "stale" : "conflict"} />
            <Mark e={c}>{c.rounded && c.quote ? shorten(c) : c.display}</Mark>
            <span>
              {c.document}{where(c) ? `, ${where(c)}` : ""}. {c.agrees ? (c.rounded ? "A rounded figure. It agrees to the precision given" : "Agrees") : c.settled_by_broker ? "Out of date, the broker has since confirmed the total" : `${money(Math.abs(c.difference))} ${c.difference < 0 ? "less" : "more"} than the sum`}.
              {c.reason && <em> {c.reason}</em>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const shorten = (c: Evidence) => /\$[\d.,]+\s?(?:million|M|m)?\b/.exec(c.quote ?? "")?.[0] ?? c.display;

/** Where each figure falls against the authority limits. A log scale from $1M to $100M. */
function Ruler({ file }: { file: FileView }) {
  const t = file.review.tiv, a = file.review.authority;
  const at = (n: number) => Math.min(98.5, Math.max(1.5, (Math.log10(Math.max(n, 1_000_000)) - 6) * 50));
  const points = [{ n: t.sum!, label: "Sum of locations", bad: false }, ...t.stated.filter((c) => !c.agrees && !c.settled_by_broker).map((c) => ({ n: c.value, label: "Stated", bad: true }))]
    .filter((p, i, all) => all.findIndex((q) => q.n === p.n) === i).sort((x, y) => x.n - y.n);
  const levels = new Set(points.map((p) => (p.n <= 10_000_000 ? 0 : p.n <= 50_000_000 ? 1 : 2)));
  return (
    <figure className="ruler" aria-label={`Authority: ${a.level ? LEVEL[a.level] : "not known"}. ${points.map((p) => `${p.label} ${money(p.n)}`).join(", ")}`}>
      <div className="ruler__scale" aria-hidden="true">
        <div className="ruler__zone" style={{ width: "50%" }}>Underwriter</div>
        <div className="ruler__zone" style={{ width: "34.95%" }}>Senior underwriter</div>
        <div className="ruler__zone ruler__zone--last">CUO</div>
        <span className="ruler__line" style={{ left: "50%" }}><b>$10M</b></span>
        <span className="ruler__line" style={{ left: "84.95%" }}><b>$50M</b></span>
        {points.map((p, i) => {                       // the lowest is labelled on its left and the highest on its right, so close figures stay readable
          const first = i === 0 && points.length > 1, last = i === points.length - 1;
          return <span key={p.n} className={`ruler__point${p.bad ? " ruler__point--bad" : ""}${(first && at(p.n) > 12) || at(p.n) > 88 ? " ruler__point--left" : ""}`} style={{ left: `${at(p.n)}%` }}>{(first || last) && <b>{money(p.n)}</b>}</span>;
        })}
      </div>
      <figcaption>
        {levels.size > 1 ? <><strong>The figures fall on different sides of an authority limit.</strong> Until the broker answers, the higher one decides who may quote: {LEVEL[a.level!].toLowerCase()}.</>
          : <>{LEVEL[a.level!]} authority{a.provisional ? ", for now. The value is not settled" : ""}.</>}
      </figcaption>
    </figure>
  );
}
