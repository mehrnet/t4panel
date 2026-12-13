# Diagnosing a delayed Telegram reply

Start with the send time, timezone and bot ID of one observed message. A webhook
can finish quickly even when a user waited several minutes for the reply.

| Interval | Evidence on the owning zone |
| --- | --- |
| Telegram message creation to receiver intake | On t4panel, the first durable acceptance logs the age of new messages and channel posts at least 30 seconds old. Telegram timestamps have one-second precision. Check the zone clock. |
| Intake to local completion | On Botsaz, correlate the same update's ingress lock creation and completion marker. On t4panel, check the bot's durable inbox and completion receipt. The workspace's last processing duration covers dispatch only and can belong to a different update. |
| Outbound reply | Establish whether the bot called a send method and received a successful Telegram API result. The recipient can confirm when the reply became visible. A local completion receipt alone establishes neither event. |

To read the delayed-intake records for one bot on t4panel, run the following
on its owning zone, with the numeric bot ID in the shell variable `bot_id`.

```sh
journalctl -u t4panel-updates --since '30 minutes ago' --utc --no-pager -o cat |
  grep -F "Late Telegram message bot=$bot_id "
```

The diagnostic logs only the bot ID, update ID and age in seconds. A callback or
edit can refer to an old message. Neither is included. During an incident,
record the queue depths and observation times alongside the trace. An empty
queue after a batch was delivered cannot establish when it first arrived.

## December 13 receiver rollout

The runtime archive from [CI run 49077733376](https://github.com/mehrnet/t4panel/actions/runs/49077733376)
supplied the receiver module. Its SHA-256 on the dedicated two-bot zone was
`bf8e23c00fc0027b7c38463281e86e6abfb0ffb0ec0daa9671d0bcfd2534d247`.
Both protected receiver checks returned 204, both webhook registrations
matched, and the respective completion receipt counts stayed at 22 and 21
across the restart. Delayed intake and duplicate suppression were exercised
in CI. The rollout check used health requests and sent no Telegram messages.
