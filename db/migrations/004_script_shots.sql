-- Hookyard 003: M2b script quality. Additive only. Safe to run more than once.
-- Shot notes per beat for the edit stage: [{"beat": "hook|situation|point|cta", "line": spoken words, "shot": what is on screen}]
alter table scripts add column if not exists shots jsonb not null default '[]'::jsonb;
