-- Hookyard 007: M7 Connect page. Additive only; 001 to 006 are untouched. Safe to run more than once.
--
-- Builds on the account tables of 006 instead of adding a second accounts table:
--   platform_accounts (social accounts: tiktok, reels, shorts), ad_accounts (meta), platform_credentials (tokens).
-- Tokens are stored only as AES-256-GCM ciphertext made by apps/map/lib/tokens.ts with the key in env
-- HOOKYARD_TOKEN_KEY, in platform_credentials.access_token_enc / refresh_token_enc; key_version says which key
-- sealed them. Nothing writes credentials yet: the Connect page is a placeholder until the owner creates the
-- developer apps.

alter table platform_accounts add column if not exists display_name text;
alter table ad_accounts       add column if not exists display_name text;

alter table platform_credentials add column if not exists key_version int;
do $$ begin
    alter table platform_credentials add constraint platform_credentials_key_version_check
        check (key_version is null or key_version > 0);
exception when duplicate_object then null; end $$;
-- a ciphertext always comes with the key version that sealed it
do $$ begin
    alter table platform_credentials add constraint platform_credentials_sealed_check
        check ((access_token_enc is null and refresh_token_enc is null) or key_version is not null);
exception when duplicate_object then null; end $$;

-- One row per account for the Connect page: provider, profile, external account id, display name, state, scopes,
-- whether a token is held (never the token), key version and expiry.
create or replace view connect_accounts as
with accts as (
    select a.id, a.profile_id,
           case a.platform when 'tiktok' then 'tiktok' when 'reels' then 'instagram' else 'youtube' end as provider,
           coalesce(a.external_ref, a.handle) as external_account_id,
           coalesce(a.display_name, a.handle) as display_name,
           a.status, a.audited, a.platform in ('tiktok', 'shorts') as audit_required, a.is_demo
    from platform_accounts a
    union all
    select d.id, d.profile_id, 'meta_ads', coalesce(d.external_ref, 'ad account ' || d.id),
           coalesce(d.display_name, d.external_ref, 'Ad account'), d.status, true, false, d.is_demo
    from ad_accounts d
)
select x.provider || ':' || x.id as id, x.provider, x.profile_id, x.external_account_id, x.display_name,
       case
           when x.status in ('not_connected', 'disabled') then 'not_connected'
           when x.status = 'auth_expired' or c.status = 'auth_expired' or c.expires_at <= now() then 'token_expired'
           when c.status = 'revoked' then 'not_connected'
           when x.audit_required and not x.audited then 'needs_audit'
           else 'connected'
       end as state,
       coalesce(to_jsonb(c.scopes), '[]'::jsonb) as scopes,
       (c.access_token_enc is not null) as has_token,
       c.key_version, c.expires_at, x.is_demo
from accts x
left join platform_credentials c
       on c.profile_id = x.profile_id and c.provider = x.provider and c.account_ref = x.id::text;
