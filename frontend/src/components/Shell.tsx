import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { signOut } from "../api/auth";
import { useMe, useOps } from "../api/hooks";
import type { CohortInfo, Me, PublicConfig } from "../api/types";
import { initials } from "../lib/format";
import { applyTheme, storedTheme, type Theme } from "../lib/theme";

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <defs>
        <linearGradient id="lg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#ffc24d" /><stop offset="1" stopColor="#f08a24" /></linearGradient>
      </defs>
      <rect width="28" height="28" rx="7" fill="url(#lg)" />
      <path d="M5 19 L11 12.5 L15.5 15.5 L23 7.5" fill="none" stroke="#1a1204" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5 23 L11 17.5 L15.5 20 L23 13" fill="none" stroke="#1a1204" strokeOpacity=".45" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="1 3.4" />
    </svg>
  );
}

const ICON: Record<string, string> = {
  fm: "M3 17V7m5 10V4m5 13v-7m5 7V9",
  lead: "M4 18h16M6 15l4-5 3 3 5-7",
  comp: "M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6l7-3zm-3 9l2 2 4-4",
  audit: "M7 4h10v16H7zM10 8h4M10 12h4M10 16h2",
  ops: "M12 8a4 4 0 100 8 4 4 0 000-8zm0-5v3m0 12v3m9-9h-3M6 12H3m15.4-6.4l-2.1 2.1M7.7 16.3l-2.1 2.1m12.8 0l-2.1-2.1M7.7 7.7L5.6 5.6",
  admin: "M9 11a3 3 0 100-6 3 3 0 000 6zm-6 9c0-3.3 2.7-6 6-6s6 2.7 6 6m1-9a3 3 0 100-6m2 15c0-2.4-1.2-4.5-3-5.6",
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
      <b>{o.level === "error" ? "Daily run failed" : "Data delayed"}</b> {first?.text}
      {o.problems.length > 1 ? ` (+${o.problems.length - 1})` : ""}
      {canOps && <> <Link to="/ops">Operations</Link></>}
    </div>
  );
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

  const items: { key: string; label: string; to: string; on: boolean }[] = [];
  if (mine) items.push({ key: "fm", label: "My portfolio", to: `/p/${mine.id}/overview`, on: at(`/p/${mine.id}`) });
  if (cohort && has("reviewer", "compliance")) {
    items.push({ key: "lead", label: "Leadership", to: `/review/${cohort.id}`, on: at("/review") || at("/report") || (at("/p/") && !at(`/p/${mine?.id ?? "-"}`)) });
    items.push({ key: "comp", label: "Compliance", to: `/compliance/${cohort.id}`, on: at("/compliance") });
  }
  if (has("compliance", "operator")) items.push({ key: "audit", label: "Audit trail", to: "/audit", on: at("/audit") });
  if (has("operator", "admin")) items.push({ key: "ops", label: "Operations", to: "/ops", on: at("/ops") });
  if (has("admin")) items.push({ key: "admin", label: "Administration", to: "/admin/people", on: at("/admin") });
  const role = m ? (mine ? `${mine.code} · Fund manager` : has("reviewer") ? "Leadership" : has("compliance") ? "Compliance" : has("admin") ? "Programme office" : has("operator") ? "Operations" : "") : "";

  return (
    <div className="app">
      <a href="#main" className="sr-only">Skip to content</a>
      <aside className="side">
        <NavLink to="/" className="brand">
          <Logo />
          <span><b>Shadow</b> Portfolio</span>
        </NavLink>
        <nav aria-label="Views" className="side-nav">
          {items.map((i) => (
            <button key={i.key} type="button" aria-current={i.on ? "page" : undefined} onClick={() => nav(i.to)}>
              <NavIcon k={i.key} />
              <span>{i.label}</span>
            </button>
          ))}
        </nav>
        {cohort && prog && (
          <div className="side-prog" title={`${cohort.name}: day ${prog.day} of ${prog.total}`}>
            <div className="side-cap">Programme</div>
            <div className="pname">{cohort.name}</div>
            <span className="progress" aria-hidden="true"><span style={{ width: `${(100 * prog.day) / prog.total}%` }} /></span>
            <div className="n small">Day {prog.day} / {prog.total}</div>
          </div>
        )}
        {m && (
          <div className="who">
            <span className="avatar" aria-hidden="true">{initials(m.name)}</span>
            <span className="wname"><b>{m.name}</b><span>{role}</span></span>
            <button type="button" className="iconbtn" aria-label={theme === "dark" ? "Use the light theme" : "Use the dark theme"} title={theme === "dark" ? "Light theme" : "Dark theme"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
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
