FROM debian:bookworm-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 util-linux passwd php8.2-cli php8.2-mysql mariadb-server \
    && rm -rf /var/lib/apt/lists/*
