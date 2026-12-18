"""Hash chains for the audit log and the decision journal.

Each record carries the SHA-256 hash of its canonical JSON form together with the previous
record's hash. Editing or deleting any record changes its hash and breaks every link after it,
so tampering is detectable by anyone who re-verifies the chain (``verify_chain``), including an
auditor working from an exported file.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

GENESIS = "0" * 64


def _default(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, datetime | date):
        return o.isoformat()
    raise TypeError(f"not serialisable: {type(o).__name__}")


def canonical(payload: Mapping[str, Any]) -> str:
    """Deterministic JSON: sorted keys, no whitespace, Decimals and dates as strings."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=_default, ensure_ascii=False)


def link_hash(prev_hash: str, seq: int, payload: Mapping[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(prev_hash.encode())
    h.update(b"|")
    h.update(str(seq).encode())
    h.update(b"|")
    h.update(canonical(payload).encode())
    return h.hexdigest()


@dataclass(frozen=True)
class ChainRecord:
    seq: int
    prev_hash: str
    hash: str
    payload: Mapping[str, Any]


def append(prev: ChainRecord | None, payload: Mapping[str, Any]) -> ChainRecord:
    seq = 1 if prev is None else prev.seq + 1
    prev_hash = GENESIS if prev is None else prev.hash
    return ChainRecord(seq=seq, prev_hash=prev_hash, hash=link_hash(prev_hash, seq, payload), payload=payload)


@dataclass(frozen=True)
class ChainVerification:
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    reason: str = ""


def verify_chain(records: Iterable[ChainRecord]) -> ChainVerification:
    prev_hash = GENESIS
    expected_seq = 1
    n = 0
    for r in records:
        n += 1
        if r.seq != expected_seq:
            return ChainVerification(False, n, r.seq, f"sequence gap: expected {expected_seq}, found {r.seq}")
        if r.prev_hash != prev_hash:
            return ChainVerification(False, n, r.seq, "previous-hash link broken (a record was removed or altered)")
        if link_hash(r.prev_hash, r.seq, r.payload) != r.hash:
            return ChainVerification(False, n, r.seq, "record content does not match its hash (altered)")
        prev_hash = r.hash
        expected_seq += 1
    return ChainVerification(True, n)
