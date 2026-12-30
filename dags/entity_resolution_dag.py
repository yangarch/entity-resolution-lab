"""Airflow 3 TaskFlow DAG for the small fixture; XCom carries only small lab data."""
from datetime import datetime, timezone

from airflow.sdk import dag, task
from run import catalog_data, resolve, report_for
from search import build_index
from storage import save


@dag(
    dag_id="entity_resolution_lab",
    start_date=datetime(2026, 12, 30, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    max_active_runs=1,
)
def entity_resolution_lab():
    @task
    def prepare_catalog():
        catalog = catalog_data()
        return {"catalog": catalog, "index": build_index(catalog)}

    @task
    def match_records(prepared):
        return resolve("holdout", prepared["catalog"], prepared["index"], 0.75, 5)

    @task
    def evaluate_and_store(prepared, rows):
        report = report_for("holdout", prepared["index"], rows, 0.75, 5)
        counts = save(report, prepared["catalog"])
        return {"report": report["metrics"]["resolution"], "counts": counts}

    @task
    def quality_gate(result):
        metrics = result["report"]
        if sum(result["counts"].values()) != metrics["rows"]:
            raise ValueError("stored outcome count does not match input count")
        if metrics["candidate_recall"] < 0.9 or metrics["fp"] > 0:
            raise ValueError(f"lab quality gate failed: {metrics}")
        print(f"candidate_recall={metrics['candidate_recall']} fp={metrics['fp']} counts={result['counts']}")

    prepared = prepare_catalog()
    rows = match_records(prepared)
    quality_gate(evaluate_and_store(prepared, rows))


entity_resolution_lab()
