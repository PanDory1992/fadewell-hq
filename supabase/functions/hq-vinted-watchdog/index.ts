// RETIRED 22.12.2026 (one scheduler). This endpoint was called every 5
// minutes by the external Google Apps Script "FADEWELL Vinted Watchdog" and
// dispatched fallback account reads when the snapshot looked stale. It did not
// know the night slots and doubled the Vinted traffic at night. The hourly
// read and its :32 retry now come only from pg_cron (dispatch_hq_vinted_primary,
// retry_hq_vinted_primary_if_missed). This stub never dispatches anything; it
// answers 200 so the Apps Script stays quiet until its trigger is removed.
Deno.serve(() => new Response(JSON.stringify({
  status: 'retired',
  replacement: 'pg_cron: dispatch_hq_vinted_primary (:07) and retry_hq_vinted_primary_if_missed (:32)',
}), { status: 200, headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }));
