"""Cut list from the word-level Scribe transcript.

Speech is kept at 1x with padded edges on word boundaries; silences are removed; long silent screen actions
(queries running, embeddings being generated, scrolling) become timelapses so the viewer still sees the result
appear; retakes, false starts, coughs and filler-only phrases are dropped.
"""
from __future__ import annotations

import json
import re

from aula_video.config import Lesson


def layout_at(lesson: Lesson, t: float) -> str:
    for a, b, layout in lesson.sections:
        if a <= t < b:
            return layout
    return lesson.sections[-1][2]


def slide_at(lesson: Lesson, t: float) -> int | None:
    layout = layout_at(lesson, t)
    if not lesson.layouts[layout].get("slides"):
        return None
    for a, b, s in lesson.get("broll", []):
        if a <= t < b:
            return int(s)
    shown = [int(s) for a, s in lesson.get("slides", []) if a <= t + 0.25]
    return shown[-1] if shown else 1


def dropped(lesson: Lesson, a: float, b: float) -> bool:
    return any(a >= x and b <= y for x, y in lesson.drops)


def words(lesson: Lesson) -> list[dict]:
    data = json.loads(lesson.transcript.read_text(encoding="utf-8"))
    events = set(lesson.tuning["drop_events"])
    return [w for w in data["words"]
            if w["type"] != "spacing" and w["text"].strip() not in events and not dropped(lesson, w["start"], w["end"])]


def runs(lesson: Lesson, ws: list[dict]) -> list[dict]:
    filler = re.compile(lesson.tuning["filler_regex"])
    groups, cur = [], [ws[0]]
    for w in ws[1:]:
        prev = cur[-1]
        cut_between = any(prev["end"] <= x + 0.05 and w["start"] >= y - 0.05 for x, y in lesson.drops)
        same_layout = layout_at(lesson, w["start"]) == layout_at(lesson, prev["start"])
        if w["start"] - prev["end"] <= lesson.tuning["join_gap"] and not cut_between and same_layout:
            cur.append(w)
        else:
            groups.append(cur)
            cur = [w]
    groups.append(cur)
    result = []
    for g in groups:
        text = " ".join(x["text"] for x in g).strip()
        norm = re.sub(r"[^\wà-ú ]", "", text.lower()).strip()
        if all(filler.match(t) for t in norm.split()) and len(norm.split()) <= 2:
            continue  # "Ééé,", "Hum,", "Ó." alone
        result.append({"start": g[0]["start"], "end": g[-1]["end"], "text": text, "words": g})
    return result


def build(lesson: Lesson) -> dict:
    tu = lesson.tuning
    rs = runs(lesson, words(lesson))
    segs: list[dict] = []
    for i, r in enumerate(rs):
        a = max(0.0, r["start"] - tu["pad_in"])
        b = r["end"] + tu["pad_out"]
        if segs and a < segs[-1]["src_end"]:
            a = segs[-1]["src_end"]
        segs.append({"kind": "speech", "src_start": round(a, 3), "src_end": round(b, 3), "speed": 1.0,
                     "layout": layout_at(lesson, r["start"]), "text": r["text"]})
        if i + 1 < len(rs):
            gap_a, gap_b = b, rs[i + 1]["start"] - tu["pad_in"]
            gap = gap_b - gap_a
            both_screen = (layout_at(lesson, gap_a) in lesson.screen_layouts
                           and layout_at(lesson, gap_b) in lesson.screen_layouts)
            if gap >= tu["timelapse_min_gap"] and both_screen and not any(gap_a < y and gap_b > x for x, y in lesson.drops):
                out_len = min(tu["timelapse_max"], max(tu["timelapse_min"], gap / tu["timelapse_ratio"]))
                speed = round(gap / out_len, 2)
                cuts = [gap_a] + [a for a, _, _ in lesson.sections if gap_a < a < gap_b] + [gap_b]
                for x, y in zip(cuts, cuts[1:]):  # one piece per layout so each gets its own reframe
                    if y - x > 0.2:
                        segs.append({"kind": "timelapse", "src_start": round(x, 3), "src_end": round(y, 3),
                                     "speed": speed, "layout": layout_at(lesson, (x + y) / 2), "text": ""})
    t = 0.0
    for s in segs:
        s["out_start"] = round(t, 3)
        t += (s["src_end"] - s["src_start"]) / s["speed"]
        s["out_end"] = round(t, 3)
        s["slide"] = slide_at(lesson, s["src_start"])
    return {"source": str(lesson.source), "segments": segs, "total": round(t, 2)}


def summary(lesson: Lesson, edl: dict) -> str:
    segs = edl["segments"]
    tl = [s for s in segs if s["kind"] == "timelapse"]
    src_min = json.loads(lesson.transcript.read_text(encoding="utf-8"))["words"][-1]["end"] / 60
    lines = [f"segments: {len(segs)} ({len(segs) - len(tl)} speech, {len(tl)} timelapse)",
             f"lesson body: {edl['total'] / 60:.1f} min (recording ~{src_min:.1f} min)",
             f"timelapses: {sum(s['src_end'] - s['src_start'] for s in tl):.0f}s of source -> "
             f"{sum(s['out_end'] - s['out_start'] for s in tl):.0f}s"]
    lines += [f"  TL {s['src_start']:7.1f}-{s['src_end']:7.1f} x{s['speed']:<5} {s['layout']}" for s in tl]
    return "\n".join(lines)
