"""Трасса инкремента в отдельной временной БД. Рабочая база остаётся неизменной."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import mart


def replay(path):
    ops, rows = mart.inputs()
    at = ops[-1]["snapshot_at"]
    with closing(mart.connect(path)) as db:
        def run(name, data, full=False):
            info = mart.refresh(db, *data, full=full)
            kpi = {c:dict(db.execute(mart.sql("kpi.sql"),
                                    {"at":at,"country":c,"review":0}).fetchone())
                   for c in ("*", "FR", "TR")} if len(data[0]) == 2 else {}
            print(name)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            if kpi:
                print("Срез B, все страны / FR / TR")
                for key, rec in kpi.items():
                    print(key, json.dumps(rec))
            print()
            return info, kpi

        run("1. Только A", mart.inputs("snapshot_a"))
        b, _ = run("2. Добавили B", (ops, rows))
        repeat, _ = run("3. Повторили B", (ops, rows))
        full, _ = run("4. Принудительно пересчитали обе даты", (ops, rows), True)
        mart.require(b["sha256"] == repeat["sha256"] == full["sha256"], "Сравнение с полным")
        mart.require(not any(repeat["writes"].values()), "Повтор изменил DM")
        mart.require(b["touched"] == [[at,code] for code in ("AE","FR","KZ","TR")], "Затронут A")

        # Только тест границ агрегации. Идентификатор компании не меняется.
        next(r for r in rows if r["foreign_jurisdiction"]=="TR")["foreign_jurisdiction"]="FR"
        patch, result = run("5. Искусственная поправка в B, перенос TR → FR", (ops, rows))
        mart.require(patch["touched"]==[[at,"FR"],[at,"TR"]], "Не те группы")
        mart.require(result["FR"]["links"]==2 and result["TR"]["links"]==0, "Ошибка переноса")
        same, _ = run("6. Повторили поправку", (ops, rows))
        rebuilt, _ = run("7. Полностью пересчитали состояние с поправкой", (ops, rows), True)
        mart.require(not any(same["writes"].values()), "Повтор поправки изменил DM")
        mart.require(same["sha256"]==patch["sha256"]==rebuilt["sha256"], "Неполное обновление")
        print("OK. Обе проверки повтора и обе сверки с полным пересчётом прошли.")


if __name__ == "__main__":
    print("SQLite",sqlite3.sqlite_version)
    with TemporaryDirectory() as folder:
        replay(Path(folder)/"demo.sqlite3")
