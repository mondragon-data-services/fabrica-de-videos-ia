"""Background worker: runs queued app jobs one at a time via the CLI, then exits when the queue is idle.

    python -m kids_story_factory.app.worker
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from kids_story_factory.app.jobs import JobStore, now_iso
from kids_story_factory.config import load_settings
from kids_story_factory.utils import atomic_write_json

IDLE_EXIT_SECONDS = 30
# tasks that read the finished video file from disk
NEEDS_VIDEO = {"approve_upload", "upload_again", "standalone_upload", "standalone_upload_again",
               "standalone_instagram", "standalone_instagram_again"}


def run_job(store: JobStore, job_id: str) -> None:
    job = store.load(job_id)
    if job is None or job.status != "queued":
        return
    job.status, job.started_at = "running", now_iso()
    store.save(job)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]
    cloud_on = store.settings.cloud.provider != "none" and not job.action.startswith("cloud_")

    def cloud_step(title: str, args: list[str]) -> None:
        log.write(f"\n=== {now_iso()} {title}: {' '.join(args)}\n".encode())
        log.flush()
        subprocess.run([sys.executable, "-m", "kids_story_factory", *args], cwd=str(store.settings.root), stdout=log,
                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, creationflags=flags, check=False)

    with open(job.log_path, "ab") as log:
        # Videos live in the cloud: a task that reads the video file (sending to YouTube or Instagram) brings it
        # to this computer first. --soft: when there is nothing to bring, the task goes on as before.
        if cloud_on and job.story_id and job.action in NEEDS_VIDEO:
            target = "--standalone-id" if job.story_id.upper().startswith("AV") else "--story-id"
            cloud_step("trazendo o vídeo da nuvem", ["cloud-restore", target, job.story_id, "--soft"])
        for index, args in enumerate(job.steps):
            job.current_step = index
            store.save(job)
            log.write(f"\n=== {now_iso()} passo {index + 1}/{len(job.steps)}: {' '.join(args)}\n".encode())
            log.flush()
            completed = subprocess.run([sys.executable, "-m", "kids_story_factory", *args], cwd=str(store.settings.root),
                                       stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                       creationflags=flags, check=False)
            job.exit_code = completed.returncode
            if completed.returncode != 0:
                job.status = "failed"
                job.message = last_error_line(job.log_tail(60))
                break
        else:
            job.status = "done"
        # Every task ends with its videos in the cloud and off this computer. --soft: a problem there is a warning
        # in this log (and shows in "Conexões e ajuda"), never a failed production. After a failed task the render
        # caches stay, so "Continuar produção" does not start over.
        if cloud_on:
            cloud_step("guardando na nuvem", ["cloud-sync", "--soft"] + ([] if job.status == "done" else ["--keep-cache"]))
    job.finished_at = now_iso()
    store.save(job)


def last_error_line(log_text: str) -> str:
    for line in reversed(log_text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("error:") or " [" in stripped and ("BLOCKED" in stripped or "FAILED" in stripped):
            return stripped[:500]
    return ""


def main() -> int:
    settings = load_settings()
    store = JobStore(settings)
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.is_set():
            atomic_write_json(store.worker_file, {"pid": os.getpid(), "heartbeat": time.time()})
            stop.wait(5)

    beat = threading.Thread(target=heartbeat, daemon=True)
    beat.start()
    idle_since = time.time()
    try:
        while True:
            job = store.next_queued()
            if job is None:
                if time.time() - idle_since > IDLE_EXIT_SECONDS:
                    return 0
                time.sleep(2)
                continue
            run_job(store, job.id)
            idle_since = time.time()
    finally:
        stop.set()
        store.worker_file.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
