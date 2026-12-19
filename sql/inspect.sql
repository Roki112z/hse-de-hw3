SELECT * FROM dm_quality ORDER BY snapshot_at,country,needs_review;
SELECT snapshot_at, russian_lei, country, age_days, needs_review, change_type
FROM dm_links ORDER BY snapshot_at,country,russian_lei;
SELECT snapshot_at, SUM(links) AS links, SUM(links*needs_review) AS review_count,
       SUM(stale) AS stale, SUM(fully) AS fully,
       ROUND(100.0*SUM(fully)/SUM(links),1) AS full_pct,
       ROUND(1.0*SUM(age_sum)/SUM(links),1) AS avg_age
FROM dm_quality GROUP BY snapshot_at ORDER BY snapshot_at;
