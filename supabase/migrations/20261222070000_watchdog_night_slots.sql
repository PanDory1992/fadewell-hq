-- Fix (22.12.2026): the external collector watchdog treated the planned night
-- gaps (01:00-09:00 Warsaw, account read only at 01/04/07) as an outage and
-- dispatched fallback account reads at 05:19, 06:34 and 08:19. At night a
-- read now counts as fresh for 200 minutes (longest planned gap 3 h + margin).
create or replace function public.claim_hq_vinted_watchdog_dispatch(p_stale_after_minutes integer default 70, p_cooldown_minutes integer default 55)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  control public.hq_collector_control%rowtype;
  is_degraded boolean;
  warsaw_hour int := extract(hour from now() at time zone 'Europe/Warsaw')::int;
  stale_after int := p_stale_after_minutes;
begin
  if p_stale_after_minutes<1 or p_stale_after_minutes>1440 then raise exception 'Invalid stale threshold'; end if;
  if p_cooldown_minutes<1 or p_cooldown_minutes>1440 then raise exception 'Invalid dispatch cooldown'; end if;
  if warsaw_hour between 1 and 9 then stale_after := greatest(p_stale_after_minutes, 200); end if;
  insert into public.hq_collector_control (collector_key) values ('vinted_live') on conflict (collector_key) do nothing;
  select * into control from public.hq_collector_control where collector_key='vinted_live' for update;
  is_degraded:=control.edge_degraded_until is not null and control.edge_degraded_until>now();
  if not is_degraded and control.last_complete_captured_at is not null and control.last_complete_captured_at>=now()-make_interval(mins=>stale_after) then
    return jsonb_build_object('accepted',false,'reason','fresh','last_complete_captured_at',control.last_complete_captured_at,'stale_after_minutes',stale_after);
  end if;
  if control.lease_run_id is not null and control.lease_until>now() then
    return jsonb_build_object('accepted',false,'reason','locked','lease_source',control.lease_source,'lease_until',control.lease_until);
  end if;
  if control.last_watchdog_dispatch_at is not null and control.last_watchdog_dispatch_at>=now()-make_interval(mins=>p_cooldown_minutes) then
    return jsonb_build_object('accepted',false,'reason','cooldown','last_watchdog_dispatch_at',control.last_watchdog_dispatch_at);
  end if;
  update public.hq_collector_control set last_watchdog_dispatch_at=now(),last_watchdog_dispatch_error=null,updated_at=now() where collector_key='vinted_live';
  return jsonb_build_object('accepted',true,'reason',case when is_degraded then 'edge_degraded' else 'stale' end,'last_complete_captured_at',control.last_complete_captured_at,'dispatched_at',now());
end;
$$;
