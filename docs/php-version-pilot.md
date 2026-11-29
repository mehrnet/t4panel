# PHP version selection pilot

Pizza has PHP 8.2.33 from the system packages and isolated PHP 7.4.33, 8.1.34, 8.3.37,
8.4.28, 8.5.13 and 8.6.0 under `/opt/t4panel/php`. The isolated distributions were
extracted from signed Sury Debian packages, with their own PHP configuration;
they are not registered in dpkg and require an explicit maintenance/update
process. The system PHP default remains 8.2.33.

For test bot `8863203143`, the PHP version setting applies to both the web FPM
worker and cron CLI. The agent authenticates the bot session and forwards a
validated version to a root-owned, socket-activated helper restricted to the
agent UID. The helper validates the runtimes and extensions, avoids switching
while cron is running, and restores the previous setting on ordinary failure.
The FPM process is restarted during a change; in-flight requests can be
interrupted. Abrupt server failures still need a durable recovery protocol.

The bot currently uses PHP 8.5.13. Its upstream Mirzabot 0.9 requires at least
8.5.12. This is a single-bot pilot, not general multi-tenant provisioning.

The pilot cron runner and the PHP switcher share an exclusive lock. A cron
run holds it through PHP execution; a scheduled run that finds it held skips
that tick, and a version change refuses to proceed while it is held. The
root-owned lock file is recreated at boot by `t4panel-pilot-lock.conf`. This
is coordination for the current pilot, not yet the shared scheduler. After
acquiring the lock, the runner reads the version file again, so a service
environment prepared before a completed switch cannot select an old version.
