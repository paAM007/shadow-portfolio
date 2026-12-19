import { useState } from "react";
import { Link } from "react-router-dom";
import { useMe } from "../api/hooks";
import { currentCohort } from "./Shell";

export type WelcomeKind = "manager" | "leadership" | "compliance" | "operations" | "admin";

const KEY = "shadowpf.welcomed.";

/** A first-visit orientation: what this screen is for and the three things to do first. Dismissed per person and role. */
export function Welcome({ kind }: { kind: WelcomeKind }) {
  const me = useMe();
  const m = me.data;
  const id = `${KEY}${kind}.${m?.subject ?? ""}`;
  const [shown, setShown] = useState(() => {
    try {
      return localStorage.getItem(id) !== "1";
    } catch {
      return true;
    }
  });
  if (!m || !shown) return null;
  const cohort = currentCohort(m);
  const pid = m.portfolios[0]?.id;
  const cid = cohort?.id ?? "";
  const first = /office|operations|team|desk/i.test(m.name) ? m.name : m.name.split(" ")[0];
  const close = () => {
    try {
      localStorage.setItem(id, "1");
    } catch {
      /* private mode: it shows again next time */
    }
    setShown(false);
  };

  const content: Record<WelcomeKind, { lead: string; steps: [string, string, string][] }> = {
    manager: {
      lead: "You run a paper copy of a live fund: the same money, the same investor flows, the same costs and SEBI limits. Leadership compares your results with the real fund manager's.",
      steps: [
        ["See where you stand", "The headline above says how far ahead of or behind the real fund you are.", `/p/${pid}/overview`],
        ["Place an order", "Pick a stock or bond, size it, and write why. It fills at today's closing price.", `/p/${pid}/order`],
        ["Keep your journal current", "Compliance reads it. Answer their questions there.", `/p/${pid}/journal`],
      ],
    },
    leadership: {
      lead: "Every manager here runs a paper copy of the real fund. This page tells you who would have done better, and whether the lead is large enough to trust yet.",
      steps: [
        ["Read the headline", "It names the leader and says whether anyone is clearly ahead.", `/review/${cid}`],
        ["Open the leaderboard", "Select a manager to see where their difference came from, and record your call: hire, shortlist, watch or not now.", `/review/${cid}/leaderboard`],
        ["Take it to the board", "The board report is a one-page summary you can print.", `/report/${cid}`],
      ],
    },
    compliance: {
      lead: "Each time a manager overrides a house limit or breaches one, it lands here for a recorded decision. Decisions are due within the deadline shown above.",
      steps: [
        ["Open the oldest item", "Late items are marked in red.", `/compliance/${cid}`],
        ["Decide and give a reason", "Accept, ask the manager for action, or escalate to the CIO.", `/compliance/${cid}`],
        ["Check the breaches", "Every open limit breach and the date it must be cured by.", `/review/${cid}/breaches`],
      ],
    },
    operations: {
      lead: "The platform loads market prices and strikes every NAV each evening after the close. This page tells you whether that happened.",
      steps: [
        ["Check the headline", "It says whether everything is up to date.", "/ops"],
        ["Look at the data feeds", "Each source shows the last date it loaded.", "/ops"],
        ["Check the audit trail", "Every run and change is recorded and tamper-evident.", "/audit"],
      ],
    },
    admin: {
      lead: "You add people, give them roles, and set up programmes. You do not see results.",
      steps: [
        ["Add people", "Give each person a role: manager, leadership, compliance or operations.", "/admin/people"],
        ["Set up a programme", "Pick the scheme to shadow, the dates and the house limits.", "/admin/programmes"],
        ["Assign managers", "Each manager gets one portfolio in the programme.", "/admin/programmes"],
      ],
    },
  };
  const c = content[kind];
  return (
    <section className="welcome" aria-labelledby="welcome-h">
      <div className="welcome-top">
        <div>
          <h2 id="welcome-h">Welcome, {first}.</h2>
          <p>{c.lead}</p>
        </div>
        <button type="button" className="btn" onClick={close}>Got it</button>
      </div>
      <ol className="steps">
        {c.steps.map(([t, d, to]) => (
          <li key={t}>
            <Link to={to}><b>{t}</b></Link>
            <span>{d}</span>
          </li>
        ))}
      </ol>
      <p className="small muted" style={{ margin: "12px 0 0" }}>
        New to the terms? <Link to="/guide">How it works</Link> explains each one in plain English.
      </p>
    </section>
  );
}
