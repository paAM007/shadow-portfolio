import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type {
  Attribution,
  AuditEvent,
  Breach,
  CohortSeries,
  DecisionQuality,
  Holdings,
  Journal,
  Leaderboard,
  Limits,
  Liquidity,
  Me,
  OrderRow,
  Overview,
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
export const useLeaderboard = (cid: string, vs: "fund" | "benchmark") =>
  useQuery({ queryKey: ["c", cid, "lb", vs], queryFn: get<Leaderboard>(`/cohorts/${cid}/leaderboard?vs=${vs}`), retry: false });
export const useCohortSeries = (cid: string) => useQuery({ queryKey: ["c", cid, "series"], queryFn: get<CohortSeries>(`/cohorts/${cid}/series`) });
export const useCohortBreaches = (cid: string) => useQuery({ queryKey: ["c", cid, "breaches"], queryFn: get<Breach[]>(`/cohorts/${cid}/breaches`) });
export const useAudit = (before?: number, action?: string) =>
  useQuery({
    queryKey: ["audit", before, action],
    queryFn: get<{ events: AuditEvent[]; next_before_seq: number | null }>(
      `/audit?limit=50${before ? `&before_seq=${before}` : ""}${action ? `&action=${encodeURIComponent(action)}` : ""}`,
    ),
  });
