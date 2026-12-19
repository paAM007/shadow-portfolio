"""Load scheme and rule-pack configuration from YAML."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from .costs import CostSchedule
from .engine import PlanConfig, SchemeConfig
from .execution import ExecutionParams
from .flows import FlowMode, FlowParams
from .liquidity import LiquidityParams
from .money import D
from .rules import RulePack

RULEPACK_DIR = Path(__file__).resolve().parents[1] / "rulepacks"

_INDEX_NAMES = {
    "NIFTY50_TRI": "Nifty 50 TRI",
    "NIFTY100_TRI": "Nifty 100 TRI",
    "NIFTY200_TRI": "Nifty 200 TRI",
    "NIFTY500_TRI": "Nifty 500 TRI",
    "NIFTY_LARGEMIDCAP250_TRI": "Nifty LargeMidcap 250 TRI",
    "NIFTY_MIDCAP150_TRI": "Nifty Midcap 150 TRI",
    "NIFTY_SMALLCAP250_TRI": "Nifty Smallcap 250 TRI",
    "BSE500_TRI": "BSE 500 TRI",
    "BSE100_TRI": "BSE 100 TRI",
}


def index_label(key: str) -> str:
    """A benchmark's name as people write it: "NIFTY500_TRI" -> "Nifty 500 TRI"."""
    if key in _INDEX_NAMES:
        return _INDEX_NAMES[key]
    words = key.replace("_", " ").split()
    return " ".join(w if w in {"TRI", "PRI", "BSE", "CRISIL"} else w.capitalize() for w in words) or key


def load_rule_pack(ref: str | Path) -> RulePack:
    path = Path(ref)
    if not path.suffix:
        path = RULEPACK_DIR / f"{ref}.yaml"
    with path.open(encoding="utf-8") as fh:
        return RulePack.from_mapping(yaml.safe_load(fh))


def scheme_from_mapping(m: Mapping[str, Any], rule_pack: RulePack | None = None) -> SchemeConfig:
    """Build a :class:`SchemeConfig` from a parsed scheme YAML document."""
    pack = rule_pack or load_rule_pack(m.get("rule_pack", "flexi_cap"))
    flows = m.get("flows", {})
    execution = m.get("execution", {})
    liquidity = m.get("liquidity", {})
    return SchemeConfig(
        scheme_id=str(m["id"]),
        name=str(m["name"]),
        category=str(m.get("category", "flexi_cap")),
        benchmark=str(m["benchmark"]),
        plans=tuple(PlanConfig(name=str(p["name"]), ter=D(str(p["ter"]))) for p in m["plans"]),
        rule_pack=pack,
        costs=CostSchedule.from_mapping(m.get("costs")),
        execution=ExecutionParams(
            participation=D(str(execution.get("participation", "0.20"))),
            impact_eta=float(execution.get("impact_eta", 0.5)),
            max_impact=float(execution.get("max_impact", 0.05)),
            use_vwap=bool(execution.get("use_vwap", False)),
        ),
        liquidity=LiquidityParams(
            participation=D(str(liquidity.get("participation", "0.20"))),
            futures_margin=D(str(liquidity.get("futures_margin", "0.12"))),
        ),
        flows=FlowParams(
            mode=FlowMode(flows.get("mode", "percent_of_aum")),
            exit_load_rate=D(str(flows.get("exit_load_rate", "0.01"))),
            default_plan_share={
                k: D(str(v)) for k, v in flows.get("plan_share", {"direct": 0.5, "regular": 0.5}).items()
            },
            redemption_settlement_days=int(flows.get("redemption_settlement_days", 2)),
        ),
        treps_default_rate=D(str(m.get("treps_default_rate", "0.065"))),
        amc=dict(m.get("amc", {})),
        primary_plan=str(m.get("primary_plan", "direct")),
    )
