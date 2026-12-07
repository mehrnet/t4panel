FROM python:3.12-slim
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      mariadb-server mariadb-client git openssl php-cli php-fpm php-mysql && rm -rf /var/lib/apt/lists/*
