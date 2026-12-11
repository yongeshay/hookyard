-- Hookyard 005: M4 Edit and M5 Variants. Additive only. Safe to run more than once.
-- Base videos: the AI-presenter flag, the quality-gate results of the last attempt, and render metadata (hook boundary,
-- caption words, b-roll, music note, timings, both attempts).
alter table videos add column if not exists ai_label boolean not null default true;
alter table videos add column if not exists gates    jsonb   not null default '{}'::jsonb;
alter table videos add column if not exists gates_ok boolean;
alter table videos add column if not exists meta     jsonb   not null default '{}'::jsonb;

-- Variants: letter A to T next to the label, state for resume (done or failed), the same flag and gates per variant.
alter table variants add column if not exists letter   text check (letter is null or letter ~ '^[A-T]$');
alter table variants add column if not exists state    text not null default 'done' check (state in ('done','failed'));
alter table variants add column if not exists error    text;
alter table variants add column if not exists ai_label boolean not null default true;
alter table variants add column if not exists gates    jsonb   not null default '{}'::jsonb;
alter table variants add column if not exists gates_ok boolean;
alter table variants add column if not exists meta     jsonb   not null default '{}'::jsonb;
-- one variant per hook per base video (idempotent re-runs)
create unique index if not exists variants_video_hook_uniq on variants(video_id, hook_id) where hook_id is not null;
