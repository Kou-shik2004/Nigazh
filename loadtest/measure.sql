-- Bytes per row from the real table and index sizes (standard 14, Data). Run after ANALYZE.
SELECT c.relname AS table_name,
       c.reltuples::bigint AS rows,
       pg_size_pretty(pg_total_relation_size(c.oid)) AS total,
       round(pg_relation_size(c.oid) / nullif(c.reltuples, 0)) AS table_bytes_per_row,
       round(pg_indexes_size(c.oid) / nullif(c.reltuples, 0)) AS index_bytes_per_row
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname = 'public'
ORDER BY pg_total_relation_size(c.oid) DESC;
