-- 009: repair. An early draft of 008 was applied to the live database from a feature branch before the file was
-- finished. That draft named the approvals column `decided_in_sandbox`; the final 008 (and all code) uses
-- `given_in_sandbox`. Because migrations are tracked by file name, the final 008 never re-ran.
-- This migration brings either shape to the final one. It is idempotent and a no-op on a database that already
-- has the final 008.

do $$
begin
    if exists (select 1 from information_schema.columns
               where table_schema = current_schema() and table_name = 'approvals' and column_name = 'decided_in_sandbox') then
        if exists (select 1 from information_schema.columns
                   where table_schema = current_schema() and table_name = 'approvals' and column_name = 'given_in_sandbox') then
            -- both exist: the draft column carries nothing the final one lacks for undecided rows; drop it
            alter table approvals drop column decided_in_sandbox;
        else
            alter table approvals rename column decided_in_sandbox to given_in_sandbox;
        end if;
    end if;
end $$;

alter table approvals add column if not exists given_in_sandbox boolean;

-- The trigger function, exactly as in the final 008.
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
