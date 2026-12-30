"""Run candidate search, legal-entity decisions and independent labeled evaluation."""
import argparse
from collections import Counter
import json
from pathlib import Path

from matching import baseline, compare, decide, normalize
from search import build_index, candidates, fingerprint
from storage import save

ROOT = Path(__file__).resolve().parent
POLICY_VERSION = "legal-entity-v1"


def load(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text())


def catalog_data():
    entries = load("canonical")
    catalog = {row["entity_id"]: normalize(row) for row in entries}
    if len(catalog) != len(entries):
        raise ValueError("duplicate canonical entity ID")
    return catalog


def key(row):
    return (row["source"], row["record_id"])


def resolve(split, catalog, index, threshold, top_k, margin=0.12):
    source = load(split)
    if len({key(row) for row in source}) != len(source):
        raise ValueError("duplicate source record ID")
    rows = []
    for raw in source:
        normalized = normalize(raw)
        hits = candidates(index, normalized, top_k)
        scored = [
            {**hit, **compare(normalized, catalog[hit["entity_id"]])}
            for hit in hits
        ]
        rows.append({
            "source": raw["source"], "record_id": raw["record_id"],
            "raw": raw, "normalized": normalized,
            "candidates": scored,
            **decide(scored, threshold, margin),
            "baseline": baseline(normalized, catalog),
        })
    return rows


def evaluate(rows, truth, policy):
    truth_by_key = {key(row): row for row in truth}
    if len(truth_by_key) != len(truth) or {key(row) for row in rows} != truth_by_key.keys():
        raise ValueError("evaluation labels and source records do not match exactly")
    expected_matches = sum(row["entity_id"] is not None for row in truth)
    if expected_matches == 0:
        raise ValueError("evaluation dataset must contain a known match")
    tp = fp = fn = candidate_hits = 0
    mistakes = []
    status_counts = Counter()
    for row in rows:
        expected = truth_by_key[key(row)]["entity_id"]
        result = row if policy == "resolution" else row["baseline"]
        prediction = result["entity_id"]
        status_counts[result["status"]] += 1
        if expected is not None:
            candidate_hits += expected in {hit["entity_id"] for hit in row["candidates"]}
        if prediction is not None and prediction == expected:
            tp += 1
        if prediction is not None and prediction != expected:
            fp += 1
        if expected is not None and prediction != expected:
            fn += 1
        if prediction != expected:
            mistakes.append({
                "record_id": row["record_id"], "expected": expected,
                "predicted": prediction, "status": result["status"],
                "scenario": truth_by_key[key(row)]["scenario"],
            })
    return {
        "rows": len(rows), "expected_matches": expected_matches,
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / expected_matches, 4),
        **({"candidate_recall": round(candidate_hits / expected_matches, 4)}
           if policy == "resolution" else {}),
        "statuses": dict(status_counts),
        "errors": mistakes,
    }


def report_for(split, index, rows, threshold, top_k, margin=0.12):
    truth = load(split + "_truth")
    policy = {"version": POLICY_VERSION, "threshold": threshold, "top_k": top_k, "margin": margin}
    run_id = fingerprint([split, index, policy, [row["raw"] for row in rows]])
    return {
        "run_id": run_id, "split": split, "index": index, "policy": policy,
        "metrics": {name: evaluate(rows, truth, name) for name in ("baseline", "resolution")},
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "holdout"], default="dev")
    parser.add_argument("--threshold", type=float, default=0.75)
    parser.add_argument("--margin", type=float, default=0.12)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--record", help="Print full decision evidence for one source record")
    parser.add_argument("--no-store", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1 or not 0 <= args.margin <= 1 or args.top_k < 1:
        parser.error("threshold/margin must be 0..1; top-k must be positive")
    catalog = catalog_data()
    index = build_index(catalog)
    rows = resolve(args.split, catalog, index, args.threshold, args.top_k, args.margin)
    report = report_for(args.split, index, rows, args.threshold, args.top_k, args.margin)
    if not args.no_store:
        report["postgres_counts"] = save(report, catalog)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if args.record:
        records = [row for row in rows if row["record_id"] == args.record]
        if not records:
            parser.error(f"unknown record: {args.record}")
        print(json.dumps(records[0], ensure_ascii=False, indent=2))
    else:
        print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
