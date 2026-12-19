"""План и цена одного запроса к dm_links до и после составного индекса."""
import hashlib
import json
import sqlite3
import statistics
from time import perf_counter_ns
from contextlib import closing

import mart

QUERY = mart.sql("lookup.sql")
PARAMS = {"country": "FR", "at": "2026-11-30T08:00:00Z"}
INDEX = next(s for s in mart.statements("schema.sql") if "CREATE INDEX IF NOT EXISTS ix_links" in s)
REPEATS = 41


def probe(db):
    def lookup():
        return db.execute(QUERY, PARAMS).fetchall()

    db.execute("ANALYZE")
    plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + QUERY, PARAMS)]
    for _ in range(5):
        lookup()
    elapsed = []
    for _ in range(REPEATS):
        start = perf_counter_ns()
        rows = lookup()
        elapsed.append((perf_counter_ns()-start)/1000)
    steps = 0

    def observe():
        nonlocal steps
        steps += 1
        return 0

    # Профилирование инструкций включено только для отдельного запуска.
    db.set_progress_handler(observe, 1)
    try:
        if lookup() != rows:
            raise AssertionError("Нестабильный результат")
    finally:
        db.set_progress_handler(None, 0)
    return dict(plan=plan, median_us=round(statistics.median(elapsed), 2),
                vm_steps=steps, rows=len(rows),
                result_sha256=hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
                used_bytes=(db.execute("PRAGMA page_count").fetchone()[0] -
                            db.execute("PRAGMA freelist_count").fetchone()[0]) *
                           db.execute("PRAGMA page_size").fetchone()[0])


def compare(db):
    db.execute("DROP INDEX IF EXISTS ix_links_country_age")
    before = probe(db)
    db.execute(INDEX)
    after = probe(db)
    if after["result_sha256"] != before["result_sha256"] or not after["rows"]:
        raise AssertionError("Нужны идентичные непустые результаты")
    return dict(input_rows=db.execute("SELECT COUNT(*) FROM dm_links").fetchone()[0],
                before=before, after=after, identical=True)


def run():
    with closing(mart.connect(readonly=True)) as src, closing(sqlite3.connect(":memory:")) as db:
        # Только копия. DDL основной аналитической базы не меняется.
        src.backup(db)
        sample = compare(db)
        db.execute("DELETE FROM dm_links")
        # 30 дат по 4000 строк, по 200 в каждой из 20 стран. Нет внешних данных.
        db.execute("""WITH RECURSIVE
          dates(d) AS (VALUES(0) UNION ALL SELECT d+1 FROM dates WHERE d<29),
          ids(i) AS (VALUES(0) UNION ALL SELECT i+1 FROM ids WHERE i<3999),
          generated AS (
             SELECT strftime('%Y-%m-%dT08:00:00Z','2026-11-01','+'||d||' days') AS stamp,
                    i, substr('FRKZAEINTRDEESITPTNLBECACHUSPLNOFIATSEJP',1+2*(i%20),2) AS code,
                    (i*17+d*7)%541 AS age
             FROM dates CROSS JOIN ids)
          INSERT INTO dm_links
          SELECT stamp,printf('R%019d',i),'Unit '||i,printf('P%019d',i),'Parent '||i,
                 code,code, strftime('%Y-%m-%dT08:00:00Z',stamp,'-'||age||' days'),
                 age,'FULLY_CORROBORATED',age>180,'same','benchmark'
          FROM generated""")
        scaled = compare(db)
    return dict(sqlite=sqlite3.sqlite_version, query=QUERY, params=PARAMS,
                warmups=5, measurements=REPEATS, unit="microseconds",
                sample=sample, synthetic=scaled)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
