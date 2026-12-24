# FADEWELL storefront operations

The public storefront is a separate projection of public Vinted facts. It is
not a view over the HQ ledger and never contains purchase cost, margin, Gmail
evidence, owner data, or other accounting fields.

## Data flow

1. Supabase cron dispatches `.github/workflows/storefront-sync.yml` every 15
   minutes through the authenticated `hq-github-scheduler` Edge Function. The
   workflow can also be started manually. After a successful sync it dispatches `storefront-updated` to the
   public site repository, which starts a build immediately. The site's hourly
   schedule remains as a fallback.
2. `cloud/storefront_live_sync.py` reads the live wardrobe once, immediately
   updates cheap catalogue facts, and enriches only new, incomplete or
   rotating cached records from detail pages. A detail-page block preserves the
   last complete description, measurements and gallery and resumes later.
3. `cloud/storefront_sync.py` accepts only Vinted category evidence for the
   jeans/trousers scope, parses measurements deterministically, and writes the
   whitelisted `fadewell_storefront_products` table.
4. Supabase RLS exposes only rows with `published = true`. A row is publishable
   only with an allowed Vinted category, at least one photo, a description, and
   all baseline measurements: waist, rise, inseam, leg opening, overall length.
   Incomplete rows remain private but are classified in `publication_notes`;
   the owner-only health/completeness RPCs surface action-required records and
   keep out-of-scope Vinted categories and operationally excluded non-DEN
   listings separate from measurement work. Explicit measurement ranges retain
   their source display and numeric bounds. The shared `operational_scope.json`
   exclusion list is applied by storefront sync, so a non-DEN listing cannot be
   republished merely because its Vinted category and measurements look complete.
5. The website reads this table using the publishable key. All purchasing stays
   on Vinted.

## Event-driven site build

The HQ repository needs the `FADEWELL_SITE_DISPATCH_TOKEN` Actions secret. It
should be a fine-grained GitHub token restricted to `PanDory1992/fadewell-site`
with repository Contents read/write permission, used only to create a
`repository_dispatch` event. If the secret is absent, the sync still succeeds
and the site's hourly fallback continues; GitHub prints a warning in the sync
run.

The normal HQ Vinted collector is deliberately independent. A storefront
detail or gallery failure cannot interrupt ledger snapshots or reconciliation.

## Availability states

- A listing returned by the current Vinted wardrobe is `available`.
- A listing absent from one wardrobe response is unchanged. Absence is not
  evidence of a sale, deletion or hidden state; explicit HQ sale and Storefront
  visibility actions own those decisions.
- A listing HQ knows was replaced stops being offered (`available = false`,
  never `sold`): HQ deleted it in a relist, or its DEN now points to another
  Vinted listing. If it is in fact still live, the next Storefront read marks it
  available again.
- Only a canonical `SOLD` state in `hq_ledger_items` marks the public record as
  sold and moves it into the Pair Archive.
- Published sold records are retained permanently.

## Pair-specific condition notes

The original Vinted description remains the evidence source. Storefront
rendering removes the seller-introduction formula, the duplicated measurement
block, and the closing sales clause, but it must retain all pair-specific
condition prose — including a line beginning with `Condition:`. If an archive
record was recovered without its original description, the Pair File states
that the notes were not recovered and points to the archived photographs; it
must not invent condition facts.

## Archive start

There is no historical backfill. The permanent archive floor is 2026-08-01.
Only HQ-confirmed sales on or after that date can be recovered or moved into
the Pair Archive. The workflow passes this date explicitly and the sync code
rejects any earlier cutoff. Old sold listings are not reconstructed from
incomplete evidence.

## Privacy-preserving storefront metrics

The public site sends only a finite event name, a finite page name and an
optional published Vinted item ID. Supabase aggregates those events directly
into daily counters. It stores no raw click rows, cookies, visitor/session IDs,
IP addresses, user agents or device identifiers. Retention is limited to two
years and daily ingestion is capped for the free plan.

The owner-only dashboard is `web/storefront.html`. On an owner/test device,
open any fadewell.eu page once with `?tracking=off` to persistently pause these
counters. Use `?tracking=on` to resume. Normal visitors receive no identifier.

## Verification

Before deployment:

```text
python -m unittest discover -s cloud -p 'test_*.py'
node scripts/check_mojibake.mjs web
git diff --check
```

After deployment, require a green `Sync FADEWELL Storefront` run, verify the
public REST response contains only the documented columns, and test Shop,
Finder, one available Pair File, one sold Pair File, and the Vinted hand-off on
the live domain.

## 30–90 day content operating cadence

- Weekly for the first month: check Search Console sitemap read date, indexed
  Pair File coverage and unexpected crawl exclusions. Do not manually submit
  every Pair URL.
- Monthly: record non-brand queries, impressions, CTR, indexed coverage,
  Pair-to-Vinted click-rate and Finder-to-Pair click-rate. Change prominent
  copy only when at least one full comparison window supports it.
- Every six months: review the measurement, sizing and silhouette guides for
  accuracy; refresh examples and links when the wardrobe vocabulary changes.
- Repurpose verified Pair DNA and archive evidence into Instagram detail posts
  and guide examples. A sold Pair remains a comparison and credibility asset,
  not a dead end.
- Potential backlinks must come from relevant vintage-denim resources,
  Warsaw/local profiles or genuinely useful guide citations. Draft outreach
  first; do not send external messages without owner approval.
