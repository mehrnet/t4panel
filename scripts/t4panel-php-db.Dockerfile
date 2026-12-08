ARG PHP_VERSION
FROM php:${PHP_VERSION}-fpm-bookworm

RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends mariadb-server python3 util-linux \
    && docker-php-ext-install -j2 mysqli opcache \
    && rm -rf /var/lib/apt/lists/*
