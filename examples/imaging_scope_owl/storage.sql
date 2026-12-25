UNION ALL
SELECT s.seriesOf_key AS study, 'StoredImage/' || o.key AS item
FROM StoredImage o JOIN Series s ON s.key = o.storedIn_key
