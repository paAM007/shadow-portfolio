import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { devSignIn, oidcSignIn } from "../api/auth";
import type { PublicConfig } from "../api/types";
import { IDLE_FLAG, Logo } from "../components/Shell";
import { ErrorBox } from "../components/ui";
import { initials } from "../lib/format";

interface DemoUser { subject: string; name: string; roles: string[]; style: string | null }

const ROLE_TEXT: Record<string, string> = {
  reviewer: "CIO · Leadership",
  compliance: "Compliance",
  admin: "Programme office",
  operator: "Operations",
};

function HeroChart() {
  // Decorative: two lines pulling apart, the idea of the product at a glance.
  return (
    <svg viewBox="0 0 480 200" className="hero-chart" aria-hidden="true">
      <defs>
        <linearGradient id="hg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#4c8dff" stopOpacity=".35" /><stop offset="1" stopColor="#4c8dff" stopOpacity="0" /></linearGradient>
      </defs>
      {[40, 80, 120, 160].map((y) => <line key={y} x1="0" x2="480" y1={y} y2={y} stroke="currentColor" strokeOpacity=".08" />)}
      <path d="M0 150 C40 140 70 128 100 132 S160 110 190 104 S250 120 280 92 S340 70 370 62 S440 40 480 28 L480 200 L0 200Z" fill="url(#hg)" />
      <path d="M0 150 C40 140 70 128 100 132 S160 110 190 104 S250 120 280 92 S340 70 370 62 S440 40 480 28" fill="none" stroke="#4c8dff" strokeWidth="2.5" />
      <path d="M0 150 C40 146 70 140 100 142 S160 128 190 126 S250 134 280 118 S340 108 370 102 S440 90 480 84" fill="none" stroke="#f5a524" strokeWidth="2" />
      <path d="M0 150 C50 148 90 146 130 144 S200 138 250 136 S330 128 380 124 S450 118 480 116" fill="none" stroke="#8090a6" strokeWidth="1.5" strokeDasharray="5 4" />
    </svg>
  );
}

export function SignIn({ cfg }: { cfg: PublicConfig }) {
  const nav = useNavigate();
  const [err, setErr] = useState<unknown>(null);
  const [idle] = useState(() => sessionStorage.getItem(IDLE_FLAG));
  useEffect(() => sessionStorage.removeItem(IDLE_FLAG), []);
  const users = useQuery({
    queryKey: ["demo-users"],
    queryFn: async () => {
      const r = await fetch("/api/v1/dev/users");
      if (!r.ok) throw new Error("Could not load demo users.");
      return (await r.json()) as DemoUser[];
    },
    enabled: cfg.auth_mode === "dev",
  });

  const pick = async (subject: string) => {
    setErr(null);
    try {
      await devSignIn(subject);
      nav("/", { replace: true });
    } catch (e) {
      setErr(e);
    }
  };

  const staff = (users.data ?? []).filter((u) => !u.style);
  const managers = (users.data ?? []).filter((u) => u.style);

  return (
    <main className="signin">
      <section className="hero">
        <div className="brand"><Logo size={34} /><span><b>Shadow</b> Portfolio</span></div>
        <div>
          <h1>Find the fund managers who beat the fund.</h1>
          <p>Paper portfolios run against your real scheme, with the same flows, costs and SEBI limits.</p>
          <HeroChart />
          <div className="hero-legend"><span className="sw" style={{ background: "#4c8dff" }} />Shadow manager <span className="sw" style={{ background: "#f5a524" }} />Real fund <span className="sw dash" />Index</div>
        </div>
        <div className="hero-foot">Paper money only · every action sealed in an audit trail</div>
      </section>
      <section className="picker">
        <h2>Sign in</h2>
        {idle && <div className="note note-info" role="status">Signed out after {idle} minutes idle.</div>}
        {cfg.auth_mode === "oidc" ? (
          <button type="button" className="btn btn-primary btn-block" style={{ marginTop: 16 }} onClick={() => void oidcSignIn()}>Continue with single sign-on</button>
        ) : (
          <>
            <p className="muted" style={{ margin: "4px 0 0" }}>Demo · pick a person</p>
            {err != null && <ErrorBox error={err} />}
            {users.error && <ErrorBox error={users.error} />}
            <div className="group-h">Leadership and oversight</div>
            <div className="people">
              {staff.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
                  <span>
                    <b>{u.name}</b>
                    <span className="small muted">{u.roles.map((r) => ROLE_TEXT[r] ?? r).join(" · ")}</span>
                  </span>
                </button>
              ))}
            </div>
            <div className="group-h">Fund managers</div>
            <div className="people">
              {managers.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{u.subject.replace("demo:p-", "")}</span>
                  <span>
                    <b>{u.name}</b>
                    <span className="small muted">{u.style}</span>
                  </span>
                </button>
              ))}
            </div>
          </>
        )}
      </section>
    </main>
  );
}
