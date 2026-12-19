create table public.trading_devices (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    name text not null check (char_length(name) between 1 and 100),
    last_seen_at timestamptz,
    account_snapshot jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table public.trading_commands (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    device_id uuid not null references public.trading_devices(id) on delete cascade,
    action text not null check (
        action in ('scan_once', 'start_auto', 'stop_auto', 'close_positions')
    ),
    confirmed boolean not null default false check (confirmed),
    status text not null default 'pending' check (
        status in ('pending', 'processing', 'completed', 'failed')
    ),
    expires_at timestamptz not null default (now() + interval '60 seconds'),
    result text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index trading_commands_pending_idx
    on public.trading_commands (device_id, created_at)
    where status = 'pending';

alter table public.trading_devices enable row level security;
alter table public.trading_commands enable row level security;

grant select on public.trading_devices to authenticated;
grant select, insert on public.trading_commands to authenticated;

create policy trading_devices_select_owner
    on public.trading_devices
    for select to authenticated
    using (user_id = (select auth.uid()));

create policy trading_commands_select_owner
    on public.trading_commands
    for select to authenticated
    using (user_id = (select auth.uid()));

create policy trading_commands_insert_owner
    on public.trading_commands
    for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and confirmed
        and status = 'pending'
        and result is null
        and expires_at <= now() + interval '60 seconds'
        and exists (
            select 1
            from public.trading_devices d
            where d.id = device_id
              and d.user_id = (select auth.uid())
        )
    );

create function public.register_trading_device(
    p_name text,
    p_device_id uuid default null
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    v_id uuid := coalesce(p_device_id, gen_random_uuid());
    v_result uuid;
begin
    if auth.uid() is null then
        raise exception 'Authentication required';
    end if;
    if p_name is null or char_length(trim(p_name)) not between 1 and 100 then
        raise exception 'Device name must be between 1 and 100 characters';
    end if;

    insert into public.trading_devices as existing (id, user_id, name, last_seen_at)
    values (v_id, auth.uid(), trim(p_name), now())
    on conflict (id) do update
        set name = excluded.name,
            last_seen_at = now()
        where existing.user_id = auth.uid()
    returning id into v_result;

    if v_result is null then
        raise exception 'Device is not owned by this account';
    end if;
    return v_result;
end;
$$;

create function public.heartbeat_trading_device(
    p_device_id uuid,
    p_snapshot jsonb
)
returns void
language plpgsql
security definer
set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then
        raise exception 'Authentication required';
    end if;
    update public.trading_devices
       set last_seen_at = now(),
           account_snapshot = coalesce(p_snapshot, '{}'::jsonb)
     where id = p_device_id
       and user_id = auth.uid();
    if not found then
        raise exception 'Device is not owned by this account';
    end if;
end;
$$;

create function public.claim_trading_command(p_device_id uuid)
returns table (command_id uuid, action text, confirmed boolean)
language plpgsql
security definer
set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then
        raise exception 'Authentication required';
    end if;
    if not exists (
        select 1
        from public.trading_devices d
        where d.id = p_device_id
          and d.user_id = auth.uid()
    ) then
        raise exception 'Device is not owned by this account';
    end if;

    update public.trading_commands c
       set status = 'failed',
           result = 'Command expired before the connector received it',
           updated_at = now()
     where c.user_id = auth.uid()
       and c.device_id = p_device_id
       and c.status = 'pending'
       and c.expires_at <= now();

    return query
    with candidate as (
        select c.id
        from public.trading_commands c
        where c.user_id = auth.uid()
          and c.device_id = p_device_id
          and c.status = 'pending'
          and c.expires_at > now()
        order by c.created_at
        for update skip locked
        limit 1
    ),
    claimed as (
        update public.trading_commands c
           set status = 'processing',
               updated_at = now()
          from candidate
         where c.id = candidate.id
        returning c.id, c.action, c.confirmed
    )
    select claimed.id, claimed.action, claimed.confirmed
    from claimed;
end;
$$;

create function public.finish_trading_command(
    p_command_id uuid,
    p_status text,
    p_result text
)
returns void
language plpgsql
security definer
set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then
        raise exception 'Authentication required';
    end if;
    if p_status not in ('completed', 'failed') then
        raise exception 'Invalid command result status';
    end if;
    update public.trading_commands
       set status = p_status,
           result = left(coalesce(p_result, ''), 2000),
           updated_at = now()
     where id = p_command_id
       and user_id = auth.uid()
       and status = 'processing';
    if not found then
        raise exception 'Command is not claimable by this account';
    end if;
end;
$$;

revoke all on function public.register_trading_device(text, uuid) from public, anon;
revoke all on function public.heartbeat_trading_device(uuid, jsonb) from public, anon;
revoke all on function public.claim_trading_command(uuid) from public, anon;
revoke all on function public.finish_trading_command(uuid, text, text) from public, anon;

grant execute on function public.register_trading_device(text, uuid) to authenticated;
grant execute on function public.heartbeat_trading_device(uuid, jsonb) to authenticated;
grant execute on function public.claim_trading_command(uuid) to authenticated;
grant execute on function public.finish_trading_command(uuid, text, text) to authenticated;
