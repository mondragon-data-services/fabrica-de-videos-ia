import pytest

from kids_story_factory.video import diagrams
from kids_story_factory.video.hyperframes import overlay_markup, schedule_overlays
from kids_story_factory.video.motion_graphics import numbers_in, validate_overlays


def _ov(variant, **extra):
    base = {"scene": 2, "type": "diagram", "variant": variant, "at_phrase": "quatro tempos", "duration": 10, "num": "",
            "title": "Titulo", "sub": "", "home": "", "away": "", "home_score": 0, "away_score": 0, "meta": "",
            "big": "", "small": "", "value": 0, "suffix": "", "label": "", "items": []}
    return {**base, **extra}


def _items(n, value=5):
    return [{"label": f"L{k}", "sub": f"{value} cv", "style": "plain", "value": value} for k in range(n)]


NARRATION = {1: "abertura", 2: "veja os quatro tempos do motor", 3: "fim", 4: "encerramento"}


@pytest.mark.parametrize("variant,extra", [
    ("engine_cycle", {}), ("airflow", {"big": "3 vezes"}), ("tire", {}),
    ("gauge", {"value": 6000, "suffix": "RPM", "label": "Conta-giros"}),
    ("bars", {"items": _items(3)}), ("flow", {"items": _items(3)}), ("flow", {"items": _items(5)})])
def test_every_variant_builds_markup_and_timeline_code(variant, extra):
    ov = {**_ov(variant, **extra), "_start": 3.0, "_dur": 9.0, "_lang": "pt-BR"}
    markup, js = overlay_markup(0, ov)
    assert 'id="ov0-p"' in markup and "ACCENT" not in markup + js and js.count("tl.") >= 3
    assert markup.count("<svg") == markup.count("</svg>")


def test_unknown_variant_and_flow_size_rules():
    kept, dropped = validate_overlays(
        [_ov("nope"), _ov("flow", items=_items(1)), _ov("bars", items=_items(3, 0)), _ov("gauge", value=0, label="x"),
         _ov("engine_cycle")], NARRATION, allowed_numbers=set(), closing_scene=4)
    assert [o["variant"] for o in kept] == ["engine_cycle"]
    assert len(dropped) == 4
    assert kept[0]["duration"] == 10


def test_diagram_numbers_must_come_from_the_facts():
    gauge = _ov("gauge", value=6000, label="RPM", suffix="RPM")
    assert validate_overlays([gauge], NARRATION, allowed_numbers=numbers_in("6.000 RPM"), closing_scene=4)[0]
    kept, dropped = validate_overlays([gauge], NARRATION, allowed_numbers=numbers_in("3.500 RPM"), closing_scene=4)
    assert not kept and "not in the verified facts" in dropped[0]["reason"]
    bars = _ov("bars", items=[{"label": "A", "sub": "10 cv", "style": "plain", "value": 10},
                              {"label": "B", "sub": "20 cv", "style": "star", "value": 99}])
    assert not validate_overlays([bars], NARRATION, allowed_numbers=numbers_in("10 e 20 cv"), closing_scene=4)[0]


def test_diagram_is_not_cut_by_a_small_graphic_and_may_spill_into_the_next_scene():
    scenes = {n: {"video_start": (n - 1) * 20.0, "duration": 20.0, "audio_start": (n - 1) * 20.0, "audio_duration": 19.0,
                  "char_starts": None} for n in (1, 2, 3)}
    narration = {1: "a", 2: "veja os quatro tempos do motor agora", 3: "c"}
    diagram = {**_ov("engine_cycle"), "duration": 14}
    small = {"scene": 2, "type": "stat", "at_phrase": "motor agora", "duration": 4, "big": "1", "small": ""}
    placed = schedule_overlays([diagram, small], scenes, narration)
    assert [o["type"] for o in placed] == ["diagram"]
    assert placed[0]["_dur"] >= 10
    late = {**diagram, "at_phrase": "motor agora"}
    assert schedule_overlays([late], scenes, narration)[0]["_dur"] <= 14


def test_gauge_scale_is_round_and_above_the_value():
    assert diagrams._nice_max(6000) == 8000 and diagrams._nice_max(5500) == 8000 and diagrams._nice_max(100) == 120
