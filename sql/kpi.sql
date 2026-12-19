-- :country = '*' для всех стран. :review = 1 оставляет очередь проверки.
SELECT COUNT(*) AS groups_count,
       COALESCE(SUM(links),0) AS links,
       COALESCE(SUM(fully),0) AS fully,
       COALESCE(SUM(partly),0) AS partly,
       COALESCE(SUM(supplied),0) AS supplied,
       COALESCE(SUM(links*needs_review),0) AS review_count,
       COALESCE(SUM(stale),0) AS stale,
       ROUND(100.0*SUM(fully)/NULLIF(SUM(links),0),1) AS full_pct,
       ROUND(1.0*SUM(age_sum)/NULLIF(SUM(links),0),1) AS avg_age
FROM dm_quality
WHERE snapshot_at = :at AND (:country='*' OR country=:country)
  AND (:review=0 OR needs_review=1);
