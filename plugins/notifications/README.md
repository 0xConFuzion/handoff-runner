# Notifications (and Watchdog)

Two independent `service` plugins share alerting:

| Plugin | Responsibility |
| --- | --- |
| `watchdog` | Detects stuck runs, waiting approvals, database errors, and low disk. Can optionally stop a stuck run or retry a failed one. Publishes alerts on the app event bus. |
| `notifications` | Delivers alerts to external channels. Mirrors the run lifecycle itself, so it is useful without the watchdog. |

Either can be enabled alone. Enable them in **Plugins → Services**. Both are
disabled by default, and their configuration options only appear while enabled.

## Notifiers

| Provider | Fields |
| --- | --- |
| Slack | Slack webhook URL |
| Discord | Discord webhook URL (posted with `wait=true` for error bodies) |
| Telegram | Bot token + chat id |
| Pushover | App token + user key |
| Opsgenie | API key (alerts are deduplicated by alias) |
| PagerDuty | Routing key (Events API v2; incidents resolve when a run recovers) |
| Gotify | Server URL + app token |
| Generic webhook | Any URL; receives a structured JSON envelope |

Webhook URLs and tokens are `secret` fields: stored server-side in SQLite and
redacted from API responses. HTTPS is required except for loopback/private
Gotify servers. Redirects are refused so a webhook can never downgrade to plain
HTTP. Configure at least one notifier, then press **Send test notification**.

## Flood control

`notify_level` sets the floor: `errors` (critical only), `important` (default,
warnings and up), or `everything`. Per-rule switches (`notify_run_started`,
`notify_run_finished`, `notify_item_success`, `notify_item_failed`) can disable
individual notifications; per-item success is off by default. A cooldown
(default 300 s) suppresses repeats.

## Message content

Run-finished notifications include file/step counts, duration, one line per
finished handoff, and a capped error list with exit codes, failure notes, and
the last log lines. Payload sizes are clipped per provider (Discord 2 000,
Telegram 4 096, Pushover 1 024, Slack/Opsgenie large).

## Alert bus

The watchdog publishes `alert` events on `RunManager.publish`:

```json
{
  "rule": "run.stuck",
  "severity": "critical",
  "title": "Run #12 looks stuck",
  "lines": ["no output for 12 min"],
  "key": "run.stuck:12",
  "run_id": 12,
  "resolve": false,
  "ts": "2026-12-07T20:00:00+00:00"
}
```

Any subscriber can consume them; the schema lives in
`handoff_runner/alerts.py`. The notifications service applies `notify_level`
to bus alerts as well.

## Upgrading from the combined watchdog

On first start, notifications copies the old notifier settings from
`plugin.watchdog.*` to `plugin.notifications.*` when the new key is unset. It
never overwrites values you have already saved.
