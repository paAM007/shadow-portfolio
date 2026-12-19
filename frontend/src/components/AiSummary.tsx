import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api, post } from "../api/client";
import type { AiSummary as Summary, PublicConfig } from "../api/types";
import { date } from "../lib/format";
import { ErrorBox } from "./ui";

/** Inline Markdown the model writes: **bold** only. Everything else stays text, so nothing it returns becomes HTML. */
function inline(s: string): ReactNode[] {
  return s.split(/(\*\*[^*]+\*\*)/g).map((part, i) => (part.startsWith("**") && part.endsWith("**") ? <b key={i}>{part.slice(2, -2)}</b> : part));
}

/** A small, safe Markdown reader for the summary: headings, bullet lists and paragraphs. */
export function SummaryText({ text }: { text: string }) {
  const out: ReactNode[] = [];
  let list: string[] = [];
  let para: string[] = [];
  const flush = () => {
    if (para.length) out.push(<p key={out.length}>{inline(para.join(" "))}</p>);
    if (list.length) out.push(<ul key={out.length}>{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>);
    para = [];
    list = [];
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const h = /^#{1,4}\s+(.*)$/.exec(line);
    const li = /^(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (!line) flush();
    else if (h) {
      flush();
      out.push(<h3 key={out.length}>{inline(h[1] ?? "")}</h3>);
    } else if (li) {
      if (para.length) flush();
      list.push(li[1] ?? "");
    } else {
      if (list.length) flush();
      para.push(line);
    }
  }
  flush();
  return <div className="ai-text">{out}</div>;
}

function written(d: Summary): string {
  const when = new Date(d.created_at).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  return d.by === "you" ? `${when}, at your request` : d.by ? `${when}, at ${d.by}'s request` : when;
}

export function useAiEnabled(): boolean {
  const q = useQuery({ queryKey: ["config"], queryFn: () => api<PublicConfig>("/config"), staleTime: 60_000 });
  return q.data?.ai_insights === true;
}

/** "Summarise the reasoning" for one manager's journal. Hidden when no AI key is set. */
export function AiSummary({ pid, who, mine }: { pid: string; who: string; mine?: boolean }) {
  const enabled = useAiEnabled();
  const qc = useQueryClient();
  const key = ["ai-summary", pid];
  // The last summary is kept, so a second reader sees it at once instead of paying for a new one.
  const kept = useQuery({ queryKey: key, queryFn: () => api<Summary | null>(`/portfolios/${pid}/insights`), enabled, staleTime: 60_000 });
  const m = useMutation({
    mutationFn: () => post<Summary>(`/portfolios/${pid}/insights`, {}),
    onSuccess: (d) => qc.setQueryData(key, d),
  });
  if (!enabled) return null;
  const data = m.isPending ? undefined : kept.data ?? undefined;
  const subject = mine ? "your" : `${who}'s`;
  return (
    <div className="ai">
      <div className="ai-head">
        <div style={{ minWidth: 0 }}>
          <h3>AI summary of {subject} reasoning</h3>
          <div className="small muted">
            {data
              ? `From the ${data.entries === data.total_entries ? "" : `latest ${data.entries} of `}${data.total_entries} journal entries, to ${date(data.as_of)}. Written ${written(data)}.`
              : `Reads ${mine ? "your" : "the"} decision journal and explains how ${mine ? "you decide" : "they decide"}, what has worked and what to ask next.`}
          </div>
        </div>
        <button type="button" className="btn btn-primary" disabled={m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? "Summarising" : data ? "Summarise again" : "Summarise reasoning"}
        </button>
      </div>
      {m.isPending && <div className="small muted" role="status" style={{ marginTop: 12 }}>Reading the journal. This takes up to a minute.</div>}
      {m.error && <div style={{ marginTop: 12 }}><ErrorBox error={m.error} /></div>}
      {data && (
        <>
          <SummaryText text={data.text} />
          <div className="small muted" style={{ marginTop: 10 }}>
            Written by AI from the journal alone. Check it against the entries before acting on it. The request is recorded in the audit trail.
          </div>
        </>
      )}
    </div>
  );
}
