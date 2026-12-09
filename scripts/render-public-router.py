#!/usr/bin/env python3
"""Render a constrained multi-bot Nginx public router configuration."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
SAFE_PATH = re.compile(r"^/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$")
SAFE_ROOT = re.compile(r"^/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$")


def checked_root(value):
    if (not isinstance(value, str) or not SAFE_ROOT.fullmatch(value)
            or any(part in (".", "..") for part in value.split("/")[1:])):
        raise ValueError("invalid configured root path")
    return value.rstrip("/") or "/"


def checked_domain(value):
    labels = value.lower().rstrip(".").split(".") if isinstance(value, str) else []
    if len(labels) < 2 or any(not HOST_LABEL.fullmatch(label) for label in labels):
        raise ValueError("invalid zone domain")
    return ".".join(labels)


def checked_blocked(paths):
    if not isinstance(paths, list) or len(paths) > 128:
        raise ValueError("blockedPaths must contain at most 128 paths")
    result = set()
    for path in paths:
        if (not isinstance(path, str) or len(path) > 256 or not SAFE_PATH.fullmatch(path)
                or path == "/" or path.endswith("/")
                or any(part in ("", ".", "..") for part in path.split("/")[1:])):
            raise ValueError("invalid blocked path")
        result.add(path)
    return sorted(result)


def checked_inventory(document):
    if not isinstance(document, dict) or set(document) != {"bots"} or not isinstance(document["bots"], list):
        raise ValueError("inventory must contain only a bots array")
    if len(document["bots"]) > 1000:
        raise ValueError("too many bot routes")
    bots = []
    seen = set()
    for entry in document["bots"]:
        if not isinstance(entry, dict) or set(entry) - {"botId", "blockedPaths"}:
            raise ValueError("invalid bot route fields")
        bot = entry.get("botId")
        if not isinstance(bot, str) or not BOT_ID.fullmatch(bot) or bot in seen:
            raise ValueError("invalid or duplicate bot ID")
        seen.add(bot)
        bots.append({"botId": bot, "blockedPaths": checked_blocked(entry.get("blockedPaths", []))})
    return sorted(bots, key=lambda item: int(item["botId"]))


def routing_revision(document):
    bots = checked_inventory(document)
    canonical = json.dumps({"bots": bots}, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def private_path_map():
    return """map $uri $private_path {
    default 0;
    ~*(?:^|/)\\. 1;
    ~*^/(?:backups|storage|logs|ingress|tmp|vendor|db|cronbot)(?:/|$) 1;
    ~*(?:^|/)(?:config[^/]*\\.php|table\\.php|install\\.sh|error_log|composer\\.(?:json|lock))(?:/|$) 1;
    ~*\\.(?:sql|env|ini|log|bak|pem|key)(?:/|$) 1;
}
map $request_uri $unsafe_encoded_path {
    default 0;
    ~*^/[^?]*(?:%2f|%5c|%2e|%00|%25) 1;
}"""


def route_block(path):
    return f"location = {path} {{ return 404; }}\nlocation ^~ {path}/ {{ return 404; }}"


def bot_server(bot, domain, worktrees, runs, ready):
    bot_id = bot["botId"]
    blocks = "\n        ".join(route_block(path) for path in bot["blockedPaths"])
    block_section = f"\n        {blocks}" if blocks else ""
    return f"""server {{
        listen __LISTEN__;
        server_name {bot_id}.{domain};
        absolute_redirect off;
        root {worktrees}/{bot_id};
        disable_symlinks on;
        index index.php index.html;
        if ($private_path) {{ return 404; }}
        if ($unsafe_encoded_path) {{ return 400; }}
{block_section}
        location / {{
            if (!-f {ready}/{bot_id}-public-ready) {{ return 503; }}
            try_files $uri $uri/ @php_extension;
        }}
        location @php_extension {{
            if (!-f {ready}/{bot_id}-public-ready) {{ return 503; }}
            if (-f $document_root$uri.php) {{ rewrite ^ $uri.php last; }}
            return 404;
        }}
        location ~ \\.php$ {{
            if (!-f {ready}/{bot_id}-public-ready) {{ return 503; }}
            try_files $uri =404;
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME $request_filename;
            fastcgi_param HTTPS on;
        fastcgi_pass unix:{runs}/t4panel-{bot_id}/web.sock;
        }}
    }}"""


def render(document, domain, worktree_root, run_root, ready_root, listen, pid_file):
    domain = checked_domain(domain)
    worktrees = checked_root(worktree_root)
    runs = checked_root(run_root)
    ready = checked_root(ready_root)
    pid = checked_root(pid_file)
    if not re.fullmatch(r"(?:127\.0\.0\.1|\[::1\]):[0-9]{1,5}", listen):
        raise ValueError("router listen address must be loopback with a port")
    if not 1024 <= int(listen.rsplit(":", 1)[1]) <= 65535:
        raise ValueError("router port is outside the permitted range")
    bots = checked_inventory(document)
    revision = routing_revision({"bots": bots})
    servers = "\n\n    ".join(bot_server(bot, domain, worktrees, runs, ready) for bot in bots)
    servers = servers.replace("__LISTEN__", listen)
    return f"""user www-data;
pid {pid};
error_log stderr;
events {{}}
http {{
    access_log off;
    include /etc/nginx/mime.types;
    client_body_temp_path {runs}/t4panel-router/client_body 1 2;
    fastcgi_temp_path {runs}/t4panel-router/fastcgi 1 2;
    proxy_temp_path {runs}/t4panel-router/proxy 1 2;
    uwsgi_temp_path {runs}/t4panel-router/uwsgi 1 2;
    scgi_temp_path {runs}/t4panel-router/scgi 1 2;
    {private_path_map()}

    server {{
        listen {listen} default_server;
        server_name _;
        location = /_t4panel_router_health {{
            default_type text/plain;
            return 200 "t4panel-router-ok:{revision}";
        }}
        location / {{ return 421; }}
    }}
    {servers}
}}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--zone-domain", required=True)
    parser.add_argument("--worktree-root", default="/t4panel")
    parser.add_argument("--run-root", default="/run")
    parser.add_argument("--ready-root", default="/etc/t4panel")
    parser.add_argument("--listen", default="127.0.0.1:18443")
    parser.add_argument("--pid-file", default="/run/t4panel-router/nginx.pid")
    args = parser.parse_args()
    try:
        content = render(json.loads(args.inventory.read_text()), args.zone_domain,
                         args.worktree_root, args.run_root, args.ready_root,
                         args.listen, args.pid_file)
        sys.stdout.write(content)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
