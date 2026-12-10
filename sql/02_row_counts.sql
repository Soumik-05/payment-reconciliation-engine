-- Business question: did every row we read from the raw files reach the database?
-- Returns rows loaded per source file, to compare with rows read from each CSV.

SELECT source_file, COUNT(*) AS rows_loaded
FROM settlements
GROUP BY source_file

UNION ALL
SELECT 'pos_sales.csv', COUNT(*) FROM sales

UNION ALL
SELECT 'stores.csv', COUNT(*) FROM stores;
