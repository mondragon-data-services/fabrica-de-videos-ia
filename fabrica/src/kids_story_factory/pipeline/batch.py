"""Batch processing (section 34 / Phase 9): bounded queue, per-story isolation, batch budget stop."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, StoryInput, StoryStatus
from kids_story_factory.pipeline import stages
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

logger = get_logger(__name__)

RESUMABLE = {StoryStatus.FAILED, StoryStatus.RETRY_PENDING}


@dataclass
class BatchReport:
    batch_id: str
    results: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    cost_usd: float = 0.0
    stopped_reason: str | None = None

    def counts(self) -> dict[str, int]:
        summary: dict[str, int] = {}
        for status in self.results.values():
            key = status.split(":")[0]
            summary[key] = summary.get(key, 0) + 1
        return summary


def new_batch_id() -> str:
    return f"batch-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"


def select_stories(ctx: ProductionContext, stories: list[StoryInput], *, resume_only: bool = False,
                   include_blocked: bool = False) -> tuple[list[StoryInput], dict[str, str]]:
    """PENDING rows start; in-progress/failed ones resume; finished or blocked ones are skipped."""
    selected, skipped = [], {}
    for story in stories:
        if story.publication_status.upper() == "SKIP":
            skipped[story.story_id] = "row marked SKIP"
            continue
        manifest: Manifest | None = ctx.store.load(story.story_id)
        if manifest is None:
            if resume_only:
                skipped[story.story_id] = "never started"
            else:
                selected.append(story)
            continue
        status = manifest.status
        if status is StoryStatus.PUBLISHED:
            skipped[story.story_id] = "already published"
        elif status is StoryStatus.BLOCKED and not include_blocked:
            skipped[story.story_id] = f"BLOCKED ({manifest.error_code}) — fix and re-run with --include-blocked"
        elif status in (StoryStatus.READY_TO_UPLOAD,) and not ctx.settings.pipeline.enable_upload:
            skipped[story.story_id] = "ready to upload (upload disabled)"
        elif status is StoryStatus.QUALITY_CHECKED and not manifest.approval.approved:
            skipped[story.story_id] = "awaiting human approval"
        elif resume_only and status is StoryStatus.PENDING:
            skipped[story.story_id] = "never started"
        else:
            selected.append(story)
    return selected, skipped


class BatchRunner:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.orchestrator = PipelineOrchestrator(ctx)

    def run(self, stories: list[StoryInput], *, until: StoryStatus | None = None, upload: bool | None = None,
            resume_only: bool = False, include_blocked: bool = False) -> BatchReport:
        settings = self.ctx.settings
        report = BatchReport(batch_id=self.ctx.batch_id or new_batch_id())
        selected, report.skipped = select_stories(self.ctx, stories, resume_only=resume_only,
                                                  include_blocked=include_blocked)
        limit = settings.pipeline.max_stories_per_batch
        if limit and len(selected) > limit:
            for story in selected[limit:]:
                report.skipped[story.story_id] = f"batch limit {limit} reached ({settings.mode} mode)"
            selected = selected[:limit]
        log_event(logger, f"batch {report.batch_id}: {len(selected)} stories queued, {len(report.skipped)} skipped",
                  stage="batch")

        stop = threading.Event()
        queue = list(selected)
        workers = max(1, settings.pipeline.max_parallel_stories)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="story") as pool:
            running: dict[Future[Manifest], StoryInput] = {}
            while queue or running:
                while queue and len(running) < workers and not stop.is_set():
                    if self.ctx.db.batch_cost(report.batch_id) >= settings.budget.max_batch_cost_usd:
                        report.stopped_reason = "BUDGET_EXCEEDED: batch budget exhausted"
                        stop.set()
                        break
                    story = queue.pop(0)
                    running[pool.submit(self.orchestrator.run_story, story, until=until, upload=upload)] = story
                if stop.is_set():
                    for story in queue:
                        report.skipped[story.story_id] = report.stopped_reason or "batch stopped"
                    queue.clear()
                if not running:
                    break
                done, _ = wait(list(running), return_when=FIRST_COMPLETED)
                for future in done:
                    story = running.pop(future)
                    try:
                        manifest = future.result()
                        report.results[story.story_id] = (manifest.status.value if not manifest.error_code
                                                          else f"{manifest.status.value}:{manifest.error_code}")
                        if manifest.error_code == "BUDGET_EXCEEDED" and "batch" in (manifest.error_message or ""):
                            report.stopped_reason = "BUDGET_EXCEEDED: batch budget exhausted"
                            stop.set()
                    except Exception as exc:  # noqa: BLE001 - one story never kills the batch
                        report.results[story.story_id] = f"FAILED:{type(exc).__name__}"
                        logger.exception("story crashed outside stage handling", extra={"story_id": story.story_id})
        report.cost_usd = round(self.ctx.db.batch_cost(report.batch_id), 4)
        log_event(logger, f"batch finished: {report.counts()} cost ${report.cost_usd}", stage="batch",
                  cost_usd=report.cost_usd)
        return report


def is_resumable(manifest: Manifest) -> bool:
    return manifest.status in RESUMABLE or (manifest.status not in stages.ERROR_STATES
                                            and manifest.status is not StoryStatus.PUBLISHED)
