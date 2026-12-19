import { Link, NavLink, useParams } from "react-router-dom";
import { useOverview } from "../api/hooks";
import type { Overview } from "../api/types";
import { ErrorBox, Kpi, Loading, Meta } from "../components/ui";
import { Welcome } from "../components/Welcome";
import { crore, date, dateTime, money, pct, pp, ratio, tone } from "../lib/format";
import { HoldingsTab } from "./portfolio/Holdings";
import { JournalTab } from "./portfolio/Journal";
import { LiquidityTab } from "./portfolio/Liquidity";
import { OrderTab } from "./portfolio/Order";
import { OverviewTab } from "./portfolio/Overview";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "holdings", label: "Holdings" },
  { id: "liquidity", label: "Cash and liquidity" },
  { id: "journal", label: "Decision journal" },
  { id: "order", label: "New order", ownerOnly: true },
] as const;

/** What each section is for, said once at its top. */
const SECTION: Record<string, { title: string; you: string; them: string }> = {
  holdings: { title: "Holdings", you: "Everything you own, by asset class, with its size and the gain or loss not yet booked.", them: "Everything this manager owns, beside the real fund's weight in each." },
  liquidity: { title: "Cash and liquidity", you: "Whether you could pay investors who redeem: cash on hand, what sells in days, and the daily flows you inherit from the real fund.", them: "Whether this portfolio could pay investors who redeem: cash on hand, what sells in days, and the daily flows it inherits from the real fund." },
  journal: { title: "Decision journal", you: "Why you made each trade, and what compliance asked. Entries are sealed once written.", them: "Why the manager made each trade, and what compliance asked. Entries are sealed once written." },
  order: { title: "New order", you: "Choose an instrument and a size. The limits check runs as you type; the order fills at today's closing price.", them: "" },
};

function Header({ o, pid, tab }: { o: Overview; pid: string; tab: string }) {
  const plan = o.primary_plan;
  const nav = o.navs[plan];
  const rf = o.risk.vs_fund;
  const you = o.returns.you, fund = o.returns.fund;
  const gap = you.Start != null && fund.Start != null ? you.Start - fund.Start : null;
  const owner = o.viewer.owner;
  const isFund = o.portfolio.kind === "real_fund";
  const subject = isFund ? o.portfolio.scheme.name : owner ? "You are" : `${o.portfolio.code} is`;
  const verdict = isFund
    ? `${o.portfolio.scheme.name} is ${pct(fund.Start, 2, true).replace("+", "up ").replace("−", "down ")} since the programme began.`
    : gap == null
      ? `${subject} level with the fund.`
      : `${subject} ${pp(Math.abs(gap), 2).replace("+", "").replace(" ", "\u00a0")} ${gap >= 0 ? "ahead of" : "behind"} the fund since the start.`;
  const context = isFund ? "The real fund" : owner ? `Your shadow of ${o.portfolio.scheme.name}` : `${o.portfolio.code}, ${o.portfolio.display_name.toLowerCase()} style, shadowing ${o.portfolio.scheme.name}`;
  const tabs = !owner && (
    <nav className="tabs" aria-label="Portfolio sections">
      {TABS.filter((t) => !("ownerOnly" in t) || o.viewer.can_trade).map((t) => (
        <NavLink key={t.id} to={`/p/${pid}/${t.id}`} aria-current={tab === t.id ? "page" : undefined}>
          {t.label}
        </NavLink>
      ))}
    </nav>
  );
  const sec = SECTION[tab];
  if (sec) {
    return (
      <section className="head">
        <div className="head-in">
          {!owner && <Link className="back" to={`/review/${o.portfolio.cohort.id}/leaderboard`}>Back to the leaderboard</Link>}
          <p className="context">{context}</p>
          <h1>{sec.title}</h1>
          <p className="meta">{owner ? sec.you : sec.them} Figures are as of {date(o.as_of)}.</p>
          {tabs}
        </div>
      </section>
    );
  }
  return (
    <section className="head">
      <div className="head-in">
        {!owner && !isFund && <Link className="back" to={`/review/${o.portfolio.cohort.id}/leaderboard`}>Back to the leaderboard</Link>}
        <div className="head-row">
          <div>
            <p className="context">
              {isFund ? "The real fund" : owner ? `Your shadow of ${o.portfolio.scheme.name}` : `${o.portfolio.display_name} shadow of ${o.portfolio.scheme.name}`}
            </p>
            <h1 className="verdict">{verdict}</h1>
            <Meta items={[!isFund && `${o.portfolio.code}, ${o.portfolio.display_name.toLowerCase()} style`, `paper portfolio, NAV struck ${date(o.as_of)}`, !owner && !isFund && "read only"]} />
          </div>
          <div className="actions">
            {o.viewer.can_trade && (
              <NavLink to={`/p/${pid}/order`} className="btn btn-primary">
                <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M7 1v12M1 7h12" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
                New order
              </NavLink>
            )}
          </div>
        </div>
        <div className="kpis">
          <Kpi label={`NAV, ${plan} plan`} value={money(nav, 4)} sub={`${pct(you["1D"], 2, true)} today`} subClass={tone(you["1D"])} />
          <Kpi label="Return since start" value={pct(you.Start, 2, true)} sub={`Fund ${pct(fund.Start, 2, true)}`} />
          <Kpi accent={gap == null ? undefined : gap >= 0 ? "good" : "bad"} label="Against the fund" value={pp(gap, 2)} sub={rf ? `Information ratio ${ratio(rf.information_ratio)}` : undefined} />
          <Kpi label="Net assets" value={crore(o.net_assets, 0)} info="Mirrors the real fund's daily subscriptions and redemptions." />
          <Kpi label="Tracking error" value={rf ? pct(rf.tracking_error, 1) : "—"} sub="against the fund, a year" />
          <Kpi
            accent={o.limits.breach ? "bad" : o.limits.warn ? "warn" : "good"}
            label="Investment limits"
            value={o.limits.breach ? `${o.limits.breach} breached` : `${o.limits.total - o.limits.warn} of ${o.limits.total} clear`}
            sub={o.limits.warn ? `${o.limits.warn} close to the limit` : "none close to the limit"}
          />
        </div>
        {tabs}
      </div>
    </section>
  );
}

export function PortfolioPage() {
  const { pid = "", tab = "overview" } = useParams();
  const o = useOverview(pid);
  if (o.isLoading) return <div className="page"><Loading /></div>;
  if (o.error || !o.data) return <div className="page"><ErrorBox error={o.error} /></div>;
  if (!o.data.as_of) return <div className="page"><div className="note note-info">This portfolio has no results yet.</div></div>;
  const asks = o.data.compliance?.action_required ?? [];
  return (
    <>
      <Header o={o.data} pid={pid} tab={tab} />
      <main className="page">
        {asks.length > 0 && (tab === "overview" || tab === "journal") && (
          <div className="asks" role="status">
            <b>
              {o.data.viewer.owner
                ? `Compliance has ${asks.length === 1 ? "a request" : `${asks.length} requests`} for you.`
                : `Compliance is waiting on ${o.data.manager ?? "this manager"} for ${asks.length === 1 ? "one request" : `${asks.length} requests`}.`}
            </b>
            {tab !== "journal" && <NavLink to={`/p/${pid}/journal`}>{o.data.viewer.owner ? "Answer in the journal" : "See the journal"}</NavLink>}
            <ul>
              {asks.slice(0, 3).map((a) => (
                <li key={`${a.kind}-${a.id}`}><b>{a.title}.</b> {a.comment} <span className="small">{dateTime(a.at)}</span></li>
              ))}
            </ul>
          </div>
        )}
        {tab === "overview" && o.data.viewer.owner && <Welcome kind="manager" />}
        {tab === "overview" && <OverviewTab pid={pid} o={o.data} />}
        {tab === "holdings" && <HoldingsTab pid={pid} />}
        {tab === "liquidity" && <LiquidityTab pid={pid} o={o.data} />}
        {tab === "journal" && <JournalTab pid={pid} owner={o.data.viewer.owner} who={o.data.manager ?? o.data.portfolio.code} />}
        {tab === "order" && o.data.viewer.can_trade && <OrderTab pid={pid} o={o.data} />}
      </main>
    </>
  );
}
