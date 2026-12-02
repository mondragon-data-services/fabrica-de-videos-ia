"""YouTube package: brand thumbnail (capa.jpg) and youtube.json read by the app's "Aulas técnicas" page."""
from __future__ import annotations

import json

from aula_video import marca
from aula_video.config import BRAND, Lesson


def thumbnail(lesson: Lesson) -> None:
    """Navy brand canvas on the left (gold kicker, huge white title, red pill, brand logo), deck illustration fading in
    on the right. 1280x720, the size YouTube recommends."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    cfg = lesson.get("thumbnail", {})
    W, H = 1280, 720
    yy, xx = np.mgrid[0:H, 0:W]
    a = np.clip(np.sqrt(((xx - 380) / W) ** 2 + ((yy - 300) / H) ** 2) * 1.3, 0, 1)[..., None]
    bg = Image.fromarray((np.array(marca.rgb("fundo")) * (1 - a) + np.array(marca.rgb("fundo_escuro")) * a).astype("uint8")).convert("RGBA")
    art_slide, art_image = cfg.get("art_slide"), cfg.get("art_image")
    if art_slide or art_image:
        # a deck slide (recorded lessons) or an image made for the lesson (narrated lessons: edit/<art_image>)
        src = lesson.deck_dir / f"slide_{int(art_slide):02d}.png" if art_slide else lesson.edit_dir / art_image
        art = Image.open(src).convert("RGB")
        if cfg.get("art_crop"):
            art = art.crop(tuple(cfg["art_crop"]))  # only the illustration: no slide text, no watermark
        art = art.resize((int(art.width * H / art.height), H), Image.LANCZOS)
        mask = Image.new("L", art.size, 0)
        md = ImageDraw.Draw(mask)
        for x in range(art.width):
            md.line([(x, 0), (x, art.height)], fill=int(255 * min(1, x / 220)))
        bg.paste(art, (W - art.width, 0), mask)

    def shadow(xy, text, font, fill):  # noqa: ANN001
        sh = Image.new("RGBA", bg.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((xy[0] + 3, xy[1] + 5), text, font=font, fill=(0, 0, 0, 200))
        bg.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
        ImageDraw.Draw(bg).text(xy, text, font=font, fill=fill)

    shadow((58, 60), cfg.get("kicker", ""), ImageFont.truetype(str(marca.font("titulo")), 64), marca.rgb("destaque"))
    big = ImageFont.truetype(str(marca.font("display")), 150)
    shadow((52, 120), cfg.get("line1", ""), big, (255, 255, 255))
    shadow((52, 262), cfg.get("line2", ""), big, (255, 255, 255))
    if cfg.get("pill"):
        d = ImageDraw.Draw(bg)
        pill = ImageFont.truetype(str(marca.font("titulo")), 58)
        width = int(d.textlength(cfg["pill"], font=pill)) + 76
        d.rounded_rectangle([58, 440, 58 + width, 532], radius=46, fill=marca.rgb("botao_inscrever"))
        d.text((96, 452), cfg["pill"], font=pill, fill=(255, 255, 255))
    logo = Image.open(BRAND / "logo_full.png").convert("RGBA")
    logo.thumbnail((230, 130), Image.LANCZOS)
    bg.alpha_composite(logo, (62, H - logo.height - 34))
    lesson.publish.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(lesson.publish / "capa.jpg", quality=92)
    print("  publicar/capa.jpg")


def ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"


def youtube_json(lesson: Lesson) -> None:
    yt = lesson.get("youtube", {})
    chapters = json.loads((lesson.parts / "chapters.json").read_text(encoding="utf-8"))
    package = {"title": yt["title"], "description": yt["description"], "tags": yt.get("tags", []),
               "video": "aula.mp4", "thumbnail": "capa.jpg", "captions": "legendas.pt-BR.srt",
               "chapters": [{"start": ts(c["start"]), "title": c["title"]} for c in chapters]}
    if lesson.get("mode") == "narrated":  # synthetic voice: the upload declares it to YouTube (containsSyntheticMedia)
        package["contains_synthetic_media"] = True
    (lesson.publish / "youtube.json").write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    if "LINK_DO_GITHUB" in yt["description"]:
        print("  ⚠ a descrição ainda tem LINK_DO_GITHUB — troque pelo link do repositório antes de publicar")
    print(f"  publicar/youtube.json ({len(chapters)} chapters)")
