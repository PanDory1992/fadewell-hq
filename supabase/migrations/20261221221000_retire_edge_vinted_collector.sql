-- P0 (audit 21.12.2026): the Edge collector is retired (Vinted answered 403);
-- hourly collection runs through Gateway v2. Its circuit-breaker state is
-- cleared so Operations and the watchdog no longer report an Edge outage.
-- The cron job hq-vinted-primary-hourly already calls hq-github-scheduler.
update public.hq_collector_control
   set edge_degraded_until = null, edge_degraded_reason = null
 where collector_key = 'vinted_live';
