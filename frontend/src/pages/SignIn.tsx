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
  reviewer: "Leadership: league table, every portfolio, attribution and the board report",
  compliance: "Compliance: reviews overrides and breaches, audit trail",
  admin: "Programme office: people, roles and programmes",
  operator: "Operations: daily batch and data feeds",
};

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
      <div className="signin-card">
        <div style={{ display: "flex", alignItems: "center", gap: 10, background: "var(--bar)", color: "var(--bar-text)", margin: "-28px -28px 24px", padding: "14px 28px", borderRadius: "14px 14px 0 0" }}>
          <Logo />
          <span style={{ fontWeight: 600, fontSize: 15 }}>Shadow Portfolio</span>
        </div>
        <h1 style={{ margin: 0, fontSize: 22, letterSpacing: "-0.02em" }}>Sign in</h1>
        {idle && <div className="note note-info" role="status">You were signed out after {idle} minutes without activity. Sign in again to carry on.</div>}
        {cfg.auth_mode === "oidc" ? (
          <>
            <p className="muted">Use your company account.</p>
            <button type="button" className="btn btn-primary" onClick={() => void oidcSignIn()}>Continue with single sign-on</button>
          </>
        ) : (
          <>
            <p className="muted" style={{ marginTop: 6 }}>
              Demo mode with sample data and paper money. Choose who to sign in as.
            </p>
            {err != null && <ErrorBox error={err} />}
            {users.error && <ErrorBox error={users.error} />}
            <h2 style={{ fontSize: 13, fontWeight: 600, margin: "18px 0 0", color: "var(--muted)" }}>Leadership and oversight</h2>
            <div className="people">
              {staff.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
                  <span>
                    <b style={{ display: "block" }}>{u.name}</b>
                    <span className="small muted">{u.roles.map((r) => ROLE_TEXT[r] ?? r).join("; ")}</span>
                  </span>
                </button>
              ))}
            </div>
            <h2 style={{ fontSize: 13, fontWeight: 600, margin: "22px 0 0", color: "var(--muted)" }}>Fund managers running a shadow portfolio</h2>
            <div className="people">
              {managers.map((u) => (
                <button key={u.subject} type="button" className="person" onClick={() => void pick(u.subject)}>
                  <span className="avatar" aria-hidden="true">{initials(u.name)}</span>
                  <span>
                    <b style={{ display: "block" }}>{u.name}</b>
                    <span className="small muted">{u.subject.replace("demo:", "").toUpperCase()}, {u.style}</span>
                  </span>
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </main>
  );
}
