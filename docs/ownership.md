# Migration ownership

| Stage | Identity and access | Placement and observed state | Runtime and source |
| --- | --- | --- | --- |
| Read-only pilot | t4panel API owns sessions and revocable owner-to-bot grants. An operator verifies ownership before enrollment. | Botsaz API supplies confirmed placement and zone reports. t4panel reads this inventory and refuses access when placement cannot be verified. | Botsaz zone runs PHP, Telegram, cron, and MariaDB. The t4panel agent reads only the authorized bot's files and tables. |
| Drafts and deploys | t4panel API continues to authorize each bot operation. | Botsaz API continues to supply placement and runtime status. t4panel records draft and build status separately. | t4panel owns Git revisions and drafts. Botsaz zone remains the only controller that activates releases and reconciles runtime configuration. |
| Runtime cutover | t4panel API owns sessions, permissions, and operator authorization. | t4panel API owns placement for each migrated bot. The assigned t4panel agent reports actual runtime state. | The t4panel agent owns runtime for migrated bots. Botsaz retains control of bots still awaiting cutover. |

Bot ownership grants and placement are separate. A zone move does not change who owns the bot. The API checks the current placement before issuing an agent grant. Each grant covers one bot, one zone, and one operation.

Record the active controller per bot before enabling runtime writes in t4panel. Revoke the old controller's write access at handoff and reject stale state reports from it. Verify a recoverable copy before cutover. If the new runtime has accepted writes, carry those writes back before reactivating the prior controller.

## Pilot inventory

Read zone-confirmed placement and deployment status from Botsaz API inventory. On the assigned host, use the local deployment record to resolve the package, version, instance directory, and shared release directory. Provision a bot-scoped read-only MariaDB identity for the viewer. Keep raw deployment records, runtime credentials, and database connection information on the zone. Fixture data should include only the fields required to exercise this mapping.

The [deployment fixtures](../contracts/fixtures/botsaz-deployments.json) use synthetic bot IDs and database names with the deployment fields and path layout from Botsaz source. The pizza host reported both pilot bots live during the read-only inspection. Recheck confirmed placement before enrolling an owner.

A scoped read of the authoritative Botsaz deployment inventory confirmed both
pilot bots live on pizza. At verification, `8863203143` ran Mirzabot 0.9 and
`8973044179` ran Faoxima 1.2.0. Use current inventory at enrollment because
placement can change.
