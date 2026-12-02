import pytest

from kids_story_factory.story.planner import adjustment_factor, allocate_beats, duration_window, plan_story
from kids_story_factory.video.scene_builder import build_timeline_from_durations
from tests.conftest import story_input


def test_eight_minute_window_matches_spec():
    window = duration_window(480, 0.09375)
    assert (window.min_seconds, window.max_seconds) == (435, 525)  # 7m15s – 8m45s
    assert window.contains(480) and not window.contains(430) and not window.contains(530)


def test_short_stories_get_a_minimum_tolerance():
    window = duration_window(60, 0.09375, 15)
    assert (window.min_seconds, window.max_seconds) == (45, 75)
    assert duration_window(480, 0.09375, 15).min_seconds == 435  # long stories keep the ratio


def test_planning_extremes_1_and_30_minutes(project):
    from tests.conftest import load_settings

    settings = load_settings(root=project, mode="DEV", use_mocks=True, load_env_file=False)
    assert (settings.story.min_duration_minutes, settings.story.max_duration_minutes) == (1, 30)
    short = plan_story(story_input(duration_minutes=1), settings)
    assert short.scene_count == settings.story.min_scenes == 3
    assert short.beat_allocation[0] == "introduction" and short.beat_allocation[-1] == "calm_closing"
    assert (short.window.min_seconds, short.window.max_seconds) == (45, 75)
    long = plan_story(story_input(duration_minutes=30), settings)
    assert long.scene_count == settings.story.max_scenes == 36
    assert 3500 < long.target_words < 4000 and long.words_per_scene < 120


def test_sheet_accepts_1_to_30_minutes(project):
    from kids_story_factory.spreadsheet.reader import SheetRow
    from kids_story_factory.spreadsheet.validator import validate_row
    from tests.conftest import load_settings

    settings = load_settings(root=project, mode="DEV", use_mocks=True, load_env_file=False)
    base = {"story_id": "004", "title_seed": "t", "theme": "x", "age_min": 3, "age_max": 5, "protagonist": "p",
            "setting": "s", "moral": "m", "language": "pt-BR"}
    for minutes, ok in ((1, True), (3, True), (30, True), (0.5, False), (31, False)):
        result = validate_row(SheetRow(row_number=5, values={**base, "duration_minutes": minutes}), settings)
        assert result.ok is ok, (minutes, result.errors)
    assert validate_row(SheetRow(5, {**base, "duration_minutes": 31}), settings).errors == [
        "duration_minutes must be between 1 and 30"]


def test_plan_story_scene_count_and_words(settings):
    plan = plan_story(story_input(duration_minutes=8), settings)
    assert plan.scene_count == len(plan.beat_allocation)
    assert plan.min_words < plan.target_words < plan.max_words
    assert plan.beat_allocation[0] == "introduction" and plan.beat_allocation[-1] == "calm_closing"


@pytest.mark.parametrize("count", [3, 6, 8, 15, 24])
def test_beats_keep_order(count):
    beats = allocate_beats(count)
    from kids_story_factory.story.planner import BEAT_ORDER

    assert len(beats) == count
    assert [BEAT_ORDER.index(b) for b in beats] == sorted(BEAT_ORDER.index(b) for b in beats)


def test_adjustment_factor_is_clamped():
    assert adjustment_factor(240, 480) == 1.8
    assert adjustment_factor(1200, 480) == 0.5
    assert adjustment_factor(500, 480) == pytest.approx(0.96)


def test_timeline_scene_duration_is_audio_plus_padding_and_never_overlaps(settings):
    audio = [10.0, 12.5, 8.0]
    timeline = build_timeline_from_durations(story_id="x", audio_durations=audio,
                                             beats=["introduction", "attempt", "calm_closing"],
                                             images=["a", "b", "c"], audios=["1", "2", "3"],
                                             sound_effects=[[], [], []], settings=settings)
    video, pad = settings.video, settings.audio
    t = video.transition_seconds
    first, middle, last = timeline.scenes
    assert first.duration == pytest.approx(video.fade_in_seconds + pad.scene_lead_in_seconds + 10 + pad.scene_tail_seconds)
    assert middle.duration == pytest.approx(pad.scene_lead_in_seconds + 12.5 + pad.scene_tail_seconds)
    assert timeline.total_duration == pytest.approx(sum(s.duration for s in timeline.scenes) - 2 * t)
    for current, nxt in zip(timeline.scenes, timeline.scenes[1:]):
        narration_end = current.audio_start + current.audio_duration
        assert nxt.audio_start > narration_end  # narrations never overlap / never cut
        assert nxt.video_start >= narration_end - 1e-6  # image stays until narration ends
    assert last.audio_start + last.audio_duration <= timeline.total_duration
    assert last.motion["type"] == "slow_zoom_out"
