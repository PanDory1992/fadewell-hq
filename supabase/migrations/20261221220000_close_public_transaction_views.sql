-- P0 (audit 21.12.2026): three views ran with their owner's rights
-- (SECURITY DEFINER), had no owner check and were readable by the anon role,
-- i.e. by anyone holding the public client key. They now run with the
-- caller's rights, so the owner-only RLS of the underlying tables applies
-- (hq_external_events, hq_vinted_transactions, *_state_events, *_message_links
-- all have "is_hq_owner()" SELECT policies). Anon loses every grant; the
-- signed-in owner keeps read access through those policies.
alter view public.hq_vinted_transaction_message_current set (security_invoker = true);
alter view public.hq_vinted_transaction_current set (security_invoker = true);
alter view public.hq_vinted_operations_exceptions set (security_invoker = true);

revoke all on public.hq_vinted_transaction_message_current from anon, public;
revoke all on public.hq_vinted_transaction_current from anon, public;
revoke all on public.hq_vinted_operations_exceptions from anon, public;

revoke insert, update, delete, truncate, references, trigger on public.hq_vinted_transaction_message_current from authenticated;
revoke insert, update, delete, truncate, references, trigger on public.hq_vinted_transaction_current from authenticated;
revoke insert, update, delete, truncate, references, trigger on public.hq_vinted_operations_exceptions from authenticated;
grant select on public.hq_vinted_transaction_message_current, public.hq_vinted_transaction_current,
  public.hq_vinted_operations_exceptions to authenticated, service_role;
