#!/usr/bin/env python3
"""One protected, bot-scoped update-worker iteration; not installed as a service."""
from t4panel_update_config import load
from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_store import UpdateStore
import t4panel_update_fastcgi as fastcgi


def run_one(bot, manager, *, settings_root, webhook_root, inbox_root, port,
            tree_root, socket_root, timeout=30, deliver=fastcgi.post):
    """Re-read trusted settings on each attempt and preserve ambiguous outcomes."""
    settings = load(bot, root=settings_root, webhook_root=webhook_root,
                    port=port, owner=manager.root_uid)
    store = UpdateStore(bot, inbox_root, owner=manager.root_uid)
    try:
        return dispatch_guarded(store, manager, tree_root=tree_root, socket_root=socket_root,
            script=settings['script'], host=settings['host'], secret_token=settings['secretToken'],
            remote_addr=settings['remoteAddress'], query_params=settings['queryParams'],
            timeout=timeout, deliver=deliver)
    finally:
        store.close()
