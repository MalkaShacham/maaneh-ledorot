#!/usr/bin/env python3
"""Reconcile a no-delta content recheck against the canonical public index.

Recheck batches confirm already-canonical source bodies. They must not advance
source/proposition counters, but they still require an auditable identity and
Evidence Family reconciliation.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
READINESS_KEYS = (
    "answer_eligible_unique_sources",
    "content_verified_unique_sources",
    "answer_eligible_propositions",
)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    batch_path = args.batch if args.batch.is_absolute() else ROOT / args.batch
    batch = load(batch_path)
    index = load(ROOT / "data/public-search-index.json")
    public_metrics = load(ROOT / "data/public-metrics.json")

    by_aid = {}
    for entry in index.get("entries", []):
        aid = entry.get("aid") or entry.get("source_aid")
        if aid is not None:
            by_aid.setdefault(str(aid), []).append(entry)

    audit = []
    for recheck in batch.get("existing_identity_rechecks", []):
        aid = str(recheck.get("aid") if isinstance(recheck, dict) else recheck)
        expected_family = recheck.get("evidence_family_id") if isinstance(recheck, dict) else None
        candidates = by_aid.get(aid, [])
        selected = next((e for e in candidates if e.get("answer_eligible")), None)
        if selected is None:
            raise SystemExit(f"AID {aid} has no answer-eligible canonical index entry")
        actual_family = selected.get("evidence_family_id")
        if expected_family and actual_family != expected_family:
            raise SystemExit(
                f"AID {aid} Evidence Family mismatch: {actual_family!r} != {expected_family!r}"
            )
        audit.append(
            {
                "aid": int(aid),
                "canonical_file": selected.get("canonical_file"),
                "evidence_family_id": actual_family,
                "answer_eligible": True,
                "has_content_evidence": bool(selected.get("has_content_evidence")),
                "proposition_count": len(selected.get("response_propositions") or []),
                "proposition_source_locator": selected.get("proposition_source_locator"),
                "matching_index_presentations": len(candidates),
            }
        )

    if len(audit) != int(batch.get("reviewed_item_count", -1)):
        raise SystemExit("reviewed_item_count does not match reconciled recheck identities")
    if not all(x["has_content_evidence"] and x["proposition_count"] for x in audit):
        raise SystemExit("a rechecked identity lacks inspected proposition evidence")

    snapshot = {key: int(public_metrics[key]) for key in READINESS_KEYS}
    batch["source_bodies_inspected"] = len(audit)
    batch["existing_identity_rechecks_count"] = len(audit)
    batch["canonical_identity_audit"] = audit
    batch["metrics_actual_before"] = snapshot
    batch["metrics_actual_after"] = snapshot
    batch["metrics_delta_actual"] = {key: 0 for key in READINESS_KEYS}
    batch["reconciliation_status"] = "reconciled_no_metric_delta"
    batch["status"] = "reconciled_no_metric_delta"
    batch["reconciliation_note"] = (
        "All rechecked AIDs resolve to answer-eligible canonical entries in their existing "
        "Evidence Families. No identity, witness, Verified promotion, or proposition counter "
        "was added; readiness metrics were read from the generated public metrics snapshot."
    )
    batch["reconciled_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    batch_path.write_text(json.dumps(batch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"batch": batch.get("batch_id"), "rechecked": len(audit), "metrics": snapshot}))


if __name__ == "__main__":
    main()
