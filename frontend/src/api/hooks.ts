import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type {
  ManagerCall,
  Attribution,
  AuditEvent,
  AdminCohort,
  AdminCohortDetail,
  AdminUser,
  Breach,
  CohortSeries,
  ComplianceQueue,
  DecisionQuality,
  Holdings,
  Journal,
  Leaderboard,
  Limits,
  Liquidity,
  Me,
  OrderRow,
  OpsStatus,
  Overview,
  RankBy,
  SchemeInfo,
  Series,
} from "./types";

const get = <T,>(path: string) => () => api<T>(path);

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: get<Me>("/me"), staleTime: 60_000 });
const P = (id: string, what: string) => `/portfolios/${id}/${what}`;
export const useOverview = (id: string) => useQuery({ queryKey: ["p", id, "overview"], queryFn: get<Overview>(P(id, "overview")) });
export const useSeries = (id: string) => useQuery({ queryKey: ["p", id, "series"], queryFn: get<Series>(P(id, "series")) });
export const useHoldings = (id: string) => useQuery({ queryKey: ["p", id, "holdings"], queryFn: get<Holdings>(P(id, "holdings")) });
export const useLimits = (id: string) => useQuery({ queryKey: ["p", id, "limits"], queryFn: get<Limits>(P(id, "limits")) });
export const useLiquidity = (id: string) => useQuery({ queryKey: ["p", id, "liquidity"], queryFn: get<Liquidity>(P(id, "liquidity")) });
export const useOrders = (id: string, status?: string) =>
  useQuery({ queryKey: ["p", id, "orders", status], queryFn: get<OrderRow[]>(P(id, `orders${status ? `?status=${status}` : ""}`)) });
export const useJournal = (id: string, limit = 50, offset = 0) =>
  useQuery({ queryKey: ["p", id, "journal", limit, offset], queryFn: get<Journal>(P(id, `journal?limit=${limit}&offset=${offset}`)) });
export const useAttribution = (id: string | null, enabled = true) =>
  useQuery({ queryKey: ["p", id, "attribution"], queryFn: get<Attribution>(P(id ?? "", "attribution")), enabled: !!id && enabled, retry: false });
export const useDecisionQuality = (id: string | null) =>
  useQuery({ queryKey: ["p", id, "dq"], queryFn: get<DecisionQuality>(P(id ?? "", "decision-quality")), enabled: !!id });
export const useLeaderboard = (cid: string, vs: "fund" | "benchmark", rankBy: RankBy = "return") =>
  useQuery({
    queryKey: ["c", cid, "lb", vs, rankBy],
    queryFn: get<Leaderboard>(`/cohorts/${cid}/leaderboard?vs=${vs}&rank_by=${rankBy}`),
    retry: false,
    placeholderData: (prev) => prev,
  });
export const useCalls = (cid: string, enabled: boolean) =>
  useQuery({ queryKey: ["c", cid, "calls"], queryFn: get<{ calls: Record<string, ManagerCall[]> }>(`/cohorts/${cid}/calls`), enabled: enabled && !!cid });
export const useCohortSeries = (cid: string) => useQuery({ queryKey: ["c", cid, "series"], queryFn: get<CohortSeries>(`/cohorts/${cid}/series`) });
export const useCohortBreaches = (cid: string) => useQuery({ queryKey: ["c", cid, "breaches"], queryFn: get<Breach[]>(`/cohorts/${cid}/breaches`) });
export interface AuditFilter {
  action?: string;
  actor?: string;
  portfolio?: string;
  since?: string;
  until?: string;
}
export const useAudit = (before: number | undefined, f: AuditFilter) =>
  useQuery({
    queryKey: ["audit", before, f],
    queryFn: () => {
      const q = new URLSearchParams({ limit: "50" });
      if (before) q.set("before_seq", String(before));
      for (const [k, v] of Object.entries(f)) if (v) q.set(k, v);
      return api<{ events: AuditEvent[]; next_before_seq: number | null }>(`/audit?${q.toString()}`);
    },
  });
export const useAuditActions = () => useQuery({ queryKey: ["audit", "actions"], queryFn: get<string[]>("/audit/actions"), staleTime: 300_000 });
export const useCompliance = (cid: string | undefined) =>
  useQuery({ queryKey: ["c", cid, "compliance"], queryFn: get<ComplianceQueue>(`/cohorts/${cid}/compliance`), enabled: !!cid });
export const useOps = (enabled = true) =>
  useQuery({ queryKey: ["ops"], queryFn: get<OpsStatus>("/ops/status"), enabled, staleTime: 60_000, refetchInterval: 300_000, retry: false });
export const useAdminUsers = () => useQuery({ queryKey: ["admin", "users"], queryFn: get<AdminUser[]>("/admin/users") });
export const useAdminCohorts = () => useQuery({ queryKey: ["admin", "cohorts"], queryFn: get<AdminCohort[]>("/admin/cohorts") });
export const useAdminCohort = (id: string | null) =>
  useQuery({ queryKey: ["admin", "cohorts", id], queryFn: get<AdminCohortDetail>(`/admin/cohorts/${id}`), enabled: !!id });
export const useSchemes = () => useQuery({ queryKey: ["admin", "schemes"], queryFn: get<SchemeInfo[]>("/admin/schemes"), staleTime: 300_000 });
