"""Non-sensitive, minute-bucketed incident log independent of business transactions."""
from collections import OrderedDict
from datetime import datetime, timezone
from threading import Lock
from time import time

CODES = frozenset({
    "overloaded", "server_error", "obs_failed", "purchase_failed", "purchase_conflict",
    "diagnostics_failed", "reward_failed", "repair_failed", "economy_mismatch", "integrity_failed",
})


class WinterIncidents:
    def __init__(self, shared):
        self.shared = shared
        self.local = OrderedDict()
        self.lock = Lock()

    def record(self, slug, code):
        if code not in CODES:
            return
        stamp = time()
        key = (slug, code, int(stamp // 60))
        if self.shared and self.shared.incident(slug, code, stamp):
            return
        with self.lock:
            _, count = self.local.pop(key, (0, 0))
            self.local[key] = (stamp, count + 1)
            if len(self.local) > 512:
                self.local.popitem(last=False)

    def recent(self, slug, limit=20):
        limit = max(0, min(limit, 100))
        rows = self.shared.incident_rows(slug, limit) if self.shared else []
        groups = {(code, minute): (stamp, count) for code, minute, stamp, count in rows or ()
                  if code in CODES}
        with self.lock:
            for (channel, code, minute), (stamp, count) in self.local.items():
                if channel == slug:
                    prior, total = groups.get((code, minute), (0, 0))
                    groups[code, minute] = (max(prior, stamp), total + count)
        ordered = sorted(groups.items(), key=lambda pair: pair[1][0], reverse=True)
        return [dict(code=code, count=count,
                     created_at=datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z"))
                for (code, _), (stamp, count) in ordered[:limit]]
