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
  reviewer: "Chief investment officer",
  compliance: "Compliance",
  admin: "Programme office",
  operator: "Operations",
};

function HeroChart() {
  // Decorative: the real fund (saffron), a shadow manager pulling ahead of it (teal) and the index (dashed).
  return (
    <svg viewBox="0 0 480 190" className="hero-chart" aria-hidden="true">
      {[38, 76, 114, 152].map((y) => <line key={y} x1="0" x2="480" y1={y} y2={y} stroke="#ffffff" strokeOpacity=".07" />)}
      <path d="M0 150 C40 140 70 128 100 132 S160 110 190 104 S250 120 280 92 S340 70 370 62 S440 40 480 28" fill="none" stroke="#3fc1bf" strokeWidth="2.6" />
      <path d="M0 150 C40 146 70 140 100 142 S160 128 190 126 S250 134 280 118 S340 108 370 102 S440 90 480 84" fill="none" stroke="#f0a820" strokeWidth="2.2" />
      <path d="M0 150 C50 148 90 146 130 144 S200 138 250 136 S330 128 380 124 S450 118 480 116" fill="none" stroke="#9aa6bd" strokeWidth="1.5" strokeDasharray="5 4" />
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
    // A first start loads the demo in the background: check again until its people exist.
    refetchInterval: (q) => (q.state.data && q.state.data.length === 0 ? 5000 : false),
  });
  const loading = users.data?.length === 0;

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
        <div className="brand"><Logo size={34} /><span><b>Shadow Portfolio</b></span></div>
        <div>
          <h1>Who would have run the fund better?</h1>
          <p>Each candidate runs a paper copy of a live scheme for a year, with its money, investor flows, costs and SEBI limits. Then you judge them on evidence.</p>
          <HeroChart />
          <div className="hero-legend">
            <span><span className="sw" style={{ background: "#3fc1bf" }} />A shadow manager</span>
            <span><span className="sw" style={{ background: "#f0a820" }} />The real fund</span>
            <span><span className="sw dash" />The index</span>
          </div>
        </div>
        <div className="hero-foot">Paper money only. Every action is sealed in an audit trail. Not affiliated with or endorsed by any fund house; the demo fund is an example from public data, not investment advice.</div>
      </section>
      <section className="picker">
        <h2>Sign in</h2>
        {idle && <div className="note note-info" role="status">Signed out after {idle} minutes idle.</div>}
        {cfg.auth_mode === "oidc" ? (
          <button type="button" className="btn btn-primary btn-block" style={{ marginTop: 16 }} onClick={() => void oidcSignIn()}>Continue with single sign-on</button>
        ) : (
          <>
            <p>This is a demo. Choose who to sign in as.</p>
            {err != null && <ErrorBox error={err} />}
            {users.error && <ErrorBox error={users.error} />}
            {loading && (
              <div className="note note-info" role="status">
                The demo programme is still loading a year of market data. The first start takes a few minutes; the people to sign in as appear here by themselves.
              </div>
            )}
            {!loading && <>
            <h3 className="group-h">Leadership and oversight</h3>
            <div className="people">
              {staff.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
                  <span>
                    <b>{u.name}</b>
                    <span className="small muted">{u.roles.map((r) => ROLE_TEXT[r] ?? r).join(", ")}</span>
                  </span>
                </button>
              ))}
            </div>
            <h3 className="group-h">Fund managers</h3>
            <div className="people">
              {managers.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
                  <span>
                    <b>{u.name}</b>
                    <span className="small muted">{u.style}</span>
                  </span>
                </button>
              ))}
            </div>
            </>}
          </>
        )}
      </section>
    </main>
  );
}
