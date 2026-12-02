"""HyperFrames engine: caption timing and splitting, fact-checked motion graphics, the composition per content
type, ElevenLabs character timings, and the ffmpeg fallback. None of these tests needs Node.js."""

import base64

from pydantic import SecretStr

from kids_story_factory.config import HyperFramesProfileCfg
from kids_story_factory.models import MotionGraphicsInfo
from kids_story_factory.providers.elevenlabs_provider import ElevenLabsTTSProvider, char_starts_for
from kids_story_factory.video.hyperframes import (
    WEAK_ENDINGS,
    build_composition,
    phrase_offsets,
    schedule_overlays,
    split_phrases,
    time_at,
)
from kids_story_factory.video.motion_graphics import numbers_in, validate_overlays
from tests.conftest import make_settings
from tests.integration.test_providers_http import FakeResponse, FakeSession

DOC = HyperFramesProfileCfg()
KIDS = HyperFramesProfileCfg(captions=False, progress_bar=False, data_overlays=False, particles=True,
                             title_card=True, end_card=True, accent_color="#ffe9a8")
NARRATION = {
    1: "Nesta sexta-feira, vinte e cinco de setembro, no último lance de um amistoso contra a Austrália, "
       "um garoto de vinte anos salvou a Seleção da derrota.",
    2: "Agora vem a parte que dói. A Alemanha fez quatro gols em seis minutos. No fim, Brasil um, Alemanha sete.",
    3: "Grandeza no futebol não é herança. É construção.",
}


def _scenes():
    rows, start = [], 0.0
    for n, text in NARRATION.items():
        rows.append({"scene_number": n, "image": f"scene_{n:03d}.jpg", "video_start": start, "duration": 12.0,
                     "audio_start": start + .6, "audio_duration": 10.0, "motion": {"type": "slow_zoom_in"},
                     "char_starts": [round(10.0 * i / len(text), 3) for i in range(len(text))]})
        start += 11.2
    return rows


# ----------------------------------------------------------------------------- captions

def test_captions_never_end_on_a_preposition_nor_split_a_spoken_number():
    text = ("Volte para trinta de junho de dois mil e dois. Estádio Internacional de Yokohama, no Japão. "
            "A Alemanha fez quatro gols em seis minutos, dos vinte e três aos vinte e nove do primeiro tempo.")
    chunks = split_phrases(text, 42)
    assert " ".join(chunks) == " ".join(text.split())
    for chunk in chunks:
        assert chunk.split()[-1].lower().strip(",.") not in WEAK_ENDINGS, chunk
        assert len(chunk.split()) > 1, chunk
    assert any("dois mil e dois" in c for c in chunks)


def test_caption_times_come_from_the_narration_timings():
    text = "Brasil um, Alemanha sete."
    starts = [0.1 * i for i in range(len(text))]
    offsets = phrase_offsets(text, ["Brasil um,", "Alemanha sete."])
    assert offsets == [0, 11]
    assert time_at(text, offsets[1], starts, 5.0) == starts[11]
    # without timings the time is proportional to the characters
    assert time_at(text, 11, None, 5.0) == 5.0 * 11 / len(text)


# ----------------------------------------------------------------------------- motion graphics

def test_only_verified_numbers_and_real_phrases_reach_the_screen():
    allowed = numbers_in("Brasil 1 x 7 Alemanha em 08/07/2014; 4 gols em 6 minutos; 1.455 atletas")
    overlays = [
        {"scene": 2, "type": "score", "at_phrase": "No fim, Brasil um", "home": "BRASIL", "away": "ALEMANHA",
         "home_score": 1, "away_score": 7, "meta": "08/07/2014 · semifinal", "duration": 5},
        {"scene": 2, "type": "stat", "at_phrase": "A Alemanha fez", "big": "5 gols", "small": "em 6 minutos"},
        {"scene": 1, "type": "lower", "at_phrase": "frase que não existe", "title": "Townsville"},
        {"scene": 1, "type": "chapter", "num": "01", "title": "Gancho"},
        {"scene": 3, "type": "stat", "at_phrase": "Grandeza no futebol", "big": "1455"},
        {"scene": 2, "type": "counter", "at_phrase": "quatro gols", "value": 1455, "label": "atletas"},
    ]
    kept, dropped = validate_overlays(overlays, NARRATION, allowed, closing_scene=3)
    assert [o["type"] for o in kept] == ["score", "counter"]
    reasons = " | ".join(d["reason"] for d in dropped)
    assert "['5']" in reasons  # "5 gols" is not in the facts (it was 4)
    assert "at_phrase not in scene 1" in reasons
    assert "no chapter card on the hook" in reasons
    assert "closing scene" in reasons


def test_graphics_never_stack_on_screen():
    overlays = [
        {"scene": 2, "type": "stat", "at_phrase": "A Alemanha fez", "big": "4 gols", "duration": 8},
        {"scene": 2, "type": "score", "at_phrase": "No fim, Brasil um", "home": "BRASIL", "away": "ALEMANHA",
         "home_score": 1, "away_score": 7, "duration": 5},
    ]
    placed = sorted(schedule_overlays(overlays, {s["scene_number"]: s for s in _scenes()}, NARRATION),
                    key=lambda o: o["_start"])
    assert placed[0]["_start"] + placed[0]["_dur"] <= placed[1]["_start"] - 0.1


# ----------------------------------------------------------------------------- composition

def test_documentary_composition_has_captions_graphics_and_progress():
    plan = MotionGraphicsInfo(keywords=["Alemanha sete"], overlays=[
        {"scene": 2, "type": "score", "at_phrase": "No fim, Brasil um", "home": "BRASIL", "away": "ALEMANHA",
         "home_score": 1, "away_score": 7, "meta": "2014", "duration": 5}])
    page = build_composition(title="24 anos sem Copa", total=35.0, scenes=_scenes(), narration=NARRATION, plan=plan,
                             style=DOC, language="pt-BR", transition=0.8)
    assert 'data-composition-id="main"' in page and 'id="mix"' in page
    assert 'class="clip cap"' in page and "<b>Alemanha sete</b>" in page
    assert 'id="progress"' in page and 'class="score"' in page and 'countTo("#ov0-a",7' in page
    assert "title-card" not in page.split("<body>")[1] and "Boa noite" not in page
    assert "Math.random" not in page and "cdn." not in page


def test_kids_composition_is_gentle():
    plan = MotionGraphicsInfo(overlays=[{"scene": 2, "type": "stat", "at_phrase": "A Alemanha fez", "big": "4"}])
    page = build_composition(title="Lilo e a Estrela Perdida", total=35.0, scenes=_scenes(), narration=NARRATION,
                             plan=plan, style=KIDS, language="pt-BR", transition=0.8)
    body = page.split("<body>")[1]
    assert 'class="clip cap"' not in body and 'id="progress"' not in body and 'class="stat"' not in body
    assert 'id="particles"' in body and "Lilo e a Estrela Perdida" in body and "Boa noite" in body
    english = build_composition(title="Lilo", total=35.0, scenes=_scenes(), narration=NARRATION, plan=plan,
                                style=KIDS, language="en-US", transition=0.8)
    assert "Good night" in english


# ----------------------------------------------------------------------------- ElevenLabs character timings

def test_tts_with_timestamps_returns_audio_and_character_timings(project):
    settings = make_settings(project, {"elevenlabs": {"word_timestamps": True}})
    settings.secrets.elevenlabs_api_key = SecretStr("k" * 20)
    text = "Um a um."
    payload = {"audio_base64": base64.b64encode(b"ID3audio").decode(),
               "alignment": {"characters": list(text),
                             "character_start_times_seconds": [0.1 * i for i in range(len(text))],
                             "character_end_times_seconds": [0.1 * (i + 1) for i in range(len(text))]}}
    session = FakeSession([FakeResponse(200, headers={"content-type": "application/json", "character-cost": "8"},
                                        payload=payload)])
    result = ElevenLabsTTSProvider(settings, session=session).synthesize(
        text, voice_id="v", model_id="eleven_v3", voice_settings={}, output_format="mp3_44100_128", language="pt-BR")
    assert session.requests[0]["url"].endswith("/v1/text-to-speech/v/with-timestamps")
    assert result.audio_bytes == b"ID3audio" and result.character_cost == 8
    assert result.char_starts == [round(0.1 * i, 3) for i in range(len(text))]


def test_tts_falls_back_to_the_plain_endpoint_when_timestamps_are_unsupported(project):
    settings = make_settings(project, {"elevenlabs": {"word_timestamps": True}})
    settings.secrets.elevenlabs_api_key = SecretStr("k" * 20)
    session = FakeSession([
        FakeResponse(422, payload={"detail": {"message": "unsupported model for timestamps"}}),
        FakeResponse(200, b"ID3", {"content-type": "audio/mpeg"}),
    ])
    result = ElevenLabsTTSProvider(settings, session=session).synthesize(
        "Oi", voice_id="v", model_id="eleven_v3", voice_settings={}, output_format="mp3_44100_128")
    assert result.audio_bytes == b"ID3" and result.char_starts is None
    assert session.requests[1]["url"].endswith("/v1/text-to-speech/v")


def test_alignment_for_different_text_is_not_trusted():
    assert char_starts_for("abc", {"characters": ["a", "b"], "character_start_times_seconds": [0, 1]}) is None
    assert char_starts_for("ab", {"characters": ["a", "b"], "character_start_times_seconds": [0, 0.5]}) == [0.0, 0.5]


# ----------------------------------------------------------------------------- subscribe / like (user rule)

def test_documentary_shows_the_subscribe_button_after_the_hook_and_at_the_end():
    page = build_composition(title="Doc", total=35.0, scenes=_scenes(), narration=NARRATION,
                             plan=MotionGraphicsInfo(), style=DOC, language="pt-BR", transition=0.8)
    body = page.split("<body>")[1]
    assert body.count("INSCREVA-SE") == 2 and "CURTIR" in body
    assert 'id="cta-e-c"' in body and 'id="cta-f-c"' in body


def test_documentary_offers_the_service_at_the_end_and_kids_never_do():
    line = "Quer vídeos assim na sua empresa? Fale com a gente: @seu_perfil"
    doc = build_composition(title="Doc", total=35.0, scenes=_scenes(), narration=NARRATION, plan=MotionGraphicsInfo(),
                            style=DOC, language="pt-BR", transition=0.8, service_cta=line).split("<body>")[1]
    # optional service line: one line with the closing buttons — same window as the final subscribe/like button
    assert doc.count(line) == 1 and 'id="cta-v-c" class="clip" data-start="26.000" data-duration="9.000"' in doc
    without = build_composition(title="Doc", total=35.0, scenes=_scenes(), narration=NARRATION,
                                plan=MotionGraphicsInfo(), style=DOC, language="pt-BR", transition=0.8)
    assert "cta-v-c" not in without.split("<body>")[1]
    # made-for-kids: never, even if a text is passed by mistake
    kids = build_composition(title="Lilo", total=35.0, scenes=_scenes(), narration=NARRATION, plan=MotionGraphicsInfo(),
                             style=KIDS.model_copy(update={"subscribe_cta": "parents"}), language="pt-BR",
                             transition=0.8, service_cta=line).split("<body>")[1]
    assert line not in kids and "cta-v-c" not in kids


def test_kids_only_get_a_calm_line_for_the_parents():
    page = build_composition(title="Lilo", total=35.0, scenes=_scenes(), narration=NARRATION,
                             plan=MotionGraphicsInfo(), style=KIDS.model_copy(update={"subscribe_cta": "parents"}),
                             language="pt-BR", transition=0.8)
    body = page.split("<body>")[1]
    assert "INSCREVA-SE" not in body and "Inscreva-se para mais histórias de ninar" in body
    # user rule: invitation at the start AND at the end (for kids: a visual line for the parents, never narrated)
    assert "Para os pais: inscreva-se no canal" in body and 'id="cta-s-c"' in body and 'id="cta-p-c"' in body
    # both lines must be stacked above the scene pictures, or the opening one is hidden behind them (a real case)
    assert "#cta-s-c, #cta-p-c { z-index: 260; }" in page


def test_documentary_script_always_ends_with_the_invitation(project):
    from kids_story_factory.pipeline.context import ProductionContext
    from kids_story_factory.story.generator import StoryGenerator
    from tests.conftest import documentary_input, story_input

    from tests.conftest import SERVICE_ON

    off = StoryGenerator(ProductionContext.build(make_settings(project)))
    assert off.ctx.settings.documentary.service_cta == {}  # the call to your own service ships switched off
    ctx = ProductionContext.build(make_settings(project, overrides=SERVICE_ON))
    generator = StoryGenerator(ctx)

    class _Scene:
        def __init__(self, text):
            self.narration = text

    class _Script:
        def __init__(self):
            self.scenes = [_Scene("Primeira cena."), _Scene("A última frase fica na memória.")]
            self.ending = "A última frase fica na memória."

    doc = generator.with_subscribe_cta(_Script(), documentary_input())
    assert "se inscreva no canal e deixe seu like" in doc.scenes[-1].narration and doc.ending.startswith("Se esse vídeo")
    # when switched on, after the invitation the narrator offers the service, once, as the very last sentence
    service = ctx.settings.documentary.service_cta["pt"]
    assert doc.scenes[-1].narration.endswith(service) and doc.ending.endswith(service)
    assert "na sua empresa" in service and "Instagram" in service and doc.scenes[-1].narration.count(service) == 1
    already = _Script()
    already.scenes[-1].narration = "Fim. Inscreva-se e curta!"
    assert generator.with_subscribe_cta(already, documentary_input()).scenes[-1].narration == (
        f"Fim. Inscreva-se e curta! {service}")  # the script already invites: only the service line is added
    both = _Script()
    both.scenes[-1].narration = "Fim. Inscreva-se! Quer vídeos assim na sua empresa? Me chama."
    assert generator.with_subscribe_cta(both, documentary_input()).scenes[-1].narration == (
        "Fim. Inscreva-se! Quer vídeos assim na sua empresa? Me chama.")
    english = generator.with_subscribe_cta(_Script(), documentary_input(language="en-US"))
    assert "subscribe" in english.scenes[-1].narration and "empresa" not in english.scenes[-1].narration
    kids = generator.with_subscribe_cta(_Script(), story_input())
    assert "inscrev" not in kids.scenes[-1].narration.lower() and "empresa" not in kids.scenes[-1].narration
    plain = off.with_subscribe_cta(_Script(), documentary_input())  # default: only the invitation is narrated
    assert "se inscreva no canal" in plain.scenes[-1].narration and "empresa" not in plain.scenes[-1].narration


# ---- per-story engine/version pinning (user rule 2026-09-30: upgrades apply to NEW videos only) ----------------
def _pinning_renderer(project, package="hyperframes@9.9.9"):
    from types import SimpleNamespace

    from kids_story_factory.video.hyperframes import HyperFramesRenderer

    settings = make_settings(project, {"hyperframes": {"package": package, "legacy_package": "hyperframes@0.8.77"}})
    renderer = HyperFramesRenderer.__new__(HyperFramesRenderer)
    renderer.ctx = SimpleNamespace(settings=settings)
    return renderer


def _stub_story_parts(video):
    from types import SimpleNamespace

    manifest = SimpleNamespace(video=video, audio=SimpleNamespace(mix_path=None), scene=lambda n: None,
                               story_script=SimpleNamespace(title="Uma história"))
    timeline = SimpleNamespace(scenes=[], as_dict=lambda: {"total": 1.0})
    plan = SimpleNamespace(overlays=[], keywords=[])
    return manifest, timeline, plan


def test_old_hyperframes_video_keeps_its_version_and_hash(project):
    from kids_story_factory.models import VideoInfo
    from tests.conftest import story_input

    story = story_input()
    before = _pinning_renderer(project, package="hyperframes@0.8.77")          # the factory before the bump
    m_new, timeline, plan = _stub_story_parts(VideoInfo())
    stored = before.render_hash(m_new, timeline, plan, story)                  # hash saved with the old video
    after = _pinning_renderer(project, package="hyperframes@0.8.94")           # the factory after the bump
    m_old, _, _ = _stub_story_parts(VideoInfo(engine="hyperframes", render_hash=stored, validated=True))
    assert after.package_for(m_old) == "hyperframes@0.8.77"
    assert after.render_hash(m_old, timeline, plan, story) == stored           # same hash -> reused, not re-rendered
    pinned, _, _ = _stub_story_parts(VideoInfo(engine="hyperframes", render_hash="x", package="hyperframes@0.8.94"))
    assert after.package_for(pinned) == "hyperframes@0.8.94"


def test_new_story_uses_the_current_version(project):
    from kids_story_factory.models import VideoInfo

    renderer = _pinning_renderer(project, package="hyperframes@0.8.94")
    fresh, _, _ = _stub_story_parts(VideoInfo())
    assert renderer.package_for(fresh) == "hyperframes@0.8.94"
    ffmpeg_old, _, _ = _stub_story_parts(VideoInfo(engine="ffmpeg", render_hash="h", validated=True))
    assert renderer.package_for(ffmpeg_old) == "hyperframes@0.8.94"            # version is only about HF renders


def test_story_rendered_by_ffmpeg_keeps_the_ffmpeg_engine(project, monkeypatch):
    from types import SimpleNamespace

    from kids_story_factory.models import VideoInfo
    from kids_story_factory.pipeline import orchestrator as orch

    calls = []

    class FakeFFmpeg:
        def __init__(self, ctx): pass
        def render(self, manifest, timeline, paths):
            calls.append("ffmpeg")
            return manifest.video

    class FakeHF:
        def __init__(self, ctx): pass
        def render(self, manifest, story, timeline, plan, paths):
            calls.append("hyperframes")
            return manifest.video

    class FakePlanner:
        def __init__(self, ctx): pass
        def plan(self, manifest, story): return None

    monkeypatch.setattr(orch, "VideoRenderer", FakeFFmpeg)
    monkeypatch.setattr(orch, "HyperFramesRenderer", FakeHF)
    monkeypatch.setattr(orch, "MotionGraphicsPlanner", FakePlanner)
    o = orch.PipelineOrchestrator.__new__(orch.PipelineOrchestrator)
    o.ctx = SimpleNamespace(settings=make_settings(project, {"video": {"engine": "hyperframes"}}))
    o._save = lambda manifest: None

    def run(video):
        o._render_engine(SimpleNamespace(video=video, motion_graphics=None, story_id="X"), None, None, None)
        return calls.pop()

    assert run(VideoInfo(engine="ffmpeg", render_hash="h", validated=True)) == "ffmpeg"          # old video
    assert run(VideoInfo()) == "hyperframes"                                                      # new video
    assert run(VideoInfo(engine="ffmpeg", render_hash="h", validated=True,
                         validation={"engine_fallback": "node exploded"})) == "hyperframes"      # retry after fallback
