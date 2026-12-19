import { NavLink, useParams } from "react-router-dom";
import { useOverview } from "../api/hooks";
import type { Overview } from "../api/types";
import { ErrorBox, Kpi, Loading } from "../components/ui";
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
  { id: "order", label: "Order ticket", ownerOnly: true },
] as const;

function Header({ o, pid, tab }: { o: Overview; pid: string; tab: string }) {
  const plan = o.primary_plan;
  const nav = o.navs[plan];
  const rf = o.risk.vs_fund;
  const you = o.returns.you, fund = o.returns.fund;
  const gap = you.Start != null && fund.Start != null ? you.Start - fund.Start : null;
  const owner = o.viewer.owner;
  const name = o.portfolio.kind === "real_fund" ? o.portfolio.scheme.name : owner ? "Your shadow portfolio" : `${o.portfolio.code}, ${o.portfolio.display_name}`;
  return (
    <section className="head">
      <div className="head-in">
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "flex-start", justifyContent: "space-between", gap: 16 }}>
          <div>
            <h1>{name}</h1>
            <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
              {o.portfolio.code} · {o.portfolio.display_name} · shadowing {o.portfolio.scheme.name} · NAV of {date(o.as_of)}
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <span className="tag tag-warn">Paper money</span>
            {!owner && <span className="tag tag-neutral">Read only</span>}
            {o.viewer.can_trade && (
              <NavLink to={`/p/${pid}/order`} className="btn btn-primary">
                <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M7 1v12M1 7h12" stroke="#fff" strokeWidth="2" strokeLinecap="round" /></svg>
                New order
              </NavLink>
            )}
          </div>
        </div>
        <div className="kpis">
          <Kpi label={`NAV, ${plan} plan`} value={money(nav, 4)} sub={`${pct(you["1D"], 2, true)} today`} subClass={tone(you["1D"])} />
          <Kpi label="Return since start" value={pct(you.Start, 2, true)} sub={`Real fund ${pct(fund.Start, 2, true)}`} subClass="muted" />
          <Kpi label="Ahead of the real fund" value={pp(gap, 2)} sub={rf ? `Information ratio ${ratio(rf.information_ratio)}` : undefined} subClass="muted" />
          <Kpi label="Net assets" value={crore(o.net_assets, 0)} sub="Mirrors the real fund's flows" subClass="muted" />
          <Kpi label="Tracking error" value={rf ? pct(rf.tracking_error, 1) : "—"} sub="Against the real fund, annualised" subClass="muted" />
          <Kpi
            label="Investment limits"
            value={o.limits.breach ? `${o.limits.breach} breached` : `${o.limits.total - o.limits.warn} of ${o.limits.total} clear`}
            sub={o.limits.warn ? `${o.limits.warn} close to the limit` : "None close to the limit"}
            subClass={o.limits.breach ? "neg" : o.limits.warn ? "" : "pos"}
          />
        </div>
        <nav className="tabs" aria-label="Sections">
          {TABS.filter((t) => !("ownerOnly" in t) || o.viewer.can_trade).map((t) => (
            <NavLink key={t.id} to={`/p/${pid}/${t.id}`} aria-current={tab === t.id ? "page" : undefined}>
              {t.label}
            </NavLink>
          ))}
        </nav>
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
        {asks.length > 0 && (
          <div className="note note-warn" role="status" style={{ marginTop: 0, marginBottom: 16 }}>
            <b>Compliance asks you to act on {asks.length === 1 ? "one item" : `${asks.length} items`}.</b>
            <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
              {asks.slice(0, 3).map((a) => (
                <li key={`${a.kind}-${a.id}`}>
                  <b>{a.title}</b>: {a.comment} <span className="small">({dateTime(a.at)})</span>
                  {a.kind === "override" && <> <NavLink to={`/p/${pid}/journal`}>Add a note to the journal</NavLink></>}
                </li>
              ))}
            </ul>
          </div>
        )}
        {tab === "overview" && <OverviewTab pid={pid} o={o.data} />}
        {tab === "holdings" && <HoldingsTab pid={pid} />}
        {tab === "liquidity" && <LiquidityTab pid={pid} o={o.data} />}
        {tab === "journal" && <JournalTab pid={pid} owner={o.data.viewer.owner} />}
        {tab === "order" && o.data.viewer.can_trade && <OrderTab pid={pid} o={o.data} />}
      </main>
    </>
  );
}
