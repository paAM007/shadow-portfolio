import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { signOut } from "../api/auth";
import { useMe, useOps } from "../api/hooks";
import type { CohortInfo, Me, PublicConfig } from "../api/types";
import { initials } from "../lib/format";

export function Logo() {
  return (
    <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
      <path d="M3 18 L9 11 L14 14 L23 5" fill="none" stroke="#6AA9F0" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3 22 L9 16 L14 19 L23 11" fill="none" stroke="#6AA9F0" strokeOpacity=".45" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="1 4" />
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
      <b>{o.level === "error" ? "The daily run needs action." : "Data needs attention."}</b> {first?.text}
      {o.problems.length > 1 ? ` (and ${o.problems.length - 1} more)` : ""}
      {canOps && <> <Link to="/ops">Open operations</Link></>}
    </div>
  );
}

export function Shell({ cfg }: { cfg: PublicConfig }) {
  const me = useMe();
  const nav = useNavigate();
  const location = useLocation();
  const idle = useIdleLock(cfg.idle_timeout_minutes ?? 15);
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

  return (
    <>
      <a href="#main" className="sr-only">Skip to content</a>
      <header className="appbar">
        <NavLink to="/" className="brand">
          <Logo />
          <span>Shadow Portfolio</span>
        </NavLink>
        {cohort && prog && (
          <div className="programme" title={`${cohort.name}: day ${prog.day} of ${prog.total}`}>
            <span className="pname">{cohort.name}</span>
            <span className="progress" aria-hidden="true">
              <span style={{ width: `${(100 * prog.day) / prog.total}%` }} />
            </span>
            <span className="n">Day {prog.day} of {prog.total}</span>
          </div>
        )}
        {items.length > 1 && (
          <nav aria-label="Views" className="seg">
            {items.map((i) => (
              <button key={i.key} type="button" aria-pressed={i.on} onClick={() => nav(i.to)}>{i.label}</button>
            ))}
          </nav>
        )}
        {m && (
          <div className="who">
            <span className="avatar" aria-hidden="true">{initials(m.name)}</span>
            <span className="wname">{m.name}</span>
            {cfg.auth_mode === "dev" ? (
              <button type="button" className="linkbtn" onClick={() => nav("/signin")}>Switch user</button>
            ) : (
              <button type="button" className="linkbtn" onClick={() => void signOut()}>Sign out</button>
            )}
          </div>
        )}
      </header>
      {m && <Freshness m={m} />}
      {idle.warn && (
        <div className="toast note note-warn" role="alertdialog" aria-live="assertive" aria-label="About to sign out">
          <b>You will be signed out in a minute</b> because nothing has happened for a while.{" "}
          <button type="button" className="btn" style={{ marginLeft: 8 }} onClick={idle.stay}>Stay signed in</button>
        </div>
      )}
      <div id="main">
        <Outlet />
      </div>
    </>
  );
}
