import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { signOut } from "../api/auth";
import { useMe } from "../api/hooks";
import type { PublicConfig } from "../api/types";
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

export function Shell({ cfg }: { cfg: PublicConfig }) {
  const me = useMe();
  const nav = useNavigate();
  const location = useLocation();
  const m = me.data;
  const cohort = m?.cohorts[0];
  const prog = cohort ? dayOf(cohort.start_date, cohort.end_date, cohort.last_run_date) : null;
  const canReview = m?.roles.some((r) => r === "reviewer" || r === "compliance");
  const canAudit = m?.roles.some((r) => r === "compliance" || r === "operator");
  const mine = m?.portfolios[0];

  return (
    <>
      <a href="#main" className="sr-only">Skip to content</a>
      <header className="appbar">
        <NavLink to="/" className="brand">
          <Logo />
          Shadow Portfolio
        </NavLink>
        {cohort && prog && (
          <div className="programme">
            <span style={{ color: "var(--bar-text)", fontWeight: 500 }}>{cohort.name}</span>
            <span className="progress" aria-hidden="true">
              <span style={{ width: `${(100 * prog.day) / prog.total}%` }} />
            </span>
            <span className="n">Day {prog.day} of {prog.total}</span>
          </div>
        )}
        <nav aria-label="Views" className="seg" style={{ marginLeft: "auto" }}>
          {mine && (
            <button type="button" aria-pressed={location.pathname.startsWith("/p/")} onClick={() => nav(`/p/${mine.id}/overview`)}>
              Fund manager
            </button>
          )}
          {canReview && cohort && (
            <button type="button" aria-pressed={location.pathname.startsWith("/review")} onClick={() => nav(`/review/${cohort.id}`)}>
              Leadership
            </button>
          )}
          {canAudit && (
            <button type="button" aria-pressed={location.pathname.startsWith("/audit")} onClick={() => nav("/audit")}>
              Audit
            </button>
          )}
        </nav>
        {m && (
          <div className="who">
            <span className="avatar" aria-hidden="true">{initials(m.name)}</span>
            <span>{m.name}</span>
            {cfg.auth_mode === "dev" ? (
              <button type="button" className="linkbtn" onClick={() => nav("/signin")}>Switch demo user</button>
            ) : (
              <button type="button" className="linkbtn" onClick={() => void signOut()}>Sign out</button>
            )}
          </div>
        )}
      </header>
      <div id="main">
        <Outlet />
      </div>
    </>
  );
}
