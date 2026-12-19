import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import mart
from prepare import reconstruct

A = "2026-11-29T08:00:00Z"
B = "2026-11-30T08:00:00Z"


class MartTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = mart.connect(Path(tmp.name) / "test.sqlite3")
        self.addCleanup(self.db.close)
        self.batches, self.rows = mart.inputs()

    def load(self):
        return mart.refresh(self.db, self.batches, self.rows)

    def metrics(self, at=B, country="*", review=0):
        return dict(self.db.execute(mart.sql("kpi.sql"), dict(at=at, country=country, review=review)).fetchone())

    def test_prepared_csv_matches_hw2(self):
        ops, ods = reconstruct()
        self.assertEqual(ops, [{k: int(v) if k.endswith("versions") else v
                                for k, v in b.items()} for b in self.batches])
        self.assertEqual(ods, mart.csv_rows("ods_relationship_history.csv"))
        self.assertEqual(len(ods), 6)

    def test_two_snapshots_and_unchanged_repeat(self):
        first = mart.refresh(self.db, *mart.inputs("snapshot_a"))
        self.assertEqual(first["detail_rows"], 4)
        second = self.load()
        self.assertEqual(second["touched"], [[B, c] for c in ("AE", "FR", "KZ", "TR")])
        again = self.load()
        self.assertFalse(again["touched"])
        self.assertEqual(sum(again["writes"].values()), 0)
        self.assertEqual(second["sha256"], again["sha256"])
        rebuilt = mart.refresh(self.db, self.batches, self.rows, full=True)
        self.assertEqual(second["sha256"], rebuilt["sha256"])

    def test_scd2_right_limit_and_sample_changes(self):
        self.load()
        rows = self.db.execute("SELECT snapshot_at,country,change_type,age_days FROM dm_links "
                               "WHERE country IN ('IN','FR','TR') ORDER BY 1,2")
        self.assertEqual(list(map(tuple, rows)), [(A,"FR","base",276), (A,"IN","base",226),
                                                 (B,"FR","changed",0), (B,"TR","new",130)])

    def test_numerators_and_empty_set(self):
        self.load()
        self.assertEqual(self.metrics(A)["review_count"],4)
        self.assertEqual(self.metrics(B)["full_pct"],25)
        self.assertEqual(self.metrics(B)["avg_age"],110.3)
        self.assertEqual(self.metrics(B,review=1)["avg_age"],155.5)
        self.assertEqual(self.metrics(B,"AE")["review_count"],1)  # оба основания, одна связь
        self.assertEqual(self.metrics(B,"IN")["links"],0)
        self.assertIsNone(self.metrics(B,"IN")["full_pct"])
        self.assertIsNone(self.metrics(B,"IN")["avg_age"])

    def test_180_day_boundary(self):
        self.load()
        tr = next(r for r in self.rows if r["foreign_jurisdiction"]=="TR")
        for days, expected in [(180,0),(181,1)]:
            tr["last_update"] = (datetime(2026,11,30)-timedelta(days=days)).strftime("%Y-%m-%dT12:00:00Z")
            self.assertEqual(self.load()["touched"], [[B,"TR"]])
            self.assertEqual(self.metrics(B,"TR")["review_count"], expected)

    def test_move_into_existing_group_and_drop(self):
        self.load()
        tr = next(r for r in self.rows if r["foreign_jurisdiction"]=="TR")
        tr["foreign_jurisdiction"]="FR"
        self.assertEqual(self.load()["touched"], [[B,"FR"],[B,"TR"]])
        self.assertEqual(self.metrics(B,"FR")["links"],2)
        self.assertEqual(self.metrics(B,"FR")["avg_age"],65)
        self.assertEqual(self.metrics(B,"FR")["full_pct"],50)
        self.assertEqual(self.metrics(B)["avg_age"],110.3)  # взвешенное среднее
        tr["registration_status"]="RETIRED"
        self.assertEqual(self.load()["touched"], [[B,"FR"]])
        self.assertEqual(self.metrics(B)["links"],3)
        self.assertFalse(self.load()["touched"])

    def test_filters_and_jurisdiction_prefix(self):
        for field, value in [("foreign_jurisdiction","RU-MOW"),("relationship_type","OTHER"),
                             ("relationship_status","INACTIVE"),("registration_status","RETIRED")]:
            self.batches, self.rows = mart.inputs()
            next(r for r in self.rows if r["foreign_jurisdiction"]=="TR")[field] = value
            self.load()
            self.assertEqual(self.metrics(B)["links"],3)
        self.batches, self.rows = mart.inputs()
        next(r for r in self.rows if r["foreign_jurisdiction"]=="TR")["foreign_jurisdiction"]="US-DE"
        self.load()
        self.assertEqual(self.metrics(B,"US")["links"],1)

    def test_rollback_on_bad_data(self):
        initial = self.load()["sha256"]
        self.rows[-1]["last_update"]="2026-12-15T12:00:00Z"
        with self.assertRaises(sqlite3.IntegrityError):
            self.load()
        self.assertEqual(mart.fingerprint(self.db), initial)
        self.assertEqual(mart.check(self.db)["detail_rows"], 8)
        self.rows.append(self.rows[0].copy())
        with self.assertRaisesRegex(ValueError, "Пересечение"):
            self.load()

    def test_reconciliation_detects_corruption(self):
        self.load()
        self.db.execute("UPDATE dm_quality SET age_sum=age_sum+1 WHERE country='KZ'")
        with self.assertRaisesRegex(ValueError, "Агрегаты"):
            mart.check(self.db)


if __name__ == "__main__":
    unittest.main()
