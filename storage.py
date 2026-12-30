"""Persist source observations and decisions in a single transaction."""
import os

DSN = os.getenv("ER_PG_DSN", "postgresql://lab:local-lab-only@127.0.0.1:15432/entity_lab")

SCHEMA = """
CREATE TABLE IF NOT EXISTS resolution_run (
    run_id text PRIMARY KEY,
    split text NOT NULL,
    index_name text NOT NULL,
    policy jsonb NOT NULL,
    metrics jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS canonical_entity (
    index_name text NOT NULL,
    entity_id text NOT NULL,
    normalized jsonb NOT NULL,
    PRIMARY KEY (index_name, entity_id)
);
CREATE TABLE IF NOT EXISTS source_record (
    run_id text REFERENCES resolution_run(run_id),
    source text NOT NULL,
    record_id text NOT NULL,
    raw jsonb NOT NULL,
    normalized jsonb NOT NULL,
    PRIMARY KEY (run_id, source, record_id)
);
CREATE TABLE IF NOT EXISTS resolution_decision (
    run_id text NOT NULL,
    source text NOT NULL,
    record_id text NOT NULL,
    index_name text NOT NULL,
    status text NOT NULL CHECK (status IN ('matched','review','no_match')),
    entity_id text,
    reason text NOT NULL,
    candidates jsonb NOT NULL,
    PRIMARY KEY (run_id, source, record_id),
    FOREIGN KEY (run_id, source, record_id) REFERENCES source_record(run_id, source, record_id),
    FOREIGN KEY (index_name, entity_id) REFERENCES canonical_entity(index_name, entity_id),
    CHECK ((status = 'matched') = (entity_id IS NOT NULL))
);
"""


def save(report, catalog):
    import psycopg
    from psycopg.types.json import Jsonb

    run_id = report["run_id"]
    index = report["index"]
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute("""
            INSERT INTO resolution_run VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (run_id) DO UPDATE SET metrics=EXCLUDED.metrics
        """, (run_id, report["split"], index, Jsonb(report["policy"]), Jsonb(report["metrics"])))
        cur.executemany("""
            INSERT INTO canonical_entity VALUES (%s,%s,%s)
            ON CONFLICT (index_name, entity_id) DO UPDATE SET normalized=EXCLUDED.normalized
        """, [(index, entity_id, Jsonb(row)) for entity_id, row in catalog.items()])
        for row in report["rows"]:
            key = (run_id, row["source"], row["record_id"])
            cur.execute("""
                INSERT INTO source_record VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (run_id,source,record_id) DO UPDATE
                SET raw=EXCLUDED.raw, normalized=EXCLUDED.normalized
            """, (*key, Jsonb(row["raw"]), Jsonb(row["normalized"])))
            cur.execute("""
                INSERT INTO resolution_decision VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (run_id,source,record_id) DO UPDATE
                SET status=EXCLUDED.status, entity_id=EXCLUDED.entity_id,
                    reason=EXCLUDED.reason, candidates=EXCLUDED.candidates
            """, (*key, index, row["status"], row["entity_id"], row["reason"], Jsonb(row["candidates"])))
        cur.execute("""
            SELECT status, count(*) FROM resolution_decision
            WHERE run_id=%s GROUP BY status ORDER BY status
        """, (run_id,))
        return dict(cur.fetchall())
