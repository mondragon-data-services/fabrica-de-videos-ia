"""Per-voice pace and tempo (elevenlabs.voices): eleven_v3 ignores voice_settings.speed, so a faster narrator is
made by speeding the generated audio up — same text, shorter audio, caption timings scaled, script sized for it."""

from dataclasses import replace

import pytest

from kids_story_factory.audio.tts import VoiceGenerator, tts_hash
from kids_story_factory.models import Manifest
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import narrator_wpm
from kids_story_factory.story.planner import plan_story
from tests.conftest import documentary_input, make_settings, requires_ffmpeg

FAST = {"elevenlabs": {"voices": {"voice-doc": {"name": "Narrador", "tempo": 1.25, "words_per_minute": 140}}}}
TEXT = "Largada em Marina Bay. As luzes se apagam e vinte carros disparam para a primeira curva."


def test_the_script_is_sized_for_the_narrator_real_pace(project):
    plain, fast = make_settings(project), make_settings(project, FAST)
    story = documentary_input()
    assert story.voice_id == "voice-doc"
    assert narrator_wpm(plain, story) == plain.documentary.words_per_minute["pt-BR"]  # a voice that is not listed
    assert narrator_wpm(fast, story) == pytest.approx(140 * 1.25)
    assert plan_story(story, fast).words_per_minute == pytest.approx(175.0)
    assert plan_story(story, fast).target_words > plan_story(story, plain).target_words  # more words fit the same time
    # another narrator on the same settings is untouched
    assert narrator_wpm(fast, documentary_input(voice_id="other")) == plain.documentary.words_per_minute["pt-BR"]
    with pytest.raises(ValueError):
        make_settings(project, {"elevenlabs": {"voices": {"voice-doc": {"tempo": 2.0}}}})  # beyond a natural range


def test_tempo_changes_the_scene_hash_but_old_narrations_keep_theirs(project):
    voices = VoiceGenerator(ProductionContext.build(make_settings(project, FAST)))
    config = voices.voice_config(documentary_input())
    assert config.tempo == 1.25
    assert tts_hash(TEXT, config) != tts_hash(TEXT, replace(config, tempo=1.0))  # a new tempo re-makes the scene audio
    plain = VoiceGenerator(ProductionContext.build(make_settings(project))).voice_config(documentary_input())
    assert plain.tempo == 1.0 and tts_hash(TEXT, plain) == tts_hash(TEXT, replace(config, tempo=1.0))


@requires_ffmpeg
def test_the_audio_gets_shorter_captions_follow_and_the_voice_is_paid_once(project, tmp_path):
    story = documentary_input()
    manifest = Manifest(story_id="DOC900", pipeline_version="1", prompt_version="1", input_hash="abc")

    def narrate(settings, name):  # noqa: ANN001, ANN202
        ctx = ProductionContext.build(settings)
        voices = VoiceGenerator(ctx)
        calls = []
        real = ctx.providers.tts.synthesize
        ctx.providers.tts.synthesize = lambda *a, **k: (calls.append(1), real(*a, **k))[1]  # type: ignore[method-assign]
        info = voices.generate(TEXT, voices.voice_config(story), manifest=manifest, out_path=tmp_path / f"{name}.mp3")
        return info, len(calls)

    normal, paid_first = narrate(make_settings(project), "normal")
    fast, paid_again = narrate(make_settings(project, FAST), "fast")
    assert paid_first == 1 and paid_again == 0  # the generated audio is reused: a new tempo costs nothing
    assert fast.duration_seconds == pytest.approx(normal.duration_seconds / 1.25, rel=0.05)
    assert fast.hash != normal.hash and fast.sample_rate == normal.sample_rate
    if normal.char_starts and fast.char_starts:
        assert fast.char_starts[-1] == pytest.approx(normal.char_starts[-1] / 1.25, abs=0.01)
        assert len(fast.char_starts) == len(TEXT)
