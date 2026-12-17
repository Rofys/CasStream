"""Deployment gate, schema readiness and shared worker heartbeat."""
import os
import time
from pathlib import Path

import requests
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import g, jsonify, request
from sqlalchemy import inspect

from app import db


def worker_ready(app):
    try:
        age = time.time() - Path(app.config["WORKER_HEARTBEAT"]).stat().st_mtime
    except OSError:
        return False
    return 0 <= age <= app.config["WORKER_MAX_AGE"]


def monitor_worker(app, failures):
    heartbeat = Path(app.config["WORKER_HEARTBEAT"])
    try:
        if not failures:
            heartbeat.parent.mkdir(parents=True, exist_ok=True)
            heartbeat.touch()
            return
    except OSError:
        failures.append("heartbeat")
    app.logger.error("Worker cycle failed: %s", failures)
    url = app.config.get("WORKER_ALERT_URL")
    if url:
        try:
            requests.post(url, json={"text": "CasStream worker: " + ", ".join(failures)},
                          timeout=5, allow_redirects=False).raise_for_status()
        except requests.RequestException:
            app.logger.error("Worker notification failed")


def install_operations(app, version):
    root = Path(app.root_path).parent
    app.config.setdefault("WORKER_HEARTBEAT", str(Path(app.instance_path) / "worker.ok"))
    app.config.setdefault("WORKER_MAX_AGE", int(os.getenv("WORKER_MAX_AGE", "600")))
    app.config.setdefault("WORKER_ALERT_URL", os.getenv("WORKER_ALERT_URL", "") if not app.testing else "")
    generation = Path(app.config.get("WEB_GENERATION_FILE", root / "tmp" / "web-generation"))
    if "WEB_GENERATION_FILE" in app.config:
        version = generation.read_text().strip()
    if version:
        import fcntl

        @app.before_request
        def release_gate():
            if request.path == "/ready" and request.method in ("GET", "HEAD"):
                return
            lock = generation.with_name("web.lock").open("a")
            g.release_lock = lock
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                if (version != "maintenance" and not generation.with_name("web.closed").exists()
                        and generation.read_text().strip() == version):
                    return
            except BlockingIOError:
                pass
            return "Maintenance", 503, {"Retry-After": "30"}

        @app.teardown_request
        def release_request_lock(error):
            lock = g.pop("release_lock", None)
            if lock:
                lock.close()

    @app.get("/ready")
    def ready():
        try:
            if version and (version == "maintenance" or generation.read_text().strip() != version):
                return jsonify(status="stale"), 503
            scripts = ScriptDirectory(str(root / "migrations"))
            with db.engine.connect() as conn:
                actual = MigrationContext.configure(conn).get_current_heads()
                if set(actual) != set(scripts.get_heads()) or not actual:
                    return jsonify(status="schema"), 503
                if set(db.metadata.tables).difference(inspect(conn).get_table_names()):
                    return jsonify(status="schema"), 503
        except Exception:
            app.logger.exception("Readiness probe failed")
            return jsonify(status="error"), 503
        return jsonify(status="ok", generation=version, database=db.engine.dialect.name), 200, {"Cache-Control": "no-store"}

    @app.get("/health/worker")
    def worker_health():
        ok = worker_ready(app)
        return jsonify(status="ok" if ok else "stale"), 200 if ok else 503, {"Cache-Control": "no-store"}
