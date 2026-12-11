-- Hookyard 002: M2 Scripts + Trends. Additive only; 001 is untouched. Safe to run more than once.

-- Trend rows say where they came from and what proves it.
alter table trends add column if not exists source   text not null default 'unknown';
alter table trends add column if not exists evidence text;            -- a link, or the word 'seed'
alter table trends add column if not exists observed jsonb;           -- numbers from a real source; null for seed/stub rows

-- Hooks: angle already exists. Add the two-stage check record and rewrite history.
alter table hooks add column if not exists source           text not null default 'generated'
    check (source in ('generated','review_quote'));
alter table hooks add column if not exists rewrite_attempted boolean not null default false;
alter table hooks add column if not exists rewritten         boolean not null default false;  -- approved text came from the rewrite
alter table hooks add column if not exists original_text     text;     -- set when a rewrite was attempted
alter table hooks add column if not exists rewrite_attempt   text;     -- the rewrite that was tried (kept when it failed too)
alter table hooks add column if not exists stages            jsonb not null default '{}'::jsonb;  -- {"regex": {...}, "llm": {...}, "first_attempt": {...}}
alter table hooks add column if not exists quote             jsonb;    -- {"author","source","url"} for a quoted real review

-- Scripts: hook + body + call to action, first 3 seconds marked.
alter table scripts add column if not exists angle             text;
alter table scripts add column if not exists hook_text         text;
alter table scripts add column if not exists body_text         text;
alter table scripts add column if not exists cta_text          text;
alter table scripts add column if not exists first_3s_end      int;     -- character offset in `body` where about 3 spoken seconds end
alter table scripts add column if not exists word_count        int;
alter table scripts add column if not exists est_seconds       numeric;
alter table scripts add column if not exists rewrite_attempted boolean not null default false;
alter table scripts add column if not exists rewritten         boolean not null default false;
alter table scripts add column if not exists stages            jsonb not null default '{}'::jsonb;
-- scripts.body (from 001) holds the full spoken text: hook + body + call to action.
