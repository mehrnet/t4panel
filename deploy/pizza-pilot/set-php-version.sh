#!/bin/sh
# Root-owned, single-bot helper. The agent must never choose a path or command.
set -eu
[ "$(id -u)" = 0 ] || { echo 'root required' >&2; exit 1; }
[ "$#" = 1 ] || { echo 'expected version' >&2; exit 2; }
case "$1" in 8.2|7.4|8.1|8.3|8.4|8.5|8.6) version=$1 ;; *) echo 'unsupported version' >&2; exit 2 ;; esac
T4PANEL_PHP_VERSION=$version
if [ "$version" = 8.2 ]; then
    [ -x /usr/bin/php8.2 ] && [ -x /usr/sbin/php-fpm8.2 ] || exit 3
else
    [ -x "/opt/t4panel/php/$version/usr/bin/php$version" ] && [ -x "/opt/t4panel/php/$version/usr/sbin/php-fpm$version" ] || exit 3
fi
. /etc/t4panel-pizza-pilot/php-paths.sh
cli=$T4PANEL_PHP_CLI
fpm=$T4PANEL_PHP_FPM
for ext in curl pdo_mysql mysqli mbstring xml gd zip bcmath; do
    "$cli" -r "exit(extension_loaded('$ext') ? 0 : 1);" || { echo "missing extension: $ext" >&2; exit 3; }
done
runuser -u t4pilot886320 --preserve-environment -- "$fpm" -t -y /etc/t4panel-pizza-pilot/fpm.conf >/dev/null 2>&1 || { echo 'invalid FPM configuration' >&2; exit 3; }
exec 9>/run/lock/t4panel-8863203143-php.lock
flock -n 9 || { echo 'version change in progress' >&2; exit 4; }
if systemctl is-active --quiet t4panel-8863203143-cron.service; then
    echo 'cron is running; try again after it finishes' >&2; exit 4
fi
settings=/etc/t4panel-pizza-pilot/php-version.env
backup=$(mktemp /etc/t4panel-pizza-pilot/.php-version.backup.XXXXXXXX)
cp -p "$settings" "$backup"
rollback() {
    result=$?
    if [ "$result" -ne 0 ]; then
        cp -p "$backup" "$settings"
        systemctl restart t4panel-8863203143-php.service || true
        systemctl start t4panel-8863203143-webhook.service || true
        systemctl start t4panel-8863203143-cron.timer || true
    fi
    rm -f "$backup"
}
trap rollback EXIT
systemctl stop t4panel-8863203143-cron.timer
if systemctl is-active --quiet t4panel-8863203143-cron.service; then
    systemctl start t4panel-8863203143-cron.timer
    echo 'cron started during switch; try again' >&2; exit 4
fi
next=$(mktemp /etc/t4panel-pizza-pilot/.php-version.next.XXXXXXXX)
chmod 644 "$next"
printf 'T4PANEL_PHP_VERSION=%s\n' "$version" > "$next"
mv -f "$next" "$settings"
systemctl restart t4panel-8863203143-php.service
systemctl start t4panel-8863203143-webhook.service
systemctl is-active --quiet t4panel-8863203143-php.service
systemctl is-active --quiet t4panel-8863203143-webhook.service
systemctl start t4panel-8863203143-cron.timer
