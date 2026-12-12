FROM debian:bookworm-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    git python3 passwd systemd procps util-linux mariadb-server mariadb-client \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
