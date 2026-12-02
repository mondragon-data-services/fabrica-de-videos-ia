"""Assemble a technical lesson.

Program = cold-open hook -> brand intro -> chapter cards interleaved with the lesson -> end card.

Stages (segments cached on disk by content):
  segments -> edit/parts/v|a/<hash>   per-cut extract: reframe, face bubble, framed slides, timelapse speed
  base     -> edit/parts/base.mp4 + voice_raw.wav (lossless concat)
  audio    -> edit/parts/mix.wav      voice chain + brand music bed ducked under the voice + stings, -14 LUFS
  captions -> edit/publicar/legendas.pt-BR.srt + edit/parts/chapters.json
  final    -> edit/publicar/aula.mp4  base + lower third + callouts + timelapse badges + mix
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aula_video import edl as edl_mod
from aula_video import tools
from aula_video import marca
from aula_video.config import BRAND, FPS, H, W, Lesson

# ---- toolkit look (fixed for every lesson; brand in brand/marca.json; see STYLE.md) ----------------------------
FACE_C, FACE_R = (1745, 905), 165          # face bubble centre/radius in the output
RING_OFFSET = 176 + 20                       # face_ring.png is 392 px: ring radius 176 + 20 px shadow margin
SLIDE_BOX = (48, 108, 1536, 864)            # framed slide on the navy canvas; the bubble sits outside it
FACE_GRADE = "eq=brightness=0.03:contrast=1.06:gamma=1.14:saturation=1.1,unsharp=5:5:0.6"
NAVY, NAVY_DARK = marca.rgb("fundo"), marca.rgb("fundo_escuro")
CALLOUT_SECONDS, LOWER_THIRD_SECONDS, CTA_SECONDS = 5.5, 7.0, 7.0
END_CARD_SECONDS, END_CARD_FADE = 14.0, 1.0  # graphics/endcard: 14 s, fading to dark over the last second
BADGE_POS = (795, 40)

GENERIC_FIXES = [
    (r"\bCloud Code\b", "Claude Code"), (r"\bstored procedure\b", "stored procedure"),
    (r"\bread-only\b", "read-only"), (r"\bÉÉÉ,?\s*", ""), (r"\bééé,?\s*", ""), (r"\bEee,?\s*", "E "), (r"\beee\b", "e"),
]


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(" ".join(map(str, cmd))[:800])
        print(r.stderr[-2000:])
        raise SystemExit("ffmpeg failed")


def fr(t: float) -> int:
    return int(round(t * FPS))


# ------------------------------------------------------------------------------------------------ program
def render_sig(lesson: Lesson, it: dict) -> list | None:
    """Size + mtime of a graphic/scene render: a re-rendered piece must invalidate its cached segment."""
    f = lesson.renders / it["file"]
    if not f.exists():
        return None
    st = f.stat()
    return [st.st_size, st.st_mtime_ns]


def narrated_mode(lesson: Lesson) -> bool:
    return lesson.get("mode") == "narrated"


def program(lesson: Lesson) -> list[dict]:
    if narrated_mode(lesson):
        from aula_video import narrated

        return narrated.program(lesson)
    edl = edl_mod.build(lesson)
    hook = lesson.get("hook", {})
    items: list[dict] = [{"kind": "speech", "src_start": float(a), "src_end": float(b), "speed": 1.0,
                          "layout": hook.get("layout", lesson.sections[0][2]), "hook": True}
                         for a, b in hook.get("ranges", [])]
    items.append({"kind": "gfx", "file": "intro.mp4", "dur": 6.4, "sound": "intro"})
    chapters = [{**ch, "file": f"ch{i}.mp4"} for i, ch in enumerate(lesson.get("chapters", []), 1)]
    first_src = edl["segments"][0]["src_start"] if edl["segments"] else 0.0

    def card(ch: dict) -> dict:
        return {"kind": "gfx", "file": ch["file"], "dur": 3.6, "sound": "whoosh",
                "chapter": ch.get("youtube") or ch["title"]}

    pending = []
    for ch in chapters:
        if ch.get("at") is None or float(ch["at"]) <= first_src:
            items.append(card(ch))
        else:
            pending.append(ch)
    for s in edl["segments"]:
        while pending and s["src_start"] >= float(pending[0]["at"]):
            items.append(card(pending.pop(0)))
        items.append({**s, "hook": False})
    items.append({"kind": "gfx", "file": "endcard.mp4", "dur": 14.0, "sound": "outro"})
    t = 0.0
    for i, it in enumerate(items):
        it["idx"] = i
        dur = it["dur"] if it["kind"] == "gfx" else (it["src_end"] - it["src_start"]) / it["speed"]
        it["out_start"], it["out_end"] = t, t + dur
        it["frames"] = fr(it["out_end"]) - fr(it["out_start"])
        if it["kind"] != "gfx" and "slide" not in it:
            it["slide"] = edl_mod.slide_at(lesson, it["src_start"])
        if it["kind"] == "gfx":
            it["src_sig"] = render_sig(lesson, it)
        t += dur
    return items


def out_time(src: float, items: list[dict]) -> float | None:
    """Output time of a source instant (first non-hook occurrence)."""
    for it in items:
        if it["kind"] == "gfx" or it.get("hook"):
            continue
        if it["src_start"] <= src < it["src_end"]:
            return it["out_start"] + (src - it["src_start"]) / it["speed"]
    later = [it for it in items if it["kind"] != "gfx" and not it.get("hook") and it["src_start"] >= src]
    return later[0]["out_start"] if later else None


# ------------------------------------------------------------------------------------------------ brand imagery
def frame_background(lesson: Lesson):  # noqa: ANN201 - PIL image
    """Brand canvas with the brand header (icon + name + lesson title), shared by every framed slide."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    yy, xx = np.mgrid[0:H, 0:W]
    a = np.clip(np.sqrt(((xx - 700) / W) ** 2 + ((yy - 420) / H) ** 2) * 1.25, 0, 1)[..., None]
    img = Image.fromarray((np.array(NAVY) * (1 - a) + np.array(NAVY_DARK) * a).astype("uint8")).convert("RGBA")
    icon = Image.open(BRAND / "icon_gold.png").convert("RGBA")
    icon.thumbnail((58, 50), Image.LANCZOS)
    img.alpha_composite(icon, (50, 30))
    d = ImageDraw.Draw(img)
    d.text((124, 30), marca.name().upper(), font=ImageFont.truetype(str(marca.font("display")), 40),
           fill=(255, 255, 255))
    d.text((126, 72), lesson.get("header", lesson.get("title", "")),
           font=ImageFont.truetype(str(marca.font("texto")), 20), fill=marca.rgb("texto_secundario"))
    return img


def slide_png(lesson: Lesson, n: int) -> Path:
    p = lesson.parts / f"slide_framed_{n:02d}.png"
    if not p.exists():
        from PIL import Image, ImageDraw, ImageFilter

        x, y, w, h = SLIDE_BOX
        canvas = frame_background(lesson)
        im = Image.open(lesson.deck_dir / f"slide_{n:02d}.png").convert("RGB").resize((w, h), Image.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=50, threshold=2)).convert("RGBA")
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=18, fill=255)
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle([x + 4, y + 12, x + w + 4, y + h + 12], radius=22, fill=(0, 0, 0, 150))
        canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
        canvas.paste(im, (x, y), mask)
        tmp = p.with_suffix(".tmp.png")
        canvas.convert("RGB").save(tmp)
        tmp.replace(p)  # atomic: a parallel reader never sees a half-written file
    return p


def badge_png(speed: float) -> Path:
    """'▶▶ ACELERADO N×' pill shown during timelapses (generated on demand in brand/overlays/, not versioned)."""
    n = max(2, round(speed))
    p = BRAND / "overlays" / f"badge_{n}x.png"
    if not p.exists():
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype(str(marca.font("titulo")), 44)
        img = Image.new("RGBA", (330, 72), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([0, 0, 329, 71], radius=36, fill=marca.rgb("painel", 225))
        for x0 in (28, 46):  # "fast forward" sign drawn as two triangles (no system emoji font needed)
            d.polygon([(x0, 22), (x0, 50), (x0 + 18, 36)], fill=marca.rgb("destaque", 255))
        d.text((78, 10), f"ACELERADO {n}×", font=font, fill=(255, 255, 255, 255))
        img.save(p)
    return p


# ------------------------------------------------------------------------------------------------ segments
def signature(it: dict) -> str:
    sig = {k: it.get(k) for k in ("kind", "file", "src_start", "src_end", "speed", "layout", "frames", "slide", "src_sig")}
    if it.get("audio"):  # narrated lessons: the segment's sound is its narration file
        a = Path(it["audio"])
        sig["audio"] = [a.name, a.stat().st_size]
    return json.dumps(sig)


def seg_name(it: dict) -> str:
    """Segments are cached by content, so inserting or removing a cut never re-renders the others."""
    return hashlib.sha1(signature(it).encode()).hexdigest()[:16]


def build_segment(lesson: Lesson, it: dict, force: bool = False) -> None:
    parts = lesson.parts
    v, a, key = parts / "v" / f"{seg_name(it)}.mp4", parts / "a" / f"{seg_name(it)}.wav", parts / "v" / f"{seg_name(it)}.json"
    sig = signature(it)
    if v.exists() and a.exists() and key.exists() and key.read_text() == sig and not force:
        return
    n = it["frames"]
    dur = n / FPS
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p", "-r", str(FPS),
           "-frames:v", str(n), "-an", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    silence = ["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{dur:.4f}",
               "-c:a", "pcm_s16le", str(a)]
    if it["kind"] in ("gfx", "scene"):
        chain = f"fps={FPS},scale={W}:{H},format=yuv420p"
        extra = dur - END_CARD_SECONDS
        if it.get("file") == "endcard.mp4" and extra > 0.001:
            # a longer closing narration: hold the finished card before its fade-out instead of ending in black
            hold = END_CARD_SECONDS - END_CARD_FADE
            chain = (f"{chain},split[ea][eb];[ea]trim=0:{hold},setpts=PTS-STARTPTS,"
                     f"tpad=stop_mode=clone:stop_duration={extra:.4f}[ea2];"
                     f"[eb]trim={hold}:{END_CARD_SECONDS},setpts=PTS-STARTPTS[eb2];[ea2][eb2]concat=n=2:v=1:a=0")
        run(["ffmpeg", "-hide_banner", "-y", "-i", str(lesson.renders / it["file"]), "-vf", chain, *enc, str(v)])
        if it.get("audio"):
            run(["ffmpeg", "-hide_banner", "-y", "-i", it["audio"], "-af",
                 f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur:.4f}", "-c:a", "pcm_s16le", str(a)])
        else:
            run(silence)
        key.write_text(sig)
        return
    layout = lesson.layouts[it["layout"]]
    speed = it["speed"]
    face = lesson.get("face", {})
    size = int(face.get("size", 258))
    fx, fy = face["positions"][layout.get("face", "A")]
    d = 2 * FACE_R
    inputs = ["-ss", f"{it['src_start']:.3f}", "-t", f"{it['src_end'] - it['src_start'] + 0.2:.3f}", "-i", str(lesson.source),
              "-loop", "1", "-i", str(BRAND / "overlays" / "face_mask.png"),
              "-loop", "1", "-i", str(BRAND / "overlays" / "face_ring.png")]
    tempo = f"setpts=(PTS-STARTPTS)/{speed}," if speed != 1 else "setpts=PTS-STARTPTS,"
    head = (f"[0:v]{tempo}fps={FPS},split=2[scr][face0];[1:v]format=gray[m];"
            f"[face0]crop={size}:{size}:{fx}:{fy},scale={d}:{d}:flags=lanczos,{FACE_GRADE},format=rgba[face1];"
            f"[face1][m]alphamerge[face];")
    if layout.get("slides"):
        inputs += ["-loop", "1", "-i", str(slide_png(lesson, it["slide"]))]
        bg = f"[3:v]fps={FPS},format=yuv420p[bg];[scr]nullsink;"
    else:
        x, y, w, h = layout["crop"]
        patch = ""
        if layout.get("patch"):  # cover the recording's own webcam circle when it lands inside the reframe
            px, py, pw, ph, color = layout["patch"]
            patch = f",drawbox=x={px}:y={py}:w={pw}:h={ph}:color={color}:t=fill"
        bg = f"[scr]crop={w}:{h}:{x}:{y},scale={W}:{H}:flags=lanczos{patch}[bg];"
    graph = (head + bg + f"[bg][face]overlay={FACE_C[0] - FACE_R}:{FACE_C[1] - FACE_R}:shortest=1[o1];"
             f"[o1][2:v]overlay={FACE_C[0] - RING_OFFSET}:{FACE_C[1] - RING_OFFSET}:shortest=1,format=yuv420p[out]")
    run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", graph, "-map", "[out]", *enc, str(v)])
    if it["kind"] == "timelapse":
        run(silence)
    else:
        run(["ffmpeg", "-hide_banner", "-y", "-ss", f"{it['src_start']:.3f}", "-t", f"{dur:.4f}", "-i", str(lesson.source),
             "-vn", "-af", f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur:.4f},"
                           f"afade=t=in:st=0:d=0.03,afade=t=out:st={max(0, dur - 0.03):.4f}:d=0.03",
             "-c:a", "pcm_s16le", str(a)])
    key.write_text(sig)


def stage_segments(lesson: Lesson, force: bool = False) -> None:
    (lesson.parts / "v").mkdir(parents=True, exist_ok=True)
    (lesson.parts / "a").mkdir(parents=True, exist_ok=True)
    items = program(lesson)
    for n in sorted({it["slide"] for it in items if it.get("slide")}):
        slide_png(lesson, n)  # prepared up front, never concurrently inside the pool
    done = [0]

    def work(it: dict) -> None:
        build_segment(lesson, it, force)
        done[0] += 1
        if done[0] % 50 == 0:
            print(f"  {done[0]}/{len(items)} segments", flush=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work, items))

    def frames_of(it: dict) -> int:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                              "stream=nb_read_packets", "-of", "csv=p=0", str(lesson.parts / "v" / f"{seg_name(it)}.mp4")],
                             capture_output=True, text=True).stdout
        return int(next((x for x in out.split() if x.isdigit()), "0"))  # stream groups repeat the value

    # a short segment silently shifts everything after it (picture, captions, callouts): refuse to continue
    with ThreadPoolExecutor(max_workers=8) as pool:
        counts = list(pool.map(frames_of, items))
    wrong = [(it["idx"], it["frames"], n) for it, n in zip(items, counts) if n != it["frames"]]
    if wrong:
        raise SystemExit(f"segments with the wrong frame count (idx, planned, actual): {wrong[:10]} — "
                         "delete those parts/v files (or run with --force) and build again")
    print(f"  {len(items)} segments ready and verified, program {items[-1]['out_end'] / 60:.2f} min")


def stage_base(lesson: Lesson) -> None:
    items = program(lesson)
    for kind, ext, target in (("v", "mp4", "base.mp4"), ("a", "wav", "voice_raw.wav")):
        lst = lesson.parts / f"{kind}_list.txt"
        lst.write_text("".join(f"file '{(lesson.parts / kind / f'{seg_name(it)}.{ext}').as_posix()}'\n" for it in items))
        run(["ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
             str(lesson.parts / target)])
    print("  base.mp4 + voice_raw.wav")


# ------------------------------------------------------------------------------------------------ audio
def stage_audio(lesson: Lesson) -> None:
    items = program(lesson)
    total = items[-1]["out_end"]
    parts = lesson.parts
    voice = parts / "voice.wav"
    # voice: DeepFilterNet (AI denoise, free, local) when installed, then rumble cut, less boom, presence, de-ess,
    # leveling — STYLE.md §5
    if narrated_mode(lesson):  # synthetic voice: nothing to denoise, only level it (STYLE.md §9)
        print("  voice: narration (no denoise)")
        run(["ffmpeg", "-hide_banner", "-y", "-i", str(parts / "voice_raw.wav"), "-af", tools.NARRATION_CHAIN,
             "-ar", "48000", "-c:a", "pcm_s16le", str(voice)])
    else:
        clean = tools.denoise(parts / "voice_raw.wav", parts / "voice_clean.wav")
        print(f"  voice: {'DeepFilterNet' if clean else 'afftdn (DeepFilterNet not installed)'}")
        run(["ffmpeg", "-hide_banner", "-y", "-i", str(parts / ("voice_clean.wav" if clean else "voice_raw.wav")), "-af",
             tools.voice_chain(clean), "-ar", "48000", "-c:a", "pcm_s16le", str(voice)])
    from aula_video import audio_marca

    audio_marca.ensure()
    audio = BRAND / "audio"
    graph = ["[0:a]aformat=channel_layouts=stereo:sample_rates=48000[v]",
             f"[1:a]aformat=channel_layouts=stereo:sample_rates=48000,atrim=0:{total:.3f},volume=0.22[bedraw]"]
    inputs = ["-i", str(voice), "-stream_loop", "-1", "-i", str(audio / "bed.mp3")]
    k, sfx = 2, []
    for it in items:
        if it["kind"] != "gfx" or it["sound"] not in ("intro", "whoosh"):
            continue
        ms = int(it["out_start"] * 1000)
        if it["sound"] == "intro":
            inputs += ["-i", str(audio / "intro.mp3")]
            graph.append(f"[{k}:a]aformat=channel_layouts=stereo:sample_rates=48000,atrim=0:{it['dur'] + 1.5},"
                         f"afade=t=out:st={it['dur'] - 0.2}:d=1.6,volume=0.9,adelay={ms}|{ms}[s{k}]")
        else:
            inputs += ["-i", str(audio / "whoosh.mp3")]
            graph.append(f"[{k}:a]aformat=channel_layouts=stereo:sample_rates=48000,volume=0.7,adelay={ms}|{ms}[s{k}]")
        sfx.append(f"[s{k}]")
        k += 1
    end = next(it for it in items if it.get("file") == "endcard.mp4")
    graph += ["[v]asplit=2[vk][vm]",
              "[bedraw][vk]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=600:makeup=1[bedd]",
              f"[bedd]volume='if(gte(t,{end['out_start']:.2f}),3.2,1)':eval=frame,afade=t=out:st={total - 2.5:.2f}:d=2.5[bed]",
              f"[vm][bed]{''.join(sfx)}amix=inputs={2 + len(sfx)}:normalize=0:dropout_transition=0,atrim=0:{total:.3f}[mix]"]
    raw = parts / "mix_raw.wav"
    run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[mix]",
         "-ar", "48000", "-c:a", "pcm_f32le", str(raw)])
    meas = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(raw), "-af", "ebur128", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    integrated = float(meas.rsplit("I:", 1)[1].split("LUFS")[0])
    gain = -14.0 - integrated
    run(["ffmpeg", "-hide_banner", "-y", "-i", str(raw), "-af",
         f"volume={gain:.2f}dB,alimiter=limit=0.72:attack=3:release=60:level=disabled",
         "-ar", "48000", "-c:a", "pcm_s16le", str(parts / "mix.wav")])
    print(f"  mix.wav (raw {integrated:.1f} LUFS, gain {gain:+.1f} dB)")


# ------------------------------------------------------------------------------------------------ captions
def fix_text(lesson: Lesson, t: str) -> str:
    for pat, rep in [*lesson.get("caption_fixes", []), *GENERIC_FIXES]:
        t = re.sub(pat, rep, t, flags=re.IGNORECASE if pat.islower() or "var" in pat else 0)
    return re.sub(r"\s+", " ", t).strip()


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def stage_captions(lesson: Lesson) -> None:
    items = program(lesson)
    if narrated_mode(lesson):
        from aula_video import narrated

        cues = narrated.cues(lesson, items)
    else:
        ws = edl_mod.words(lesson)
        cues = []
        for it in items:
            if it["kind"] != "speech":
                continue
            for w in ws:
                if w["type"] == "word" and it["src_start"] <= w["start"] and w["end"] <= it["src_end"] + 0.05:
                    cues.append((it["out_start"] + (w["start"] - it["src_start"]),
                                 it["out_start"] + (w["end"] - it["src_start"]), w["text"]))
    # readable cues: <= 42 chars per line, 2 lines, break on pauses and sentence ends
    blocks, cur = [], []
    for c in cues:
        if cur and (c[0] - cur[-1][1] > 0.7 or len(" ".join(x[2] for x in [*cur, c])) > 84
                    or (cur[-1][2][-1:] in ".?!" and len(" ".join(x[2] for x in cur)) > 30)):
            blocks.append(cur)
            cur = []
        cur.append(c)
    if cur:
        blocks.append(cur)
    def balanced(words_: list[str]) -> tuple[int, str]:
        """Best 2-line split (shortest longest line) of a cue: (longest line, text with the line break)."""
        best = (len(" ".join(words_)), " ".join(words_))  # a single word cannot be split
        for k in range(1, len(words_)):
            a, b2 = " ".join(words_[:k]), " ".join(words_[k:])
            if best[1].find("\n") < 0 or max(len(a), len(b2)) < best[0]:
                best = (max(len(a), len(b2)), a + "\n" + b2)
        return best

    def fit(b: list) -> list[list]:
        """A cue whose best 2-line split still has a line over 42 chars is cut in two cues (at the middle word)."""
        words_ = [x[2] for x in b]
        if len(" ".join(words_)) <= 42 or balanced(words_)[0] <= 42 or len(b) < 2:
            return [b]
        mid = len(b) // 2
        return fit(b[:mid]) + fit(b[mid:])

    blocks = [piece for b in blocks for piece in fit(b)]
    lines = []
    for i, b in enumerate(blocks, 1):
        raw = [x[2] for x in b]
        text = fix_text(lesson, " ".join(raw))
        if not text:
            continue
        if len(text) > 42:
            text = balanced(text.split())[1]
        end = min(b[-1][1] + 0.35, blocks[i][0][0] - 0.02) if i < len(blocks) else b[-1][1] + 0.5
        lines.append(f"{len(lines) + 1}\n{srt_time(b[0][0])} --> {srt_time(end)}\n{text}\n")
    lesson.publish.mkdir(parents=True, exist_ok=True)
    (lesson.publish / "legendas.pt-BR.srt").write_text("\n".join(lines), encoding="utf-8")
    chapters = [{"start": 0.0, "title": lesson.get("youtube", {}).get("intro_chapter", "Introdução")}]
    chapters += [{"start": round(it["out_start"], 1), "title": it["chapter"]} for it in items if it.get("chapter")]
    for src, title in lesson.get("markers", []):
        t = out_time(float(src), items)
        if t is not None:
            chapters.append({"start": round(t, 1), "title": title})
    chapters.sort(key=lambda c: c["start"])
    (lesson.parts / "chapters.json").write_text(json.dumps(chapters, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  {len(lines)} caption cues, {len(chapters)} chapters")
    for c in chapters:
        print(f"    {int(c['start']) // 60:02d}:{int(c['start']) % 60:02d} {c['title']}")


# ------------------------------------------------------------------------------------------------ final
def cta_start_time(lesson: Lesson, items: list[dict], after_intro: dict) -> float:
    """Opening subscribe/like card: lesson.json cta_start.at wins; otherwise the first moment on a screen layout
    (app/IDE, where the lower-left corner is free) after the name lower third, within the first 3 minutes of the
    lesson — never over a slide."""
    cta_at = lesson.get("cta_start", {}).get("at")
    if cta_at is not None:
        return out_time(float(cta_at), items)
    earliest = after_intro["out_start"] + 1.0 + LOWER_THIRD_SECONDS + 1.5
    for it in items:
        if it["kind"] == "gfx" or it.get("hook") or it["out_end"] < earliest:
            continue
        if it["out_start"] > after_intro["out_start"] + 180:
            break
        if not lesson.layouts[it["layout"]].get("slides"):
            window_start = max(it["out_start"], earliest)
            nxt = [x for x in items if x["out_start"] >= window_start and x["kind"] != "gfx"]
            span = [x for x in nxt if x["out_start"] < window_start + CTA_SECONDS]
            if all(not lesson.layouts[x["layout"]].get("slides") for x in span):
                return window_start
    return earliest


def overlays(lesson: Lesson, items: list[dict]) -> list[tuple[Path, float, float, int, int]]:
    out = []
    if narrated_mode(lesson):  # no presenter on screen: only the opening subscribe/like invitation (house rule)
        from aula_video import narrated

        return [(lesson.renders / "cta_start.mov", narrated.opening_cta_time(items), CTA_SECONDS, 0, 0)]
    intro = next(it for it in items if it.get("file") == "intro.mp4")
    after_intro = next((it for it in items[intro["idx"] + 1:] if it["kind"] != "gfx"), intro)
    out.append((lesson.renders / "lowerthird.mov", after_intro["out_start"] + 1.0, LOWER_THIRD_SECONDS, 0, 0))
    # opening subscribe/like invitation (house rule: start AND end of every video), after the name lower third
    out.append((lesson.renders / "cta_start.mov", cta_start_time(lesson, items, after_intro), CTA_SECONDS, 0, 0))
    if lesson.get("hook", {}).get("callout"):
        out.append((lesson.renders / "co_hook.mov", 1.4, min(CALLOUT_SECONDS, intro["out_start"] - 1.6), 0, 0))
    for i, co in enumerate(lesson.get("callouts", []), 1):
        t = out_time(float(co["at"]), items)
        if t is not None:
            out.append((lesson.renders / f"co_{i:02d}.mov", t, CALLOUT_SECONDS, 0, 0))
    for it in items:
        if it["kind"] == "timelapse":
            out.append((badge_png(it["speed"]), it["out_start"], it["out_end"] - it["out_start"], *BADGE_POS))
    return out


def stage_final(lesson: Lesson) -> None:
    items = program(lesson)
    total = items[-1]["out_end"]
    ovs = overlays(lesson, items)
    inputs = ["-i", str(lesson.parts / "base.mp4"), "-i", str(lesson.parts / "mix.wav")]
    fc, prev = [], "[0:v]"
    for i, (f, t0, dur, x, y) in enumerate(ovs):
        inputs += (["-loop", "1", "-t", f"{dur:.3f}", "-i", str(f)] if f.suffix == ".png" else ["-i", str(f)])
        fc.append(f"[{i + 2}:v]format=rgba,trim=0:{dur:.3f},setpts=PTS-STARTPTS+{t0:.3f}/TB[o{i}]")
        fc.append(f"{prev}[o{i}]overlay={x}:{y}:eof_action=pass:enable='between(t,{t0:.3f},{t0 + dur:.3f})'[v{i}]")
        prev = f"[v{i}]"
    lesson.publish.mkdir(parents=True, exist_ok=True)
    script = lesson.parts / "final_graph.txt"
    script.write_text(";\n".join(fc), encoding="utf-8")
    video = lesson.parts / "final_video.mp4"
    run(["ffmpeg", "-hide_banner", "-y", *inputs, "-/filter_complex", str(script), "-map", prev,
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-profile:v", "high", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
         "-an", "-t", f"{total:.3f}", str(video)])
    audio = encode_audio(lesson.parts / "mix.wav", lesson.parts / "final_audio.m4a")
    run(["ffmpeg", "-hide_banner", "-y", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy",
         "-t", f"{total:.3f}", "-movflags", "+faststart", str(lesson.publish / "aula.mp4")])
    print(f"  publicar/aula.mp4 ({total / 60:.2f} min, {len(ovs)} overlays)")


def encode_audio(wav: Path, target: Path) -> Path:
    """AAC of the master. The encoder can overshoot a transient by several dB (seen: master -4.5 dBFS -> file +0.3 dBFS), which
    breaks the -1 dBTP rule (STYLE.md §5): decode the result, and if it peaks above -1 dBFS try a higher bitrate."""
    for br in ("192k", "256k", "320k"):
        run(["ffmpeg", "-hide_banner", "-y", "-i", str(wav), "-c:a", "aac", "-b:a", br, str(target)])
        out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(target), "-af", "astats=metadata=0", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        peaks = [float(m) for m in re.findall(r"Peak level dB:\s*(-?[\d.]+)", out)]
        peak = max(peaks) if peaks else 0.0
        print(f"  audio {br}: pico {peak:.2f} dBFS")
        if peak <= -1.0:
            break
    return target


STAGES = ("segments", "base", "audio", "captions", "final")


def run_stages(lesson: Lesson, stages: list[str], force: bool = False) -> None:
    for name in stages or STAGES:
        print(f"[{name}]", flush=True)
        if name == "segments":
            stage_segments(lesson, force)
        else:
            {"base": stage_base, "audio": stage_audio, "captions": stage_captions, "final": stage_final}[name](lesson)
