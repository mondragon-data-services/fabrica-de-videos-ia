"""Pipeline state machine (section 6).

Happy path is strictly linear; a stage may only advance one step at a time.
Any non-terminal state may move to an error state. Error states resume to the
checkpoint recorded in `status_before_error`. Explicit rewinds (e.g. re-render)
move backwards to an earlier happy-path state — never past an upload.
"""

from __future__ import annotations

from enum import StrEnum

from kids_story_factory.models import Manifest, StoryStatus
from kids_story_factory.utils import utc_now_iso

HAPPY_PATH: tuple[StoryStatus, ...] = (
    StoryStatus.PENDING,
    StoryStatus.VALIDATED,
    StoryStatus.SCRIPT_GENERATED,
    StoryStatus.SCRIPT_APPROVED,
    StoryStatus.VISUAL_BIBLE_CREATED,
    StoryStatus.AUDIO_GENERATED,
    StoryStatus.IMAGES_GENERATED,
    StoryStatus.VIDEO_RENDERED,
    StoryStatus.THUMBNAIL_GENERATED,
    StoryStatus.QUALITY_CHECKED,
    StoryStatus.READY_TO_UPLOAD,
    StoryStatus.UPLOADING,
    StoryStatus.UPLOADED,
    StoryStatus.YOUTUBE_PROCESSING,
    StoryStatus.PUBLISHED,
)
ERROR_STATES: frozenset[StoryStatus] = frozenset({StoryStatus.FAILED, StoryStatus.RETRY_PENDING, StoryStatus.BLOCKED})
TERMINAL_STATES: frozenset[StoryStatus] = frozenset({StoryStatus.PUBLISHED})
# Once a video may exist on YouTube, never rewind before this point automatically.
UPLOAD_BOUNDARY = StoryStatus.UPLOADING


class Stage(StrEnum):
    VALIDATE_INPUT = "validate_input"
    GENERATE_STORY = "generate_story"
    VALIDATE_STORY = "validate_story"
    CREATE_CHARACTER_BIBLE = "create_character_bible"
    CREATE_VISUAL_BIBLE = "create_visual_bible"
    GENERATE_AUDIO = "generate_audio"
    GENERATE_IMAGES = "generate_images"
    RENDER_VIDEO = "render_video"
    GENERATE_THUMBNAIL = "generate_thumbnail"
    RUN_QUALITY_CHECKS = "run_quality_checks"
    APPROVE = "approve"
    UPLOAD_YOUTUBE = "upload_youtube"
    VERIFY_YOUTUBE_PROCESSING = "verify_youtube_processing"
    FINALIZE = "finalize"


class InvalidTransition(RuntimeError):
    pass


def index_of(status: StoryStatus) -> int:
    try:
        return HAPPY_PATH.index(status)
    except ValueError as exc:
        raise InvalidTransition(f"{status} is not a happy-path state") from exc


def is_error(status: StoryStatus) -> bool:
    return status in ERROR_STATES


def reached(status: StoryStatus, checkpoint: StoryStatus) -> bool:
    """True if `status` is at or beyond `checkpoint` on the happy path."""
    if is_error(status):
        return False
    return index_of(status) >= index_of(checkpoint)


def next_status(status: StoryStatus) -> StoryStatus | None:
    position = index_of(status)
    return HAPPY_PATH[position + 1] if position + 1 < len(HAPPY_PATH) else None


def can_transition(current: StoryStatus, target: StoryStatus, *, rewind: bool = False) -> bool:
    if current == target:
        return True
    if current in TERMINAL_STATES:
        return False
    if target in ERROR_STATES:
        return True
    if current in ERROR_STATES:
        return target in HAPPY_PATH or target in ERROR_STATES
    step = index_of(target) - index_of(current)
    if step == 1:
        return True
    if rewind and step < 0:
        return index_of(current) < index_of(UPLOAD_BOUNDARY)
    return False


def transition(manifest: Manifest, target: StoryStatus, *, rewind: bool = False) -> None:
    current = manifest.status
    if not can_transition(current, target, rewind=rewind):
        raise InvalidTransition(f"story {manifest.story_id}: cannot move {current} -> {target}")
    if target not in ERROR_STATES:
        manifest.error_code = None
        manifest.error_message = None
        if current in ERROR_STATES:
            manifest.status_before_error = None
    manifest.status = target
    manifest.updated_at = utc_now_iso()


def fail(manifest: Manifest, error_state: StoryStatus, code: str, message: str) -> None:
    if error_state not in ERROR_STATES:
        raise InvalidTransition(f"{error_state} is not an error state")
    if manifest.status not in ERROR_STATES:
        manifest.status_before_error = manifest.status
    manifest.status = error_state
    manifest.error_code = code
    manifest.error_message = message[:2000]
    manifest.updated_at = utc_now_iso()


def resume_point(manifest: Manifest) -> StoryStatus:
    """Checkpoint to continue from: last successful happy-path state."""
    if manifest.status in ERROR_STATES:
        return manifest.status_before_error or StoryStatus.PENDING
    return manifest.status


def rewind_to(manifest: Manifest, checkpoint: StoryStatus) -> None:
    """Move back to an earlier checkpoint so later stages re-run (artifacts are reused if still valid)."""
    base = resume_point(manifest)
    if index_of(base) >= index_of(UPLOAD_BOUNDARY):
        raise InvalidTransition(f"story {manifest.story_id}: refusing to rewind a story that reached {base}")
    if index_of(checkpoint) > index_of(base):
        return
    manifest.status = checkpoint
    manifest.status_before_error = None
    manifest.error_code = None
    manifest.error_message = None
    manifest.updated_at = utc_now_iso()
