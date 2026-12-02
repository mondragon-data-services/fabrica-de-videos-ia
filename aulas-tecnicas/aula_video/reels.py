"""Instagram Reels / YouTube Shorts cut of a lesson — vertical 1080x1920, ~60 s, brand style.

Layout (Instagram safe zone: keep text and faces between y≈250 and y≈1550; the bottom is covered by the caption and
the right edge by the buttons):
  250–390   brand header (icon + brand name + short title); the opening follow card covers it for 3.8 s
  392       gold label chip of the part (O TESTE, O PROBLEMA...)
  410–1010  content panel: app crop (1000x600) or the original slide (1000x558), rounded, shadow
  1040–1230 burned captions, word by word, the spoken word in gold (Reels are watched muted)
  1260–1540 face bubble with the gold ring
Structure: hook clips -> (opening follow card over the header) -> content clips -> end card (follow/like/save).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from aula_video import build as B
from aula_video import edl as E
from aula_video import tools
from aula_video import marca
from aula_video.config import BRAND, FPS, Lesson

RW, RH = 1080, 1920
PANEL_X, PANEL_Y, PANEL_W = 40, 410, 1000
FACE_C, FACE_R = (540, 1400), 140
CAPTION_Y = 1135
END_SECONDS = 4.0
CTA_SECONDS = 3.8


def out_dir(lesson: Lesson) -> Path:
    return lesson.publish / "reels"


def work_dir(lesson: Lesson) -> Path:
    return lesson.parts / "reels"


def panel_height(clip: dict, cfg: dict) -> int:
    if clip.get("view"):
        _, _, w, h = cfg["views"][clip["view"]]
        return round(PANEL_W * h / w)
    return 558  # slides are 1376x768


# ------------------------------------------------------------------------------------------------ imagery
def canvas(lesson: Lesson, label: str, ph: int) -> Path:
    """Vertical navy canvas: header, label chip and the panel's shadow (one PNG per label/panel height)."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    safe = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") or "x"
    p = work_dir(lesson) / f"canvas_{safe}_{ph}.png"
    if p.exists():
        return p
    yy, xx = np.mgrid[0:RH, 0:RW]
    a = np.clip(np.sqrt(((xx - 540) / RW) ** 2 + ((yy - 760) / RH) ** 2) * 1.6, 0, 1)[..., None]
    img = Image.fromarray((np.array(marca.rgb("fundo")) * (1 - a) + np.array(marca.rgb("fundo_escuro")) * a).astype("uint8")).convert("RGBA")
    d = ImageDraw.Draw(img)
    icon = Image.open(BRAND / "icon_gold.png").convert("RGBA")
    icon.thumbnail((64, 55), Image.LANCZOS)
    img.alpha_composite(icon, (60, 262))
    d.text((138, 262), marca.name().upper(), font=ImageFont.truetype(str(marca.font("display")), 44),
           fill=(255, 255, 255))
    d.text((60, 322), lesson.get("reels", {}).get("title", lesson.get("title", "")).upper(),
           font=ImageFont.truetype(str(marca.font("titulo")), 50), fill=marca.rgb("destaque"))
    shadow = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([PANEL_X + 4, PANEL_Y + 14, PANEL_X + PANEL_W + 4, PANEL_Y + ph + 14],
                                             radius=26, fill=(0, 0, 0, 160))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
    img.convert("RGB").save(p)
    return p


def chip(lesson: Lesson, label: str) -> Path:
    """Gold label chip drawn over the panel's top-left corner."""
    from PIL import Image, ImageDraw, ImageFont

    safe = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") or "x"
    p = work_dir(lesson) / f"chip_{safe}.png"
    if p.exists():
        return p
    font = ImageFont.truetype(str(marca.font("titulo")), 38)
    w = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(label, font=font)) + 48
    img = Image.new("RGBA", (w, 56), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, 55], radius=16, fill=marca.rgb("destaque", 255))
    d.text((24, 6), label, font=font, fill=marca.rgb("painel", 255))
    img.save(p)
    return p


def masks(lesson: Lesson) -> dict[str, Path]:
    from PIL import Image, ImageDraw, ImageFilter

    wd = work_dir(lesson)
    out = {}
    for ph in (558, 600):
        p = wd / f"panel_mask_{ph}.png"
        if not p.exists():
            m = Image.new("L", (PANEL_W * 4, ph * 4), 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, PANEL_W * 4 - 1, ph * 4 - 1], radius=88, fill=255)
            m.resize((PANEL_W, ph), Image.LANCZOS).save(p)
        out[f"panel_{ph}"] = p
    face = wd / "face_mask.png"
    if not face.exists():
        m = Image.new("L", (FACE_R * 8, FACE_R * 8), 0)
        ImageDraw.Draw(m).ellipse([0, 0, FACE_R * 8 - 1, FACE_R * 8 - 1], fill=255)
        m.resize((2 * FACE_R, 2 * FACE_R), Image.LANCZOS).save(face)
    ring = wd / "face_ring.png"
    if not ring.exists():
        rr, s = FACE_R + 10, 4
        r = Image.new("RGBA", (2 * rr * s, 2 * rr * s), (0, 0, 0, 0))
        dr = ImageDraw.Draw(r)
        dr.ellipse([0, 0, 2 * rr * s - 1, 2 * rr * s - 1], fill=marca.rgb("destaque", 255))
        inner = 11 * s
        dr.ellipse([inner, inner, 2 * rr * s - 1 - inner, 2 * rr * s - 1 - inner], fill=(0, 0, 0, 0))
        r = r.resize((2 * rr, 2 * rr), Image.LANCZOS)
        sh = Image.new("RGBA", (2 * rr + 40, 2 * rr + 40), (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse([20, 28, 2 * rr + 20, 2 * rr + 28], fill=(0, 0, 0, 120))
        sh = sh.filter(ImageFilter.GaussianBlur(10))
        sh.alpha_composite(r, (20, 20))
        sh.save(ring)
    out.update(face=face, ring=ring)
    return out


# ------------------------------------------------------------------------------------------------ clips
def clips(lesson: Lesson) -> list[dict]:
    cfg = lesson.get("reels", {})
    t, out = 0.0, []
    for i, c in enumerate(cfg.get("clips", [])):
        a, b = map(float, c["src"])
        it = {"idx": i, "src_start": a, "src_end": b, "label": c.get("label", ""), "view": c.get("view"),
              "slide": c.get("slide"), "ph": panel_height(c, cfg), "out_start": t}
        it["frames"] = B.fr(t + (b - a)) - B.fr(t)
        t += b - a
        it["out_end"] = t
        out.append(it)
    return out


def build_clip(lesson: Lesson, it: dict, mk: dict[str, Path]) -> tuple[Path, Path]:
    cfg = lesson.get("reels", {})
    wd = work_dir(lesson)
    v, a = wd / f"clip_{it['idx']:02d}.mp4", wd / f"clip_{it['idx']:02d}.wav"
    n = it["frames"]
    dur = n / FPS
    face = lesson.get("face", {})
    size = int(face.get("size", 258))
    fx, fy = face["positions"][lesson.layouts[E.layout_at(lesson, it["src_start"])].get("face", "A")]
    ph = it["ph"]
    inputs = ["-loop", "1", "-i", str(canvas(lesson, it["label"], ph)),
              "-ss", f"{it['src_start']:.3f}", "-t", f"{dur + 0.2:.3f}", "-i", str(lesson.source),
              "-loop", "1", "-i", str(mk[f"panel_{ph}"]), "-loop", "1", "-i", str(mk["face"]),
              "-loop", "1", "-i", str(mk["ring"]), "-loop", "1", "-i", str(chip(lesson, it["label"]))]
    if it["view"]:
        x, y, w, h = cfg["views"][it["view"]]
        panel = f"[scr]crop={w}:{h}:{x}:{y},scale={PANEL_W}:{ph}:flags=lanczos,format=rgba[pn];"
    else:
        inputs += ["-loop", "1", "-i", str(lesson.deck_dir / f"slide_{int(it['slide']):02d}.png")]
        panel = f"[6:v]scale={PANEL_W}:{ph}:flags=lanczos,format=rgba[pn];[scr]nullsink;"
    d = 2 * FACE_R
    ring_off = FACE_R + 10 + 20
    graph = (f"[1:v]setpts=PTS-STARTPTS,fps={FPS},split=2[scr][f0];" + panel +
             f"[2:v]format=gray[pm];[pn][pm]alphamerge[pnl];"
             f"[f0]crop={size}:{size}:{fx}:{fy},scale={d}:{d}:flags=lanczos,{B.FACE_GRADE},format=rgba[f1];"
             f"[3:v]format=gray[fm];[f1][fm]alphamerge[face];"
             f"[0:v]fps={FPS},format=rgba[bg];[bg][pnl]overlay={PANEL_X}:{PANEL_Y}[o1];"
             f"[o1][5:v]overlay={PANEL_X + 24}:{PANEL_Y - 18}[o2];"
             f"[o2][face]overlay={FACE_C[0] - FACE_R}:{FACE_C[1] - FACE_R}[o3];"
             f"[o3][4:v]overlay={FACE_C[0] - ring_off}:{FACE_C[1] - ring_off},format=yuv420p[out]")
    B.run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", graph, "-map", "[out]",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS),
           "-frames:v", str(n), "-an", str(v)])
    B.run(["ffmpeg", "-hide_banner", "-y", "-ss", f"{it['src_start']:.3f}", "-t", f"{dur:.4f}", "-i", str(lesson.source),
           "-vn", "-af", f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur:.4f},"
                         f"afade=t=in:st=0:d=0.03,afade=t=out:st={max(0, dur - 0.03):.4f}:d=0.03",
           "-c:a", "pcm_s16le", str(a)])
    return v, a


# ------------------------------------------------------------------------------------------------ captions
def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def captions(lesson: Lesson, items: list[dict]) -> Path:
    """Word-by-word burned captions: 1–3 words per line, uppercase, the spoken word in gold."""
    ws = E.words(lesson)
    words = []
    for it in items:
        for w in ws:
            if w["type"] == "word" and it["src_start"] <= w["start"] and w["end"] <= it["src_end"] + 0.05:
                text = re.sub(r"[\"“”]", "", B.fix_text(lesson, w["text"])).upper()  # quotes read as noise on screen
                if text:
                    words.append({"t0": it["out_start"] + w["start"] - it["src_start"],
                                  "t1": it["out_start"] + w["end"] - it["src_start"], "text": text, "clip": it["idx"]})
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
            events.append(f"Dialogue: 0,{ass_time(w['t0'])},{ass_time(t1)},Cap,,0,0,0,,{{\\pos(540,{CAPTION_Y})}}{line}")
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n"
            f"Style: Cap,{marca.font_name('titulo')},92,&H00FFFFFF,&H00FFFFFF,{marca.ass_color('fundo')},"
            "&H96000000,0,0,0,0,100,100,1,0,1,"
            "7,3,5,60,60,0,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    p = work_dir(lesson) / "captions.ass"
    p.write_text(head + "\n".join(events) + "\n", encoding="utf-8")
    return p


def reels_pieces(cfg: dict) -> list[dict]:
    """Opening follow card and end card of the Reels; texts not given in lesson.json "reels" come from marca.json."""
    handle = cfg.get("handle", marca.get("redes.instagram", ""))
    return [
        {"template": "reels_cta", "out": "reels_cta.mov",
         "vars": {"text": cfg.get("cta_start", {}).get("text", marca.get("convites.reels_inicio",
                                                                         "Segue o perfil pra mais aulas assim!"))}},
        {"template": "reels_end", "out": "reels_end.mp4",
         "vars": {"title": cfg.get("end", {}).get("title", marca.get("convites.reels_fim_titulo", "GOSTOU? SEGUE A GENTE")),
                  "handle": handle,
                  "sub": cfg.get("end", {}).get("sub", marca.get("convites.reels_fim_detalhe", ""))}}]


# ------------------------------------------------------------------------------------------------ assemble
def render(lesson: Lesson) -> Path:
    from aula_video import graphics

    cfg = lesson.get("reels", {})
    wd, od = work_dir(lesson), out_dir(lesson)
    wd.mkdir(parents=True, exist_ok=True)
    od.mkdir(parents=True, exist_ok=True)
    graphics.render_pieces(lesson, reels_pieces(cfg))
    items = clips(lesson)
    mk = masks(lesson)
    parts = [build_clip(lesson, it, mk) for it in items]
    end_v, end_a = wd / "end.mp4", wd / "end.wav"
    nend = B.fr(items[-1]["out_end"] + END_SECONDS) - B.fr(items[-1]["out_end"])
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(lesson.renders / "reels_end.mp4"), "-vf",
           f"fps={FPS},scale={RW}:{RH},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
           "-frames:v", str(nend), "-an", str(end_v)])
    B.run(["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t",
           f"{nend / FPS:.4f}", "-c:a", "pcm_s16le", str(end_a)])
    parts.append((end_v, end_a))
    for k, ext in ((0, "mp4"), (1, "wav")):
        (wd / f"list_{ext}.txt").write_text("".join(f"file '{p[k].as_posix()}'\n" for p in parts))
        B.run(["ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", str(wd / f"list_{ext}.txt"),
               "-c", "copy", str(wd / f"base.{ext}")])
    total = items[-1]["out_end"] + nend / FPS
    # audio: same voice chain as the lesson, brand bed a bit more present (Reels), whoosh on each new part
    hook_end = max((it["out_end"] for it in items if it["label"] == items[0]["label"]), default=0.0)
    changes = [it["out_start"] for i, it in enumerate(items) if i and it["label"] != items[i - 1]["label"]]
    from aula_video import audio_marca

    audio_marca.ensure()
    audio = BRAND / "audio"
    clean = tools.denoise(wd / "base.wav", wd / "voice_clean.wav")
    graph = [f"[0:a]{tools.voice_chain(clean)},aformat=channel_layouts=stereo:sample_rates=48000,asplit=2[vk][vm]",
             f"[1:a]aformat=channel_layouts=stereo:sample_rates=48000,atrim=0:{total:.3f},volume=0.30[bedraw]",
             "[bedraw][vk]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=500:makeup=1[bedd]",
             f"[bedd]volume='if(gte(t,{items[-1]['out_end']:.2f}),3.0,1)':eval=frame,"
             f"afade=t=out:st={total - 1.0:.2f}:d=1.0[bed]"]
    inputs = ["-i", str(wd / ("voice_clean.wav" if clean else "base.wav")), "-stream_loop", "-1", "-i", str(audio / "bed.mp3")]
    sfx = []
    for k, t0 in enumerate(changes, 2):
        ms = int(t0 * 1000)
        inputs += ["-i", str(audio / "whoosh.mp3")]
        graph.append(f"[{k}:a]aformat=channel_layouts=stereo:sample_rates=48000,volume=0.45,adelay={ms}|{ms}[s{k}]")
        sfx.append(f"[s{k}]")
    graph.append(f"[vm][bed]{''.join(sfx)}amix=inputs={2 + len(sfx)}:normalize=0:dropout_transition=0,"
                 f"atrim=0:{total:.3f}[mix]")
    raw = wd / "mix_raw.wav"
    B.run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[mix]",
           "-ar", "48000", "-c:a", "pcm_f32le", str(raw)])
    meas = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(raw), "-af", "ebur128", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    gain = -14.0 - float(meas.rsplit("I:", 1)[1].split("LUFS")[0])
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(raw), "-af",
           f"volume={gain:.2f}dB,alimiter=limit=0.79:attack=3:release=60:level=disabled",
           "-ar", "48000", "-c:a", "pcm_s16le", str(wd / "mix.wav")])
    # picture: opening follow card over the header right after the hook, then captions burned LAST
    ass = captions(lesson, items)
    fonts = str(BRAND / "fonts").replace("\\", "/").replace(":", "\\:")
    ass_path = str(ass).replace("\\", "/").replace(":", "\\:")
    cta = lesson.renders / "reels_cta.mov"
    fc = (f"[2:v]format=rgba,trim=0:{CTA_SECONDS},setpts=PTS-STARTPTS+{hook_end:.3f}/TB[cta];"
          f"[0:v][cta]overlay=0:0:eof_action=pass:enable='between(t,{hook_end:.3f},{hook_end + CTA_SECONDS:.3f})'[v1];"
          f"[v1]subtitles='{ass_path}':fontsdir='{fonts}'[v]")
    target = od / "reels.mp4"
    B.run(["ffmpeg", "-hide_banner", "-y", "-i", str(wd / "base.mp4"), "-i", str(wd / "mix.wav"), "-i", str(cta),
           "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-c:v", "libx264", "-preset", "slow", "-crf", "18",
           "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k",
           "-t", f"{total:.3f}", "-movflags", "+faststart", str(target)])
    print(f"  publicar/reels/reels.mp4 ({total:.1f} s, {len(items)} clips)")
    return target


def cover(lesson: Lesson) -> None:
    """Reels cover 1080x1920. The profile grid shows only the centre 1080x1350 (y 285–1635): brand, huge title and
    red pill live there; the deck illustration (no slide text) fills the lower part."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    cfg = lesson.get("reels", {}).get("cover", {})
    thumb = lesson.get("thumbnail", {})
    yy, xx = np.mgrid[0:RH, 0:RW]
    a = np.clip(np.sqrt(((xx - 380) / RW) ** 2 + ((yy - 700) / RH) ** 2) * 1.5, 0, 1)[..., None]
    img = Image.fromarray((np.array(marca.rgb("fundo")) * (1 - a) + np.array(marca.rgb("fundo_escuro")) * a).astype("uint8")).convert("RGBA")
    slide = cfg.get("slide", thumb.get("art_slide", 1))
    art_image = cfg.get("art_image", thumb.get("art_image") if lesson.get("mode") == "narrated" else None)
    # narrated lessons have no deck: the cover uses the illustration made for the lesson (edit/<art_image>)
    art = Image.open(lesson.edit_dir / art_image if art_image else lesson.deck_dir / f"slide_{int(slide):02d}.png").convert("RGB")
    if cfg.get("art_crop", thumb.get("art_crop")):
        art = art.crop(tuple(cfg.get("art_crop", thumb.get("art_crop"))))
    art = art.resize((RW, int(art.height * RW / art.width)), Image.LANCZOS)
    keep = RH - 1190  # the illustration only fills the area below the title and the pill
    if art.height > keep:
        art = art.crop((0, art.height - keep, RW, art.height))
    fade = Image.new("L", art.size, 0)
    fd = ImageDraw.Draw(fade)
    for y in range(art.height):
        fd.line([(0, y), (RW, y)], fill=int(255 * min(1, y / 260)))
    img.paste(art, (0, RH - art.height), fade)
    icon = Image.open(BRAND / "icon_gold.png").convert("RGBA")
    icon.thumbnail((96, 82), Image.LANCZOS)
    img.alpha_composite(icon, (60, 330))
    ImageDraw.Draw(img).text((176, 336), marca.name().upper(),
                             font=ImageFont.truetype(str(marca.font("display")), 56), fill=(255, 255, 255))
    big = ImageFont.truetype(str(marca.font("display")), 170)
    y = 470
    for line in cfg.get("lines", [lesson.get("title", "").upper()]):
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((66, y + 8), line, font=big, fill=(0, 0, 0, 210))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(9)))
        ImageDraw.Draw(img).text((60, y), line, font=big, fill=(255, 255, 255))
        y += 168
    if cfg.get("pill"):
        d = ImageDraw.Draw(img)
        pill = ImageFont.truetype(str(marca.font("titulo")), 80)
        w = int(d.textlength(cfg["pill"], font=pill)) + 90
        d.rounded_rectangle([60, y + 30, 60 + w, y + 150], radius=60, fill=marca.rgb("botao_inscrever"))
        d.text((104, y + 42), cfg["pill"], font=pill, fill=(255, 255, 255))
    out_dir(lesson).mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_dir(lesson) / "capa_reels.jpg", quality=92)
    print("  publicar/reels/capa_reels.jpg")


def caption_text(lesson: Lesson) -> None:
    ig = lesson.get("reels", {}).get("instagram", {})
    if not ig:
        return
    text = ig["caption"].strip() + "\n\n" + " ".join(ig.get("hashtags", []))
    (out_dir(lesson) / "instagram.txt").write_text(
        f"TÍTULO (texto da capa): {ig.get('title', '')}\n\nLEGENDA:\n{text}\n", encoding="utf-8")
    print(f"  publicar/reels/instagram.txt ({len(text)} caracteres, {len(ig.get('hashtags', []))} hashtags)")


def run(lesson: Lesson) -> None:
    if lesson.get("mode") == "narrated":  # no recording: parts are the lesson's illustrations + a short Reels script
        from aula_video import narrated_reels

        narrated_reels.run(lesson)
        return
    render(lesson)
    cover(lesson)
    caption_text(lesson)
