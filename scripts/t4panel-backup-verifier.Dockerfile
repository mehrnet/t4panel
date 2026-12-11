FROM python:3.12-slim-bookworm
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      mariadb-server mariadb-client git && rm -rf /var/lib/apt/lists/* \
      && mkdir -m 0700 /input /scratch /opt/t4panel
COPY scripts/t4panel_*.py scripts/verify-test-bot-backup.py /opt/t4panel/
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/t4panel
ENTRYPOINT ["/usr/bin/timeout", "--signal=TERM", "--kill-after=10s", "600s", "/usr/local/bin/python3", "/opt/t4panel/verify-test-bot-backup.py"]
