"""Performance and risk analytics from daily NAV series.

NAV per unit already removes the effect of investor flows, so returns computed from it are
time-weighted, which is what SEBI requires funds to report and what makes participants
comparable regardless of the flows they received.

Conventions: 252 sessions a year for annualising volatility; returns annualised as CAGR on
calendar days (365) once a series is longer than a year, simple otherwise (SEBI/AMFI practice
reports absolute returns under one year). Risk-free rate is configurable (default 6.5%, close to
the 91-day T-bill yield).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date

import numpy as np
import numpy.typing as npt

TRADING_DAYS = 252
FloatArray = npt.NDArray[np.float64]


def daily_returns(levels: FloatArray) -> FloatArray:
    levels = np.asarray(levels, dtype=np.float64)
    return levels[1:] / levels[:-1] - 1.0


def cumulative_return(levels: FloatArray) -> float:
    return float(levels[-1] / levels[0] - 1.0) if len(levels) > 1 else 0.0


def annualised_return(levels: FloatArray, start: date, end: date) -> float:
    days = (end - start).days
    total = cumulative_return(levels)
    if days <= 0:
        return 0.0
    if days < 365:
        return total  # absolute return, as reported for periods under a year
    return float((1 + total) ** (365.0 / days) - 1)


def volatility(r: FloatArray) -> float:
    return float(np.std(r, ddof=1) * math.sqrt(TRADING_DAYS)) if len(r) > 1 else 0.0


def downside_deviation(r: FloatArray, mar_daily: float = 0.0) -> float:
    if len(r) < 2:
        return 0.0
    d = np.minimum(r - mar_daily, 0.0)
    return float(math.sqrt(np.mean(d**2)) * math.sqrt(TRADING_DAYS))


def max_drawdown(levels: FloatArray) -> float:
    if len(levels) < 2:
        return 0.0
    peaks = np.maximum.accumulate(levels)
    return float(np.min(levels / peaks - 1.0))


def beta(r: FloatArray, m: FloatArray) -> float:
    if len(r) < 2:
        return 0.0
    var = float(np.var(m, ddof=1))
    return float(np.cov(r, m, ddof=1)[0, 1] / var) if var > 0 else 0.0


@dataclass(frozen=True)
class Metrics:
    start: date
    end: date
    sessions: int
    total_return: float
    annualised_return: float
    volatility: float
    sharpe: float
    sortino: float
    max_drawdown: float
    # relative to a comparison series (real fund or benchmark)
    excess_return: float  # total return minus comparison's, in fraction
    tracking_error: float
    information_ratio: float
    beta: float
    alpha: float  # Jensen's alpha, annualised
    # confidence that the excess is not luck: t-stat of mean daily active return
    active_t_stat: float
    excess_ci_low: float  # 90% bootstrap interval for annualised active return
    excess_ci_high: float

    def as_dict(self) -> dict[str, object]:
        d = asdict(self)
        d["start"] = self.start.isoformat()
        d["end"] = self.end.isoformat()
        return d


def compute_metrics(
    dates: list[date],
    levels: FloatArray,
    comparison: FloatArray,
    risk_free: float = 0.065,
    seed: int = 7,
) -> Metrics:
    """All the leaderboard metrics for one NAV series against a comparison series on the same dates."""
    levels = np.asarray(levels, dtype=np.float64)
    comparison = np.asarray(comparison, dtype=np.float64)
    if len(levels) != len(comparison) or len(levels) != len(dates):
        raise ValueError("series must be aligned on the same dates")
    r = daily_returns(levels)
    m = daily_returns(comparison)
    rf_daily = (1 + risk_free) ** (1 / TRADING_DAYS) - 1
    vol = volatility(r)
    ann = annualised_return(levels, dates[0], dates[-1])
    # Sharpe and Sortino use annualised mean excess daily return, the textbook definition
    mean_excess = float(np.mean(r - rf_daily)) * TRADING_DAYS if len(r) else 0.0
    sharpe = mean_excess / vol if vol > 0 else 0.0
    dd = downside_deviation(r, rf_daily)
    sortino = mean_excess / dd if dd > 0 else 0.0
    active = r - m
    te = volatility(active)
    active_ann = float(np.mean(active)) * TRADING_DAYS if len(active) else 0.0
    ir = active_ann / te if te > 0 else 0.0
    b = beta(r, m)
    comp_mean = float(np.mean(m - rf_daily)) * TRADING_DAYS if len(m) else 0.0
    alpha = mean_excess - b * comp_mean
    t_stat = (
        float(np.mean(active) / (np.std(active, ddof=1) / math.sqrt(len(active))))
        if len(active) > 2 and np.std(active, ddof=1) > 0
        else 0.0
    )
    lo, hi = _bootstrap_ci(active, seed=seed)
    return Metrics(
        start=dates[0],
        end=dates[-1],
        sessions=len(r),
        total_return=cumulative_return(levels),
        annualised_return=ann,
        volatility=vol,
        sharpe=sharpe,
        sortino=sortino,
        max_drawdown=max_drawdown(levels),
        excess_return=cumulative_return(levels) - cumulative_return(comparison),
        tracking_error=te,
        information_ratio=ir,
        beta=b,
        alpha=alpha,
        active_t_stat=t_stat,
        excess_ci_low=lo,
        excess_ci_high=hi,
    )


def _bootstrap_ci(active: FloatArray, n: int = 2000, block: int = 10, seed: int = 7) -> tuple[float, float]:
    """90% interval for annualised mean active return using a moving-block bootstrap.

    Blocks keep the short-run autocorrelation in daily returns, which a plain bootstrap ignores.
    """
    k = len(active)
    if k < 2 * block:
        return (0.0, 0.0)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, k - block + 1, size=(n, math.ceil(k / block)))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(n, -1)[:, :k]
    means = active[idx].mean(axis=1) * TRADING_DAYS
    return float(np.percentile(means, 5)), float(np.percentile(means, 95))


def turnover_ratio(purchases: float, sales: float, average_net_assets: float, days: int) -> float:
    """SEBI portfolio turnover: lower of purchases and sales over average net assets, annualised."""
    if average_net_assets <= 0 or days <= 0:
        return 0.0
    return min(purchases, sales) / average_net_assets * (365.0 / days)


def rebase(levels: FloatArray, at: int = 0) -> FloatArray:
    arr: FloatArray = np.asarray(levels, dtype=np.float64)
    out: FloatArray = (arr / arr[at] - 1.0) * 100.0
    return out
