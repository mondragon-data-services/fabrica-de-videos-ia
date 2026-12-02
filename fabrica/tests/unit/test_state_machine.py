import pytest

from kids_story_factory.models import Manifest, StoryStatus as S
from kids_story_factory.pipeline import stages


def manifest(status: S = S.PENDING) -> Manifest:
    return Manifest(story_id="001", pipeline_version="1", prompt_version="1", status=status)


def test_happy_path_advances_one_step_at_a_time():
    m = manifest()
    for target in stages.HAPPY_PATH[1:]:
        stages.transition(m, target)
    assert m.status is S.PUBLISHED


def test_cannot_skip_stages():
    m = manifest(S.SCRIPT_GENERATED)
    with pytest.raises(stages.InvalidTransition):
        stages.transition(m, S.AUDIO_GENERATED)


def test_published_is_terminal():
    m = manifest(S.PUBLISHED)
    assert not stages.can_transition(S.PUBLISHED, S.FAILED)
    with pytest.raises(stages.InvalidTransition):
        stages.transition(m, S.PENDING, rewind=True)


def test_fail_records_checkpoint_and_resume_point():
    m = manifest(S.AUDIO_GENERATED)
    stages.fail(m, S.RETRY_PENDING, "PROVIDER_ERROR", "boom")
    assert m.status is S.RETRY_PENDING
    assert m.status_before_error is S.AUDIO_GENERATED
    assert stages.resume_point(m) is S.AUDIO_GENERATED
    stages.transition(m, stages.resume_point(m))
    assert m.status is S.AUDIO_GENERATED and m.error_code is None


def test_fail_twice_keeps_original_checkpoint():
    m = manifest(S.IMAGES_GENERATED)
    stages.fail(m, S.FAILED, "X", "one")
    stages.fail(m, S.BLOCKED, "Y", "two")
    assert m.status_before_error is S.IMAGES_GENERATED


def test_rewind_allowed_before_upload_only():
    m = manifest(S.QUALITY_CHECKED)
    stages.rewind_to(m, S.IMAGES_GENERATED)
    assert m.status is S.IMAGES_GENERATED
    uploaded = manifest(S.UPLOADED)
    with pytest.raises(stages.InvalidTransition):
        stages.rewind_to(uploaded, S.IMAGES_GENERATED)


def test_reached():
    assert stages.reached(S.VIDEO_RENDERED, S.AUDIO_GENERATED)
    assert not stages.reached(S.AUDIO_GENERATED, S.VIDEO_RENDERED)
    assert not stages.reached(S.FAILED, S.PENDING)


def test_error_state_is_not_a_fail_target():
    with pytest.raises(stages.InvalidTransition):
        stages.fail(manifest(), S.VALIDATED, "X", "not an error state")
