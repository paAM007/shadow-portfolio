import { Welcome } from "../components/Welcome";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, del, patch, post } from "../api/client";
import { useAdminCohort, useAdminCohorts, useAdminUsers, useMe, useSchemes } from "../api/hooks";
import type { AdminCohort, AdminUser, AiStatus, Role } from "../api/types";
import { ErrorBox, Loading, Panel, Seg } from "../components/ui";
import { date, dateTime } from "../lib/format";

const ROLES: { value: Role; label: string; hint: string }[] = [
  { value: "participant", label: "Fund manager", hint: "Runs a shadow portfolio in a programme" },
  { value: "reviewer", label: "Leadership", hint: "Sees the league table and every portfolio (CEO, CIO, board)" },
  { value: "compliance", label: "Compliance", hint: "Reviews overrides and breaches; reads the audit trail" },
  { value: "operator", label: "Operations", hint: "Runs the daily batch and watches data feeds" },
  { value: "admin", label: "Programme admin", hint: "Sets up people and programmes; never sees results" },
];
const roleLabel = (r: string) => ROLES.find((x) => x.value === r)?.label ?? r;
const VIS_FUND = { none: "Hidden", mix: "Asset mix only", holdings: "Full holdings" } as const;
const VIS_REVIEW = { live: "Live", monthly: "Month-ends only", end: "At the end only" } as const;

function useWrite<T>(fn: (v: T) => Promise<unknown>, keys: string[][]) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => keys.forEach((k) => void qc.invalidateQueries({ queryKey: k })) });
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="label" style={{ display: "block" }}>
      {label}
      {children}
      {hint && <div className="hint">{hint}</div>}
    </label>
  );
}

// ------------------------------------------------------------------ AI summaries
function AiSettings() {
  const qc = useQueryClient();
  const st = useQuery({ queryKey: ["admin", "ai"], queryFn: () => api<AiStatus>("/admin/ai") });
  const [key, setKey] = useState("");
  const done = (s: AiStatus) => {
    qc.setQueryData(["admin", "ai"], s);
    void qc.invalidateQueries({ queryKey: ["config"] });
    setKey("");
  };
  const save = useMutation({ mutationFn: () => api<AiStatus>("/admin/ai", { method: "PUT", body: JSON.stringify({ api_key: key.trim() }) }), onSuccess: done });
  const remove = useMutation({ mutationFn: () => del<AiStatus>("/admin/ai"), onSuccess: done });
  const valid = /^sk-ant-[A-Za-z0-9_-]{14,}$/.test(key.trim());
  const s = st.data;
  return (
    <Panel
      title="AI summaries"
      info="Lets the managers, leadership and compliance ask AI to summarise the reasoning in a manager's decision journal. Off until a key is added."
      sub={s ? (s.enabled ? `On. Key ending ${s.hint ?? "(hidden)"}, model ${s.model}.` : "Off. No AI key has been added.") : undefined}
    >
      {st.error ? <ErrorBox error={st.error} /> : !s ? <Loading rows={1} /> : s.store !== "vault" ? (
        <div className="note note-info">This installation keeps secrets in files managed by your platform team, so the key is set there, not here.</div>
      ) : (
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            if (valid) save.mutate();
          }}
          style={{ display: "grid", gap: 12, maxWidth: 560 }}
        >
          <Field label={s.enabled ? "Replace the Anthropic API key" : "Anthropic API key"} hint="Stored only in the secrets vault. Nobody can read it back from here, and every change is in the audit trail.">
            <input className="field" type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder="sk-ant-…" aria-invalid={key.length > 0 && !valid} />
          </Field>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button type="submit" className="btn btn-primary" disabled={!valid || save.isPending}>{save.isPending ? "Saving" : s.enabled ? "Replace key" : "Turn on AI summaries"}</button>
            {s.enabled && (
              <button type="button" className="btn" disabled={remove.isPending} onClick={() => { if (window.confirm("Turn off AI summaries and delete the key from the vault?")) remove.mutate(); }}>
                Turn off and delete key
              </button>
            )}
          </div>
          {(save.error || remove.error) && <ErrorBox error={save.error ?? remove.error} />}
        </form>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ people
function AddPerson({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ subject: "", name: "", email: "" });
  const [roles, setRoles] = useState<Role[]>([]);
  const m = useWrite(() => post("/admin/users", { subject: f.subject.trim(), name: f.name.trim(), email: f.email.trim() || null, roles }), [["admin", "users"]]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate(undefined, { onSuccess: onDone });
  };
  return (
    <form onSubmit={submit} className="panel" style={{ background: "var(--panel-2)", marginTop: 12 }}>
      <div className="form-grid">
        <Field label="Full name"><input className="field" required maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Work email"><input className="field" type="email" maxLength={320} value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        <Field label="Sign-in id" hint="The identity provider's subject for this person, as your IT team gives it">
          <input className="field" required maxLength={255} value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} />
        </Field>
      </div>
      <fieldset className="roles">
        <legend className="label">Roles</legend>
        {ROLES.map((r) => (
          <label key={r.value} className="check">
            <input type="checkbox" checked={roles.includes(r.value)} onChange={(e) => setRoles(e.target.checked ? [...roles, r.value] : roles.filter((x) => x !== r.value))} />
            <span><b>{r.label}</b> <span className="muted small">{r.hint}</span></span>
          </label>
        ))}
      </fieldset>
      {m.error ? <ErrorBox error={m.error} /> : null}
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <button type="submit" className="btn btn-primary" disabled={m.isPending}>Add person</button>
        <button type="button" className="btn" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

function RolesCell({ u, self }: { u: AdminUser; self: boolean }) {
  const keys = [["admin", "users"]];
  const grant = useWrite((role: Role) => post(`/admin/users/${u.id}/roles`, { role }), keys);
  const revoke = useWrite((role: Role) => del(`/admin/users/${u.id}/roles/${role}`), keys);
  const missing = ROLES.filter((r) => !u.roles.includes(r.value));
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
      {u.roles.map((r) => (
        <span key={r} className="tag tag-neutral">
          {roleLabel(r)}
          {!(self && r === "admin") && (
            <button type="button" className="chip-x" aria-label={`Remove ${roleLabel(r)} from ${u.name}`} disabled={revoke.isPending}
              onClick={() => { if (window.confirm(`Remove the ${roleLabel(r)} role from ${u.name}? It is recorded in the audit trail.`)) revoke.mutate(r); }}>×</button>
          )}
        </span>
      ))}
      {missing.length > 0 && (
        <select className="field mini" aria-label={`Give ${u.name} a role`} value="" disabled={grant.isPending} onChange={(e) => e.target.value && grant.mutate(e.target.value as Role)}>
          <option value="">Add role</option>
          {missing.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
      )}
      {(grant.error || revoke.error) ? <ErrorBox error={grant.error ?? revoke.error} /> : null}
    </div>
  );
}

function People() {
  const users = useAdminUsers();
  const me = useMe();
  const [adding, setAdding] = useState(false);
  const [q, setQ] = useState("");
  if (users.isLoading) return <Loading rows={1} />;
  if (users.error || !users.data) return <ErrorBox error={users.error} />;
  const needle = q.trim().toLowerCase();
  const list = users.data.filter((u) => !needle || `${u.name} ${u.email ?? ""} ${u.subject}`.toLowerCase().includes(needle));
  return (
    <Panel flush title="People" sub={`${users.data.length} people`} info="Every change is recorded in the audit trail."
      right={<div style={{ display: "flex", gap: 8 }}><input className="field" style={{ marginTop: 0, width: 220 }} placeholder="Search people" aria-label="Search people" value={q} onChange={(e) => setQ(e.target.value)} /><button type="button" className="btn btn-primary" onClick={() => setAdding(true)} disabled={adding}>Add person</button></div>}>
      {adding && <div style={{ padding: "0 16px 16px" }}><AddPerson onDone={() => setAdding(false)} /></div>}
      <div className="scroll-x">
        <table className="t">
          <thead><tr><th scope="col">Name</th><th scope="col" className="l">Email</th><th scope="col" className="l">Roles</th><th scope="col" className="l">Last seen</th></tr></thead>
          <tbody>
            {list.map((u) => (
              <tr key={u.id}>
                <th scope="row">{u.name}<div className="small muted mono">{u.subject}</div></th>
                <td className="l">{u.email ?? <span className="muted">—</span>}</td>
                <td className="l" style={{ whiteSpace: "normal" }}><RolesCell u={u} self={u.id === me.data?.id} /></td>
                <td className="l n">{u.last_seen_at ? dateTime(u.last_seen_at) : <span className="muted">Never</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

// ------------------------------------------------------------------ programmes
function NewProgramme({ onDone }: { onDone: (id: string) => void }) {
  const schemes = useSchemes();
  const [f, setF] = useState({ scheme_id: "", name: "", start_date: "", end_date: "", start_mode: "copy", real_fund_visibility: "mix", reviewer_visibility: "live" });
  const m = useWrite((b: typeof f) => post<{ id: string }>("/admin/cohorts", b), [["admin", "cohorts"], ["me"]]);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <form className="panel" style={{ background: "var(--panel-2)" }} onSubmit={(e) => { e.preventDefault(); m.mutate({ ...f, scheme_id: f.scheme_id || schemes.data?.[0]?.id || "" }, { onSuccess: (r) => onDone((r as { id: string }).id) }); }}>
      <div className="form-grid">
        <Field label="Name"><input className="field" required minLength={3} maxLength={200} value={f.name} onChange={set("name")} placeholder="Flexi Cap shadow programme 2027" /></Field>
        <Field label="Scheme to shadow">
          <select className="field" value={f.scheme_id || schemes.data?.[0]?.id || ""} onChange={set("scheme_id")}>
            {(schemes.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name} (vs {s.benchmark})</option>)}
          </select>
        </Field>
        <Field label="Starts"><input className="field" type="date" required value={f.start_date} onChange={set("start_date")} /></Field>
        <Field label="Ends" hint="At least a year after the start, so results mean something"><input className="field" type="date" required value={f.end_date} onChange={set("end_date")} /></Field>
        <Field label="Fund managers start from">
          <select className="field" value={f.start_mode} onChange={set("start_mode")}>
            <option value="copy">A copy of the real fund</option>
            <option value="cash">All cash</option>
          </select>
        </Field>
        <Field label="Fund managers see the real fund's">
          <select className="field" value={f.real_fund_visibility} onChange={set("real_fund_visibility")}>
            {Object.entries(VIS_FUND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </Field>
        <Field label="Leadership sees results">
          <select className="field" value={f.reviewer_visibility} onChange={set("reviewer_visibility")}>
            {Object.entries(VIS_REVIEW).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </Field>
      </div>
      {m.error ? <ErrorBox error={m.error} /> : null}
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <button type="submit" className="btn btn-primary" disabled={m.isPending}>Create draft programme</button>
      </div>
    </form>
  );
}

function ProgrammeDetail({ id }: { id: string }) {
  const d = useAdminCohort(id);
  const users = useAdminUsers();
  const keys = [["admin", "cohorts"], ["me"], ["ops"]];
  const [who, setWho] = useState("");
  const [label, setLabel] = useState("");
  const add = useWrite(() => post(`/admin/cohorts/${id}/participants`, { user_id: who, display_name: label.trim() || "Shadow portfolio" }), keys);
  const start = useWrite(() => post(`/admin/cohorts/${id}/start`, {}), keys);
  const change = useWrite((b: Record<string, string>) => patch(`/admin/cohorts/${id}`, b), keys);
  if (d.isLoading) return <Loading rows={1} />;
  if (d.error || !d.data) return <ErrorBox error={d.error} />;
  const c = d.data;
  const inIt = new Set(c.portfolios.map((p) => p.user_id));
  const candidates = (users.data ?? []).filter((u) => !inIt.has(u.id));
  const final = c.status === "closed";
  return (
    <div className="grid">
      <Panel className="s5" title="Settings" sub={`${date(c.start_date)} to ${date(c.end_date)}, starts as ${c.start_mode === "copy" ? "fund copy" : "cash"}`}
        right={<span className={`tag ${c.status === "active" ? "tag-good" : c.status === "draft" ? "tag-warn" : "tag-neutral"}`}>{c.status === "draft" ? "Draft" : c.status === "active" ? "Running" : "Closed"}</span>}>
        <div style={{ display: "grid", gap: 12, marginTop: 12 }}>
          <Field label="Fund managers see the real fund's" hint="Changes apply from the next page load and are recorded in the audit trail">
            <select className="field" disabled={final || change.isPending} value={c.real_fund_visibility} onChange={(e) => change.mutate({ real_fund_visibility: e.target.value })}>
              {Object.entries(VIS_FUND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </Field>
          <Field label="Leadership sees results">
            <select className="field" disabled={final || change.isPending} value={c.reviewer_visibility} onChange={(e) => change.mutate({ reviewer_visibility: e.target.value })}>
              {Object.entries(VIS_REVIEW).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </Field>
          {change.error ? <ErrorBox error={change.error} /> : null}
          {c.status === "draft" && (
            <div>
              <button type="button" className="btn btn-primary" disabled={start.isPending || c.portfolios.length === 0}
                onClick={() => { if (window.confirm(`Start ${c.name}? Every portfolio is opened on ${date(c.start_date)} and participants can no longer be added.`)) start.mutate(undefined); }}>
                Start programme
              </button>
              {c.portfolios.length === 0 && <div className="hint">Add at least one fund manager first.</div>}
              {start.error ? <ErrorBox error={start.error} /> : null}
            </div>
          )}
          {c.status === "active" && (
            <div>
              <button type="button" className="btn" disabled={change.isPending}
                onClick={() => { if (window.confirm(`Close ${c.name}? Its settings become final; results stay available to leadership and compliance.`)) change.mutate({ status: "closed" }); }}>
                Close programme
              </button>
              <div className="hint">Close it once the final review is done.</div>
            </div>
          )}
        </div>
      </Panel>
      <Panel flush className="s7" title="Fund managers" sub={`${c.portfolios.length} in this programme`} info="Administrators see who is in a programme, never their results.">
        <div className="scroll-x">
          <table className="t">
            <thead><tr><th scope="col">Code</th><th scope="col" className="l">Person</th><th scope="col" className="l">Portfolio name</th><th scope="col" className="l">Last seen</th></tr></thead>
            <tbody>
              {c.portfolios.length === 0 ? <tr><td colSpan={4} className="empty">Nobody yet.</td></tr> : c.portfolios.map((p) => (
                <tr key={p.id}>
                  <th scope="row" className="n">{p.code}</th>
                  <td className="l">{p.name}<div className="small muted">{p.email ?? ""}</div></td>
                  <td className="l">{p.display_name}</td>
                  <td className="l n">{p.last_seen_at ? dateTime(p.last_seen_at) : <span className="muted">Never</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {c.status === "draft" && (
          <form className="add-row" onSubmit={(e) => { e.preventDefault(); add.mutate(undefined, { onSuccess: () => { setWho(""); setLabel(""); } }); }}>
            <Field label="Person">
              <select className="field" required value={who} onChange={(e) => setWho(e.target.value)}>
                <option value="">Choose</option>
                {candidates.map((u) => <option key={u.id} value={u.id}>{u.name}{u.email ? ` (${u.email})` : ""}</option>)}
              </select>
            </Field>
            <Field label="Portfolio name"><input className="field" maxLength={200} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Quality compounders" /></Field>
            <button type="submit" className="btn btn-primary" style={{ alignSelf: "flex-end" }} disabled={!who || add.isPending}>Add</button>
            {add.error ? <div style={{ gridColumn: "1 / -1" }}><ErrorBox error={add.error} /></div> : null}
          </form>
        )}
      </Panel>
    </div>
  );
}

function Programmes() {
  const list = useAdminCohorts();
  const { cid } = useParams();
  const nav = useNavigate();
  const [creating, setCreating] = useState(false);
  if (list.isLoading) return <Loading rows={1} />;
  if (list.error || !list.data) return <ErrorBox error={list.error} />;
  const sel: AdminCohort | undefined = list.data.find((c) => c.id === cid) ?? list.data[0];
  return (
    <div className="grid">
      <Panel flush className="s12" title="Programmes" right={<button type="button" className="btn btn-primary" onClick={() => setCreating(!creating)}>{creating ? "Cancel" : "New programme"}</button>}>
        {creating && <div style={{ padding: "0 16px 16px" }}><NewProgramme onDone={(id) => { setCreating(false); nav(`/admin/programmes/${id}`); }} /></div>}
        <div className="scroll-x">
          <table className="t">
            <thead><tr><th scope="col">Programme</th><th scope="col">Status</th><th scope="col">Runs</th><th scope="col">Fund managers</th><th scope="col">Last day closed</th></tr></thead>
            <tbody>
              {list.data.length === 0 ? <tr><td colSpan={5} className="empty">No programmes yet.</td></tr> : list.data.map((c) => (
                <tr key={c.id} className={c.id === sel?.id ? "sel" : undefined}>
                  <th scope="row"><button type="button" className="sortbtn linklike" aria-current={c.id === sel?.id} onClick={() => nav(`/admin/programmes/${c.id}`)}>{c.name}</button></th>
                  <td>{c.status === "draft" ? "Draft" : c.status === "active" ? "Running" : "Closed"}</td>
                  <td className="n">{date(c.start_date)} to {date(c.end_date)}</td>
                  <td className="n">{c.participants}</td>
                  <td className="n">{date(c.last_run_date)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      {sel && <div className="s12"><h2 className="section-h">{sel.name}</h2><ProgrammeDetail id={sel.id} /></div>}
    </div>
  );
}

export function AdminPage() {
  const { section = "people" } = useParams();
  const nav = useNavigate();
  return (
    <>
      <section className="head">
        <div className="head-in">
          <div className="head-row">
            <div>
              <h1>Administration</h1>
              <p className="meta">Add people, give them roles and set up programmes. The programme office does not see results.</p>
            </div>
            <Seg<string> label="Section" value={section === "programmes" || section === "ai" ? section : "people"} onChange={(v) => nav(`/admin/${v}`)}
              options={[{ value: "people", label: "People and roles" }, { value: "programmes", label: "Programmes" }, { value: "ai", label: "AI summaries" }]} />
          </div>
        </div>
      </section>
      <main className="page"><Welcome kind="admin" />{section === "programmes" ? <Programmes /> : section === "ai" ? <AiSettings /> : <People />}</main>
    </>
  );
}
