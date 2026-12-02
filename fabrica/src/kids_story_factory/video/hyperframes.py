"""HyperFrames render engine: the produced story (images, per-scene timeline, final audio mix) becomes an HTML
composition with motion graphics, rendered to MP4 by the pinned `hyperframes` CLI.

Everything is placed on the SAME timeline the ffmpeg renderer uses (scene starts, crossfades, the final mix), so the
two engines are interchangeable and ffmpeg stays the automatic fallback.

Per content type (settings.hyperframes.kids / .documentary):
- documentary: Ken Burns + crossfades, captions synced to the narration (ElevenLabs character timings), key-word
  highlight, progress bar and the fact-checked data graphics planned by motion_graphics.py.
- kids: Ken Burns + crossfades, drifting light particles, soft vignette, a gentle title card and a good-night card;
  no captions and no data graphics (bedtime pace).
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Asset, Manifest, MotionGraphicsInfo, StoryInput, VideoInfo
from kids_story_factory.pipeline.checkpoints import StoryPaths, copy_if_different, file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import profile_for
from kids_story_factory.utils import sha256_file, sha256_parts, utc_now_iso
from kids_story_factory.video import diagrams
from kids_story_factory.video.scene_builder import Timeline
from kids_story_factory.video.validator import validate_video

logger = get_logger(__name__)

BUILDER_VERSION = "hf-builder-v1"
WEAK_ENDINGS = {"a", "o", "as", "os", "um", "uma", "de", "da", "do", "das", "dos", "no", "na", "nos", "nas", "em",
                "e", "com", "que", "para", "por", "pelo", "pela", "ao", "à", "se", "seu", "sua", "mais", "muito",
                "the", "of", "to", "and", "in", "on", "el", "la", "los", "las", "y", "en", "del"}
NUMBER_WORDS = {"um", "uma", "dois", "duas", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze",
                "doze", "treze", "quatorze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove",
                "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa", "cem", "cento",
                "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos", "oitocentos",
                "novecentos", "mil", "milhões", "milhão"}
GOOD_NIGHT = {"pt": "Boa noite", "en": "Good night", "es": "Buenas noches"}
CTA_TEXT = {  # (subscribe button, like button, parents' line at the end, parents' line at the start)
    "pt": ("INSCREVA-SE", "CURTIR", "Gostou? Inscreva-se para mais histórias de ninar",
           "Para os pais: inscreva-se no canal e receba novas histórias de ninar"),
    "en": ("SUBSCRIBE", "LIKE", "Enjoyed it? Subscribe for more bedtime stories",
           "For parents: subscribe to get new bedtime stories"),
    "es": ("SUSCRÍBETE", "ME GUSTA", "¿Te gustó? Suscríbete para más cuentos para dormir",
           "Para los padres: suscríbete y recibe nuevos cuentos para dormir"),
}
BELL = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 22a2.5 2.5 0 0 0 2.4-2h-4.8A2.5 2.5 0 0 0 12 22zm7-6V11'
        'a7 7 0 0 0-5.5-6.8V3.5a1.5 1.5 0 0 0-3 0v.7A7 7 0 0 0 5 11v5l-2 2v1h18v-1z"/></svg>')
THUMB = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 21h4V9H2v12zm20-11a2 2 0 0 0-2-2h-6.3l1-4.6v-.3a1.5 1.5 0 0 0-.4-1'
         'L13.2 1 6.6 7.6A2 2 0 0 0 6 9v10a2 2 0 0 0 2 2h9a2 2 0 0 0 1.8-1.2l3-7.1c.1-.2.2-.5.2-.7z"/></svg>')
MOTION = {
    "slow_zoom_in": ('{scale:1.0,x:0,y:0}', '{scale:1.12,x:0,y:0}'),
    "slow_zoom_out": ('{scale:1.12,x:0,y:0}', '{scale:1.0,x:0,y:0}'),
    "pan_right": ('{scale:1.1,xPercent:-3,y:0}', '{scale:1.1,xPercent:3,y:0}'),
    "pan_left": ('{scale:1.1,xPercent:3,y:0}', '{scale:1.1,xPercent:-3,y:0}'),
    "vertical_up": ('{scale:1.1,yPercent:3,x:0}', '{scale:1.1,yPercent:-3,x:0}'),
    "vertical_down": ('{scale:1.1,yPercent:-3,x:0}', '{scale:1.1,yPercent:3,x:0}'),
}
JS_SEP = "\n    "
DIAGRAM_SPILL = 4.0  # seconds a diagram may run into the next scene


class HyperFramesError(RuntimeError):
    pass


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


# ----------------------------------------------------------------------------- captions

def _bad_cut(words: list[str], cut: int) -> bool:
    """A cut after words[cut-1] that ends on an article/preposition or splits a spoken number."""
    last = words[cut - 1].lower().strip(",.;:")
    nxt = words[cut].lower().strip(",.;:") if cut < len(words) else ""
    return last in WEAK_ENDINGS or (last in NUMBER_WORDS and nxt in NUMBER_WORDS | {"e"})


def _split_clause(words: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    while len(" ".join(words)) > max_chars:
        if len(words) <= 3 or (len(" ".join(words)) <= max_chars + 12 and len(words) <= 9):
            break  # a slightly long line beats an orphan word
        cut = 1
        while cut < len(words) and len(" ".join(words[:cut + 1])) <= max_chars:
            cut += 1
        best = cut
        while best > 1 and _bad_cut(words, best):
            best -= 1
        cut = best if best > 1 else cut
        while len(words) - cut < 3 and cut > 2:  # never leave a one- or two-word tail
            cut -= 1
            while cut > 2 and _bad_cut(words, cut):
                cut -= 1
        chunks.append(" ".join(words[:cut]))
        words = words[cut:]
    if words:
        chunks.append(" ".join(words))
    return chunks


def split_phrases(text: str, max_chars: int = 42) -> list[str]:
    """One-line caption chunks: split at punctuation first, never inside a spoken number, never ending on an
    article or preposition, no orphan words."""
    chunks: list[str] = []
    for clause in (c.strip() for c in re.split(r"(?<=[.!?;:,])\s+", text.strip())):
        if not clause:
            continue
        for piece in _split_clause(clause.split(), max_chars):
            if chunks and len(piece.split()) <= 3 and len(chunks[-1]) + 1 + len(piece) <= max_chars:
                chunks[-1] = f"{chunks[-1]} {piece}"
            else:
                chunks.append(piece)
    return chunks


def phrase_offsets(text: str, phrases: list[str]) -> list[int]:
    """Character offset of each chunk in the narration, searched left to right."""
    offsets, cursor = [], 0
    for p in phrases:
        pos = text.find(p, cursor)
        pos = cursor if pos < 0 else pos
        offsets.append(pos)
        cursor = pos + len(p)
    return offsets


def time_at(text: str, pos: int, char_starts: list[float] | None, audio_duration: float) -> float:
    """Seconds into the scene audio when character `pos` is spoken: exact with ElevenLabs timings, else by
    character proportion."""
    if char_starts and len(char_starts) == len(text):
        return float(char_starts[min(max(pos, 0), len(text) - 1)])
    return audio_duration * pos / max(1, len(text))


def highlight(phrase: str, keywords: list[str]) -> str:
    out = esc(phrase)
    for kw in sorted(keywords, key=len, reverse=True):
        out = re.sub(rf"(?<![\w>])({re.escape(esc(kw))})(?![\w<])", r"<b>\1</b>", out, flags=re.IGNORECASE)
    return out


# ----------------------------------------------------------------------------- overlays

def overlay_markup(i: int, ov: dict[str, Any], accent: str = "#ffd400") -> tuple[str, str]:
    """(markup, GSAP code) for one data graphic. Times are absolute; the clip owns visibility."""
    oid, t0, dur, kind = f"ov{i}", ov["_start"], ov["_dur"], ov["type"]
    out = f"{t0 + dur - .4:.3f}"
    if kind == "chapter":
        body = (f'<div class="chapter"><div class="ch-num" id="{oid}-n">{esc(ov["num"])}</div>'
                f'<div class="ch-bar" id="{oid}-b"></div><div class="ch-title" id="{oid}-t">{esc(ov["title"])}</div></div>')
        js = [f'tl.fromTo("#{oid}-n",{{opacity:0,x:-80}},{{opacity:1,x:0,duration:.5,ease:"power3.out"}},{t0});',
              f'tl.fromTo("#{oid}-b",{{scaleX:0}},{{scaleX:1,duration:.6,ease:"power2.inOut"}},{t0 + .15:.3f});',
              f'tl.fromTo("#{oid}-t",{{opacity:0,y:30}},{{opacity:1,y:0,duration:.5,ease:"power2.out"}},{t0 + .35:.3f});',
              f'tl.to("#{oid}-c .chapter",{{opacity:0,duration:.4}},{out});']
    elif kind == "score":
        hs, as_ = int(ov.get("home_score", 0)), int(ov.get("away_score", 0))
        body = (f'<div class="score"><div class="sc-row"><span class="sc-team">{esc(ov["home"])}</span>'
                f'<span class="sc-num" id="{oid}-h">0</span><span class="sc-x">×</span>'
                f'<span class="sc-num" id="{oid}-a">0</span><span class="sc-team">{esc(ov["away"])}</span></div>'
                + (f'<div class="sc-meta">{esc(ov["meta"])}</div>' if ov.get("meta") else "") + '</div>')
        js = [f'tl.fromTo("#{oid}-c .score",{{opacity:0,y:-40,scale:.9}},{{opacity:1,y:0,scale:1,duration:.5,ease:"back.out(1.6)"}},{t0});',
              f'countTo("#{oid}-h",{hs},{t0 + .5:.3f},{max(.4, .25 * hs):.2f});',
              f'countTo("#{oid}-a",{as_},{t0 + .5:.3f},{max(.4, .25 * as_):.2f});',
              f'tl.to("#{oid}-c .score",{{opacity:0,y:-20,duration:.4}},{out});']
    elif kind == "timeline":
        items = ov.get("items") or []
        cells = "".join(
            f'<div class="tl-item {esc(it.get("style", "plain"))}" id="{oid}-{k}"><div class="tl-dot"></div>'
            f'<div class="tl-year">{esc(it.get("label", ""))}</div><div class="tl-sub">{esc(it.get("sub", ""))}</div></div>'
            for k, it in enumerate(items))
        body = f'<div class="timeline"><div class="tl-line" id="{oid}-l"></div>{cells}</div>'
        js = [f'tl.fromTo("#{oid}-l",{{scaleX:0}},{{scaleX:1,duration:1.2,ease:"power2.inOut"}},{t0});']
        step = min(.35, max(.12, (dur * .45) / max(1, len(items))))
        for k, it in enumerate(items):
            js.append(f'tl.fromTo("#{oid}-{k}",{{opacity:0,y:30}},{{opacity:1,y:0,duration:.35,ease:"power2.out"}},{t0 + .3 + k * step:.3f});')
            if it.get("style") in ("hi", "star"):
                js.append(f'tl.fromTo("#{oid}-{k} .tl-dot",{{scale:1}},{{scale:1.7,duration:.35,yoyo:true,repeat:1,ease:"power2.out",immediateRender:false}},{t0 + .6 + k * step:.3f});')
        js.append(f'tl.to("#{oid}-c .timeline",{{opacity:0,duration:.4}},{out});')
    elif kind == "counter":
        body = (f'<div class="counter"><div class="ct-num"><span id="{oid}-v">0</span>'
                f'<span class="ct-suf">{esc(ov.get("suffix", ""))}</span></div>'
                f'<div class="ct-label">{esc(ov.get("label", ""))}</div></div>')
        js = [f'tl.fromTo("#{oid}-c .counter",{{opacity:0,scale:.8}},{{opacity:1,scale:1,duration:.5,ease:"back.out(1.4)"}},{t0});',
              f'countTo("#{oid}-v",{int(ov.get("value", 0))},{t0 + .2:.3f},1.6);',
              f'tl.to("#{oid}-c .counter",{{opacity:0,duration:.4}},{out});']
    elif kind == "lower":
        body = (f'<div class="lower"><div class="lw-bar"></div><div><div class="lw-title">{esc(ov["title"])}</div>'
                f'<div class="lw-sub">{esc(ov.get("sub", ""))}</div></div></div>')
        js = [f'tl.fromTo("#{oid}-c .lower",{{opacity:0,x:-60}},{{opacity:1,x:0,duration:.5,ease:"power3.out"}},{t0});',
              f'tl.to("#{oid}-c .lower",{{opacity:0,x:-30,duration:.4}},{out});']
    elif kind == "stat":
        body = (f'<div class="stat"><div class="st-big">{esc(ov["big"])}</div>'
                + (f'<div class="st-small">{esc(ov["small"])}</div>' if ov.get("small") else "") + '</div>')
        js = [f'tl.fromTo("#{oid}-c .st-big",{{opacity:0,scale:1.6,filter:"blur(12px)"}},{{opacity:1,scale:1,filter:"blur(0px)",duration:.45,ease:"power3.out"}},{t0});',
              f'tl.to("#{oid}-c .stat",{{opacity:0,duration:.4}},{out});']
        if ov.get("small"):
            js.insert(1, f'tl.fromTo("#{oid}-c .st-small",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.4}},{t0 + .35:.3f});')
    elif kind == "diagram":
        try:
            body, lines = diagrams.build(oid, ov, t0, dur, out, accent)
        except KeyError as exc:
            raise HyperFramesError(f"unknown diagram variant {ov.get('variant')!r}") from exc
        js = lines
    else:
        raise HyperFramesError(f"unknown overlay type {kind!r}")
    markup = (f'<div id="{oid}-c" class="clip ov" data-start="{t0}" data-duration="{dur}" '
              f'data-track-index="{6 + i % 3}">{body}</div>')
    return markup, JS_SEP.join(js)


def schedule_overlays(overlays: list[dict[str, Any]], scenes: dict[int, dict[str, Any]],
                      narration: dict[int, str]) -> list[dict[str, Any]]:
    """Absolute start/duration for every graphic; one data graphic on screen at a time (chapter cards live in their
    own zone), so scoreboards, stats and lower thirds never stack."""
    placed = []
    for ov in overlays:
        n = int(ov["scene"])
        if n not in scenes:
            continue
        t = scenes[n]
        if ov["type"] == "chapter":
            start = t["video_start"] + .2
        else:
            text = narration[n]
            pos = text.lower().find(str(ov.get("at_phrase", "")).lower())
            start = t["audio_start"] + time_at(text, max(pos, 0), t.get("char_starts"), t["audio_duration"])
        end_of_scene = t["video_start"] + t["duration"] - .3
        # a diagram keeps explaining while the next scene fades in; the other graphics stay inside their scene
        if ov["type"] == "diagram":
            end_of_scene += DIAGRAM_SPILL
        dur = min(float(ov.get("duration", 4.5)), max(1.2, end_of_scene - start))
        placed.append({**ov, "_start": round(start, 3), "_dur": round(dur, 3)})
    graphics = sorted((o for o in placed if o["type"] != "chapter"), key=lambda o: o["_start"])
    dropped: list[dict[str, Any]] = []
    for k, prev in enumerate(graphics):
        nxt = next((g for g in graphics[k + 1:] if g not in dropped), None)
        if nxt is None or prev in dropped or prev["_start"] + prev["_dur"] <= nxt["_start"] - .15:
            continue
        if prev["type"] == "diagram" and nxt["type"] != "diagram":
            dropped.append(nxt)  # a diagram is never cut short by a small graphic: the small one gives way
        elif prev["type"] == "diagram" and nxt["_start"] - .15 - prev["_start"] < 4.0:
            dropped.append(nxt)  # two diagrams too close: the second waits for a later phrase (or is dropped)
        else:
            prev["_dur"] = round(max(1.2, nxt["_start"] - .15 - prev["_start"]), 3)
    return [o for o in placed if o not in dropped]


# ----------------------------------------------------------------------------- composition

def build_composition(*, title: str, total: float, scenes: list[dict[str, Any]], narration: dict[int, str],
                      plan: MotionGraphicsInfo, style: Any, language: str, transition: float,
                      assets_prefix: str = "assets", width: int = 1920, height: int = 1080, fps: int = 30,
                      service_cta: str = "") -> str:
    """The whole index.html. `scenes` rows: scene_number, image (file name), video_start, duration, audio_start,
    audio_duration, motion, char_starts."""
    by_number = {s["scene_number"]: s for s in scenes}
    scene_html, js, captions = [], [], []
    for s in scenes:
        n, start, dur = s["scene_number"], round(s["video_start"], 3), round(s["duration"], 3)
        scene_html.append(
            f'<div id="s{n}" class="clip scene" style="z-index:{n}" data-start="{start}" data-duration="{dur}" '
            f'data-track-index="0"><div class="kb" id="kb{n}"><img src="{assets_prefix}/{s["image"]}" alt=""></div></div>')
        frm, to = MOTION.get((s.get("motion") or {}).get("type", ""), MOTION["slow_zoom_in"])
        js.append(f'tl.fromTo("#kb{n}",{frm},{{...{to},duration:{dur},ease:"none"}},{start});')
        if n != scenes[0]["scene_number"]:
            js.append(f'tl.fromTo("#kb{n}",{{opacity:0}},{{opacity:1,duration:{transition},ease:"none",immediateRender:false}},{start});')
        if style.captions:
            text = narration[n]
            phrases = split_phrases(text, style.caption_max_chars)
            offsets = phrase_offsets(text, phrases)
            times = [time_at(text, o, s.get("char_starts"), s["audio_duration"]) for o in offsets]
            for k, phrase in enumerate(phrases):
                cs = s["audio_start"] + times[k]
                ce = s["audio_start"] + (times[k + 1] if k + 1 < len(phrases) else s["audio_duration"] + .25)
                cid = f"c{n}_{k}"
                captions.append(
                    f'<div id="{cid}" class="clip cap" data-start="{cs:.3f}" data-duration="{max(.3, ce - cs):.3f}" '
                    f'data-track-index="5"><span class="cap-in" id="{cid}i">{highlight(phrase, plan.keywords)}</span></div>')
                js.append(f'tl.fromTo("#{cid}i",{{opacity:0,y:14,scale:.94}},{{opacity:1,y:0,scale:1,duration:.16,ease:"power2.out"}},{cs:.3f});')

    overlays_html = []
    if style.data_overlays:
        for i, ov in enumerate(schedule_overlays(plan.overlays, by_number, narration)):
            markup, code = overlay_markup(i, {**ov, "_lang": language}, style.accent_color)
            overlays_html.append(markup)
            js.append(code)

    extras = []
    if style.progress_bar:
        extras.append(f'<div id="progress-c" class="clip" data-start="0" data-duration="{total}" data-track-index="2"><div id="progress"></div></div>')
        js.append(f'tl.fromTo("#progress",{{scaleX:0}},{{scaleX:1,duration:{total},ease:"none"}},0);')
    if style.particles:
        extras.append(f'<div id="particles-c" class="clip" data-start="0" data-duration="{total}" data-track-index="3"><canvas id="particles" width="1920" height="1080"></canvas></div>')
        js.append(f'tl.to({{p:0}},{{p:1,duration:{total},ease:"none",onUpdate:()=>paintParticles(tl.time())}},0);')
    if style.title_card:
        extras.append(f'<div id="title-c" class="clip" data-start="0.4" data-duration="5.2" data-track-index="4">'
                      f'<div class="title-card" id="title-card"><div class="tc-rule"></div><div class="tc-text">{esc(title)}</div>'
                      f'<div class="tc-rule"></div></div></div>')
        js += ['tl.fromTo("#title-card",{opacity:0,scale:.94,filter:"blur(8px)"},{opacity:1,scale:1,filter:"blur(0px)",duration:1.4,ease:"power2.out"},0.4);',
               'tl.to("#title-card",{opacity:0,filter:"blur(6px)",duration:1.2,ease:"power1.in"},4.4);']
    js += _subscribe_cta(style, language, total, scenes, extras, service_cta)
    if style.end_card:
        words = GOOD_NIGHT.get(language.split("-")[0].lower(), GOOD_NIGHT["pt"])
        end_start = max(0.0, total - 5.5)
        extras.append(f'<div id="end-c" class="clip" data-start="{end_start:.3f}" data-duration="{total - end_start:.3f}" data-track-index="4">'
                      f'<div class="end-card" id="end-card"><div class="moon"></div><div class="ec-text">{esc(words)}</div></div></div>')
        js.append(f'tl.fromTo("#end-card",{{opacity:0,y:20}},{{opacity:1,y:0,duration:1.6,ease:"power2.out"}},{end_start + .3:.3f});')

    return TEMPLATE.format(
        title=esc(title), total=total, accent=style.accent_color,
        diagram_css=diagrams.DIAGRAM_CSS.replace("ACCENT", style.accent_color),
        width=width, height=height, fps=fps,
        scenes=JS_SEP.join(scene_html), extras=JS_SEP.join(extras), overlays=JS_SEP.join(overlays_html),
        captions=JS_SEP.join(captions), js=JS_SEP.join(js))


def _subscribe_cta(style: Any, language: str, total: float, scenes: list[dict[str, Any]], extras: list[str],
                   service_cta: str = "") -> list[str]:
    """The subscribe/like call to action — project default: every video invites at the START and at the END.
    viewer: an animated button right after the hook and a larger one over the last seconds; parents (made-for-kids):
    one calm line addressed to the parents early in the story and one under the good-night card — never narrated.
    service_cta (viewer only, never made-for-kids): one line above the closing buttons saying this kind of video
    is a service on offer."""
    mode = getattr(style, "subscribe_cta", "none")
    sub, like, parents, parents_start = CTA_TEXT.get(language.split("-")[0].lower(), CTA_TEXT["pt"])
    js: list[str] = []
    if mode == "parents":
        early = scenes[1]["audio_start"] + 1.5 if len(scenes) > 1 else 2.0
        start = max(0.0, total - 4.8)
        windows = [("s", early, min(5.5, max(0.0, start - early - 0.5)), parents_start), ("p", start, total - start, parents)]
        for key, t0, dur, text in windows:
            if dur <= 1.0:
                continue
            extras.append(f'<div id="cta-{key}-c" class="clip" data-start="{t0:.3f}" data-duration="{dur:.3f}" '
                          f'data-track-index="4"><div class="cta-parents" id="cta-{key}">{esc(text)}</div></div>')
            js.append(f'tl.fromTo("#cta-{key}",{{opacity:0,y:14}},{{opacity:.92,y:0,duration:1.2,ease:"power2.out"}},{t0 + .4:.3f});')
            if key == "s":
                js.append(f'tl.to("#cta-{key}",{{opacity:0,duration:.6}},{t0 + dur - .7:.3f});')
        return js
    if mode != "viewer":
        return js
    windows = []
    if len(scenes) > 1:  # right after the hook, while the big question is being set up
        early = scenes[1]["audio_start"] + 2.0
        windows.append(("e", early, 5.5, "cta-small"))
    windows.append(("f", max(0.0, total - 9.0), min(9.0, total), "cta-big"))
    for key, start, dur, size in windows:
        cid = f"cta-{key}"
        extras.append(
            f'<div id="{cid}-c" class="clip" data-start="{start:.3f}" data-duration="{dur:.3f}" data-track-index="4">'
            f'<div class="cta {size}" id="{cid}"><div class="cta-sub" id="{cid}-s">{BELL}<span>{esc(sub)}</span></div>'
            f'<div class="cta-like" id="{cid}-l">{THUMB}<span>{esc(like)}</span></div></div></div>')
        js += [f'tl.fromTo("#{cid}",{{opacity:0,y:30,scale:.85}},{{opacity:1,y:0,scale:1,duration:.5,ease:"back.out(1.7)"}},{start + .1:.3f});',
               f'tl.fromTo("#{cid}-s svg",{{rotation:0}},{{rotation:18,duration:.12,yoyo:true,repeat:5,ease:"sine.inOut",transformOrigin:"50% 10%",immediateRender:false}},{start + .8:.3f});',
               f'tl.fromTo("#{cid}-s",{{scale:1}},{{scale:1.08,duration:.18,yoyo:true,repeat:1,ease:"power2.out",immediateRender:false}},{start + 1.6:.3f});',
               f'tl.fromTo("#{cid}-l",{{scale:1}},{{scale:1.12,duration:.18,yoyo:true,repeat:1,ease:"power2.out",immediateRender:false}},{start + 2.2:.3f});',
               f'tl.to("#{cid}",{{opacity:0,y:20,duration:.4}},{start + dur - .5:.3f});']
    if service_cta.strip():
        _, start, dur, _ = windows[-1]
        extras.append(f'<div id="cta-v-c" class="clip" data-start="{start:.3f}" data-duration="{dur:.3f}" '
                      f'data-track-index="9"><div class="cta-service" id="cta-v">{esc(service_cta.strip())}</div></div>')
        js += [f'tl.fromTo("#cta-v",{{opacity:0,y:16}},{{opacity:1,y:0,duration:.6,ease:"power2.out"}},{start + 2.8:.3f});',
               f'tl.to("#cta-v",{{opacity:0,duration:.4}},{start + dur - .5:.3f});']
    return js


class HyperFramesRenderer:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def _style(self, story: StoryInput) -> Any:
        profile = profile_for(self.ctx.settings, story.content_type)
        return self.ctx.settings.hyperframes.kids if profile.is_kids else self.ctx.settings.hyperframes.documentary

    def _service_cta(self, story: StoryInput) -> str:
        """Line offering this kind of video as a service: never on made-for-kids videos. Kids' render hashes do not
        include it, so adding or changing the text never re-renders a kids story."""
        if profile_for(self.ctx.settings, story.content_type).is_kids:
            return ""
        return self.ctx.settings.app.service_cta_screen.strip()

    def _rows(self, manifest: Manifest, timeline: Timeline) -> list[dict[str, Any]]:
        rows = []
        for t in timeline.scenes:
            audio = manifest.scene(t.scene_number).audio
            rows.append({"scene_number": t.scene_number, "image": f"scene_{t.scene_number:03d}.jpg",
                         "video_start": t.video_start, "duration": t.duration, "audio_start": t.audio_start,
                         "audio_duration": t.audio_duration, "motion": t.motion,
                         "char_starts": audio.char_starts if audio else None, "source": t.image})
        return rows

    def package_for(self, manifest: Manifest) -> str:
        """HyperFrames version for this story: the one it was already rendered with (old videos never change when
        the pinned version is bumped), or the current pinned version for a story that has no HyperFrames render yet."""
        cfg, current = self.ctx.settings.hyperframes, manifest.video
        if current.engine == "hyperframes" and current.render_hash:
            return current.package or cfg.legacy_package
        return cfg.package

    def render_hash(self, manifest: Manifest, timeline: Timeline, plan: MotionGraphicsInfo, story: StoryInput,
                    package: str | None = None) -> str:
        images = [manifest.scene(s.scene_number).image.file_hash for s in timeline.scenes]  # type: ignore[union-attr]
        mix_hash = sha256_file(Path(manifest.audio.mix_path)) if manifest.audio.mix_path else ""
        timings = [bool(manifest.scene(s.scene_number).audio and manifest.scene(s.scene_number).audio.char_starts)
                   for s in timeline.scenes]
        return sha256_parts(BUILDER_VERSION, timeline.as_dict(), images, mix_hash, plan.overlays, plan.keywords,
                            timings, self._style(story).model_dump(), package or self.package_for(manifest),
                            self.ctx.settings.hyperframes.quality, manifest.story_script.title,
                            *([service] if (service := self._service_cta(story)) else []))

    def build_project(self, manifest: Manifest, story: StoryInput, timeline: Timeline, plan: MotionGraphicsInfo,
                      project: Path) -> Path:
        settings = self.ctx.settings
        assets = project / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        gsap = (settings.path(settings.hyperframes.gsap_file) if settings.hyperframes.gsap_file
                else Path(__file__).with_name("vendor") / "gsap.min.js")
        if not gsap.exists():
            raise HyperFramesError(f"GSAP runtime not found at {gsap}")
        shutil.copyfile(gsap, assets / "gsap.min.js")
        shutil.copyfile(manifest.audio.mix_path, assets / "mix.m4a")  # type: ignore[arg-type]
        rows = self._rows(manifest, timeline)
        for row in rows:
            Image.open(row["source"]).convert("RGB").save(assets / row["image"], "JPEG", quality=92)
        narration = {s.scene_number: s.narration for s in manifest.story_script.scenes}
        page = build_composition(title=manifest.story_script.title, total=round(timeline.total_duration, 3),
                                 scenes=rows, narration=narration, plan=plan, style=self._style(story),
                                 language=story.language, transition=settings.video.transition_seconds,
                                 width=settings.video.width, height=settings.video.height, fps=settings.video.fps,
                                 service_cta=self._service_cta(story))
        (project / "index.html").write_text(page, encoding="utf-8")
        (project / "motion_graphics.json").write_text(json.dumps(
            {"keywords": plan.keywords, "overlays": plan.overlays, "dropped": plan.dropped}, ensure_ascii=False,
            indent=1), encoding="utf-8")
        return project / "index.html"

    def encode_like_pipeline(self, source: Path, output: Path) -> None:
        """Re-encode the HyperFrames MP4 with the pipeline's encoder settings (the ffmpeg engine's). The raw
        HyperFrames output runs ~12 Mbps (a 7-minute video was 638 MB): too heavy for the app's video player and
        slow to upload; this keeps the same look at the size the channel already uses, with faststart."""
        from kids_story_factory.video.ffmpeg import run_ffmpeg

        v = self.ctx.settings.video
        output.unlink(missing_ok=True)
        run_ffmpeg([self.ctx.providers.ffmpeg.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
                    "-c:v", v.video_codec, "-preset", v.preset, "-crf", str(v.crf + 2), "-maxrate", v.max_bitrate,
                    "-bufsize", v.buffer_size, "-pix_fmt", "yuv420p", "-profile:v", "high", "-r", str(v.fps),
                    "-g", str(v.fps * 2), "-bf", "2", "-c:a", "aac", "-b:a", v.audio_bitrate,
                    "-ar", str(v.audio_sample_rate), "-movflags", "+faststart", str(output)],
                   timeout=v.ffmpeg_timeout_seconds, description="hyperframes re-encode")

    def _cli(self, project: Path, *args: str, timeout: float, package: str | None = None) -> subprocess.CompletedProcess[str]:
        cfg = self.ctx.settings.hyperframes
        npx = shutil.which(cfg.npx)
        if not npx:
            raise HyperFramesError(f"'{cfg.npx}' (Node.js) not found on PATH; install Node.js 22+")
        env = {**os.environ, "HYPERFRAMES_NO_TELEMETRY": "1", "NO_COLOR": "1"}
        try:
            return subprocess.run([npx, "--yes", package or cfg.package, *args], cwd=project, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout, env=env, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HyperFramesError(f"hyperframes {args[0]} timed out after {timeout:.0f}s") from exc

    def render(self, manifest: Manifest, story: StoryInput, timeline: Timeline, plan: MotionGraphicsInfo,
               paths: StoryPaths, stage: str = "render_video") -> VideoInfo:
        settings, v = self.ctx.settings, self.ctx.settings.video
        package = self.package_for(manifest)
        render_hash = self.render_hash(manifest, timeline, plan, story, package)
        current = manifest.video
        if (current.engine == "hyperframes" and current.validated and current.render_hash == render_hash
                and file_is_valid(current.path, current.file_hash)):
            log_event(logger, "video already rendered and valid; reusing", story_id=manifest.story_id, stage=stage)
            return current
        project = paths.video_dir / "hyperframes"
        self.build_project(manifest, story, timeline, plan, project)
        log_event(logger, f"HyperFrames project built ({len(plan.overlays)} graphics)", story_id=manifest.story_id,
                  stage=stage)
        if settings.hyperframes.check_before_render:
            check = self._cli(project, "check", timeout=900, package=package)
            if check.returncode != 0:
                tail = "\n".join((check.stdout + check.stderr).strip().splitlines()[-12:])
                raise HyperFramesError(f"hyperframes check failed:\n{tail}")
        tmp_output = paths.video_dir / "final_video.hf.tmp.mp4"
        tmp_output.unlink(missing_ok=True)
        result = self._cli(project, "render", "--output", str(tmp_output), "--fps", str(v.fps),
                           "--quality", settings.hyperframes.quality, timeout=settings.hyperframes.render_timeout_seconds,
                           package=package)
        if result.returncode != 0 or not tmp_output.exists():
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-12:])
            raise HyperFramesError(f"hyperframes render failed:\n{tail}")
        encoded = paths.video_dir / "final_video.hf.enc.tmp.mp4"
        self.encode_like_pipeline(tmp_output, encoded)
        os.replace(encoded, tmp_output)
        check = validate_video(self.ctx.providers.ffmpeg, tmp_output, width=v.width, height=v.height, fps=v.fps,
                               expected_duration=timeline.total_duration, duration_tolerance=max(0.5, v.duration_tolerance_seconds),
                               video_codec="h264", audio_codec="aac", timeout=v.ffmpeg_timeout_seconds)
        if not check.ok:
            raise HyperFramesError(f"HyperFrames video failed validation: {check.errors}")
        os.replace(tmp_output, paths.final_video)
        file_hash = sha256_file(paths.final_video)
        info = VideoInfo(path=str(paths.final_video), render_hash=render_hash, file_hash=file_hash,
                         duration_seconds=round(check.duration, 3), width=check.width, height=check.height,
                         fps=check.fps, video_codec=check.video_codec, audio_codec=check.audio_codec,
                         size_bytes=check.size_bytes, rendered_at=utc_now_iso(), validated=True,
                         validation=check.as_dict(), engine="hyperframes", package=package)
        asset = Asset(type="final_video", path=info.path, hash=file_hash, provider="hyperframes",
                      model=package, pipeline_version=settings.pipeline_version,
                      input_hash=render_hash, size_bytes=check.size_bytes,
                      metadata={"duration": info.duration_seconds, "graphics": len(plan.overlays)})
        self.ctx.db.add_asset(manifest.story_id, asset.model_dump(mode="json"))
        copy_if_different(paths.final_video, settings.path(settings.paths.output) / "videos" / f"{manifest.story_id}.mp4")
        return info


TEMPLATE = """<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <script src="./assets/gsap.min.js"></script>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: #000; font-family: Arial, sans-serif; color: #fff; }}
    #main {{ position: relative; width: 100%; height: 100%; overflow: hidden; background: #000; }}
    .scene {{ position: absolute; inset: 0; overflow: hidden; }}
    .kb {{ position: absolute; inset: 0; will-change: transform, opacity; }}
    .kb img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    #vignette {{ position: absolute; inset: 0; z-index: 100; pointer-events: none;
      background: radial-gradient(ellipse at 50% 45%, transparent 55%, rgba(0,0,0,.5) 100%),
                  linear-gradient(to top, rgba(0,0,0,.45) 0%, transparent 26%); }}
    #progress {{ position: absolute; left: 0; top: 0; width: 100%; height: 6px; background: {accent};
      transform-origin: left center; box-shadow: 0 0 12px rgba(255,212,0,.6); }}
    #progress-c {{ z-index: 400; }}
    #particles-c {{ z-index: 150; pointer-events: none; }}
    #particles {{ position: absolute; inset: 0; width: 1920px; height: 1080px; }}
    .cap {{ position: absolute; inset: 0; z-index: 300; display: flex; align-items: flex-end; justify-content: center;
      padding: 0 160px 92px; pointer-events: none; }}
    .cap-in {{ display: inline-block; max-width: 1500px; text-align: center; font-size: 56px; line-height: 1.2;
      font-weight: 800; letter-spacing: -.01em; padding: 12px 28px; border-radius: 16px;
      background: rgba(0,0,0,.52); text-shadow: 0 3px 10px rgba(0,0,0,.8); }}
    .cap-in b {{ color: {accent}; }}
    .ov {{ position: absolute; inset: 0; z-index: 200; pointer-events: none; }}
    .chapter {{ position: absolute; left: 140px; top: 330px; }}
    .ch-num {{ font-size: 150px; font-weight: 900; color: {accent}; line-height: 1; text-shadow: 0 6px 30px rgba(0,0,0,.7); }}
    .ch-bar {{ width: 520px; height: 8px; background: #fff; margin: 18px 0; transform-origin: left center; }}
    .ch-title {{ font-size: 76px; font-weight: 900; letter-spacing: .02em; text-transform: uppercase; text-shadow: 0 6px 30px rgba(0,0,0,.8); }}
    .score {{ position: absolute; left: 0; right: 0; top: 90px; display: flex; flex-direction: column; align-items: center; }}
    .sc-row {{ display: flex; align-items: center; gap: 34px; background: rgba(6,12,24,.86); border: 2px solid {accent};
      border-radius: 20px; padding: 22px 46px; box-shadow: 0 20px 60px rgba(0,0,0,.6); }}
    .sc-team {{ font-size: 50px; font-weight: 800; letter-spacing: .04em; }}
    .sc-num {{ font-size: 110px; font-weight: 900; color: {accent}; min-width: 90px; text-align: center; line-height: 1; }}
    .sc-x {{ font-size: 60px; color: #9fb0c8; }}
    .sc-meta {{ margin-top: 16px; font-size: 32px; color: #e6edf7; background: rgba(0,0,0,.55); padding: 8px 22px; border-radius: 10px; }}
    .timeline {{ position: absolute; left: 110px; right: 110px; top: 150px; display: flex; justify-content: space-between;
      background: rgba(6,12,24,.78); border-radius: 24px; padding: 40px 50px 34px; }}
    .tl-line {{ position: absolute; left: 80px; right: 80px; top: 64px; height: 4px; background: rgba(255,255,255,.35); transform-origin: left center; }}
    .tl-item {{ position: relative; display: flex; flex-direction: column; align-items: center; width: 170px; }}
    .tl-dot {{ width: 30px; height: 30px; border-radius: 50%; background: #56657c; border: 4px solid #0b1424; }}
    .tl-item.star .tl-dot {{ background: {accent}; box-shadow: 0 0 22px {accent}; }}
    .tl-item.hi .tl-dot {{ background: #ff4d4d; box-shadow: 0 0 22px rgba(255,77,77,.8); }}
    .tl-year {{ margin-top: 16px; font-size: 40px; font-weight: 900; }}
    .tl-item.star .tl-year {{ color: {accent}; }}
    .tl-sub {{ margin-top: 6px; font-size: 24px; color: #c9d4e3; text-align: center; }}
    .counter {{ position: absolute; left: 0; right: 0; top: 250px; display: flex; flex-direction: column; align-items: center; }}
    .ct-num {{ font-size: 260px; font-weight: 900; color: {accent}; line-height: .9; text-shadow: 0 10px 50px rgba(0,0,0,.8); }}
    .ct-suf {{ font-size: 110px; margin-left: 24px; color: #fff; }}
    .ct-label {{ font-size: 50px; font-weight: 800; text-transform: uppercase; letter-spacing: .05em; background: rgba(0,0,0,.55); padding: 10px 30px; border-radius: 12px; }}
    .lower {{ position: absolute; left: 110px; top: 110px; display: flex; gap: 22px; align-items: stretch;
      background: rgba(6,12,24,.82); padding: 20px 34px 22px 22px; border-radius: 14px; }}
    .lw-bar {{ width: 8px; border-radius: 4px; background: {accent}; }}
    .lw-title {{ font-size: 44px; font-weight: 800; }}
    .lw-sub {{ font-size: 30px; color: #c9d4e3; margin-top: 4px; }}
    .stat {{ position: absolute; left: 0; right: 0; top: 280px; display: flex; flex-direction: column; align-items: center; }}
    .st-big {{ font-size: 170px; font-weight: 900; color: {accent}; text-shadow: 0 10px 50px rgba(0,0,0,.85); line-height: 1; }}
    .st-small {{ margin-top: 18px; font-size: 54px; font-weight: 800; background: rgba(0,0,0,.6); padding: 8px 28px; border-radius: 12px; }}
    {diagram_css}
    .title-card {{ position: absolute; left: 0; right: 0; top: 380px; display: flex; flex-direction: column; align-items: center; gap: 26px; z-index: 250; }}
    .tc-text {{ max-width: 1500px; text-align: center; font-family: Georgia, serif; font-size: 92px; font-weight: 700; line-height: 1.12;
      color: #fffaf0; text-shadow: 0 0 30px rgba(255,233,168,.75), 0 6px 26px rgba(0,0,0,.6); }}
    .tc-rule {{ width: 280px; height: 2px; background: linear-gradient(90deg, transparent, {accent}, transparent); }}
    .end-card {{ position: absolute; left: 0; right: 0; top: 330px; display: flex; flex-direction: column; align-items: center; gap: 30px; z-index: 250; }}
    .moon {{ width: 110px; height: 110px; border-radius: 50%; background: radial-gradient(circle at 38% 38%, #fffbe8, #ffe9a8 60%, #e9c46a);
      box-shadow: 0 0 60px rgba(255,233,168,.8), 0 0 140px rgba(255,233,168,.4); }}
    .cta {{ position: absolute; display: flex; gap: 22px; align-items: center; z-index: 350; }}
    /* above the caption band: a 2-line caption reaches ~250px from the bottom (hyperframes check: content_overlap) */
    .cta-small {{ right: 70px; bottom: 300px; transform-origin: right center; }}
    .cta-big {{ left: 0; right: 0; bottom: 300px; justify-content: center; }}
    .cta-sub, .cta-like {{ display: flex; align-items: center; gap: 14px; font-weight: 900; letter-spacing: .04em;
      border-radius: 999px; box-shadow: 0 14px 40px rgba(0,0,0,.55); }}
    .cta-sub {{ background: #e62117; color: #fff; }}
    .cta-like {{ background: rgba(255,255,255,.95); color: #111; }}
    .cta svg {{ fill: currentColor; }}
    .cta-small .cta-sub, .cta-small .cta-like {{ font-size: 30px; padding: 14px 26px; }}
    .cta-small svg {{ width: 34px; height: 34px; }}
    .cta-big .cta-sub, .cta-big .cta-like {{ font-size: 46px; padding: 20px 40px; }}
    .cta-big svg {{ width: 50px; height: 50px; }}
    /* both parents' lines (start and end) must sit above the scene images (z-index 1..N): without this the
       opening line was scheduled but painted behind the pictures and never showed (a real case) */
    #cta-s-c, #cta-p-c {{ z-index: 260; }}
    /* the service line sits above the closing buttons (they end ~410px from the bottom) */
    .cta-service {{ position: absolute; left: 0; right: 0; bottom: 440px; text-align: center; z-index: 350; opacity: 0;
      font-size: 38px; font-weight: 700; color: #fff; text-shadow: 0 3px 18px rgba(0,0,0,.85), 0 0 4px rgba(0,0,0,.9); }}
    .cta-parents {{ position: absolute; left: 0; right: 0; top: 640px; text-align: center; font-family: Georgia, serif;
      font-size: 40px; color: #fff5dc; text-shadow: 0 3px 16px rgba(0,0,0,.7); opacity: 0; }}
    .ec-text {{ font-family: Georgia, serif; font-size: 96px; color: #fffaf0; text-shadow: 0 0 30px rgba(255,233,168,.7), 0 6px 26px rgba(0,0,0,.6); }}
  </style>
</head>
<body>
  <div id="main" data-composition-id="main" data-start="0" data-duration="{total}" data-width="{width}" data-height="{height}" data-fps="{fps}">
    {scenes}
    <div id="vignette" class="clip" data-start="0" data-duration="{total}" data-track-index="1"></div>
    {extras}
    {overlays}
    {captions}
    <audio id="mix" src="./assets/mix.m4a" data-start="0" data-duration="{total}" data-track-index="3" data-volume="1"></audio>
  </div>
  <script>
    const tl = gsap.timeline({{ paused: true }});
    // Numbers that count up: a pure function of tween progress, so any seek lands the same frame.
    function countTo(sel, value, at, dur) {{
      const el = document.querySelector(sel); const o = {{ v: 0 }};
      tl.fromTo(o, {{ v: 0 }}, {{ v: value, duration: dur, ease: "power1.out", immediateRender: false,
        onUpdate: () => {{ el.textContent = String(Math.round(o.v)); }} }}, at);
    }}
    // Drifting light motes (kids): seeded table, every frame a pure function of the timeline time.
    const motes = (() => {{ let s = 0x51a7e11; const r = () => ((s = (Math.imul(1664525, s) + 1013904223) >>> 0) / 4294967296);
      return Array.from({{ length: 70 }}, () => ({{ x: r() * 1920, y: r() * 1080, vy: 8 + r() * 18, ax: 10 + r() * 30,
        w: .2 + r() * .5, ph: r() * 6.283, r: 1.2 + r() * 2.8, tw: .6 + r() * 1.4 }})); }})();
    function paintParticles(t) {{
      const c = document.getElementById("particles"); if (!c) return; const g = c.getContext("2d");
      g.clearRect(0, 0, 1920, 1080);
      for (const m of motes) {{
        const y = ((m.y - m.vy * t) % 1180 + 1180) % 1180 - 50, x = m.x + Math.sin(t * m.w + m.ph) * m.ax;
        const a = .25 + .45 * (0.5 + 0.5 * Math.sin(t * m.tw + m.ph));
        const grd = g.createRadialGradient(x, y, 0, x, y, m.r * 5);
        grd.addColorStop(0, `rgba(255,244,200,${{a.toFixed(3)}})`); grd.addColorStop(1, "rgba(255,244,200,0)");
        g.fillStyle = grd; g.beginPath(); g.arc(x, y, m.r * 5, 0, 6.283); g.fill();
      }}
    }}
    {js}
    window.__timelines["main"] = tl;
  </script>
</body>
</html>
"""
