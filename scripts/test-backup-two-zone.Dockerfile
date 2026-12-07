FROM python:3.12-slim
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      mariadb-server mariadb-client git openssl php-cli php-fpm php-mysql python3 util-linux \
      && rm -rf /var/lib/apt/lists/*
RUN groupadd -r t4b8863203143 && useradd -r -M -g t4b8863203143 -d /nonexistent \
      -s /usr/sbin/nologin t4b8863203143 && groupadd -r t4b8973044179 \
      && useradd -r -M -g t4b8973044179 -d /nonexistent -s /usr/sbin/nologin t4b8973044179 \
      && mkdir -p /t4panel /opt/t4panel \
      /etc/t4panel /etc/t4panel-scheduler /var/lib/t4panel-lifecycle /usr/local/libexec/t4panel
