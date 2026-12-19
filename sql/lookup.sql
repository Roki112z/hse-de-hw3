-- Карточка детализации одной страны. Сортировка однозначна при равном возрасте.
SELECT russian_lei, russian_name, foreign_name, age_days, needs_review
FROM dm_links
WHERE country=:country AND snapshot_at=:at
ORDER BY age_days DESC, russian_lei
LIMIT 20;
