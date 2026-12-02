"""Narrated lessons (STYLE.md §9): a lesson without a screen recording — an AI voice reads the script and the
picture is built from HyperFrames scenes (graphics/scene) plus the fixed brand pieces (intro, chapter cards, opening
invitation, end card).

lesson.json (mode "narrated"):
  voice      {"id", "model", "settings", "lead", "tail", "pronounce": {"Dockerfile": "Dóquerfaile"}}
  scenes     [{"id", "hook"|"chapter"(1-based)|"outro", "text": narration, "els": [...], "min_dur"}]
  chapters   [{"title", "subtitle", "youtube"}]      (same as recorded lessons)
Element times ("at", "out", ...) are seconds from the start of the NARRATION, or "~words said" = the moment the
narrator starts saying those words (optionally "~words+0.3" / "~words-0.2").

Stages: voices (ElevenLabs, cached) -> scenes (HyperFrames renders, cached) -> the usual build (segments/audio/
captions/final) with the program below.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aula_video import marca
from aula_video.config import FPS, HYPERFRAMES, TEMPLATES, Lesson

API = "https://api.elevenlabs.io"
TIME_KEYS = {"at", "out", "endAll", "noteOut"}
INTRO_SECONDS, CHAPTER_SECONDS, END_SECONDS = 6.4, 3.6, 14.0


# ------------------------------------------------------------------------------------------------ small helpers
def fr(t: float) -> int:
    return int(round(t * FPS))


def norm(w: str) -> str:
    w = unicodedata.normalize("NFKD", w.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in w if not unicodedata.combining(c)))


def api_key() -> str:
    return marca.api_key()


def voice_cfg(lesson: Lesson) -> dict:
    v = lesson.get("voice", {})
    voice_id = v.get("id") or marca.get("voz.id", "")
    if not voice_id:
        raise SystemExit("Escolha a voz da narração: \"voz\": {\"id\": ...} em brand/marca.json (vale para todas as aulas) "
                         "ou \"voice\": {\"id\": ...} no lesson.json. O ID está na Voice Library da ElevenLabs.")
    return {"id": voice_id, "model": v.get("model", marca.get("voz.modelo", "eleven_v3")),
            "settings": v.get("settings", {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0,
                                           "use_speaker_boost": True, "speed": 1.0}),
            "lead": float(v.get("lead", 0.5)), "tail": float(v.get("tail", 0.8)),
            "pronounce": v.get("pronounce", {})}


# Optional house rule: the closing narration can also say that this kind of video is a service you offer. The text
# comes from brand/marca.json "chamada_servico.narrada" (empty = off, the default); lesson.json "service_cta" overrides
# it for one lesson ("" turns it off). It is appended to the outro scene when the outro does not mention it yet.
SERVICE_MARKER = "na sua empresa"


def scenes_of(lesson: Lesson) -> list[dict]:
    scenes = lesson.get("scenes", [])
    service = str(lesson.get("service_cta", marca.get("chamada_servico.narrada", ""))).strip()
    for sc in scenes:
        text = sc.get("text", "").lower()
        if sc.get("outro") and service and SERVICE_MARKER not in text and service.lower() not in text:
            sc["text"] = f"{sc.get('text', '').rstrip()} {service}".strip()
    return scenes


def voice_dir(lesson: Lesson) -> Path:
    return lesson.edit_dir / "voice"


def spoken_tokens(text: str, pronounce: dict) -> tuple[list[str], list[int]]:
    """Script tokens with the pronunciation fixes applied. A fix may use several words ("3.11" -> "três ponto onze");
    `origin[i]` is the script token each spoken token belongs to, so captions keep the original words and timings."""
    out, origin = [], []
    for i, tok in enumerate(text.split()):
        m = re.match(r"^(\W*)(.*?)(\W*)$", tok, re.S)
        pre, core, post = m.groups()
        parts = (pre + pronounce.get(core, core) + post).split()
        out += parts
        origin += [i] * len(parts)
    return out, origin


# ------------------------------------------------------------------------------------------------ voices
def quota() -> tuple[int, int]:
    import requests

    r = requests.get(f"{API}/v1/user/subscription", headers={"xi-api-key": api_key()}, timeout=30)
    r.raise_for_status()
    j = r.json()
    return int(j["character_count"]), int(j["character_limit"])


def tts(text: str, cfg: dict) -> tuple[bytes, dict]:
    import requests

    body = {"text": text, "model_id": cfg["model"], "voice_settings": cfg["settings"], "language_code": "pt"}
    for attempt in range(4):
        r = requests.post(f"{API}/v1/text-to-speech/{cfg['id']}/with-timestamps?output_format=mp3_44100_128",
                          headers={"xi-api-key": api_key(), "Content-Type": "application/json"}, json=body, timeout=240)
        if r.status_code == 200:
            j = r.json()
            return base64.b64decode(j["audio_base64"]), j["alignment"]
        if r.status_code in (429, 500, 502, 503):
            time.sleep(4 * (attempt + 1))
            continue
        raise SystemExit(f"ElevenLabs {r.status_code}: {r.text[:300]}")
    raise SystemExit("ElevenLabs: too many retries")


def words_from_alignment(al: dict, tokens: list[str], origin: list[int], script: list[str]) -> list[dict]:
    chars, starts, ends = al["characters"], al["character_start_times_seconds"], al["character_end_times_seconds"]
    words, cur = [], None
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if cur:
                words.append(cur)
                cur = None
            continue
        if cur is None:
            cur = {"start": s, "end": e, "chars": ch}
        else:
            cur["end"], cur["chars"] = e, cur["chars"] + ch
    if cur:
        words.append(cur)
    if len(words) != len(tokens):
        raise SystemExit(f"alignment has {len(words)} words but the script has {len(tokens)}: {tokens[:6]}...")
    merged: dict[int, dict] = {}
    for o, w in zip(origin, words):
        cur = merged.setdefault(o, {"text": script[o], "start": w["start"], "end": w["end"]})
        cur["end"] = w["end"]
    return [{"text": v["text"], "start": round(v["start"], 3), "end": round(v["end"], 3)} for _, v in sorted(merged.items())]


def run(cmd: list) -> None:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(" ".join(map(str, cmd))[:600])
        print(r.stderr[-1500:])
        raise SystemExit("ffmpeg failed")


def audio_seconds(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout
    return float(out.strip())


def voices(lesson: Lesson, force: bool = False) -> None:
    cfg = voice_cfg(lesson)
    d = voice_dir(lesson)
    d.mkdir(parents=True, exist_ok=True)
    todo = []
    for sc in scenes_of(lesson):
        text = " ".join(sc["text"].split())
        key = hashlib.sha256(json.dumps([text, cfg], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        meta = d / f"{sc['id']}.json"
        if not force and meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("key") == key and (d / f"{sc['id']}.mp3").exists():
            continue
        todo.append((sc, text, key))
    if not todo:
        print("  voices: all cached")
        return
    chars = sum(len(t) for _, t, _ in todo)
    used, limit = quota()
    print(f"  voices: {len(todo)} scenes, {chars} characters (~{int(chars * 0.6)} credits); account {used}/{limit} used")
    if limit - used < chars * 1.2:
        raise SystemExit("not enough ElevenLabs credits for this narration")
    for sc, text, key in todo:
        script = text.split()
        tokens, origin = spoken_tokens(text, cfg["pronounce"])
        audio, al = tts(" ".join(tokens), cfg)
        (d / f"{sc['id']}.mp3").write_bytes(audio)
        words = words_from_alignment(al, tokens, origin, script)
        (d / f"{sc['id']}.json").write_text(json.dumps({"key": key, "text": text, "words": words}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
        print(f"    {sc['id']}: {len(script)} words, {words[-1]['end']:.1f}s", flush=True)


# ------------------------------------------------------------------------------------------------ timing
def scene_info(lesson: Lesson, sc: dict) -> dict:
    """Narration words + total scene length (lead + narration + tail, at least min_dur)."""
    cfg = voice_cfg(lesson)
    meta = json.loads((voice_dir(lesson) / f"{sc['id']}.json").read_text(encoding="utf-8"))
    mp3 = voice_dir(lesson) / f"{sc['id']}.mp3"
    speech = audio_seconds(mp3)
    lead = float(sc.get("lead", cfg["lead"]))
    dur = lead + speech + float(sc.get("tail", cfg["tail"]))
    dur = max(dur, float(sc.get("min_dur", 0)))
    if sc.get("outro"):  # the end card lasts at least 14 s and stretches when the closing narration is longer
        dur = max(END_SECONDS, dur)
    dur = fr(dur) / FPS
    return {"words": meta["words"], "speech": speech, "lead": lead, "dur": dur}


def resolve_time(value, words: list[dict], lead: float, cursor: list[int]) -> float:
    """Number -> seconds as written; "~some words[+/-0.3]" -> when the narrator says them (monotonic search)."""
    if not isinstance(value, str):
        return float(value)
    m = re.match(r"^~(.+?)(?:([+-]\d+(?:\.\d+)?))?$", value.strip())
    if not m:
        raise SystemExit(f"bad time {value!r}")
    target = [norm(w) for w in m.group(1).split() if norm(w)]
    toks = [norm(w["text"]) for w in words]
    for start_from in (cursor[0], 0):
        for i in range(start_from, len(toks) - len(target) + 1):
            if toks[i:i + len(target)] == target:
                cursor[0] = i
                return lead + words[i]["start"] + float(m.group(2) or 0)
    raise SystemExit(f"anchor {value!r} not found in the narration")


def resolve_spec(obj, words, lead, cursor):
    if isinstance(obj, dict):
        return {k: (resolve_time(v, words, lead, cursor) if k in TIME_KEYS else resolve_spec(v, words, lead, cursor))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve_spec(x, words, lead, cursor) for x in obj]
    return obj


# ------------------------------------------------------------------------------------------------ scene renders
def copy_art(lesson: Lesson, spec: dict, proj: Path) -> None:
    """Illustrations used by `image` elements (paths relative to the lesson's edit/ folder) travel with the scene project."""
    for rel in sorted({e["src"] for e in spec["els"] if e.get("type") == "image"}):
        src = lesson.edit_dir / rel
        if not src.exists():
            raise SystemExit(f"image {rel} not found in {lesson.edit_dir}")
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, proj / rel)


def scene_spec(lesson: Lesson, sc: dict, info: dict) -> dict:
    cursor = [0]
    els = resolve_spec(sc.get("els", []), info["words"], info["lead"], cursor)
    for e in els:  # a changed picture must re-render the scene: the cache signature is built from this spec
        if e.get("type") == "image":
            f = lesson.edit_dir / e["src"]
            e["sha"] = hashlib.sha256(f.read_bytes()).hexdigest()[:16] if f.exists() else "missing"
    chapters = lesson.get("chapters", [])
    chip = None
    if sc.get("chapter"):
        chip = {"text": chapters[sc["chapter"] - 1]["title"].upper(), "i": sc["chapter"], "n": len(chapters)}
    return {"dur": info["dur"], "header": lesson.get("header", lesson.get("title", "")), "chip": chip, "els": els}


def render_scenes(lesson: Lesson, force: bool = False, only: list[str] | None = None) -> None:
    from aula_video import graphics

    graphics.sync_assets()
    template = (TEMPLATES / "scene" / "index.html").read_text(encoding="utf-8")
    lesson.renders.mkdir(parents=True, exist_ok=True)
    jobs = []
    for sc in scenes_of(lesson):
        if sc.get("outro") or (only and sc["id"] not in only):
            continue
        info = scene_info(lesson, sc)
        spec = scene_spec(lesson, sc, info)
        payload = json.dumps(spec, ensure_ascii=False, sort_keys=True)
        sig = hashlib.sha256((payload + template + marca.signature()).encode()).hexdigest()
        target = lesson.renders / f"scene_{sc['id']}.mp4"
        sigfile = lesson.renders / f".scene_{sc['id']}.sig"
        if target.exists() and sigfile.exists() and sigfile.read_text() == sig and not force:
            continue
        jobs.append((sc["id"], spec, payload, sig, target, sigfile))

    def work(job) -> None:
        sid, spec, payload, sig, target, sigfile = job
        proj = lesson.edit_dir / "scenes" / sid
        if proj.exists():
            shutil.rmtree(proj)
        shutil.copytree(TEMPLATES / "scene" / "assets", proj / "assets")
        copy_art(lesson, spec, proj)
        html = template.replace("__DURATION__", f"{spec['dur']:.3f}").replace("__SPEC__", payload.replace("</", "<\\/"))
        (proj / "index.html").write_text(html, encoding="utf-8")
        print(f"  render scene {sid} ({spec['dur']:.1f}s)", flush=True)
        r = subprocess.run(["npx", "--yes", HYPERFRAMES, "render", "--quiet", "--quality", "delivery", "--fps", str(FPS),
                            "-o", str(target)], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", shell=True)
        if r.returncode != 0 or not target.exists():
            raise SystemExit(f"HyperFrames render failed for scene {sid}:\n{(r.stdout + r.stderr)[-1800:]}")
        sigfile.write_text(sig)

    # HyperFrames waits on Chrome screenshots more than it burns CPU, so several scenes render at once (RENDER_WORKERS)
    with ThreadPoolExecutor(max_workers=int(os.environ.get("RENDER_WORKERS", "4"))) as pool:
        list(pool.map(work, jobs))
    print(f"  scenes: {len(jobs)} rendered, {len(scenes_of(lesson)) - len(jobs)} cached")


def write_project(lesson: Lesson, sc: dict) -> tuple[Path, dict]:
    template = (TEMPLATES / "scene" / "index.html").read_text(encoding="utf-8")
    info = scene_info(lesson, sc)
    spec = scene_spec(lesson, sc, info)
    proj = lesson.edit_dir / "scenes" / sc["id"]
    if proj.exists():
        shutil.rmtree(proj)
    shutil.copytree(TEMPLATES / "scene" / "assets", proj / "assets")
    copy_art(lesson, spec, proj)
    payload = json.dumps(spec, ensure_ascii=False, sort_keys=True)
    html = template.replace("__DURATION__", f"{spec['dur']:.3f}").replace("__SPEC__", payload.replace("</", "<\\/"))
    (proj / "index.html").write_text(html, encoding="utf-8")
    return proj, spec


def preview_scenes(lesson: Lesson, only: list[str] | None = None) -> None:
    """Quick layout check: a few snapshots per scene (edit/scenes/<id>/snapshots), no video render."""
    from aula_video import graphics

    graphics.sync_assets()
    todo = [sc for sc in scenes_of(lesson) if not sc.get("outro") and (not only or sc["id"] in only)]

    def work(sc: dict) -> None:
        proj, spec = write_project(lesson, sc)
        d = spec["dur"]
        marks = ",".join(f"{t:.2f}" for t in (d * 0.2, d * 0.4, d * 0.6, d * 0.8, d - 0.4))
        r = subprocess.run(["npx", "--yes", HYPERFRAMES, "snapshot", "--at", marks], cwd=proj, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", shell=True)
        print(f"  preview {sc['id']} ({d:.1f}s) {'ok' if r.returncode == 0 else 'FAILED ' + (r.stdout + r.stderr)[-300:]}", flush=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(work, todo))


def narration_wav(lesson: Lesson, sc: dict, info: dict) -> Path:
    """The scene's narration padded with silence to exactly the scene length (lead + speech + tail)."""
    out = lesson.parts / "narration" / f"{sc['id']}.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    mp3 = voice_dir(lesson) / f"{sc['id']}.mp3"
    sig = f"{mp3.stat().st_size}:{info['lead']}:{info['dur']}"
    sigfile = out.with_suffix(".sig")
    if out.exists() and sigfile.exists() and sigfile.read_text() == sig:
        return out
    ms = int(round(info["lead"] * 1000))
    run(["ffmpeg", "-hide_banner", "-y", "-i", mp3, "-af",
         f"aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms},apad,atrim=0:{info['dur']:.4f}",
         "-c:a", "pcm_s16le", out])
    sigfile.write_text(sig)
    return out


# ------------------------------------------------------------------------------------------------ program
def program(lesson: Lesson) -> list[dict]:
    chapters = lesson.get("chapters", [])
    infos = {sc["id"]: scene_info(lesson, sc) for sc in scenes_of(lesson)}

    def scene_item(sc: dict) -> dict:
        info = infos[sc["id"]]
        item = {"kind": "scene", "scene": sc["id"], "file": f"scene_{sc['id']}.mp4", "dur": info["dur"],
                "audio": str(narration_wav(lesson, sc, info)), "lead": info["lead"]}
        if sc.get("outro"):
            item.update({"kind": "gfx", "file": "endcard.mp4", "sound": "outro"})
        return item

    items: list[dict] = [scene_item(sc) for sc in scenes_of(lesson) if sc.get("hook")]
    items.append({"kind": "gfx", "file": "intro.mp4", "dur": INTRO_SECONDS, "sound": "intro"})
    for i, ch in enumerate(chapters, 1):
        items.append({"kind": "gfx", "file": f"ch{i}.mp4", "dur": CHAPTER_SECONDS, "sound": "whoosh",
                      "chapter": ch.get("youtube") or ch["title"]})
        items += [scene_item(sc) for sc in scenes_of(lesson) if sc.get("chapter") == i]
    items += [scene_item(sc) for sc in scenes_of(lesson) if sc.get("outro")]
    if not items[-1].get("file") == "endcard.mp4":
        items.append({"kind": "gfx", "file": "endcard.mp4", "dur": END_SECONDS, "sound": "outro"})
    t = 0.0
    for i, it in enumerate(items):
        it["idx"], it["out_start"], it["out_end"] = i, t, t + it["dur"]
        it["frames"] = fr(it["out_end"]) - fr(it["out_start"])
        from aula_video.build import render_sig  # a re-rendered scene must invalidate its cached segment

        it["src_sig"] = render_sig(lesson, it)
        t += it["dur"]
    return items


def opening_cta_time(items: list[dict]) -> float:
    """The opening invitation card goes over the first lesson scene after the first chapter card (its lower-left
    corner is kept free by the scene design)."""
    card = next(it for it in items if it.get("chapter"))
    nxt = next(it for it in items[card["idx"] + 1:] if it["kind"] == "scene")
    return nxt["out_start"] + 1.0


# ------------------------------------------------------------------------------------------------ captions
def cues(lesson: Lesson, items: list[dict]) -> list[tuple[float, float, str]]:
    out = []
    infos = {sc["id"]: scene_info(lesson, sc) for sc in scenes_of(lesson)}
    for it in items:
        sid = it.get("scene") or ("outro" if it.get("file") == "endcard.mp4" and "outro" in infos else None)
        if not sid:
            continue
        info = infos[sid]
        for w in info["words"]:
            out.append((it["out_start"] + info["lead"] + w["start"], it["out_start"] + info["lead"] + w["end"], w["text"]))
    return out
