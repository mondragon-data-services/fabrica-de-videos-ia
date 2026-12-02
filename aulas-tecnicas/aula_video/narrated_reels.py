"""Reels / Shorts (vertical 1080x1920, ~60 s) of a NARRATED lesson — STYLE.md §7 adapted to lessons without a recording.

There is no screen recording and no presenter, so the picture is made from the lesson's own illustrations: each part is one
illustration in the rounded panel (slow zoom) + the gold label chip + a key-term card + burned word-by-word captions. The voice
is the channel's synthetic narrator reading a SHORT script written for the Reel (one ElevenLabs request per part, cached).

lesson.json "reels" block:
  title, handle, cta_start {text}, end {title, sub}
  parts   [{"id", "label", "image": "art/x.jpg", "focus": [fx, fy], "card": ["TITLE", "sub"], "text": narration, "hook": bool}]
  cover   {"lines": [...], "pill", "art_image", "art_crop"}      instagram {title, caption, hashtags}
Same layout, safe zone, opening follow card (after the hook) and end card as the recorded-lesson Reels (reels.py).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from aula_video import build as B
from aula_video import narrated as N
from aula_video import reels as R
from aula_video import tools
from aula_video import marca
from aula_video.config import BRAND, FPS, Lesson

LEAD, TAIL = 0.12, 0.30
PH = 600
CARD = (40, 1270, 1000, 250)


def vdir(lesson: Lesson) -> Path:
    return lesson.edit_dir / "voice_reels"


def parts_of(lesson: Lesson) -> list[dict]:
    return lesson.get("reels", {}).get("parts", [])


# ------------------------------------------------------------------------------------------------ voices
def voices(lesson: Lesson, force: bool = False) -> None:
    cfg = N.voice_cfg(lesson)
    d = vdir(lesson)
    d.mkdir(parents=True, exist_ok=True)
    todo = []
    for p in parts_of(lesson):
        text = " ".join(p["text"].split())
        key = hashlib.sha256(json.dumps([text, cfg], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        meta = d / f"{p['id']}.json"
        if not force and meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("key") == key and (d / f"{p['id']}.mp3").exists():
            continue
        todo.append((p, text, key))
    if not todo:
        print("  reels voices: all cached")
        return
    chars = sum(len(t) for _, t, _ in todo)
    used, limit = N.quota()
    print(f"  reels voices: {len(todo)} parts, {chars} characters; account {used}/{limit} used")
    if limit - used < chars * 1.2:
        raise SystemExit("not enough ElevenLabs credits for the Reels narration")
    for p, text, key in todo:
        script = text.split()
        tokens, origin = N.spoken_tokens(text, cfg["pronounce"])
        audio, al = N.tts(" ".join(tokens), cfg)
        (d / f"{p['id']}.mp3").write_bytes(audio)
        words = N.words_from_alignment(al, tokens, origin, script)
        (d / f"{p['id']}.json").write_text(json.dumps({"key": key, "text": text, "words": words}, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
        print(f"    {p['id']}: {len(script)} words, {words[-1]['end']:.1f}s", flush=True)


def items(lesson: Lesson) -> list[dict]:
    out, t = [], 0.0
    for i, p in enumerate(parts_of(lesson)):
        meta = json.loads((vdir(lesson) / f"{p['id']}.json").read_text(encoding="utf-8"))
        speech = N.audio_seconds(vdir(lesson) / f"{p['id']}.mp3")
        dur = B.fr(LEAD + speech + TAIL) / FPS
        it = {"idx": i, "part": p, "words": meta["words"], "speech": speech, "label": p["label"], "ph": PH, "out_start": t,
              "out_end": t + dur, "hook": bool(p.get("hook"))}
        it["frames"] = B.fr(t + dur) - B.fr(t)
        out.append(it)
        t += dur
    return out


# ------------------------------------------------------------------------------------------------ imagery
def card_png(lesson: Lesson, p: dict) -> Path:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    wd = R.work_dir(lesson)
    out = wd / f"card_{p['id']}.png"
    title, sub = (p.get("card") or ["", ""])[:2]
    sig = wd / f"card_{p['id']}.sig"
    if out.exists() and sig.exists() and sig.read_text(encoding="utf-8") == f"{title}|{sub}":
        return out
    w, h = CARD[2], CARD[3]
    fonts = BRAND / "fonts"
    sh = Image.new("RGBA", (w + 60, h + 60), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([30, 38, w + 30, h + 38], radius=30, fill=(0, 0, 0, 150))
    img = sh.filter(ImageFilter.GaussianBlur(14))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([30, 30, w + 29, h + 29], radius=30, fill=marca.rgb("painel", 245), outline=marca.rgb("destaque", 255), width=4)
    big = ImageFont.truetype(str(marca.font("display")), 92)
    small = ImageFont.truetype(str(fonts / "BarlowCondensed-Medium.ttf"), 54)
    d.text((70, 52), title.upper(), font=big, fill=marca.rgb("destaque", 255))
    d.text((70, 160), sub, font=small, fill=marca.rgb("texto_secundario", 255))
    img.save(out)
    sig.write_text(f"{title}|{sub}", encoding="utf-8")
    return out


def build_clip(lesson: Lesson, it: dict, mk: dict[str, Path]) -> tuple[Path, Path]:
    wd = R.work_dir(lesson)
    p = it["part"]
    v, a = wd / f"clip_{it['idx']:02d}.mp4", wd / f"clip_{it['idx']:02d}.wav"
    n = it["frames"]
    dur = n / FPS
    fx, fy = p.get("focus", [0.5, 0.5])
    img = lesson.edit_dir / p["image"]
    sig = f"{img.stat().st_size}:{p}:{n}:{LEAD}"
    sigf = wd / f"clip_{it['idx']:02d}.sig"
    if v.exists() and a.exists() and sigf.exists() and sigf.read_text(encoding="utf-8") == sig:
        return v, a
    pw = R.PANEL_W
    zoom = 0.10
    graph = (f"[1:v]crop=w=iw:h=trunc(iw*{PH}/{pw}/2)*2:x=0:y=(ih-oh)*{fy},scale=2400:-2:flags=lanczos,"
             f"zoompan=z='1+{zoom}*on/{n}':x='(iw-iw/zoom)*{fx}':y='(ih-ih/zoom)*{fy}':d=1:s={pw}x{PH}:fps={FPS},format=rgba[pn];"
             f"[2:v]format=gray[pm];[pn][pm]alphamerge[pnl];"
             f"[0:v]fps={FPS},format=rgba[bg];[bg][pnl]overlay={R.PANEL_X}:{R.PANEL_Y}[o1];"
             f"[o1][3:v]overlay={R.PANEL_X + 24}:{R.PANEL_Y - 18}[o2];"
             f"[o2][4:v]overlay={CARD[0] - 30}:{CARD[1] - 30},format=yuv420p[out]")
    inputs = ["-loop", "1", "-i", str(R.canvas(lesson, it["label"], PH)), "-loop", "1", "-framerate", str(FPS), "-i", str(img),
              "-loop", "1", "-i", str(mk[f"panel_{PH}"]), "-loop", "1", "-i", str(R.chip(lesson, it["label"])),
              "-loop", "1", "-i", str(card_png(lesson, p))]
    B.run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", graph, "-map", "[out]", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS), "-frames:v", str(n), "-an", str(v)])
    ms = int(LEAD * 1000)
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(vdir(lesson) / f"{p['id']}.mp3"), "-af",
           f"aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms},apad,atrim=0:{dur:.4f}",
           "-c:a", "pcm_s16le", str(a)])
    sigf.write_text(sig, encoding="utf-8")
    return v, a


# ------------------------------------------------------------------------------------------------ captions
def captions(lesson: Lesson, its: list[dict]) -> Path:
    """Word-by-word burned captions: 1–3 words per line, uppercase, the spoken word in gold (same rules as reels.captions)."""
    words = []
    for it in its:
        for w in it["words"]:
            text = re.sub(r"[\"“”]", "", w["text"]).upper()
            if text:
                words.append({"t0": it["out_start"] + LEAD + w["start"], "t1": it["out_start"] + LEAD + w["end"], "text": text,
                              "clip": it["idx"]})
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) == 3 or w["clip"] != cur[-1]["clip"] or w["t0"] - cur[-1]["t1"] > 0.45
                    or len(" ".join(x["text"] for x in [*cur, w])) > 22 or cur[-1]["text"][-1:] in ".?!,"):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    gold, white = r"{\c" + marca.ass_color("destaque") + "&}", r"{\c&H00FFFFFF&}"
    events = []
    for ci, ch in enumerate(chunks):
        end_chunk = min(ch[-1]["t1"] + 0.25, chunks[ci + 1][0]["t0"]) if ci + 1 < len(chunks) else ch[-1]["t1"] + 0.4
        for wi, w in enumerate(ch):
            t1 = ch[wi + 1]["t0"] if wi + 1 < len(ch) else end_chunk
            line = " ".join((gold + x["text"] + white) if j == wi else x["text"] for j, x in enumerate(ch))
            events.append(f"Dialogue: 0,{R.ass_time(w['t0'])},{R.ass_time(t1)},Cap,,0,0,0,,{{\\pos(540,{R.CAPTION_Y})}}{line}")
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n"
            f"Style: Cap,{marca.font_name('titulo')},92,&H00FFFFFF,&H00FFFFFF,{marca.ass_color('fundo')},"
            "&H96000000,0,0,0,0,100,100,1,0,1,"
            "7,3,5,60,60,0,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    out = R.work_dir(lesson) / "captions.ass"
    out.write_text(head + "\n".join(events) + "\n", encoding="utf-8")
    return out


# ------------------------------------------------------------------------------------------------ assemble
def render(lesson: Lesson) -> Path:
    from aula_video import graphics

    cfg = lesson.get("reels", {})
    wd, od = R.work_dir(lesson), R.out_dir(lesson)
    wd.mkdir(parents=True, exist_ok=True)
    od.mkdir(parents=True, exist_ok=True)
    graphics.render_pieces(lesson, R.reels_pieces(cfg))
    its = items(lesson)
    mk = R.masks(lesson)
    parts = [build_clip(lesson, it, mk) for it in its]
    end_v, end_a = wd / "end.mp4", wd / "end.wav"
    nend = B.fr(its[-1]["out_end"] + R.END_SECONDS) - B.fr(its[-1]["out_end"])
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(lesson.renders / "reels_end.mp4"), "-vf",
           f"fps={FPS},scale={R.RW}:{R.RH},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
           "-frames:v", str(nend), "-an", str(end_v)])
    B.run(["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t",
           f"{nend / FPS:.4f}", "-c:a", "pcm_s16le", str(end_a)])
    parts.append((end_v, end_a))
    for k, ext in ((0, "mp4"), (1, "wav")):
        (wd / f"list_{ext}.txt").write_text("".join(f"file '{p[k].as_posix()}'\n" for p in parts))
        B.run(["ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", str(wd / f"list_{ext}.txt"),
               "-c", "copy", str(wd / f"base.{ext}")])
    total = its[-1]["out_end"] + nend / FPS
    hook_end = max((it["out_end"] for it in its if it["hook"]), default=0.0)
    changes = [it["out_start"] for i, it in enumerate(its) if i and it["label"] != its[i - 1]["label"]]
    from aula_video import audio_marca

    audio_marca.ensure()
    audio = BRAND / "audio"
    graph = [f"[0:a]{tools.NARRATION_CHAIN},aformat=channel_layouts=stereo:sample_rates=48000,asplit=2[vk][vm]",
             f"[1:a]aformat=channel_layouts=stereo:sample_rates=48000,atrim=0:{total:.3f},volume=0.30[bedraw]",
             "[bedraw][vk]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=500:makeup=1[bedd]",
             f"[bedd]volume='if(gte(t,{its[-1]['out_end']:.2f}),3.0,1)':eval=frame,afade=t=out:st={total - 1.0:.2f}:d=1.0[bed]"]
    inputs = ["-i", str(wd / "base.wav"), "-stream_loop", "-1", "-i", str(audio / "bed.mp3")]
    sfx = []
    for k, t0 in enumerate(changes, 2):
        ms = int(t0 * 1000)
        inputs += ["-i", str(audio / "whoosh.mp3")]
        graph.append(f"[{k}:a]aformat=channel_layouts=stereo:sample_rates=48000,volume=0.45,adelay={ms}|{ms}[s{k}]")
        sfx.append(f"[s{k}]")
    graph.append(f"[vm][bed]{''.join(sfx)}amix=inputs={2 + len(sfx)}:normalize=0:dropout_transition=0,atrim=0:{total:.3f}[mix]")
    raw = wd / "mix_raw.wav"
    B.run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[mix]",
           "-ar", "48000", "-c:a", "pcm_f32le", str(raw)])
    meas = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(raw), "-af", "ebur128", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    gain = -14.0 - float(meas.rsplit("I:", 1)[1].split("LUFS")[0])
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(raw), "-af",
           f"volume={gain:.2f}dB,alimiter=limit=0.79:attack=3:release=60:level=disabled",
           "-ar", "48000", "-c:a", "pcm_s16le", str(wd / "mix.wav")])
    ass = captions(lesson, its)
    fonts = str(BRAND / "fonts").replace("\\", "/").replace(":", "\\:")
    ass_path = str(ass).replace("\\", "/").replace(":", "\\:")
    cta = lesson.renders / "reels_cta.mov"
    fc = (f"[2:v]format=rgba,trim=0:{R.CTA_SECONDS},setpts=PTS-STARTPTS+{hook_end:.3f}/TB[cta];"
          f"[0:v][cta]overlay=0:0:eof_action=pass:enable='between(t,{hook_end:.3f},{hook_end + R.CTA_SECONDS:.3f})'[v1];"
          f"[v1]subtitles='{ass_path}':fontsdir='{fonts}'[v]")
    target = od / "reels.mp4"
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(wd / "base.mp4"), "-i", str(wd / "mix.wav"), "-i", str(cta),
           "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-c:v", "libx264", "-preset", "slow", "-crf", "18",
           "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k",
           "-t", f"{total:.3f}", "-movflags", "+faststart", str(target)])
    print(f"  publicar/reels/reels.mp4 ({total:.1f} s, {len(its)} partes)")
    return target


def run(lesson: Lesson) -> None:
    voices(lesson)
    render(lesson)
    R.cover(lesson)
    R.caption_text(lesson)
