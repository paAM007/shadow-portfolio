import { Link, useParams } from "react-router-dom";
import { useAttribution, useCalls, useCompliance, useLeaderboard, useMe } from "../api/hooks";
import { CALL } from "../components/Calls";
import type { LeaderRow } from "../api/types";
import { ErrorBox, Loading } from "../components/ui";
import { crore, date, dateTime, pct, plain, pp, ratio, tone } from "../lib/format";
import { VerdictTag } from "./Review";

/** One sentence on where a leading manager's difference from the fund came from, from the attribution. */
function Why({ r }: { r: LeaderRow }) {
  const q = useAttribution(r.portfolio_id);
  const name = r.participant ?? r.name;
  if (!q.data) return <li><b>{name}</b>: {q.error ? "attribution not available." : "loading…"}</li>;
  const a = q.data;
  const alloc = a.segments.reduce((t, s) => t + s.allocation, 0);
  const sel = a.segments.reduce((t, s) => t + s.selection, 0);
  const top = [...a.segments].sort((x, y) => y.total - x.total).slice(0, 2).filter((s) => s.total > 0);
  const worst = [...a.segments].sort((x, y) => x.total - y.total)[0];
  const seg = (s: { segment: string; total: number; avg_weight: number; avg_weight_fund: number }) =>
    `${s.segment.replace("Equity: ", "")} (${pp(s.total, 2)}, held ${pct(s.avg_weight, 1)} against the fund's ${pct(s.avg_weight_fund, 1)})`;
  return (
    <li>
      <b>{name}</b> is <span className={tone(a.excess)}>{pp(a.excess, 2)}</span> against the fund since the start: {pp(alloc, 2)} from sector weights,{" "}
      {pp(sel, 2)} from stock picks and {pp(a.trading_costs_fees, 2)} in costs.
      {top.length ? ` Most of it came from ${top.map(seg).join(" and ")}.` : ""}
      {worst && worst.total < 0 ? ` The largest drag was ${seg(worst)}.` : ""}
    </li>
  );
}

/** A one-page programme report for the board or the investment committee: prints cleanly on A4. */
export function ReportPage() {
  const { cid = "" } = useParams();
  const me = useMe();
  const lb = useLeaderboard(cid, "fund", "information_ratio");
  const bench = useLeaderboard(cid, "benchmark", "information_ratio");
  const comp = useCompliance(cid);
  const cohort = me.data?.cohorts.find((c) => c.id === cid);
  const calls = useCalls(cid, !!me.data?.roles.includes("reviewer" as never)).data?.calls;

  if (lb.isLoading || me.isLoading) return <div className="page"><Loading /></div>;
  if (lb.error || !lb.data) return <div className="page"><ErrorBox error={lb.error} /></div>;
  const d = lb.data;
  const shadow = d.rows.filter((r) => r.kind === "shadow").sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99));
  const fund = d.rows.find((r) => r.kind === "real_fund");
  const benchRows = new Map((bench.data?.rows ?? []).map((r) => [r.portfolio_id, r]));
  const excess = shadow.map((r) => r.excess_return).sort((a, b) => a - b);
  const median = excess.length ? (excess.length % 2 ? excess[(excess.length - 1) / 2]! : (excess[excess.length / 2 - 1]! + excess[excess.length / 2]!) / 2) : null;
  const ahead = shadow.filter((r) => r.verdict === "ahead");
  const behind = shadow.filter((r) => r.verdict === "behind");
  const c = comp.data?.counts;
  const sessions = shadow[0]?.sessions ?? 0;

  return (
    <main className="page report">
      <div className="no-print" style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 16 }}>
        <Link className="btn" to={`/review/${cid}`}>Back to the overview</Link>
        <button type="button" className="btn btn-primary" onClick={() => window.print()}>Print or save as PDF</button>
      </div>
      <article className="panel sheet">
        <header style={{ borderBottom: "2px solid var(--ink)", paddingBottom: 12 }}>
          <div className="small muted">Shadow portfolio programme, report to the board and investment committee, confidential</div>
          <h1 style={{ margin: "6px 0 2px", fontSize: 24, letterSpacing: "-0.02em" }}>{cohort?.name.replace(/(\d)-(\d)/g, "$1\u2011$2") ?? "Programme report"}</h1>
          <div className="muted small">
            {cohort ? `${date(cohort.start_date)} to ${date(cohort.end_date)}` : ""}, results to {date(d.as_of)} ({plain(sessions, 0)} trading sessions), prepared {dateTime(new Date().toISOString())} for {me.data?.name}
          </div>
        </header>

        <section>
          <h2>Summary</h2>
          <ul className="bullets">
            <li>
              <b>{d.beating_comparison} of {d.participants}</b> fund managers are ahead of the real fund after costs and TER.{" "}
              {ahead.length ? <><b>{ahead.length}</b> {ahead.length === 1 ? "is" : "are"} ahead with 90% confidence ({ahead.map((r) => r.code).join(", ")})</> : <>None is ahead with 90% confidence yet</>};{" "}
              {behind.length ? <><b>{behind.length}</b> {behind.length === 1 ? "is" : "are"} clearly behind ({behind.map((r) => r.code).join(", ")})</> : <>none is clearly behind</>}.
              {" "}For the rest, skill cannot yet be told from luck.
            </li>
            <li>
              The median manager is <b className={tone(median)}>{pp(median, 2)}</b> a year against the real fund
              {fund ? <>, which returned <b>{pct(fund.total_return, 2, true)}</b> since the start (Sharpe {ratio(fund.sharpe)}) on net assets of {crore(fund.net_assets, 0)}</> : null}.
            </li>
            {c && (
              <li>
                Compliance: <b>{c.total}</b> overrides and breaches in the programme; <b>{c.pending}</b> await a decision, <b>{c.action_required}</b> were sent back to the manager, <b>{c.escalated}</b> escalated,{" "}
                <b className={c.overdue_breaches ? "neg" : ""}>{c.overdue_breaches}</b> breaches are past their cure date.
              </li>
            )}
          </ul>
        </section>

        <section>
          <h2>Managers, ranked by information ratio against the real fund</h2>
          <div className="scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th scope="col">#</th>
                <th scope="col" className="l">Manager</th>
                <th scope="col">Return</th>
                <th scope="col">vs fund, a year</th>
                <th scope="col">90% range</th>
                <th scope="col" className="l">Skill or luck?</th>
                <th scope="col">vs index</th>
                <th scope="col">Info ratio</th>
                <th scope="col">Active share</th>
                <th scope="col">Max drawdown</th>
                <th scope="col">Breaches</th>
              </tr>
            </thead>
            <tbody>
              {shadow.map((r) => (
                <tr key={r.portfolio_id}>
                  <td className="n">{r.rank}</td>
                  <th scope="row" className="l"><span style={{ whiteSpace: "nowrap" }}>{r.code}</span> <span className="muted">{r.participant ?? r.name}</span></th>
                  <td className={`n ${tone(r.total_return)}`}>{pct(r.total_return, 1, true)}</td>
                  <td className={`n ${tone(r.excess_return)}`}>{pp(r.excess_return, 2)}</td>
                  <td className="n muted">{pp(r.excess_ci_low, 1).replace(" pp", "")} to {pp(r.excess_ci_high, 1)}</td>
                  <td className="l"><VerdictTag v={r.verdict} /></td>
                  <td className={`n ${tone(benchRows.get(r.portfolio_id)?.excess_return)}`}>{pp(benchRows.get(r.portfolio_id)?.excess_return, 2)}</td>
                  <td className="n">{ratio(r.information_ratio)}</td>
                  <td className="n">{r.active_share == null ? "—" : pct(r.active_share, 0)}</td>
                  <td className="n">{pct(r.max_drawdown, 1)}</td>
                  <td className="n">{r.breaches}{r.open_breaches ? <span className="neg"> ({r.open_breaches} open)</span> : ""}</td>
                </tr>
              ))}
            </tbody>
            {fund && (
              <tfoot>
                <tr>
                  <td />
                  <th scope="row" className="l">Real fund</th>
                  <td className="n">{pct(fund.total_return, 1, true)}</td>
                  <td className="n">—</td>
                  <td className="n">—</td>
                  <td />
                  <td className={`n ${tone(benchRows.get(fund.portfolio_id)?.excess_return)}`}>{pp(benchRows.get(fund.portfolio_id)?.excess_return, 2)}</td>
                  <td className="n">—</td>
                  <td className="n">—</td>
                  <td className="n">{pct(fund.max_drawdown, 1)}</td>
                  <td className="n">—</td>
                </tr>
              </tfoot>
            )}
          </table>
          </div>
        </section>

        <section>
          <h2>What the top three did differently</h2>
          <ul className="bullets">
            {shadow.slice(0, 3).map((r) => <Why key={r.portfolio_id} r={r} />)}
          </ul>
        </section>

        {calls && shadow.some((r) => calls[r.portfolio_id]?.length) && (
          <section>
            <h2>Leadership's calls</h2>
            <ul className="bullets">
              {(["hire", "shortlist", "watch", "not_now"] as const).flatMap((k) =>
                shadow
                  .filter((r) => calls[r.portfolio_id]?.[0]?.call === k)
                  .map((r) => {
                    const c = calls[r.portfolio_id]![0]!;
                    return (
                      <li key={r.portfolio_id}>
                        <b>{CALL[k].label}: {r.participant ?? r.name}</b> ({r.code}). {c.reason}{" "}
                        <span className="muted">{c.by === "you" ? "Your call" : `${c.by ?? "Leadership"}'s call`}, {date(c.created_at)}, on results to {date(c.as_of)}.</span>
                      </li>
                    );
                  }),
              )}
            </ul>
          </section>
        )}

        <section className="small muted" style={{ lineHeight: 1.55 }}>
          <h2>How to read this</h2>
          <p>
            Every shadow portfolio starts from the real fund on day one, receives the same subscriptions and redemptions, pays the same TER and realistic
            trading costs and market impact, and works under the same SEBI and house limits. Returns are for the Direct plan. Excess return is annualised;
            the 90% range comes from a block bootstrap of daily return differences. "Clearly ahead" means the whole range is above zero. A manager who is
            ahead but not clearly ahead may simply have been lucky, so promotion or allocation decisions should rest on the clearly-ahead group and on
            the decision journal, not on rank alone.
          </p>
          <p>
            Prices: NSE closing prices; the real fund's NAV as published to AMFI; benchmark {bench.data?.comparison_label ?? "as set for the scheme"}. Paper portfolios only: no orders reach a broker or an exchange. Every figure here is reproducible
            from the hash-chained audit trail.
          </p>
        </section>
      </article>
    </main>
  );
}
