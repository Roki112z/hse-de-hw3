"""Восстановление переносимой проекции ODS из двух принятых полных снимков ДЗ-2."""
import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
# Отпечатки raw.batch из hw_2/evidence/05-warehouse.txt
ACCEPTED = {
    "snapshot_a": "ed2de0df5626b8025defce4354a542b14996994f4f477f9267dca919f2793c5f",
    "snapshot_b": "c58bab04beed6710e1bf051d3986aeb093f73cc65af29426a3f8bbfaf6a8a15f",
}
FIELDS = ("russian_lei", "russian_name", "foreign_lei", "foreign_name",
          "foreign_jurisdiction", "relationship_type", "relationship_status",
          "registration_status", "evidence_url", "last_update", "corroboration_level")


def utc(value):
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if ts.utcoffset() is None:
        raise ValueError("Ожидается дата с часовым поясом")
    return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize(record):
    row = {k: record[k].strip() for k in FIELDS}
    for key in FIELDS:
        if key not in ("russian_name", "foreign_name", "evidence_url", "last_update"):
            row[key] = row[key].upper()
    row["last_update"] = utc(row["last_update"])
    if not all(row.values()) or not all(re.fullmatch("[A-Z0-9]{20}", row[k])
                                        for k in ("foreign_lei", "russian_lei")):
        raise ValueError("Ошибка обязательных полей ODS")
    return row


def reconstruct():
    batches, history, active = [], [], {}
    for name, expected in ACCEPTED.items():
        raw = json.loads((DATA / "source" / f"{name}.json").read_text(encoding="utf-8"))
        canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if hashlib.sha256(canonical.encode()).hexdigest() != expected or raw["batch_id"] != name:
            raise ValueError(f"Пакет {name} не совпадает с журналом ДЗ-2")
        time = utc(raw["snapshot_at"])
        current = {r["russian_lei"]: r for r in map(normalize, raw["rows"])}
        if not current or len(current) != len(raw["rows"]):
            raise ValueError("Пустая поставка или повтор LEI")
        closed = inserted = 0
        for lei, old in list(active.items()):
            if lei not in current or any(old[k] != current[lei][k] for k in FIELDS):
                old.update(valid_to=time, closed_by=name)
                del active[lei]
                closed += 1
        for lei, row in current.items():
            if lei not in active:
                version = dict(row, valid_from=time, valid_to="", opened_by=name, closed_by="")
                history.append(version)
                active[lei] = version
                inserted += 1
        batches.append(dict(batch_id=name, snapshot_at=time,
                            inserted_versions=inserted, closed_versions=closed))
    return batches, sorted(history, key=lambda r: (r["russian_lei"], r["valid_from"]))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    applied, versions = reconstruct()
    write_csv(DATA / "ops_applied_batch.csv", applied)
    write_csv(DATA / "ods_relationship_history.csv", versions)
    print(f"Хеши исходных пакетов совпали. Срезов {len(applied)}, версий ODS {len(versions)}.")
