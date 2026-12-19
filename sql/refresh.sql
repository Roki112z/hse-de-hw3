-- Транзакция начата в mart.py. Сравниваем обе стороны, чтобы не пропустить
-- удаление, перенос в другую группу или исправление старой поставки.
DROP TABLE IF EXISTS temp.wanted;
CREATE TEMP TABLE wanted AS SELECT * FROM v_wanted;
CREATE UNIQUE INDEX temp.uq_wanted ON wanted(snapshot_at,russian_lei);

DROP TABLE IF EXISTS temp.dirty;
CREATE TEMP TABLE dirty (
    snapshot_at TEXT NOT NULL, country TEXT NOT NULL,
    PRIMARY KEY(snapshot_at,country)
) WITHOUT ROWID;
WITH removed AS (SELECT * FROM dm_links EXCEPT SELECT * FROM wanted),
     added AS (SELECT * FROM wanted EXCEPT SELECT * FROM dm_links)
INSERT INTO dirty
SELECT snapshot_at, country FROM removed
UNION
SELECT snapshot_at, country FROM added;

-- Для принудительного пересчёта обрабатываем также неизменившиеся группы.
INSERT OR IGNORE INTO dirty
SELECT snapshot_at, country FROM wanted WHERE :full = 1
UNION
SELECT snapshot_at, country FROM dm_quality WHERE :full = 1;

DELETE FROM dm_quality WHERE (snapshot_at,country) IN (SELECT * FROM dirty);
DELETE FROM dm_links   WHERE (snapshot_at,country) IN (SELECT * FROM dirty);
INSERT INTO dm_links
SELECT w.* FROM wanted AS w JOIN dirty USING(snapshot_at,country);

INSERT INTO dm_quality(snapshot_at,country,needs_review,links,fully,partly,supplied,stale,age_sum)
SELECT snapshot_at, country, needs_review, COUNT(*),
       SUM(corroboration_level='FULLY_CORROBORATED'),
       SUM(corroboration_level='PARTIALLY_CORROBORATED'),
       SUM(corroboration_level='ENTITY_SUPPLIED_ONLY'),
       SUM(age_days>180), SUM(age_days)
FROM dm_links JOIN dirty USING(snapshot_at,country)
GROUP BY snapshot_at, country, needs_review;
