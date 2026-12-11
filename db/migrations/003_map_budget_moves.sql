-- Hookyard 003: M1b, the Map reads and writes Postgres. Additive only; 001 and 002 are untouched. Safe to run more than once.

-- Recorded budget moves. "Spend moved" on the Map is the sum of the approved rows here.
-- The Map writes one row when the owner approves a budget_move approval. `sandbox` says whether
-- sandbox mode was on at that moment (then nothing was actually spent).
create table if not exists budget_moves (
    id          bigint generated always as identity primary key,
    profile_id  bigint not null references profiles(id) on delete cascade,
    approval_id bigint references approvals(id) on delete set null,
    amount_usd  numeric not null check (amount_usd >= 0),
    status      text not null default 'approved' check (status in ('approved')),
    sandbox     boolean not null default true,
    is_demo     boolean not null default false,
    created_at  timestamptz not null default now()
);
create unique index if not exists budget_moves_approval_key on budget_moves(approval_id) where approval_id is not null;
create index if not exists budget_moves_profile_idx on budget_moves(profile_id, created_at desc);

-- Read paths of the Map.
create index if not exists variants_video_idx on variants(video_id);
create index if not exists posts_variant_idx on posts(variant_id);
create index if not exists ad_tests_variant_idx on ad_tests(variant_id);
