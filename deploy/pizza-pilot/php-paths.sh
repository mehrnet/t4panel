#!/bin/sh
case "${T4PANEL_PHP_VERSION:-}" in
    8.2) T4PANEL_PHP_CLI=/usr/bin/php8.2; T4PANEL_PHP_FPM=/usr/sbin/php-fpm8.2 ;;
    7.4|8.1|8.3|8.4|8.5|8.6)
        root="/opt/t4panel/php/$T4PANEL_PHP_VERSION"
        T4PANEL_PHP_CLI="$root/usr/bin/php$T4PANEL_PHP_VERSION"
        T4PANEL_PHP_FPM="$root/usr/sbin/php-fpm$T4PANEL_PHP_VERSION"
        PHPRC="$root/config/php.ini"
        PHP_INI_SCAN_DIR="$root/config/conf.d"
        export PHPRC PHP_INI_SCAN_DIR ;;
    *) echo "Invalid PHP version" >&2; exit 1 ;;
esac
test -x "$T4PANEL_PHP_CLI"
test -x "$T4PANEL_PHP_FPM"
