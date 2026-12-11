-- Hookyard 006: M6 publishing and testing. Additive only; 001 to 005 are untouched. Safe to run more than once.

-- Connected social accounts per profile. No token is ever stored here (see platform_credentials).
create table if not exists platform_accounts (
    id                bigint generated always as identity primary key,
    profile_id        bigint not null references profiles(id) on delete cascade,
    platform          text not null check (platform in ('tiktok','reels','shorts')),
    handle            text not null,
    external_ref      text,                              -- platform user / IG user / channel id (not a secret)
    account_type      text,                              -- e.g. instagram: business | creator; tiktok: creator
    status            text not null default 'not_connected'
                      check (status in ('not_connected','connected','auth_expired','disabled')),
    audited           boolean not null default false,    -- TikTok / YouTube app audit cleared for this account's client
    privacy_level     text not null default 'private' check (privacy_level in ('private','friends','public')),
    organic_daily_cap int check (organic_daily_cap is null or organic_daily_cap >= 0),  -- null = engine default
    timezone          text not null default 'UTC',
    is_demo           boolean not null default false,
    created_at        timestamptz not null default now(),
    unique (profile_id, platform, handle)
);
create index if not exists platform_accounts_profile_idx on platform_accounts(profile_id, platform);

-- Ad accounts (Meta first; TikTok Ads later).
create table if not exists ad_accounts (
    id           bigint generated always as identity primary key,
    profile_id   bigint not null references profiles(id) on delete cascade,
    provider     text not null default 'meta',
    external_ref text,                                   -- act_<id>; not a secret
    page_ref     text,                                   -- Facebook Page id used as the ad identity
    status       text not null default 'not_connected'
                 check (status in ('not_connected','connected','auth_expired','disabled')),
    is_demo      boolean not null default false,
    created_at   timestamptz not null default now(),
    unique (profile_id, provider)
);

-- Shape of the encrypted token store. NOT implemented in M6: the engine only has the `none` credentials
-- implementation. A real store (owned by the Connect flow) keeps tokens encrypted with a key held outside the
-- database (key_id names which key); nothing here is ever plain text.
create table if not exists platform_credentials (
    id                bigint generated always as identity primary key,
    profile_id        bigint not null references profiles(id) on delete cascade,
    provider          text not null,                     -- tiktok | instagram | youtube | meta_ads
    account_ref       text not null,                     -- platform_accounts.id or ad_accounts.id as text
    access_token_enc  bytea,
    refresh_token_enc bytea,
    expires_at        timestamptz,
    scopes            text[] not null default '{}',
    key_id            text,
    status            text not null default 'connected' check (status in ('connected','auth_expired','revoked')),
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now(),
    unique (provider, profile_id, account_ref)
);

-- Rolling-window rate limiter, persisted so several workers and restarts agree. sandbox rows only count in sandbox.
create table if not exists rate_events (
    id          bigint generated always as identity primary key,
    bucket      text not null,                           -- e.g. tiktok:12:post
    units       int not null default 1,
    sandbox     boolean not null default true,
    ts          timestamptz not null default now(),
    post_id     bigint
);
create index if not exists rate_events_bucket_idx on rate_events(bucket, ts desc);

-- posts: account, organic rules, idempotency and actionable states.
alter table posts add column if not exists account_id          bigint references platform_accounts(id) on delete set null;
alter table posts add column if not exists video_id            bigint references videos(id) on delete cascade;
alter table posts add column if not exists caption             text;
alter table posts add column if not exists privacy             text;
alter table posts add column if not exists issue               text;       -- needs_audit | rate_limited | auth_expired | rejected | ...
alter table posts add column if not exists error_code          text;
alter table posts add column if not exists error_detail        text;
alter table posts add column if not exists attempts            int not null default 0;
alter table posts add column if not exists next_attempt_at     timestamptz;
alter table posts add column if not exists publishing_since    timestamptz;
alter table posts add column if not exists approval_id         bigint references approvals(id) on delete set null;
alter table posts add column if not exists last_request_log    jsonb;     -- redacted request plan of the last attempt
alter table posts add column if not exists is_simulated        boolean not null default false;

alter table posts drop constraint if exists posts_state_check;
alter table posts add constraint posts_state_check check (state in
    ('awaiting_approval','queued','publishing','sandboxed','posted','failed',
     'needs_audit','rate_limited','auth_expired','rejected'));

-- One organic post per base video per account (never two variants of one video on one account).
create unique index if not exists posts_account_video_uniq on posts(account_id, video_id) where account_id is not null;
-- With several accounts per platform the same variant can go to each of them once.
alter table posts drop constraint if exists posts_variant_id_platform_key;
create unique index if not exists posts_variant_platform_account_uniq on posts(variant_id, platform, coalesce(account_id, 0));
create index if not exists posts_account_sched_idx on posts(account_id, scheduled_for);
create index if not exists posts_due_idx on posts(state, scheduled_for);

update posts p set video_id = v.video_id from variants v where v.id = p.variant_id and p.video_id is null;

-- ad_tests: Meta ids, evidence and the simulated flag.
alter table ad_tests add column if not exists ad_platform   text not null default 'meta';
alter table ad_tests add column if not exists phase         text not null default 'running'
    check (phase in ('creative','running','ended'));
alter table ad_tests add column if not exists campaign_ref  text;
alter table ad_tests add column if not exists adset_ref     text;
alter table ad_tests add column if not exists creative_ref  text;
alter table ad_tests add column if not exists video_ref     text;
alter table ad_tests add column if not exists impressions   bigint;
alter table ad_tests add column if not exists views_3s      bigint;
alter table ad_tests add column if not exists clicks        bigint;
alter table ad_tests add column if not exists spend_usd     numeric;
alter table ad_tests add column if not exists win_prob      numeric;
alter table ad_tests add column if not exists ci_low        numeric;
alter table ad_tests add column if not exists ci_high       numeric;
alter table ad_tests add column if not exists evidence      jsonb not null default '{}'::jsonb;
alter table ad_tests add column if not exists is_simulated  boolean not null default false;
alter table ad_tests add column if not exists sandbox       boolean not null default true;
alter table ad_tests add column if not exists ends_at       timestamptz;

-- Stats snapshots (one row per read), every row says whether it is simulated.
create table if not exists ad_stats (
    id          bigint generated always as identity primary key,
    test_id     bigint not null references ad_tests(id) on delete cascade,
    profile_id  bigint not null references profiles(id) on delete cascade,
    as_of       timestamptz not null,
    hours       numeric not null,
    impressions bigint not null,
    views_3s    bigint not null,
    clicks      bigint not null,
    spend_usd   numeric not null,
    hold_3s     numeric,
    ctr         numeric,
    is_simulated boolean not null default false,
    is_demo     boolean not null default false,
    unique (test_id, as_of)
);
create index if not exists ad_stats_test_idx on ad_stats(test_id, as_of);

-- Budget proposals are approvals of kind budget_move; this records when the approved move was handed to the adapter.
alter table approvals add column if not exists executed_at     timestamptz;
alter table approvals add column if not exists executed_result jsonb;
