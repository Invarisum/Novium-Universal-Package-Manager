"""Background job system for NUPM.

Allows long-running operations (update, install, vendor) to be queued and
executed in the background so the terminal returns immediately. Job state is
persisted as JSON files under the cache root so status survives process restarts.

Usage:
    nupm update --background        # returns job id immediately
    nupm job list                   # show all jobs
    nupm job status <id>            # check one job
    nupm job cancel <id>            # cancel a queued job
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import load_config
from .install import check_for_updates, execute_install

_jobs_dir: Path | None = None
_worker: threading.Thread | None = None
_worker_started = False
_worker_lock = threading.Lock()
_worker_stop = threading.Event()

#: Default maximum number of retries for a failed background job.
DEFAULT_MAX_RETRIES = 3


def _jobs_dir_path() -> Path:
    """Resolve the jobs directory under the cache root."""
    global _jobs_dir
    if _jobs_dir is not None:
        return _jobs_dir
    cfg = load_config()
    cache_root = Path(
        cfg.get("cache_dir")
        or os.environ.get("NOVIUM_CACHE_DIR")
        or os.environ.get("NOVIUM_PKG_CACHE")
        or ""
    )
    if not cache_root or not cache_root.is_absolute():
        from .cache import PackageCache as _PC

        cache_root = _PC.default_cache_root()
    _jobs_dir = cache_root / "jobs"
    _jobs_dir.mkdir(parents=True, exist_ok=True)
    return _jobs_dir


def _job_path(job_id: str) -> Path:
    return _jobs_dir_path() / f"{job_id}.json"


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def create_job(command: str, args: dict[str, Any]) -> str:
    """Create a new background job and return its id."""
    job_id = str(uuid.uuid4())
    job = {
        "id": job_id,
        "command": command,
        "args": args,
        "status": "queued",  # queued | running | done | failed | cancelled
        "created": _now_iso(),
        "started": None,
        "finished": None,
        "result": None,
        "error": None,
        "progress": 0,
        "retries": 0,
        "max_retries": args.pop("max_retries", DEFAULT_MAX_RETRIES),
    }
    _job_path(job_id).write_text(
        json.dumps(job, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    _start_worker()
    return job_id


def list_jobs() -> list[dict[str, Any]]:
    """Return all jobs sorted by created time (newest first)."""
    jobs_dir = _jobs_dir_path()
    jobs: list[dict[str, Any]] = []
    if not jobs_dir.is_dir():
        return jobs
    for f in sorted(jobs_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if f.suffix == ".json":
            try:
                jobs.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                continue
    return jobs


def get_job(job_id: str) -> dict[str, Any] | None:
    """Return a single job by id, or None."""
    p = _job_path(job_id)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def cancel_job(job_id: str) -> bool:
    """Mark a queued job as cancelled. Returns True if found and cancelled."""
    job = get_job(job_id)
    if job is None:
        return False
    if job["status"] != "queued":
        return False
    job["status"] = "cancelled"
    job["finished"] = _now_iso()
    _job_path(job_id).write_text(
        json.dumps(job, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return True


def _set_job_status(
    job_id: str, status: str, result: Any = None, error: str | None = None,
    progress: int | None = None,
) -> None:
    job = get_job(job_id)
    if job is None:
        return
    job["status"] = status
    if status == "running" and not job.get("started"):
        job["started"] = _now_iso()
    if status in ("done", "failed", "cancelled"):
        job["finished"] = _now_iso()
    if result is not None:
        job["result"] = result
    if error is not None:
        job["error"] = error
    if progress is not None:
        job["progress"] = progress
    _job_path(job_id).write_text(
        json.dumps(job, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _start_worker() -> None:
    """Start the background worker thread if not already running."""
    global _worker, _worker_started
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
        _worker_stop.clear()
        _worker = threading.Thread(target=_worker_loop, daemon=True, name="nupm-jobs")
        _worker.start()


def _stop_worker() -> None:
    """Ask the background worker to exit and wait for it briefly.

    The worker runs for the lifetime of the process in production; tests call
    this so a worker never leaks into the next test and races on ``_jobs_dir``.
    """
    global _worker_started
    with _worker_lock:
        _worker_stop.set()
        _worker_started = False
        worker = _worker
    if worker is not None and worker is not threading.current_thread():
        worker.join(timeout=5)


def _worker_loop() -> None:
    """Process queued jobs one at a time (respects the global op lock)."""
    while not _worker_stop.is_set():
        job = _pop_next_job()
        if job is None:
            # No work; sleep briefly and check again (the stop flag is
            # re-checked at the top of the loop).
            time.sleep(1.0)
            continue

        job_id = job["id"]
        command = job["command"]
        args = job["args"]

        _set_job_status(job_id, "running", progress=0)
        try:
            if command == "update":
                rc = _run_update_background(job_id, args)
            elif command == "install":
                rc = _run_install_background(job_id, args)
            elif command == "vendor":
                rc = _run_vendor_background(job_id, args)
            elif command == "fetch":
                rc = _run_fetch_background(job_id, args)
            elif command == "remove" or command == "uninstall":
                rc = _run_remove_background(job_id, args)
            else:
                rc = 1
                _set_job_status(
                    job_id, "failed", error=f"unknown command: {command}",
                    progress=100,
                )
                continue

            _set_job_status(
                job_id, "done" if rc == 0 else "failed",
                result={"rc": rc}, progress=100,
            )
        except Exception as exc:
            retries = job.get("retries", 0) + 1
            max_retries = job.get("max_retries", DEFAULT_MAX_RETRIES)
            if retries <= max_retries:
                # Re-queue for retry with backoff
                job["retries"] = retries
                job["status"] = "queued"
                job["started"] = None
                job["error"] = str(exc)
                _job_path(job_id).write_text(
                    json.dumps(job, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                backoff = min(2 ** retries, 30)
                time.sleep(backoff)
                continue
            _set_job_status(job_id, "failed", error=str(exc), progress=100)


def _pop_next_job() -> dict[str, Any] | None:
    """Atomically claim the next queued job. Returns None if none available."""
    jobs_dir = _jobs_dir_path()
    if not jobs_dir.is_dir():
        return None
    for f in sorted(jobs_dir.iterdir(), key=lambda p: p.stat().st_mtime):
        if f.suffix != ".json":
            continue
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(job, dict) or not {"id", "command", "args"} <= job.keys():
            continue  # malformed job file: skip instead of crashing the worker
        if job.get("status") != "queued":
            continue
        # Mark as claimed (running) so another worker doesn't pick it up.
        job["status"] = "running"
        job["started"] = _now_iso()
        try:
            f.write_text(json.dumps(job, indent=2, sort_keys=True) + "\n",
                         encoding="utf-8")
        except OSError:
            continue
        return job
    return None


def _run_update_background(job_id: str, args: dict[str, Any]) -> int:

    project_dir = Path(args.get("project_dir", ".")).resolve()
    registry_url = args.get("registry_url", "")
    bump = args.get("bump", "minor")
    return check_for_updates(
        project_dir, registry_url=registry_url, bump=bump,
        dry_run=args.get("dry_run", False),
        json_out=args.get("json_out", False),
    )


def _run_install_background(job_id: str, args: dict[str, Any]) -> int:

    project_dir = Path(args.get("project_dir", ".")).resolve()
    return execute_install(
        project_dir,
        registry_url=args.get("registry_url", ""),
        package_spec=args.get("package_spec"),
        allow_source=args.get("allow_source", True),
        jobs=args.get("jobs", 8),
        require_signature=args.get("require_signature", False),
        publisher_key=args.get("publisher_key", ""),
        dry_run=args.get("dry_run", False),
        json_out=args.get("json_out", False),
        frozen=args.get("frozen", False),
        offline=args.get("offline", False),
        editable=args.get("editable", False),
    )


def _run_fetch_background(job_id: str, args: dict[str, Any]) -> int:
    import argparse

    from .commands import cmd_fetch

    ns = argparse.Namespace(
        urls=list(args.get("urls") or []),
        out=args.get("out", ""),
        from_file=args.get("from_file", ""),
        checksum=args.get("checksum", ""),
        sha256=args.get("sha256", ""),
        algo=args.get("algo", "sha256"),
        jobs=int(args.get("jobs", 4)),
        timeout=float(args.get("timeout", 30.0)),
        max_bytes=int(args.get("max_bytes", 0)),
        no_resume=bool(args.get("no_resume", False)),
        stdout=False, background=False, json=bool(args.get("json_out", False)),
    )
    return cmd_fetch(ns)


def _run_vendor_background(job_id: str, args: dict[str, Any]) -> int:
    import argparse

    from .commands import cmd_vendor

    ns = argparse.Namespace(
        path=args.get("path", "."),
        out=args.get("out", ""),
        dry_run=args.get("dry_run", False),
        offline=args.get("offline", False),
        json=args.get("json_out", False),
    )
    return cmd_vendor(ns)


def _run_remove_background(job_id: str, args: dict[str, Any]) -> int:
    import argparse

    from .commands import cmd_remove

    ns = argparse.Namespace(
        package=args.get("package", ""),
        registry=args.get("registry_url", ""),
        dry_run=args.get("dry_run", False),
        json=args.get("json_out", False),
        background=False,
    )
    return cmd_remove(ns)
