-- Hookyard 001: initial schema (Postgres 13+).
-- Every content table has profile_id (brand profile, white-label) and is_demo (labelled sample data).

create table if not exists profiles (
    id             bigint generated always as identity primary key,
    slug           text not null unique,
    name           text not null,
    allowed_claims jsonb not null default '[]'::jsonb,   -- product claims the claims checker accepts
    is_demo        boolean not null default false,
    created_at     timestamptz not null default now()
);

create table if not exists brand_kits (
    id           bigint generated always as identity primary key,
    profile_id   bigint not null references profiles(id) on delete cascade,
    product_name text,
    product_url  text,
    voice_notes  text,
    palette      jsonb not null default '{}'::jsonb,
    logo_uri     text,
    extra        jsonb not null default '{}'::jsonb,
    is_demo      boolean not null default false,
    created_at   timestamptz not null default now()
);
create index if not exists brand_kits_profile_idx on brand_kits(profile_id);

-- profile_id null = app-wide setting (app_name, logo, colours); otherwise per-profile.
create table if not exists settings (
    id         bigint generated always as identity primary key,
    profile_id bigint references profiles(id) on delete cascade,
    key        text not null,
    value      jsonb not null default 'null'::jsonb,
    updated_at timestamptz not null default now()
);
create unique index if not exists settings_global_key on settings(key) where profile_id is null;
create unique index if not exists settings_profile_key on settings(profile_id, key) where profile_id is not null;

create table if not exists jobs (
    id              bigint generated always as identity primary key,
    profile_id      bigint references profiles(id) on delete cascade,
    type            text not null,
    payload         jsonb not null default '{}'::jsonb,
    status          text not null default 'queued' check (status in ('queued','running','done','dead')),
    attempts        int not null default 0,
    max_attempts    int not null default 3,
    idempotency_key text unique,
    locked_at       timestamptz,
    locked_by       text,
    run_after       timestamptz not null default now(),
    last_error      text,
    result          jsonb,
    is_demo         boolean not null default false,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);
create index if not exists jobs_claim_idx on jobs(run_after, id) where status = 'queued';
create index if not exists jobs_running_idx on jobs(locked_at) where status = 'running';
create index if not exists jobs_profile_idx on jobs(profile_id);

create table if not exists agent_log (
    id         bigint generated always as identity primary key,
    ts         timestamptz not null default now(),
    profile_id bigint references profiles(id) on delete cascade,
    job_id     bigint references jobs(id) on delete set null,
    agent      text not null,
    department text not null,
    message    text not null,
    status     text not null default 'done' check (status in ('running','done','failed','waiting_for_you')),
    is_demo    boolean not null default false
);
create index if not exists agent_log_profile_ts_idx on agent_log(profile_id, ts desc);
create index if not exists agent_log_agent_idx on agent_log(agent);

create table if not exists trends (
    id           bigint generated always as identity primary key,
    profile_id   bigint not null references profiles(id) on delete cascade,
    kind         text not null check (kind in ('format','hook','sound','ad')),
    title        text not null,
    evidence_url text,
    score        numeric,
    data         jsonb not null default '{}'::jsonb,
    is_demo      boolean not null default false,
    created_at   timestamptz not null default now()
);
create index if not exists trends_profile_idx on trends(profile_id, created_at desc);

create table if not exists hooks (
    id             bigint generated always as identity primary key,
    profile_id     bigint not null references profiles(id) on delete cascade,
    batch_key      text not null,                       -- identifies the brief run that produced it
    text           text not null,
    angle          text,
    claims         jsonb not null default '[]'::jsonb,
    status         text not null default 'approved' check (status in ('approved','rejected')),
    reject_reasons jsonb not null default '[]'::jsonb,
    is_demo        boolean not null default false,
    created_at     timestamptz not null default now()
);
create index if not exists hooks_profile_batch_idx on hooks(profile_id, batch_key);

create table if not exists scripts (
    id             bigint generated always as identity primary key,
    profile_id     bigint not null references profiles(id) on delete cascade,
    hook_id        bigint references hooks(id) on delete set null,
    body           text not null,
    claims         jsonb not null default '[]'::jsonb,
    status         text not null default 'approved' check (status in ('approved','rejected')),
    reject_reasons jsonb not null default '[]'::jsonb,
    is_demo        boolean not null default false,
    created_at     timestamptz not null default now()
);
create index if not exists scripts_profile_idx on scripts(profile_id);
create index if not exists scripts_hook_idx on scripts(hook_id);

create table if not exists avatars (
    id             bigint generated always as identity primary key,
    profile_id     bigint not null references profiles(id) on delete cascade,
    external_id    text not null,
    name           text not null,
    picked_by_user boolean not null default false,
    meta           jsonb not null default '{}'::jsonb,
    is_demo        boolean not null default false,
    created_at     timestamptz not null default now(),
    unique (profile_id, external_id)
);

create table if not exists voice_tracks (
    id          bigint generated always as identity primary key,
    profile_id  bigint not null references profiles(id) on delete cascade,
    script_id   bigint references scripts(id) on delete set null,
    voice_id    text,
    storage_uri text,
    duration_s  numeric,
    is_demo     boolean not null default false,
    created_at  timestamptz not null default now()
);
create index if not exists voice_tracks_script_idx on voice_tracks(script_id);

-- base videos (the ~62 a week that get filmed once)
create table if not exists videos (
    id             bigint generated always as identity primary key,
    profile_id     bigint not null references profiles(id) on delete cascade,
    script_id      bigint references scripts(id) on delete set null,
    avatar_id      bigint references avatars(id) on delete set null,
    voice_track_id bigint references voice_tracks(id) on delete set null,
    storage_uri    text,
    footage_uri    text,
    duration_s     numeric,
    state          text not null default 'made',
    is_demo        boolean not null default false,
    created_at     timestamptz not null default now()
);
create index if not exists videos_profile_idx on videos(profile_id, created_at desc);

-- 20 versions of a base video, each with a different first 3 seconds
create table if not exists variants (
    id          bigint generated always as identity primary key,
    profile_id  bigint not null references profiles(id) on delete cascade,
    video_id    bigint not null references videos(id) on delete cascade,
    hook_id     bigint references hooks(id) on delete set null,
    label       text not null,                         -- "Hook A" .. "Hook T"
    storage_uri text,
    is_demo     boolean not null default false,
    created_at  timestamptz not null default now(),
    unique (video_id, label)
);
create index if not exists variants_profile_idx on variants(profile_id);

create table if not exists posts (
    id            bigint generated always as identity primary key,
    profile_id    bigint not null references profiles(id) on delete cascade,
    variant_id    bigint not null references variants(id) on delete cascade,
    platform      text not null check (platform in ('tiktok','reels','shorts')),
    state         text not null default 'awaiting_approval'
                  check (state in ('awaiting_approval','queued','sandboxed','posted','failed')),
    external_id   text,
    ai_label      boolean not null default true,
    scheduled_for timestamptz,
    posted_at     timestamptz,
    is_demo       boolean not null default false,
    created_at    timestamptz not null default now(),
    unique (variant_id, platform)
);
create index if not exists posts_profile_state_idx on posts(profile_id, state);

create table if not exists ad_tests (
    id          bigint generated always as identity primary key,
    profile_id  bigint not null references profiles(id) on delete cascade,
    variant_id  bigint not null references variants(id) on delete cascade,
    platform    text not null,
    external_id text,
    hold_3s     numeric,
    ctr         numeric,
    budget_usd  numeric not null default 0,
    state       text not null default 'testing' check (state in ('winner','testing','paused')),
    is_demo     boolean not null default false,
    started_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    unique (variant_id, platform)
);
create index if not exists ad_tests_profile_state_idx on ad_tests(profile_id, state);

create table if not exists approvals (
    id         bigint generated always as identity primary key,
    profile_id bigint not null references profiles(id) on delete cascade,
    kind       text not null,                          -- post_batch | budget_move | ...
    payload    jsonb not null default '{}'::jsonb,
    state      text not null default 'pending' check (state in ('pending','approved','not_yet')),
    decided_at timestamptz,
    is_demo    boolean not null default false,
    created_at timestamptz not null default now()
);
create index if not exists approvals_profile_state_idx on approvals(profile_id, state);

create table if not exists cost_ledger (
    id         bigint generated always as identity primary key,
    ts         timestamptz not null default now(),
    profile_id bigint references profiles(id) on delete cascade,
    slot       text not null,
    plugin     text not null,
    amount_usd numeric not null default 0,
    note       text,
    is_demo    boolean not null default false
);
create index if not exists cost_ledger_profile_ts_idx on cost_ledger(profile_id, ts desc);
