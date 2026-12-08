ARG PHP_VERSION=8.5
FROM php:${PHP_VERSION}-fpm-bookworm

RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends acl mariadb-server python3 util-linux \
    && docker-php-ext-install -j2 mysqli \
    && if php -r 'exit(PHP_VERSION_ID >= 80500 ? 0 : 1);'; then :; else docker-php-ext-install -j2 opcache; fi \
    && php -r 'exit(extension_loaded("Zend OPcache") ? 0 : 1);' \
    && rm -rf /var/lib/apt/lists/*
