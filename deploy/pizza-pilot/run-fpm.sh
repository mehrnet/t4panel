#!/bin/sh
set -eu
. /etc/t4panel-pizza-pilot/php-paths.sh
case "${1:-}" in
    --check) exec "$T4PANEL_PHP_FPM" -t -y /etc/t4panel-pizza-pilot/fpm.conf ;;
    --serve) exec "$T4PANEL_PHP_FPM" -F -y /etc/t4panel-pizza-pilot/fpm.conf ;;
    *) echo "Expected --check or --serve" >&2; exit 1 ;;
esac
