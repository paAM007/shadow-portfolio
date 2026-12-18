"""The decision journal: every order carries a written, locked rationale.

An entry records the thesis, conviction (1 to 5), expected holding horizon and the exit trigger
that would prove the participant wrong. Entries are immutable once saved; later thoughts are
added as dated follow-up notes, and when a position is closed the participant records whether
the thesis played out. Journal analytics then answer the question leadership actually cares
about: is this person's conviction informative?
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

MIN_THESIS_CHARS = 40
MIN_EXIT_CHARS = 15


class Horizon(StrEnum):
    UNDER_3M = "under_3m"
    M3_TO_12 = "3_to_12m"
    Y1_TO_3 = "1_to_3y"
    OVER_3Y = "over_3y"


class Outcome(StrEnum):
    PLAYED_OUT = "played_out"
    PARTLY = "partly"
    DID_NOT = "did_not"
    TOO_EARLY = "too_early"


@dataclass(frozen=True)
class JournalDraft:
    thesis: str
    conviction: int
    horizon: Horizon
    exit_trigger: str
    override_reason: str | None = None  # required when a soft (house) limit would be breached


def validate_draft(d: JournalDraft, needs_override: bool) -> list[str]:
    problems = []
    if len(d.thesis.strip()) < MIN_THESIS_CHARS:
        problems.append(f"Explain why this, and why now, in at least {MIN_THESIS_CHARS} characters.")
    if not 1 <= d.conviction <= 5:
        problems.append("Conviction must be between 1 and 5.")
    if len(d.exit_trigger.strip()) < MIN_EXIT_CHARS:
        problems.append("Say what would prove you wrong.")
    if needs_override and len((d.override_reason or "").strip()) < MIN_THESIS_CHARS:
        problems.append("This order breaks a house limit. Give a reason for the override (at least 40 characters).")
    return problems


@dataclass(frozen=True)
class DecisionOutcome:
    conviction: int
    excess_return: float  # decision's return minus benchmark over the holding period
    played_out: bool | None  # participant's own verdict, if recorded


def hit_rate_by_conviction(outcomes: list[DecisionOutcome]) -> dict[int, dict[str, float]]:
    """Share of decisions that beat the benchmark, and the average excess, by conviction level."""
    groups: dict[int, list[DecisionOutcome]] = defaultdict(list)
    for o in outcomes:
        groups[o.conviction].append(o)
    out = {}
    for c in sorted(groups):
        g = groups[c]
        out[c] = {
            "decisions": float(len(g)),
            "hit_rate": sum(1 for o in g if o.excess_return > 0) / len(g),
            "avg_excess": sum(o.excess_return for o in g) / len(g),
        }
    return out


def conviction_is_informative(outcomes: list[DecisionOutcome]) -> float:
    """Spearman-style rank correlation between conviction and excess return (-1 to 1)."""
    n = len(outcomes)
    if n < 3:
        return 0.0

    def ranks(xs: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: xs[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rc = ranks([float(o.conviction) for o in outcomes])
    rx = ranks([o.excess_return for o in outcomes])
    mc, mx = sum(rc) / n, sum(rx) / n
    cov = sum((a - mc) * (b - mx) for a, b in zip(rc, rx, strict=True))
    vc = sum((a - mc) ** 2 for a in rc) ** 0.5
    vx = sum((b - mx) ** 2 for b in rx) ** 0.5
    return cov / (vc * vx) if vc > 0 and vx > 0 else 0.0
