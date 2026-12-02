"""First look at a new lesson: deck images, Scribe transcript, contact sheets and screen-layout detection.

Nothing here decides the edit: it produces the evidence (edit/analysis.json, edit/takes_packed.md,
edit/verify/sheets/*.jpg) from which the lesson.json sections, drops, slides and chapters are written.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import numpy as np

from aula_video.config import Lesson



def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                         capture_output=True, text=True, encoding="utf-8").stdout
    return json.loads(out or "{}")


# ------------------------------------------------------------------------------------------------ deck
def extract_deck(lesson: Lesson) -> int:
    """Slides as images (edit/deck/slide_NN.png). Works for decks whose slides are single pictures (Gemini/NotebookLM
    exports); for text decks export the slides as PNG from PowerPoint into edit/deck/ with the same names."""
    from PIL import Image

    decks = sorted(lesson.folder.glob("*.pptx"))
    if not decks:
        print("  no .pptx next to the recording (a PDF deck must be exported to PNG: edit/deck/slide_NN.png)")
        return 0
    lesson.deck_dir.mkdir(parents=True, exist_ok=True)
    z = zipfile.ZipFile(decks[0])
    pres = z.read("ppt/presentation.xml").decode("utf8")
    rels = z.read("ppt/_rels/presentation.xml.rels").decode("utf8")
    rel = {m.group(1): m.group(2) for m in re.finditer(r'<Relationship [^>]*?Id="(rId\d+)"[^>]*?Target="([^"]+)"', rels)}
    rel.update({m.group(2): m.group(1) for m in re.finditer(r'<Relationship [^>]*?Target="([^"]+)"[^>]*?Id="(rId\d+)"', rels)})
    count = 0
    for i, rid in enumerate(re.findall(r'<p:sldId [^>]*r:id="(rId\d+)"', pres), 1):
        path = "ppt/" + rel[rid]
        xml = z.read(path).decode("utf8")
        embeds = re.findall(r'r:embed="(rId\d+)"', xml)
        texts = [t for t in re.findall(r"<a:t>([^<]*)</a:t>", xml) if t.strip()]
        if len(embeds) != 1 or texts:
            print(f"  slide {i}: {len(embeds)} images and {len(texts)} text runs — export it as PNG from PowerPoint")
            continue
        srels = z.read(path.replace("slides/", "slides/_rels/") + ".rels").decode("utf8")
        m = (re.search(r'Id="%s"[^>]*Target="([^"]+)"' % embeds[0], srels)
             or re.search(r'Target="([^"]+)"[^>]*Id="%s"' % embeds[0], srels))
        Image.open(io.BytesIO(z.read("ppt/" + m.group(1).replace("../", "")))).convert("RGB").save(
            lesson.deck_dir / f"slide_{i:02d}.png")
        count += 1
    print(f"  {count} slides -> {lesson.deck_dir}")
    return count


# ------------------------------------------------------------------------------------------------ transcript
def _key() -> str:
    from aula_video.marca import api_key

    return api_key()


def transcribe(lesson: Lesson, language: str = "por") -> Path:
    """Word-level Scribe v2 transcript (cached: never re-transcribe an unchanged recording)."""
    import requests

    out = lesson.transcript
    if out.exists():
        print(f"  cached {out.name}")
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    wav = lesson.edit_dir / "audio" / "voice_16k.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(lesson.source), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(wav)], check=True)
    with wav.open("rb") as f:
        r = requests.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": _key()},
                          files={"file": ("aula.wav", f, "audio/wav")}, timeout=1800,
                          data={"model_id": "scribe_v2", "diarize": "true", "tag_audio_events": "true",
                                "timestamps_granularity": "word", "language_code": language})
    if r.status_code != 200:
        raise SystemExit(f"Scribe {r.status_code}: {r.text[:300]}")
    out.write_text(json.dumps(r.json(), ensure_ascii=False), encoding="utf-8")
    print(f"  {len(r.json().get('words', []))} words -> {out}")
    return out


def pack(lesson: Lesson, gap: float = 0.5) -> Path:
    """Phrase-level reading view: one line per phrase with its [start-end] source range."""
    words = [w for w in json.loads(lesson.transcript.read_text(encoding="utf-8"))["words"] if w["type"] != "spacing"]
    lines, cur = [], []
    for w in words:
        if cur and w["start"] - cur[-1]["end"] >= gap:
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    body = "\n".join(f"  [{g[0]['start']:07.2f}-{g[-1]['end']:07.2f}] " + " ".join(w["text"] for w in g) for g in lines)
    out = lesson.edit_dir / "takes_packed.md"
    out.write_text(f"# {lesson.source.name} ({len(lines)} phrases)\n\n{body}\n", encoding="utf-8")
    print(f"  {len(lines)} phrases -> {out}")
    return out


# ------------------------------------------------------------------------------------------------ screen analysis
def _gray(lesson: Lesson, crop: str, fps: float, size: int = 32, ss: float = 0, dur: float | None = None) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-ss", str(ss), *(["-t", str(dur)] if dur else []), "-i", str(lesson.source),
           "-vf", f"fps={fps},crop={crop},scale={size}:{size},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, size, size).astype(np.float32)


def _runs(values: list, t0: float = 0.0, step: float = 1.0) -> list[list]:
    out: list[list] = []
    for i, v in enumerate(values):
        t = t0 + i * step
        if out and out[-1][2] == v:
            out[-1][1] = t + step
        else:
            out.append([t, t + step, v])
    return [r for r in out if r[1] - r[0] >= 2 * step or r is out[0] or r is out[-1]]


def scan(lesson: Lesson) -> dict:
    info = probe(lesson.source)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    w, h = int(video["width"]), int(video["height"])
    size = int(lesson.get("face", {}).get("size", 258))
    corners = {"BR": (w - size - 14, h - size - 60), "TR": (w - size - 14, 12), "BL": (14, h - size - 60), "TL": (14, 12)}
    # webcam circle: the corner with the most texture (a face) at each second
    act = {k: _gray(lesson, f"{size}:{size}:{x}:{y}", 1).std(axis=(1, 2)) for k, (x, y) in corners.items()}
    n = min(len(v) for v in act.values())
    face = [max(act, key=lambda k: act[k][i]) for i in range(n)]
    # dark (IDE/terminal) vs light (browser/app) screen
    lum = _gray(lesson, f"{w // 2}:{h // 2}:{w // 4}:{h // 4}", 1, 16).mean(axis=(1, 2))
    theme = ["dark" if v < 100 else "light" for v in lum[:n]]
    # slide / scene changes: big jumps of the centre area between consecutive half-seconds
    centre = _gray(lesson, f"{w * 6 // 10}:{h * 6 // 10}:{w * 2 // 10}:{h * 2 // 10}", 2, 48)
    diff = np.abs(np.diff(centre, axis=0)).mean(axis=(1, 2))
    changes = [round((i + 1) / 2, 1) for i in range(len(diff)) if diff[i] > 6]
    merged: list[float] = []
    for c in changes:
        if not merged or c - merged[-1] > 1.5:
            merged.append(c)
    report = {"resolution": [w, h], "duration": float(info["format"]["duration"]),
              "face_corner_runs": _runs(face), "screen_theme_runs": _runs(theme), "scene_changes": merged,
              "face_corner_boxes": {k: [x, y, size] for k, (x, y) in corners.items()}}
    (lesson.edit_dir / "analysis.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"  face corner runs: {report['face_corner_runs'][:12]}")
    print(f"  screen theme runs: {report['screen_theme_runs'][:12]}")
    print(f"  {len(merged)} scene changes -> edit/analysis.json")
    return report


def sheets(lesson: Lesson, step: int = 15) -> None:
    """Contact sheets (one frame every `step` seconds, 48 per sheet) to look at the whole recording quickly."""
    out = lesson.edit_dir / "verify" / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    dur = float(probe(lesson.source)["format"]["duration"])
    from aula_video.marca import font as brand_font

    font = "fontfile='" + str(brand_font("texto_negrito")).replace("\\", "/").replace(":", "\\:") + "'"
    span = step * 48
    for i, ss in enumerate(range(0, int(dur) + 1, span)):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(ss), "-t", str(span), "-i", str(lesson.source), "-vf",
                        f"fps=1/{step},scale=384:-2,drawtext={font}:text='%{{pts\\:hms\\:{ss}}}':x=4:y=4:fontsize=18:"
                        f"fontcolor=yellow:box=1:boxcolor=black@0.7,tile=6x8:padding=2", "-frames:v", "1",
                        str(out / f"sheet_{i}.jpg")], check=True)
    print(f"  contact sheets -> {out}")
