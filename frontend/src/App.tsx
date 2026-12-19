import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { completeOidcSignIn, getToken, loadConfig, onAuthChange } from "./api/auth";
import { useMe } from "./api/hooks";
import type { PublicConfig } from "./api/types";
import { currentCohort, Shell } from "./components/Shell";
import { ErrorBox, Loading } from "./components/ui";
import { AdminPage } from "./pages/Admin";
import { AuditPage } from "./pages/Audit";
import { CompliancePage } from "./pages/Compliance";
import { GuidePage } from "./pages/Guide";
import { OpsPage } from "./pages/Ops";
import { PortfolioPage } from "./pages/Portfolio";
import { ReportPage } from "./pages/Report";
import { ReviewPage } from "./pages/Review";
import { SignIn } from "./pages/SignIn";

function useSignedIn(): boolean | null {
  const [state, setState] = useState<boolean | null>(null);
  const qc = useQueryClient();
  useEffect(() => {
    const check = () => getToken().then((t) => setState(!!t));
    const off = onAuthChange(() => {
      qc.clear();
      void check();
    });
    void check();
    return () => {
      off();
    };
  }, [qc]);
  return state;
}

function Callback() {
  const nav = useNavigate();
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    completeOidcSignIn().then((to) => nav(to.startsWith("/") ? to : "/", { replace: true }), setErr);
  }, [nav]);
  return err ? <div className="page"><ErrorBox error={err} /></div> : <div className="page"><Loading /></div>;
}

function Home() {
  const me = useMe();
  if (me.isLoading) return <div className="page"><Loading /></div>;
  if (me.error || !me.data) return <div className="page"><ErrorBox error={me.error} /></div>;
  const m = me.data;
  const cohort = currentCohort(m);
  const has = (r: string) => m.roles.includes(r as never);
  if (m.portfolios[0]) return <Navigate to={`/p/${m.portfolios[0].id}/overview`} replace />;
  if (cohort && has("reviewer")) return <Navigate to={`/review/${cohort.id}`} replace />;
  if (cohort && has("compliance")) return <Navigate to={`/compliance/${cohort.id}`} replace />;
  if (has("admin")) return <Navigate to="/admin/people" replace />;
  if (has("operator")) return <Navigate to="/ops" replace />;
  if (has("compliance")) return <Navigate to="/audit" replace />;
  return (
    <div className="page">
      <div className="note note-info">
        You are signed in as {m.name}, but no programme or role is assigned to you yet. Ask the programme office to add you.
      </div>
    </div>
  );
}

export function App() {
  const [cfg, setCfg] = useState<PublicConfig | null>(null);
  const [cfgErr, setCfgErr] = useState<unknown>(null);
  useEffect(() => {
    loadConfig().then((c) => {
      document.documentElement.dataset.brand = c.brand ?? "ink";
      setCfg(c);
    }, setCfgErr);
  }, []);
  const signedIn = useSignedIn();

  if (cfgErr) return <div className="page"><ErrorBox error={cfgErr} /></div>;
  if (!cfg || signedIn === null) return null;
  return (
    <Routes>
      <Route path="/auth/callback" element={<Callback />} />
      <Route path="/signin" element={signedIn && cfg.auth_mode === "oidc" ? <Navigate to="/" replace /> : <SignIn cfg={cfg} />} />
      {signedIn ? (
        <Route element={<Shell cfg={cfg} />}>
          <Route index element={<Home />} />
          <Route path="/p/:pid/:tab?" element={<PortfolioPage />} />
          <Route path="/review/:cid/:view?" element={<ReviewPage />} />
          <Route path="/guide" element={<GuidePage />} />
          <Route path="/report/:cid" element={<ReportPage />} />
          <Route path="/compliance/:cid" element={<CompliancePage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/ops" element={<OpsPage />} />
          <Route path="/admin" element={<Navigate to="/admin/people" replace />} />
          <Route path="/admin/:section/:cid?" element={<AdminPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      ) : (
        <Route path="*" element={<Navigate to="/signin" replace />} />
      )}
    </Routes>
  );
}
