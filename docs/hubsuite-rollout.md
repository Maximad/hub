# HubSuite rollout and shift checks

This release changes reporting, checkout, discovery, staff screens and the weekly management review. It adds one optional measurement table. It does not rewrite existing sales, ledger entries, stock counts or closed periods.

## Release sequence

1. Record the deployed revision, timezone, configured business cutoff, active public flags, payment accounts, open shifts and named engineering and finance leads. Confirm the production hostname and TLS before changing any public links. Internal links are relative.
2. Follow [the production backup procedure](production-backups.md). Verify the database and matching media in an isolated restore, including a private receipt and a public image. Record the backup identifier, duration and next drill. Keep integrations disconnected in the restored environment.
3. Build from the reviewed change, with locked dependencies. Rehearse on staging. Run `python manage.py migrate --noinput` for `core.0064_guest_journey`, then collect static assets and run the existing release checks. Deploy matching templates, CSS and JavaScript together. Purge old static assets from the browser or edge cache using the normal release process.
4. Sign in as a manager and open **الأداء المالي → مراجعة آخر سبعة أيام** at `/staff/reports/week/`. Check reports and cash close separately. Show the cashier how to use **طلب 15**, **جلسة 15**, **O-15** and **V-15**. A conflicting bare number requires a choice. Verify table, time, amount and remaining balance before posting.
5. For the first two closes, reconcile every receipt, reversal, outstanding bill and active meter. Assign every difference to a named person. Recompute prior reports for comparison before considering any ledger correction. Never create a compensating sale merely to make the prior report agree.
6. If a financial discrepancy or repeated posting appears, pause collection on the affected till. Record the original request and receipt, then check the ledger before retrying. Use the existing release rollback procedure with the previous revision and matching assets. Leave the additive measurement table in place during an application rollback. Restoring an older database after real transactions requires a separate reconciliation plan.

## Public content and member access

| Setting | Release behavior |
| --- | --- |
| `PUBLIC_HOMEPAGE_ENABLED` | Existing gate stays in control. Run `python manage.py public_site_readiness --strict` in the enabled staging configuration. |
| `PUBLIC_VENUE_ADDRESS`, `PUBLIC_VENUE_HOURS`, `PUBLIC_VENUE_MAP` | Defaults use [هَب السويداء on Google Maps](https://www.google.com/maps/place/هَب+السويداء/@32.705006,36.5671031,17z/data=!3m1!4b1!4m6!3m5!1s0x151bd500571ddcf9:0x9285178e3515f28d!8m2!3d32.705006!4d36.569678!16s%2Fg%2F11zzy907vr), PH39+VP3, noon to midnight. Confirm the venue entrance on a physical phone. Update hours when the schedule changes. |
| `PUBLIC_VENUE_CONTACT` | Blank until the venue supplies an approved HTTPS contact page. |
| `PUBLIC_VENUE_PHOTO_ID` | Zero keeps the fallback artwork. Set only to a reviewed, active, publishable catalog image. Check image rights and Arabic alternative text. |
| `PUBLIC_ATTENDANCE_RESPONSE` | Optional Arabic reply window. Name the reviewer and agree on a window before publishing it. A request still needs review. |
| `MEMBER_LOGIN_DELIVERY_BACKEND` | Keep disabled until the existing provider is ready. Set to `webhook` with `MEMBER_LOGIN_WEBHOOK_URL` and the provider's `MEMBER_LOGIN_WEBHOOK_TOKEN` through the secret store. Use an authenticated HTTPS endpoint, never a public test receiver. The in-memory backend is for tests only. |

Test the provider with a consenting test member. Receive a code, complete verification, try a replay, verify an expired code, check resend limits, and try a timeout and an unknown phone. Confirm consistent recovery messages and no codes in logs. Keep the existing identity-checked desk fallback while delivery is unavailable. No provider credentials are included here.

## How to read the numbers

- Sales use the order creation time in the business timezone. With cutoff 04:00, a 01:30 sale belongs to the previous day. Methods reflect active, unreversed payments attached to those orders. Cash movements use their posting day. An older bill paid today can therefore change an older sales report while contributing to today's drawer.
- A cancelled order keeps its record and separate cancellation value. It contributes no sales, units, receivable or cost estimate. A delivery status alone does not void a bill. Record actual spoilage independently. The daily CSV adds `cancelled_value_syp` at the end and quotes embedded commas and line breaks.
- The performance report defaults to this month and the preceding three calendar months. Month changes compare equal numbers of days. Totals cover the whole selected range. A missing cost, current-cost fallback or flagged historical import prevents a confident operating result. The weekly product review uses saved costs, pre-discount item revenue and current availability. Unallocated discounts cannot establish realized price per item.
- Current unpaid visits and independent bills are live, regardless of age. The oldest timestamp is the opening or creation time. A running meter may create a final charge at closure. Approval alone never starts a pending managed meter. Estimates use the stored rate, grace, minimum and rounding at page load. Refresh before quoting. Customer minute allowances retain the existing midnight reset.
- Service times use completed, recorded pairs of transitions within the seven-day window. Stations and four-hour time bands identify bottlenecks. Direct completions and missing transitions do not become zero-minute samples. Prioritize a count and recipe review for high-selling items with missing costs. Check package conversions and yield, current supplier prices, waste records and receipt evidence before repricing.
- Attendance requests, approved requests and recorded arrivals are different populations. Use each event finance link for verified ticket receipts, reversals, allocated expenses and the local room-hour calculation. The trial calculator uses actual inputs, leaves missing fields blank and posts no money. Compare a similar weekday, time and space. Confirm displaced trade, outstanding costs and refunds before drawing a conclusion.
- The renewal count is a conservative proxy. It requires another activated, paid, unreversed subscription to the same plan starting exactly at expiry. Late renewals, early starts and plan changes require separate review. Use the occupancy calculator with actual usage and staff time, then compare visits in equal windows before and after joining. Meter fees are not additional revenue to add to billed orders.

## Optional first-party measurements

`PUBLIC_JOURNEY_METRICS=false` by default. Review the venue's disclosure, retention policy and access before enabling it. Set up a daily `python manage.py prune_guest_metrics` run while data is retained. The command keeps the latest 35 business dates. Turning off measurement stops new observations. It does not delete old rows automatically.

Only anonymous requests without a Do Not Track or Global Privacy Control opt-out are eligible. The site uses first-party sessions and short-lived signed form tokens. Observations contain a random key, business date, channel, intent or takeaway flags and an optional link to the submitted order. The order can contain personal data. Protect database access accordingly. The measurement table does not store raw search text, IP addresses, phone numbers or a device profile.

A homepage session counts once per business date and calendar state. Directions and contact clicks indicate intent, never confirmed footfall. A cart begins with the first item on a menu form. Reloading a new form can start a new cart. Retries on the same form count once. QR and general menu are separate, takeaway is identified by the selected fulfillment mode. The accepted numerator counts linked orders currently accepted, preparing, ready or served. JavaScript blocking, abandoned sessions, delivery errors and signed token expiry can affect these estimates. Keep operational reconciliations independent of measurement.

## Venue acceptance record

| Lead | Rehearsal | Record before expanding |
| --- | --- | --- |
| Venue | Five first-time guests find the entrance, hours and menu, search, recover from no results and check out. | Completions, time, every assist, wrong item, abandoned cart and suggested copy change. |
| Shift | Waiter selects a bill, adds modifiers, hands over to prep and serves. Cashier locates an old account, reviews the meter and closes. | Queue ages, choice errors, item handoff delays, receipt references and open-owner list. |
| Finance | Interrupt collection, retry the same request, disconnect a printer, reprint, reverse a mistaken tender and close. | A single valid collection, matching ledger and drawer, withdrawal and variance owner. |
| Network | Try an offline router and lost notification, restore connectivity and retry. | No charge before activation, one session, one final bill and a named escalation contact. |
| Events | Try a full performance, duplicate request, withdrawal and a lost browser. Compare one event with a matched non-event period. | Verified receipts, refunds, attendance, direct costs, displaced trade and contribution per room-hour. |
| Membership | Pilot one plan and an off-peak internet offer. | Actual benefit and support costs, repeat visits, renewal cohort and contribution per occupied seat-hour. |

Use the first two weeks for a baseline. Set thresholds with the venue before expanding an offer. A second venue requires a separate decision on data isolation, onboarding, recovery, support effort and willingness to pay. No trial, publication, deployment or campaign starts from this checklist.
