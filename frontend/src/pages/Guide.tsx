import { Link } from "react-router-dom";
import { useMe } from "../api/hooks";
import { currentCohort } from "../components/Shell";

const TERMS: [string, string][] = [
  ["Shadow portfolio", "A paper copy of a real scheme, run by a candidate manager. It starts with the same money, receives the same daily investor purchases and redemptions, pays the same costs and follows the same SEBI and house limits. No real money moves."],
  ["The real fund", "The scheme being shadowed, as its own manager actually ran it. Shown in saffron on every chart."],
  ["Return since start", "How much a portfolio's NAV has grown since the programme began, after expenses and trading costs."],
  ["Ahead of or behind the fund", "The difference between a manager's return and the real fund's, in percentage points (pp). Per year unless it says since the start."],
  ["Clearly ahead", "We are 90% confident the manager is ahead, not just lucky. Early in a programme most managers are \"too close to call\"; that is normal, and it changes as the evidence builds."],
  ["90% range", "The band the manager's true yearly lead (or lag) most likely sits in. If the whole band is above zero, the manager is clearly ahead."],
  ["Information ratio", "Lead over the fund divided by how far the manager strays from it. Above 0.5 is good: a steady lead, not a lucky bet."],
  ["Sharpe ratio", "Return per unit of risk taken. Higher is better."],
  ["Tracking error", "How differently from the fund a portfolio moves, per year. Low means close to the fund; high means bold bets."],
  ["Worst fall", "The largest drop from a peak to a trough during the programme."],
  ["Active share", "How much of the portfolio differs from the real fund today. 0% is an exact copy."],
  ["Allocation and selection", "Where a lead came from. Allocation: holding more or less of a sector than the fund. Selection: picking better stocks within a sector."],
  ["House limit", "A limit set by the AMC on top of SEBI's, such as the most in any one sector. A manager can override a soft house limit with a written reason; compliance then decides."],
  ["Breach", "A portfolio outside a limit, usually because prices moved. It must be cured (brought back inside) by the date shown."],
  ["Decision journal", "The reason for every trade, written before it is placed. Entries are sealed and cannot be edited, so the record is honest."],
  ["NAV struck", "The day's net asset value per unit, calculated each evening after the market closes."],
];

export function GuidePage() {
  const me = useMe();
  const cohort = currentCohort(me.data);
  return (
    <>
      <section className="head">
        <div className="head-in">
          <p className="context">How it works</p>
          <h1 className="verdict">Find out who would have run the fund better, with evidence you can trust.</h1>
        </div>
      </section>
      <main className="page guide">
        <p>
          Candidate managers each run a paper copy of a live scheme{cohort ? ` (${cohort.name})` : ""}. They trade at real closing prices, pay real costs,
          absorb the same investor money coming in and going out, and must stay within the same limits as the real fund.
          After a year, leadership can see who did better than the real fund's manager, and whether that lead is skill or luck.
        </p>

        <h2>What happens each day</h2>
        <ol>
          <li>Managers place orders during the day, each with a written reason. A limits check runs before anything is accepted.</li>
          <li>After the market closes, the platform loads that day's official prices from NSE and the fund's published NAV.</li>
          <li>Orders fill at the closing price, with brokerage, taxes and market impact charged.</li>
          <li>Every portfolio's NAV is struck, limits are checked again, and any breach is sent to compliance.</li>
          <li>By the next morning, every screen shows the new results.</li>
        </ol>

        <h2>Who sees what</h2>
        <p>
          <b>Managers</b> see only their own portfolio and the real fund. <b>Leadership</b> sees every manager by name, the leaderboard and the board report, and records a call on each manager that only leadership sees.
          <b> Compliance</b> decides on overrides and breaches and can read every journal. <b>Operations</b> watches the daily run. The <b>programme office</b> manages
          people and programmes but never sees results. Every sign-in, order, decision and change is written to a tamper-evident <Link to="/audit">audit trail</Link>.
        </p>

        <h2>Disclaimer</h2>
        <p>Shadow Portfolio is an independent project. It is not affiliated with, endorsed by or sponsored by PPFAS Asset Management or Parag Parikh Mutual Fund. The demo uses Parag Parikh Flexi Cap Fund only as an example, built from its public disclosures and AMFI NAVs. Nothing here is investment advice or a recommendation to buy or sell any security or fund.</p>

        <h2>Words you will see</h2>
        <dl className="terms">
          {TERMS.map(([t, d]) => (
            <div key={t} style={{ display: "contents" }}>
              <dt>{t}</dt>
              <dd>{d}</dd>
            </div>
          ))}
        </dl>

        <h2>Where the data comes from</h2>
        <p>
          Share prices and the trading calendar come from NSE's daily bhavcopy. The real fund's NAV comes from AMFI, and its holdings from the AMC's monthly
          disclosure. Exchange rates come from the European Central Bank. Nothing on these screens is made up: if a source is late, a banner says so.
        </p>
      </main>
    </>
  );
}
