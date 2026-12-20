import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { signOut } from "../api/auth";
import { useMe, useOps } from "../api/hooks";
import type { CohortInfo, Me, PublicConfig } from "../api/types";
import { initials } from "../lib/format";
import { applyTheme, saveTheme, storedTheme, type Theme } from "../lib/theme";

/** The real fund's line in saffron and its shadow in teal, offset below it. */
export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <rect width="28" height="28" rx="7" style={{ fill: "var(--rail-2)" }} />
      <path d="M5 18.5 L11 12 L15.5 15 L23 7.5" fill="none" stroke="#f0a820" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5 22.5 L11 16 L15.5 19 L23 11.5" fill="none" stroke="#3fc1bf" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const ICON: Record<string, string> = {
  home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
  fm: "M3 17V7m5 10V4m5 13v-7m5 7V9",
  holdings: "M4 6h16M4 12h16M4 18h10",
  order: "M12 5v14M5 12h14",
  cash: "M3 7h18v10H3zM12 9.5a2.5 2.5 0 100 5 2.5 2.5 0 000-5zM6 10v4m12-4v4",
  journal: "M6 3h11a1 1 0 011 1v16H7a2 2 0 01-2-2V4a1 1 0 011-1zm-1 15a2 2 0 012-2h11M9 7h6M9 11h5",
  lead: "M4 18h16M6 15l4-5 3 3 5-7",
  board: "M5 20V10m5 10V4m5 16v-8m5 8V8",
  breach: "M12 3l9 16H3zm0 6v4m0 3v.5",
  report: "M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5",
  comp: "M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6l7-3zm-3 9l2 2 4-4",
  audit: "M7 4h10v16H7zM10 8h4M10 12h4M10 16h2",
  ops: "M12 8a4 4 0 100 8 4 4 0 000-8zm0-5v3m0 12v3m9-9h-3M6 12H3m15.4-6.4l-2.1 2.1M7.7 16.3l-2.1 2.1m12.8 0l-2.1-2.1M7.7 7.7L5.6 5.6",
  admin: "M9 11a3 3 0 100-6 3 3 0 000 6zm-6 9c0-3.3 2.7-6 6-6s6 2.7 6 6m1-9a3 3 0 100-6m2 15c0-2.4-1.2-4.5-3-5.6",
  ai: "M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9z",
  guide: "M12 21a9 9 0 100-18 9 9 0 000 18zm-2.5-11.5a2.5 2.5 0 114 2c-.9.6-1.5 1.1-1.5 2.5m0 3v.5",
};

function NavIcon({ k }: { k: string }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <path d={ICON[k] ?? ICON.fm} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function dayOf(start: string, end: string, last: string | null) {
  const s = Date.parse(start), e = Date.parse(end), l = Date.parse(last ?? start);
  const total = Math.max(1, Math.round((e - s) / 864e5));
  const day = Math.min(total, Math.max(0, Math.round((l - s) / 864e5)));
  return { day, total };
}

/** The programme a person is working in: their own, else the running one, else the latest. */
export function currentCohort(m: Me | undefined): CohortInfo | undefined {
  if (!m) return undefined;
  const mine = m.portfolios[0]?.cohort_id;
  const order = { active: 0, closed: 1, draft: 2 } as const;
  return (
    m.cohorts.find((c) => c.id === mine) ??
    [...m.cohorts].sort((a, b) => order[a.status] - order[b.status] || b.start_date.localeCompare(a.start_date))[0]
  );
}

export const IDLE_FLAG = "shadowpf.idleSignedOut";

/** Signs the user out after a period without input, with a minute's warning. Required by the AMC's access policy. */
function useIdleLock(minutes: number) {
  const [warn, setWarn] = useState(false);
  const last = useRef(Date.now());
  useEffect(() => {
    const limit = minutes * 60_000;
    const bump = () => {
      last.current = Date.now();
    };
    const events = ["pointerdown", "keydown", "wheel", "touchstart", "mousemove"] as const;
    events.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const t = window.setInterval(() => {
      const idle = Date.now() - last.current;
      if (idle >= limit) {
        sessionStorage.setItem(IDLE_FLAG, String(minutes));
        void signOut();
      } else {
        setWarn(idle >= limit - 60_000);
      }
    }, 5_000);
    return () => {
      events.forEach((e) => window.removeEventListener(e, bump));
      window.clearInterval(t);
    };
  }, [minutes]);
  return { warn, stay: () => { last.current = Date.now(); setWarn(false); } };
}

function Freshness({ m }: { m: Me }) {
  const staff = m.roles.some((r) => r !== "participant");
  const ops = useOps(staff);
  const canOps = m.roles.some((r) => r === "operator" || r === "admin");
  const o = ops.data;
  if (!o || o.level === "ok") return null;
  const first = o.problems.find((p) => p.severity === "error") ?? o.problems[0];
  return (
    <div className={`banner ${o.level === "error" ? "banner-bad" : "banner-warn"}`} role="status">
      <b>{o.level === "error" ? "The daily run failed." : "Data is delayed."}</b> {first?.text}
      {o.problems.length > 1 ? ` (+${o.problems.length - 1})` : ""}
      {canOps && <> <Link to="/ops">Operations</Link></>}
    </div>
  );
}

/** On a phone the sections scroll sideways: keep the current one in view. */
function scrollIntoNav(el: HTMLAnchorElement | null) {
  if (el && window.matchMedia("(max-width: 760px)").matches) el.scrollIntoView({ block: "nearest", inline: "center" });
}

export function Shell({ cfg }: { cfg: PublicConfig }) {
  const me = useMe();
  const nav = useNavigate();
  const location = useLocation();
  const idle = useIdleLock(cfg.idle_timeout_minutes ?? 15);
  const [theme, setTheme] = useState<Theme>(storedTheme);
  useEffect(() => applyTheme(theme), [theme]);
  const m = me.data;
  const cohort = currentCohort(m);
  const prog = cohort ? dayOf(cohort.start_date, cohort.end_date, cohort.last_run_date) : null;
  const has = (...r: string[]) => !!m?.roles.some((x) => r.includes(x));
  const mine = m?.portfolios[0];
  const at = (p: string) => location.pathname.startsWith(p);

  type Item = { key: string; label: string; to: string; on: boolean };
  const groups: { title?: string; items: Item[] }[] = [];
  const path = location.pathname;
  if (mine) {
    const base = `/p/${mine.id}`;
    const tab = path.startsWith(base) ? path.slice(base.length + 1) || "overview" : "";
    groups.push({ title: m && m.roles.length > 1 ? "My portfolio" : undefined, items: [
      { key: "home", label: "Overview", to: `${base}/overview`, on: tab === "overview" },
      { key: "holdings", label: "Holdings", to: `${base}/holdings`, on: tab === "holdings" },
      { key: "order", label: "New order", to: `${base}/order`, on: tab === "order" },
      { key: "cash", label: "Cash and liquidity", to: `${base}/liquidity`, on: tab === "liquidity" },
      { key: "journal", label: "Decision journal", to: `${base}/journal`, on: tab === "journal" },
    ] });
  }
  if (cohort && has("reviewer", "compliance")) {
    const r = `/review/${cohort.id}`;
    const lead: Item[] = [];
    if (has("reviewer")) lead.push({ key: "home", label: "Overview", to: r, on: path === r });
    lead.push({ key: "board", label: "Leaderboard", to: `${r}/leaderboard`, on: at(`${r}/leaderboard`) || (at("/p/") && !at(`/p/${mine?.id ?? "-"}`)) });
    lead.push({ key: "breach", label: "Limit breaches", to: `${r}/breaches`, on: at(`${r}/breaches`) });
    const comp: Item = { key: "comp", label: has("compliance") ? "Decisions to make" : "Compliance", to: `/compliance/${cohort.id}`, on: at("/compliance") };
    if (has("compliance")) lead.unshift(comp); else lead.push(comp);
    if (has("reviewer")) lead.push({ key: "report", label: "Board report", to: `/report/${cohort.id}`, on: at("/report") });
    groups.push({ title: mine ? "Programme" : undefined, items: lead });
  }
  const admin: Item[] = [];
  if (has("compliance", "operator")) admin.push({ key: "audit", label: "Audit trail", to: "/audit", on: at("/audit") });
  if (has("operator", "admin")) admin.push({ key: "ops", label: "Operations", to: "/ops", on: at("/ops") });
  if (has("admin")) {
    admin.push({ key: "admin", label: "People and roles", to: "/admin/people", on: at("/admin/people") });
    admin.push({ key: "lead", label: "Programmes", to: "/admin/programmes", on: at("/admin/programmes") });
    admin.push({ key: "ai", label: "AI summaries", to: "/admin/ai", on: at("/admin/ai") });
  }
  if (admin.length) groups.push({ title: groups.length ? "Oversight" : undefined, items: admin });
  groups.push({ title: undefined, items: [{ key: "guide", label: "How it works", to: "/guide", on: at("/guide") }] });
  const role = m ? (mine ? `${mine.code}, fund manager` : has("reviewer") ? "Leadership" : has("compliance") ? "Compliance" : has("admin") ? "Programme office" : has("operator") ? "Operations" : "") : "";

  return (
    <div className="app">
      <a href="#main" className="sr-only">Skip to content</a>
      <aside className="side">
        <NavLink to="/" className="brand">
          <Logo />
          <span><b>Shadow Portfolio</b></span>
        </NavLink>
        <nav aria-label="Sections" className="side-nav">
          {groups.map((g, gi) => (
            <div key={gi} className={`nav-group${gi === groups.length - 1 ? " nav-help" : ""}`} role="group" aria-label={g.title}>
              {g.title && <div className="nav-h">{g.title}</div>}
              {g.items.map((i) => (
                <Link key={i.key + i.to} to={i.to} aria-current={i.on ? "page" : undefined} title={i.label} ref={i.on ? scrollIntoNav : undefined}>
                  <NavIcon k={i.key} />
                  <span>{i.label}</span>
                </Link>
              ))}
            </div>
          ))}
        </nav>
        {cohort && prog && (
          <div className="side-prog" title={`${cohort.name}: day ${prog.day} of ${prog.total}`}>
            <div className="side-cap">Programme</div>
            <div className="pname">{cohort.name}</div>
            <span className="progress" aria-hidden="true"><span style={{ width: `${(100 * prog.day) / prog.total}%` }} /></span>
            <div className="n small">Day {prog.day} of {prog.total}</div>
          </div>
        )}
        {m && (
          <div className="who">
            <span className="avatar" aria-hidden="true">{initials(m.name)}</span>
            <span className="wname"><b>{m.name}</b><span>{role}</span></span>
            <button type="button" className="iconbtn" aria-label={theme === "dark" ? "Use the light theme" : "Use the dark theme"} title={theme === "dark" ? "Light theme" : "Dark theme"} onClick={() => {
                const next = theme === "dark" ? "light" : "dark";
                saveTheme(next);
                setTheme(next);
              }}>
              <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                {theme === "dark" ? <path d="M12 4V2m0 20v-2m8-8h2M2 12h2m13.7-5.7l1.4-1.4M4.9 19.1l1.4-1.4m0-11.4L4.9 4.9m14.2 14.2l-1.4-1.4M12 7a5 5 0 100 10 5 5 0 000-10z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /> : <path d="M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />}
              </svg>
            </button>
            {cfg.auth_mode === "dev" ? (
              <button type="button" className="iconbtn" aria-label="Switch user" title="Switch user" onClick={() => nav("/signin")}>
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
              </button>
            ) : (
              <button type="button" className="iconbtn" aria-label="Sign out" title="Sign out" onClick={() => void signOut()}>
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
              </button>
            )}
          </div>
        )}
      </aside>
      <div className="main-col">
        {cfg.auth_mode === "dev" && (
          <div className="banner banner-demo" role="note">
            <b>Demo mode.</b> Anyone can sign in as anyone, without a password. Use made-up data only; a real deployment signs in through single sign-on.
          </div>
        )}
        {m && <Freshness m={m} />}
        {idle.warn && (
          <div className="toast note note-warn" role="alertdialog" aria-live="assertive" aria-label="About to sign out">
            <b>Signing out in 1 minute</b> (no activity).{" "}
            <button type="button" className="btn" style={{ marginLeft: 8 }} onClick={idle.stay}>Stay signed in</button>
          </div>
        )}
        <div id="main" key={theme}>
          <Outlet />
        </div>
      </div>
    </div>
  );
}
