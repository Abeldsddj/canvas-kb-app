-- Evaluate only at upgrade. A new install keeps the schema default even after
-- its first course is added. Never overwrite an explicit choice.
INSERT OR IGNORE INTO settings(key, value)
SELECT 'auto_generate', 'false'
WHERE EXISTS (SELECT 1 FROM courses) OR EXISTS (SELECT 1 FROM settings);
