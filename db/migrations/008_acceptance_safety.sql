-- 008: acceptance-review safety fixes (additive, idempotent).
--
-- 1. Approvals record whether they were given while sandbox was on. The flag is set by the database itself (trigger),
--    from the global setting `sandbox_state`, whoever writes the decision (Map or engine), so no caller can forget it.
--    Live actions refuse an approval given in sandbox or decided before sandbox was turned off.
-- 2. Posts: a `publishing` claim carries an idempotency token, a heartbeat (visibility timeout) and the moment the first
--    request that can create a public post was sent; a post whose outcome is unknown goes to `needs_check` instead of
--    being sent again.
-- 3. Jobs: `waiting_for_gpu_budget` (presenter work parked until the Modal monthly budget allows it).

alter table approvals add column if not exists given_in_sandbox boolean;   -- null = decided before this migration (treated as sandbox)
alter table approvals add column if not exists renewed_from bigint references approvals(id) on delete set null;

-- Sandbox switch in the database. Missing row = sandbox ON (fail closed).
insert into settings(profile_id, key, value)
select null, 'sandbox_state', jsonb_build_object('on', true, 'changed_at', now(), 'off_since', null, 'by', 'migration 008')
where not exists (select 1 from settings where profile_id is null and key = 'sandbox_state');

create or replace function hk_approval_sandbox_flag() returns trigger language plpgsql as $$
declare
    st jsonb;
begin
    if new.state = 'approved' and (tg_op = 'INSERT' or old.state is distinct from 'approved') then
        select value into st from settings where profile_id is null and key = 'sandbox_state';
        new.given_in_sandbox := coalesce((st->>'on')::boolean, true);
        new.decided_at := clock_timestamp();          -- the decision time is the database's, never the caller's
    elsif tg_op = 'UPDATE' then
        new.given_in_sandbox := old.given_in_sandbox;   -- cannot be rewritten after the decision
        if old.state = 'approved' then
            new.decided_at := old.decided_at;
        end if;
    else
        new.given_in_sandbox := null;
    end if;
    return new;
end $$;

drop trigger if exists approvals_sandbox_flag on approvals;
create trigger approvals_sandbox_flag before insert or update on approvals
    for each row execute function hk_approval_sandbox_flag();

-- Posts: idempotent publishing.
alter table posts add column if not exists publish_token  text;
alter table posts add column if not exists heartbeat_at   timestamptz;
alter table posts add column if not exists create_sent_at timestamptz;
alter table posts add column if not exists check_reason   text;

alter table posts drop constraint if exists posts_state_check;
alter table posts add constraint posts_state_check check (state in
    ('awaiting_approval','queued','publishing','sandboxed','posted','failed',
     'needs_audit','rate_limited','auth_expired','rejected','needs_check'));
create index if not exists posts_publishing_idx on posts(state, heartbeat_at) where state = 'publishing';

-- Jobs: a parked state the dashboard can show.
alter table jobs drop constraint if exists jobs_status_check;
alter table jobs add constraint jobs_status_check check (status in ('queued','running','done','dead','waiting_for_gpu_budget'));
create index if not exists jobs_waiting_idx on jobs(status) where status = 'waiting_for_gpu_budget';
