-- Все даты имеют один формат ISO 8601 UTC с суффиксом Z.
CREATE TABLE IF NOT EXISTS ops_applied_batch (
    batch_id TEXT NOT NULL UNIQUE,
    snapshot_at TEXT NOT NULL PRIMARY KEY,
    inserted_versions INTEGER NOT NULL CHECK (inserted_versions >= 0),
    closed_versions INTEGER NOT NULL CHECK (closed_versions >= 0)
);

CREATE TABLE IF NOT EXISTS ods_relationship_history (
    russian_lei TEXT NOT NULL CHECK(length(russian_lei)=20),
    russian_name TEXT NOT NULL,
    foreign_lei TEXT NOT NULL CHECK(length(foreign_lei)=20 AND foreign_lei<>russian_lei),
    foreign_name TEXT NOT NULL,
    foreign_jurisdiction TEXT NOT NULL,
    relationship_type TEXT NOT NULL,
    relationship_status TEXT NOT NULL,
    registration_status TEXT NOT NULL,
    evidence_url TEXT NOT NULL,
    last_update TEXT NOT NULL,
    corroboration_level TEXT NOT NULL
        CHECK(corroboration_level IN ('FULLY_CORROBORATED','PARTIALLY_CORROBORATED','ENTITY_SUPPLIED_ONLY')),
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    opened_by TEXT NOT NULL REFERENCES ops_applied_batch(batch_id),
    closed_by TEXT REFERENCES ops_applied_batch(batch_id),
    PRIMARY KEY (russian_lei, valid_from),
    CHECK(valid_to IS NULL OR valid_to > valid_from),
    CHECK((closed_by IS NULL) = (valid_to IS NULL))
);

-- Состояние на каждую успешную поставку. Дата публикации не заменяет дату наблюдения.
DROP VIEW IF EXISTS v_wanted;
CREATE VIEW v_wanted AS
WITH dates AS (
    SELECT snapshot_at, LAG(snapshot_at) OVER (ORDER BY snapshot_at) AS prev_at
    FROM ops_applied_batch
), eligible AS (
    SELECT h.*, substr(foreign_jurisdiction,1,2) AS country
    FROM ods_relationship_history AS h
    WHERE relationship_type = 'IS_DIRECTLY_CONSOLIDATED_BY'
      AND relationship_status = 'ACTIVE' AND registration_status = 'PUBLISHED'
      AND substr(foreign_jurisdiction,1,2) <> 'RU'
), current_rows AS (
    SELECT d.snapshot_at, d.prev_at, h.*,
           CAST(julianday(date(d.snapshot_at))-julianday(date(h.last_update)) AS INTEGER) AS age_days
    FROM dates AS d JOIN eligible AS h
      ON h.valid_from <= d.snapshot_at
     AND (h.valid_to IS NULL OR d.snapshot_at < h.valid_to)
)
SELECT c.snapshot_at, c.russian_lei, c.russian_name, c.foreign_lei, c.foreign_name,
       c.country, c.foreign_jurisdiction, c.last_update, c.age_days, c.corroboration_level,
       (c.age_days > 180 OR c.corroboration_level = 'ENTITY_SUPPLIED_ONLY') AS needs_review,
       CASE WHEN c.prev_at IS NULL THEN 'base'
            WHEN p.russian_lei IS NULL THEN 'new'
            WHEN p.valid_from <> c.valid_from THEN 'changed'
            ELSE 'same' END AS change_type,
       c.evidence_url
FROM current_rows AS c
LEFT JOIN eligible AS p ON p.russian_lei = c.russian_lei
    AND p.valid_from <= c.prev_at AND (p.valid_to IS NULL OR c.prev_at < p.valid_to);

-- Слой детализации позволяет расшифровать каждую ячейку агрегата.
CREATE TABLE IF NOT EXISTS dm_links (
    snapshot_at TEXT NOT NULL,
    russian_lei TEXT NOT NULL,
    russian_name TEXT NOT NULL,
    foreign_lei TEXT NOT NULL,
    foreign_name TEXT NOT NULL,
    country TEXT NOT NULL CHECK(length(country)=2 AND country<>'RU'),
    foreign_jurisdiction TEXT NOT NULL,
    last_update TEXT NOT NULL,
    age_days INTEGER NOT NULL CHECK(age_days>=0),
    corroboration_level TEXT NOT NULL,
    needs_review INTEGER NOT NULL CHECK(needs_review IN (0,1)),
    change_type TEXT NOT NULL CHECK(change_type IN ('base','new','changed','same')),
    evidence_url TEXT NOT NULL,
    PRIMARY KEY(snapshot_at,russian_lei)
);
CREATE INDEX IF NOT EXISTS ix_links_country_age
ON dm_links(country, snapshot_at, age_days DESC, russian_lei);

-- Главная витрина хранит аддитивные компоненты, а не готовые проценты.
CREATE TABLE IF NOT EXISTS dm_quality (
    snapshot_at TEXT NOT NULL,
    country TEXT NOT NULL CHECK(length(country)=2 AND country<>'RU'),
    needs_review INTEGER NOT NULL CHECK(needs_review IN (0,1)),
    links INTEGER NOT NULL CHECK(links>0),
    fully INTEGER NOT NULL CHECK(fully>=0),
    partly INTEGER NOT NULL CHECK(partly>=0),
    supplied INTEGER NOT NULL CHECK(supplied>=0),
    stale INTEGER NOT NULL CHECK(stale BETWEEN 0 AND links),
    age_sum INTEGER NOT NULL CHECK(age_sum>=0),
    PRIMARY KEY(snapshot_at,country,needs_review),
    CHECK(links=fully+partly+supplied)
);
