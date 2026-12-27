# Cron Watchdog Alerts

Scheduled actions fail silently: the queue stalls, a worker dies, a job raises
an error every night — and you find out days later when invoices were never mailed.
This module emails administrators when a scheduled action fails, hangs, or is
overdue beyond a configurable lag. Actions you switched off are not reported. Free, LGPL-3, Odoo 14.0 – 20.0.

## Installation
1. Install from **Apps** (search "Cron Watchdog Alerts").
2. Standard `mail` and `web` modules only. Active immediately with sensible
   defaults (60-minute lag, one alert per action per 24 h).

## Configuration
Optional System Parameters (Settings → Technical → System Parameters):
- `cron_watchdog_alert.enabled` — `False` disables all alerting (default on).
- `cron_watchdog_alert.lag_minutes` — how overdue an action must be before it
  counts as stalled (default 60, minimum 15 to avoid noise from a busy queue).
Per-action: open a Scheduled Action → **Watchdog** section → tick
**Exclude from Watchdog** for jobs you don't care about.

## Usage
- A watchdog job checks every 30 minutes; failing and overdue actions trigger one email to
  all Settings administrators (sent immediately, not queued — the mail queue
  itself may be the thing that is down).
- A lightweight, throttled check also runs on normal backend page loads, so
  **even a fully dead cron worker is caught** while people keep using Odoo.
- An action that is still running is reported when it is overdue and was already
  seen running one lag earlier.
- Each action re-alerts at most once per 24 hours; the last alert time is
  visible on the action's form (not updated while the action is still running).
- If the email cannot be sent, it is tried again at the next check.

## Honest limits
If the cron worker is dead AND nobody opens Odoo, no in-Odoo mechanism can
alert you — pair this with an external uptime check if you need that guarantee.
Page loads served from a read-only database replica do not run the check.

## Notes per version
Same behaviour on 14.0 – 20.0. Tests run on 17.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
