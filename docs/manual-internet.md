# Running the HubSuite internet desk

The venue can keep its existing Cudy Wi-Fi and upstream connection. A cashier with a phone can manage the front desk. HubSuite stores the start and end times on the server. Closing the browser or locking the phone leaves a running session open.

**Network access is manual.** Give the customer the venue's guest connection details in person. HubSuite does not need the Wi-Fi password, control the access point, detect the customer's connection, impose bandwidth limits or block a returning device. Once a guest knows the shared password, that guest can reconnect. Treat the desk as a record of agreed service and charges. Avoid promising a technical cut-off.

## Manager setup

1. Deploy the application with migration `core.0065_manual_internet_desk` and its static assets. The switch defaults to off. Applying the migration alone leaves the existing workflow selected.
2. Finish any existing customer internet sessions before switching. Standalone unlimited owner and team grants stay open and separate from the customer desk. In **الإنترنت**, choose **إعداد الإدارة اليدوية** at `/staff/internet/manual/settings/`. A manager with owner or admin privileges can change the policy and packages.
3. Enable **إدارة الإنترنت يدوياً من هَبّ** and choose whether to serve guests, members or both. Decide if the cashier needs a guest phone number. Save the current prices before accepting customers.
4. For hourly use, enable metering, enter the hourly SYP rate and choose any grace period, minimum minutes, rounding increment, minimum charge and session cap. A blank product selection creates a dedicated service item hidden from the menu and POS. Existing sessions keep their original price rules and service item.
5. For prepaid time, choose **الأسعار والباقات** → **إضافة باقة**. Review any existing packages before selling. Use a single timed session for a one-visit pass. Use a minute balance for time the customer can reuse. For a validity period, enter both its value and unit. Only offer prices and services approved for the venue.
6. Optional customer requests use `/wifi/` or the menu. Enable both customer visits and internet self-service. Customer visits also affect ordering and table accounts. Leave self-service off to let staff handle every step. A customer needs an existing data connection to submit a web request. Staff can always start directly on their own phone.

## Front desk on a phone

1. Open `/staff/internet/` and choose **بدء جلسة** or the matching request number under **طلبات الزبائن**. Check the customer and the table. If the customer already has a food bill, select that visit to get a combined receipt. A standalone metered session or package sale opens its own visit.
2. Choose the service. Confirm the price with the customer and help them connect to the guest Wi-Fi. Test the connection together. Only then tick the confirmation and start. A customer request alone creates no bill.
3. Check **الجلسات الجارية**. The desk refreshes its list about every 30 seconds while visible. A warning appears at five minutes remaining and at expiry. The last refresh time and a connection warning help identify a stale display. These are on-screen warnings. There is no background notification on a locked phone. Check the desk again when reopening the phone.
4. Select **إنهاء** when the customer finishes. If the session was started from a guest request, that same browser can also stop its own timer. Staff-started sessions without a request stay under staff control. A stop records billable use. Ask the customer to disconnect and record **تمّت المتابعة**. That acknowledgment never collects a payment.
5. Choose **الحساب** to collect in the regular cashier. Settlement and close finalizes any running meter on the visit before collecting the combined balance. Inspect the final amount. If a service interruption requires a time correction, make it **before** settling the visit.
6. Before closing the venue, check open sessions, pending requests, follow-ups and unpaid visits separately. An empty list of active sessions alone is not proof of payment.

## Billing rules

| Choice | What is charged |
| --- | --- |
| Hourly | The current estimate updates with server time. Finishing posts the final fee to the visit once. A session within the grace period costs zero. Beyond grace, apply the minimum and rounding to the full elapsed time. The configured cap is per session. |
| New package | One sale on the visit at the applicable package or membership price. Ending usage does not sell it again. A single-session pass is spent on that visit. |
| Included membership minutes | Select the member and the included-minutes option. HubSuite checks the active subscription and applicable benefit. Usage is capped by the available reservation. No extra order is issued for covered minutes. |
| Existing pass | Select the correct voucher and owner. For a reusable guest balance, record a phone at sale and verify the same phone on a subsequent visit. A pass tied to an open visit stays with that visit. |
| Complimentary | An owner or admin can start a free session. No fee is posted. |

A member with multiple eligible subscriptions or a package-specific benefit needs the corresponding voucher. The desk guards against overlapping internet sessions for the same visit, member or recorded guest phone. For a walk-in without a phone, check the guest list before starting a separate visit.

## Outages, corrections and rollback

- If the connection drops, write down the actual time. Once the service is back, reload the desk to see whether the earlier action was saved. A server timer continues across a local outage. Unsubmitted actions cannot reach HubSuite offline.
- An owner or admin can enter the actual earlier end time or a corrected metered amount and a reason on the end screen. The time must fall between the start and the current time. Use the existing cashier correction workflow for a bill already settled.
- To return to the previous workflow, finish the active manual sessions, review the open bills and follow-ups, restore the previous self-service preference and switch off manual mode. Keep the additive migration and historical transactions. Reversing the migration removes the desk's tracking fields.
- Keep the venue connection independent from this release. No changes to the upstream service or router administration are required.

## Verification

Run the normal PostgreSQL-backed Django suite. The targeted checks are `python manage.py test core.tests.test_manual_internet` and, with Playwright and Chromium available, `python manage.py test core.browser_workflows`. Use a test database and synthetic customer identities. The verification screens use example rates.
