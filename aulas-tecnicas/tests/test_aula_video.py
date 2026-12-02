"""Toolkit rules that must not regress (no recording needed: a synthetic transcript and lesson)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aula_video import build, config, edl, graphics  # noqa: E402

TOOLKIT = Path(__file__).resolve().parents[1]


def _word(text, start, end):
    return {"text": text, "start": start, "end": end, "type": "word", "speaker_id": "s0"}


@pytest.fixture
def lesson(tmp_path):
    folder = tmp_path / "2026-10-01_teste"
    edit = folder / "edit"
    (edit / "transcripts").mkdir(parents=True)
    words = [_word("Olá", 0.5, 0.8), _word("pessoal.", 0.85, 1.3),            # intro speech on the app
             _word("Ééé,", 3.0, 3.4),                                          # filler alone -> dropped
             _word("Vamos", 5.0, 5.3), _word("rodar.", 5.35, 5.8),            # then 20 s of silent screen action
             _word("Pronto,", 26.0, 26.4), _word("rodou.", 26.45, 26.9),
             _word("Errei", 30.0, 30.4), _word("isso.", 30.45, 30.8),          # retake -> dropped by lesson.drop
             _word("Agora", 40.0, 40.3), _word("os", 40.35, 40.5), _word("slides.", 40.55, 41.0)]
    (edit / "transcripts" / "rec.json").write_text(json.dumps({"words": words}), encoding="utf-8")
    data = json.loads((TOOLKIT / "lesson.template.json").read_text(encoding="utf-8"))
    data.update({"source": "rec.mp4", "transcript": "transcripts/rec.json",
                 "sections": [[0, 35, "app_A"], [35, 60, "slides"]], "slides": [[35, 1], [40.5, 2]],
                 "drop": [[29.9, 30.9, "retake"]], "hook": {"layout": "app_A", "ranges": [[25.9, 27.0]]},
                 "chapters": [{"at": None, "title": "Um"}, {"at": 39.0, "title": "Dois", "youtube": "Capítulo dois"}],
                 "callouts": [{"at": 5.0, "kicker": "K", "text": "T", "sub": "S"}]})
    (edit / "lesson.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return config.load(folder)


def test_cut_list_drops_fillers_and_retakes_and_timelapses_silent_screen(lesson):
    segs = edl.build(lesson)["segments"]
    texts = " ".join(s["text"] for s in segs)
    assert "Ééé" not in texts and "Errei" not in texts
    tl = [s for s in segs if s["kind"] == "timelapse"]
    long_wait = next(s for s in tl if s["src_start"] < 10 < s["src_end"])       # the 20 s of silent screen action
    assert long_wait["layout"] == "app_A" and long_wait["speed"] == 8.0
    assert all(1.39 <= (s["src_end"] - s["src_start"]) / s["speed"] <= 4.01 for s in tl)  # speed is rounded to 0.01
    assert all(s["kind"] != "timelapse" or s["layout"] in lesson.screen_layouts for s in segs)
    assert [s["slide"] for s in segs if s["layout"] == "slides"] == [1]   # segment starts at 39.9, before slide 2
    assert edl.slide_at(lesson, 41.0) == 2 and edl.slide_at(lesson, 10.0) is None


def test_program_places_hook_intro_chapters_and_end_card(lesson):
    items = build.program(lesson)
    kinds = [it.get("file") or ("HOOK" if it.get("hook") else it["kind"]) for it in items]
    assert kinds[:3] == ["HOOK", "intro.mp4", "ch1.mp4"] and kinds[-1] == "endcard.mp4"
    ch2 = kinds.index("ch2.mp4")
    assert items[ch2 + 1]["src_start"] >= 39.0 and items[ch2]["chapter"] == "Capítulo dois"
    # frame counts come from absolute boundaries: they add up to the whole program with no drift
    assert sum(it["frames"] for it in items) == build.fr(items[-1]["out_end"])
    names = [build.seg_name(it) for it in items]
    assert len(set(names)) == len(names)


def test_graphic_pieces_follow_the_lesson(lesson):
    pieces = {p["out"]: p for p in graphics.pieces(lesson)}
    assert {"intro.mp4", "lowerthird.mov", "cta_start.mov", "endcard.mp4", "ch1.mp4", "ch2.mp4", "co_01.mov"} <= set(pieces)
    assert pieces["ch2.mp4"]["vars"]["kicker"] == "CAPÍTULO 2 DE 2"
    lesson.data["presenter"] = {"name": "Maria Lima", "role": "Engenheira de dados"}  # lesson.json wins over marca.json
    assert {p["out"]: p for p in graphics.pieces(lesson)}["lowerthird.mov"]["vars"] == {"name": "Maria Lima",
                                                                                     "role": "Engenheira de dados"}


def test_overlays_and_badges(lesson):
    items = build.program(lesson)
    ovs = build.overlays(lesson, items)
    names = [o[0].name for o in ovs]
    assert names[0] == "lowerthird.mov" and "co_01.mov" in names and any(n.startswith("badge_") for n in names)
    # subscribe/like at the start (cta_start, right after the lower third) and at the end (end card in the program)
    assert names[1] == "cta_start.mov" and ovs[1][1] >= ovs[0][1] + 7.0
    assert build.program(lesson)[-1]["file"] == "endcard.mp4"
    assert all(o[0].exists() for o in ovs if o[0].suffix == ".png")


def test_brand_kit_is_complete():
    from aula_video import marca

    for rel in ("marca.json", "icon_gold.png", "icon_white.png", "logo_full.png", "gsap.min.js", "fonts/OFL.txt",
                "overlays/face_mask.png", "overlays/face_ring.png"):
        assert (config.BRAND / rel).exists(), rel
    for key in marca.DEFAULT_FONTS:  # every font named in marca.json ships with the toolkit (free licenses only)
        assert marca.font(key).exists(), key
    for piece in graphics.PIECES:
        html = (config.TEMPLATES / piece / "index.html").read_text(encoding="utf-8")
        assert 'href="assets/brand.css"' in html and 'src="assets/brand.js"' in html, piece
        assert "@font-face" not in html, piece  # fonts come from brand.css only


def test_brand_css_and_js_come_from_marca_json():
    from aula_video import marca

    css, js = marca.css(), marca.js()
    assert '"Brand Sans"' in css and f"--brand-destaque: {marca.color('destaque')};" in css
    assert all(f"fonts/{marca.font(k).name}" in css for k in ("display", "titulo", "texto", "mono"))
    assert marca.name() in js and "data-brand" in js
    assert marca.ass_color("destaque").startswith("&H00") and len(marca.ass_color("destaque")) == 10


def test_pieces_take_texts_from_marca_and_service_line_is_off_by_default(lesson):
    from aula_video import marca

    by_out = {p["out"]: p["vars"] for p in graphics.pieces(lesson)}
    assert by_out["lowerthird.mov"]["name"] == marca.get("apresentador.nome")
    assert by_out["cta_start.mov"]["text"] == marca.get("convites.inicio_texto")
    assert by_out["endcard.mp4"]["service"] == marca.get("chamada_servico.tela", "")
    lesson.data["endcard"] = {"service": "Chamada da aula"}
    assert {p["out"]: p["vars"] for p in graphics.pieces(lesson)}["endcard.mp4"]["service"] == "Chamada da aula"


def test_example_lessons_are_valid_json_with_the_required_keys():
    for p in (TOOLKIT / "examples").glob("*.lesson.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("mode") == "narrated":
            for key in ("title", "voice", "scenes", "chapters", "youtube", "thumbnail"):
                assert key in data, (p.name, key)
            assert {sc["chapter"] for sc in data["scenes"] if sc.get("chapter")} <= set(range(1, len(data["chapters"]) + 1))
            assert sum(1 for sc in data["scenes"] if sc.get("outro")) == 1
            continue
        for key in ("source", "title", "layouts", "sections", "chapters", "youtube", "thumbnail"):
            assert key in data, (p.name, key)
        assert set(lay for _, _, lay in data["sections"]) <= set(data["layouts"])


def test_narrated_anchors_pronunciation_and_word_merging():
    from aula_video import narrated

    words = [{"text": t, "start": i * 0.5, "end": i * 0.5 + 0.4}
             for i, t in enumerate("Use o Python 3.11, depois Docker Compose e o container.".split())]
    cur = [0]
    assert narrated.resolve_time("~Docker Compose", words, 0.5, cur) == pytest.approx(0.5 + 2.5)
    assert narrated.resolve_time("~container+0.25", words, 0.0, cur) == pytest.approx(4.5 + 0.25)
    assert narrated.resolve_time(1.5, words, 0.5, cur) == 1.5
    with pytest.raises(SystemExit):
        narrated.resolve_time("~palavra inexistente", words, 0.0, cur)
    spec = narrated.resolve_spec([{"type": "list", "items": [{"t": "x", "at": "~Python"}], "out": "~Docker"}], words, 0.5, [0])
    assert spec[0]["items"][0]["at"] == pytest.approx(1.5) and spec[0]["out"] == pytest.approx(3.0)
    tokens, origin = narrated.spoken_tokens("Python 3.11, (Docker)", {"3.11": "três ponto onze", "Docker": "Dóquer"})
    assert tokens == ["Python", "três", "ponto", "onze,", "(Dóquer)"] and origin == [0, 1, 1, 1, 2]
    al = {"characters": list(" ".join(tokens)), "character_start_times_seconds": [i * 0.1 for i in range(len(" ".join(tokens)))],
          "character_end_times_seconds": [i * 0.1 + 0.09 for i in range(len(" ".join(tokens)))]}
    merged = narrated.words_from_alignment(al, tokens, origin, "Python 3.11, (Docker)".split())
    assert [w["text"] for w in merged] == ["Python", "3.11,", "(Docker)"]
    assert merged[1]["start"] < merged[1]["end"] and merged[0]["end"] <= merged[1]["start"]


def test_narrated_program_has_hook_intro_chapters_scenes_and_end(tmp_path, monkeypatch):
    from aula_video import narrated
    from aula_video.config import Lesson

    (tmp_path / "voice").mkdir()
    scenes = [{"id": "gancho", "hook": True, "text": "a b", "els": []}, {"id": "um", "chapter": 1, "text": "c d", "els": []},
              {"id": "fim", "outro": True, "text": "e f", "els": []}]
    for sc in scenes:
        (tmp_path / "voice" / f"{sc['id']}.json").write_text(json.dumps({"key": "k", "words": []}), encoding="utf-8")
        (tmp_path / "voice" / f"{sc['id']}.mp3").write_bytes(b"x")
    lesson = Lesson(edit_dir=tmp_path, data={"mode": "narrated", "scenes": scenes, "chapters": [{"title": "Cap"}],
                                             "voice": {"id": "voz-de-teste"}})
    monkeypatch.setattr(narrated, "audio_seconds", lambda path: 5.0)
    monkeypatch.setattr(narrated, "narration_wav", lambda lesson_, sc, info: tmp_path / f"{sc['id']}.wav")
    items = narrated.program(lesson)
    assert [it.get("scene") or it["file"] for it in items] == ["gancho", "intro.mp4", "ch1.mp4", "um", "fim"]
    assert items[-1]["dur"] == narrated.END_SECONDS and items[-1]["audio"].endswith("fim.wav")
    # optional service line: off by default (marca.json "chamada_servico.narrada" = ""), appended once when set
    monkeypatch.setattr(narrated.marca, "get", lambda key, default=None: "" if key == "chamada_servico.narrada" else default)
    assert narrated.scenes_of(lesson)[-1]["text"] == "e f"
    on = Lesson(edit_dir=tmp_path, data={"mode": "narrated", "service_cta": "Quer vídeos assim na sua empresa? Fale comigo.",
                                         "scenes": [{"id": "fim", "outro": True, "text": "e f", "els": []}]})
    assert narrated.scenes_of(on)[-1]["text"] == "e f Quer vídeos assim na sua empresa? Fale comigo."
    assert narrated.scenes_of(on)[-1]["text"].count("na sua empresa") == 1
    with pytest.raises(SystemExit):  # no voice anywhere: a clear message instead of a hidden default voice
        narrated.voice_cfg(Lesson(edit_dir=tmp_path, data={}))
    # a closing narration longer than the 14 s end card stretches it instead of being cut
    monkeypatch.setattr(narrated, "audio_seconds", lambda path: 17.0)
    assert narrated.program(lesson)[-1]["dur"] == pytest.approx(17.0 + 0.5 + 0.8, abs=0.04)
    assert items[0]["dur"] == pytest.approx(5.0 + 0.5 + 0.8, abs=0.04)
    assert all(a["out_end"] == pytest.approx(b["out_start"]) for a, b in zip(items, items[1:]))
    assert narrated.opening_cta_time(items) == pytest.approx(items[3]["out_start"] + 1.0)


def test_reels_clips_and_word_by_word_captions(lesson):
    from aula_video import reels

    lesson.data["reels"] = {"views": {"app": [0, 0, 780, 468]},
                            "clips": [{"src": [0.4, 1.4], "view": "app", "label": "O TESTE"},
                                      {"src": [40.0, 41.1], "slide": 2, "label": "RESUMO"}]}
    items = reels.clips(lesson)
    assert [it["ph"] for it in items] == [600, 558] and items[1]["out_start"] == pytest.approx(1.0)
    assert sum(it["frames"] for it in items) == build.fr(items[-1]["out_end"])
    reels.work_dir(lesson).mkdir(parents=True, exist_ok=True)
    ass = reels.captions(lesson, items).read_text(encoding="utf-8")
    lines = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert any(r"{\c&H0064B9E3&}OLÁ" in ln for ln in lines) and all('"' not in ln.split(",,")[-1] for ln in lines)
    assert "Barlow Condensed ExtraBold" in ass and "PlayResY: 1920" in ass
