"""SQLite-витрина по двум переносимым таблицам из ДЗ-2. Python 3.9+."""
import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def setting(name, default):
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                default = value.strip()
    return os.environ.get(name, default)


DB = ROOT / setting("MART_DB", "build/gleif.sqlite3")


def sql(name):
    return (ROOT / "sql" / name).read_text(encoding="utf-8")


def statements(name):
    # executescript делает неявный COMMIT. Здесь схема, загрузка и сверка атомарны.
    query = ""
    for line in sql(name).splitlines(keepends=True):
        query += line
        if sqlite3.complete_statement(query):
            yield query
            query = ""
    if query.strip():
        raise ValueError(f"Не закончен SQL в {name}")


def connect(path=DB, readonly=False):
    if readonly:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    else:
        Path(path).parent.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def csv_rows(name):
    with (DATA / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def inputs(through=None):
    batches = csv_rows("ops_applied_batch.csv")
    rows = csv_rows("ods_relationship_history.csv")
    if through:
        cutoff = next((b["snapshot_at"] for b in batches if b["batch_id"] == through), None)
        if not cutoff:
            raise ValueError("Неизвестный срез")
        batches = [b for b in batches if b["snapshot_at"] <= cutoff]
        rows = [r for r in rows if r["valid_from"] <= cutoff]
        for row in rows:
            if row["valid_to"] > cutoff:
                row.update(valid_to="", closed_by="")
    for row in rows:
        for field in ("valid_to", "closed_by"):
            row[field] = row[field] or None
    return batches, rows


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_input(batches, rows):
    require(batches and rows, "Пустые данные")
    times = {b["batch_id"]: b["snapshot_at"] for b in batches}
    for stamp in times.values():
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    prev = {}
    for r in sorted(rows, key=lambda x: (x["russian_lei"], x["valid_from"])):
        lei = r["russian_lei"]
        require(all(str(v or "").strip() for k, v in r.items() if k not in ("valid_to","closed_by")),
                "Не заполнены поля ODS")
        require(all(re.fullmatch("[A-Z0-9]{20}", code) for code in (lei, r["foreign_lei"])), "LEI")
        require(re.fullmatch("[A-Z]{2}(-[A-Z0-9]+)?", r["foreign_jurisdiction"]), "Юрисдикция")
        require(r["evidence_url"] == f"https://api.gleif.org/api/v1/lei-records/{lei}/direct-parent-relationship",
                "Ошибка ссылки на источник")
        datetime.strptime(r["last_update"], "%Y-%m-%dT%H:%M:%SZ")
        require(r["valid_from"] == times[r["opened_by"]], "Ошибка начала периода")
        if r["closed_by"]:
            require(r["valid_to"] == times[r["closed_by"]], "Ошибка закрытия периода")
        if lei in prev:
            require(prev[lei] and prev[lei] <= r["valid_from"], f"Пересечение периодов {lei}")
        prev[lei] = r["valid_to"]


def check(db):
    """Независимая сверка. Считаем на Python непосредственно по версиям ODS."""
    require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Ошибка SQLite")
    for table, key in (("dm_quality", "snapshot_at,country,needs_review"),
                       ("dm_links", "snapshot_at,russian_lei")):
        duplicates = db.execute(f"SELECT 1 FROM {table} GROUP BY {key} HAVING COUNT(*)>1").fetchone()
        require(not duplicates, f"Повтор ключа {table}")
        fields = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        invalid = " OR ".join(f"{f} IS NULL OR trim({f})=''" for f in fields)
        require(not db.execute(f"SELECT 1 FROM {table} WHERE {invalid}").fetchone(),
                f"Пропуск в {table}")

    versions = db.execute("SELECT * FROM ods_relationship_history").fetchall()
    details, groups, previous = {}, defaultdict(lambda: [0] * 6), None
    for (stamp,) in db.execute("SELECT snapshot_at FROM ops_applied_batch ORDER BY 1"):
        current = {}
        for r in versions:
            if r["valid_from"] > stamp or (r["valid_to"] and r["valid_to"] <= stamp):
                continue
            country = r["foreign_jurisdiction"].split("-")[0]
            if (country == "RU" or r["registration_status"] != "PUBLISHED"
                or r["relationship_status"] != "ACTIVE"
                or r["relationship_type"] != "IS_DIRECTLY_CONSOLIDATED_BY"):
                continue
            age = (date.fromisoformat(stamp[:10])-date.fromisoformat(r["last_update"][:10])).days
            level = r["corroboration_level"]
            flag = int(age > 180 or level == "ENTITY_SUPPLIED_ONLY")
            lei = r["russian_lei"]
            require(lei not in current, "Две версии LEI на дату")
            change = ("base" if previous is None else "new" if lei not in previous else
                      "same" if previous[lei] == r["valid_from"] else "changed")
            current[lei] = r["valid_from"]
            details[stamp, lei] = (r["russian_name"], r["foreign_lei"], r["foreign_name"], country,
                                    r["foreign_jurisdiction"], r["last_update"], age, level, flag,
                                    change, r["evidence_url"])
            acc = groups[stamp, country, flag]
            acc[0] += 1
            acc[1 + ("FULLY_CORROBORATED","PARTIALLY_CORROBORATED","ENTITY_SUPPLIED_ONLY").index(level)] += 1
            acc[4] += int(age > 180)
            acc[5] += age
        previous = current
    links = {tuple(r[:2]): tuple(r[2:]) for r in db.execute("SELECT * FROM dm_links")}
    quality = {tuple(r[:3]): list(r[3:]) for r in db.execute("SELECT * FROM dm_quality")}
    require(links == details, "Детали расходятся с ODS")
    require(quality == groups, "Агрегаты расходятся с ODS")
    return {"keys_and_fields": "ok", "ods_reconciliation": "ok",
            "detail_rows": len(links), "groups": len(quality)}


def fingerprint(db):
    result = {t: [tuple(x) for x in db.execute(f"SELECT * FROM {t} ORDER BY {key}")]
              for t, key in (("dm_links","1,2"), ("dm_quality","1,2,3"))}
    return hashlib.sha256(json.dumps(result, ensure_ascii=False).encode()).hexdigest()


def refresh(db, batches, rows, full=False):
    validate_input(batches, rows)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for statement in statements("schema.sql"):
            db.execute(statement)
        old = db.execute("SELECT MAX(snapshot_at) FROM ops_applied_batch").fetchone()[0]
        require(not old or old <= max(x["snapshot_at"] for x in batches) or full,
                "Откат на ранний срез требует --full или отдельной БД")
        # Полный перенос маленького источника. Инкремент применяется к обеим DM.
        db.execute("DELETE FROM ods_relationship_history")
        db.execute("DELETE FROM ops_applied_batch")
        db.executemany("INSERT INTO ops_applied_batch VALUES "
                       "(:batch_id,:snapshot_at,:inserted_versions,:closed_versions)", batches)
        db.executemany("""INSERT INTO ods_relationship_history VALUES (
           :russian_lei,:russian_name,:foreign_lei,:foreign_name,:foreign_jurisdiction,
           :relationship_type,:relationship_status,:registration_status,:evidence_url,
           :last_update,:corroboration_level,:valid_from,:valid_to,:opened_by,:closed_by)""", rows)
        writes = {}
        for statement in statements("refresh.sql"):
            db.execute(statement, {"full": int(full)})
            normalized = re.sub(r"--[^\n]*", "", statement).strip()
            match = re.match(r"(INSERT INTO|DELETE FROM) (dm_\w+)", normalized)
            if match:
                key = match[2] + ("_insert" if match[1].startswith("INSERT") else "_delete")
                writes[key] = db.execute("SELECT changes()").fetchone()[0]
        report = check(db)
        report.update(mode="full" if full else "incremental", versions=len(rows),
                      touched=[list(r) for r in db.execute("SELECT * FROM dirty ORDER BY 1,2")],
                      writes=writes, sha256=fingerprint(db))
    return report


def inspect(db):
    for table in ("dm_links", "dm_quality"):
        meta = db.execute(f"PRAGMA table_info({table})").fetchall()
        print(table, "PK", [x["name"] for x in sorted(meta, key=lambda r: r["pk"]) if x["pk"]])
    for query in statements("inspect.sql"):
        print(query.strip())
        cursor = db.execute(query)
        print(" | ".join(col[0] for col in cursor.description))
        for row in cursor:
            print(" | ".join(map(str, row)))
        print()
    at = db.execute("SELECT max(snapshot_at) FROM ops_applied_batch").fetchone()[0]
    print(sql("lookup.sql"), "country = FR, at =", at)
    for row in db.execute(sql("lookup.sql"), {"country": "FR", "at": at}):
        print(dict(row))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "check", "inspect"])
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--through", choices=["snapshot_a", "snapshot_b"])
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    with closing(connect(args.db, readonly=args.action != "build")) as con:
        if args.action == "inspect":
            inspect(con)
        else:
            result = (check(con) if args.action == "check" else
                      refresh(con, *inputs(args.through), full=args.full))
            print(json.dumps(result, indent=2, ensure_ascii=False))
