"""Bounded shared token buckets for seasonal API traffic."""
from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic

from flask import request, session

# Burst size and seconds to refill from empty. Public trees share a NAT budget.
DEFAULT_LIMITS = {
    "public": (300, 10),
    "reports": (12, 10),
    "diagnostics": (2, 60),
    "read": (60, 10),
    "placement": (20, 10),
    "purchase": (12, 10),
    "moderation": (30, 10),
}
GROUPS = {
    "season_cabinet.season_diagnostics": "diagnostics",
    "season_cabinet.season_incidents": "reports",
    "season_cabinet.pilot_access": "reports",
    "season_cabinet.pilot_settings": "reports",
    "winter.tree": "public",
    "season_archive.archive": "public",
    "season_archive.results": "public",
    "season_archive.personal_results": "read",
    "season_cabinet.my_collection": "read",
    "winter.visit": "read",
    "season_cabinet.season_analytics": "reports",
    "season_cabinet.season_history": "reports",
    "season_cabinet.season_export": "reports",
    "winter.personal": "public",
    "winter.participants": "public",
    "winter.hide": "moderation",
    "winter.restore": "moderation",
    "winter.hidden": "read",
    "winter.search": "read",
    "winter.unplaced": "read",
    "tree_shop.catalog": "read",
    "tree_shop.inventory": "read",
    "tree_shop.buy": "purchase",
}


class WinterBuckets:
    def __init__(self, max_keys=8192):
        self.max_keys = max_keys
        self.entries = OrderedDict()
        self.lock = Lock()

    def consume(self, key, capacity, seconds):
        with self.lock:
            now = monotonic()
            tokens, previous = self.entries.pop(key, (capacity, now))
            tokens = min(capacity, tokens + (now - previous) * capacity / seconds)
            retry = ceil((1 - tokens) * seconds / capacity) if tokens < 1 else 0
            self.entries[key] = (tokens if retry else tokens - 1, now)
            if len(self.entries) > self.max_keys:
                self.entries.popitem(last=False)
            return retry


def register_winter_limits(app):
    buckets = WinterBuckets()

    @app.before_request
    def winter_limit():
        if request.method == "OPTIONS":
            return
        group = GROUPS.get(request.endpoint)
        if request.endpoint == "winter.mine":
            group = "read" if request.method in ("GET", "HEAD") else "placement"
        if not group:
            return

        # ProxyFix already resolves trusted proxies. Never parse forwarded headers here.
        uid = session.get("user_id")
        actor = ("ip", request.remote_addr) if group == "public" or not uid else ("user", uid)
        key = (group, request.view_args.get("slug", "")[:100], actor)
        limit = app.config.get("WINTER_RATE_LIMITS", {}).get(group, DEFAULT_LIMITS[group])
        shared = app.extensions.get("winter_shared")
        retry = shared.consume(key, *limit) if shared else None
        if retry is None:
            retry = buckets.consume(key, *limit)
        if retry:
            return ({"code": "rate_limited", "error": "Слишком много запросов. Повторите позже."},
                    429, {"Retry-After": str(retry), "Cache-Control": "private, no-store"})
