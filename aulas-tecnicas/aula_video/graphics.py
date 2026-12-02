"""Motion graphics (HyperFrames): intro, chapter cards, lower third, callouts, end card.

The templates in graphics/<piece>/index.html are the toolkit design and never change per lesson; the brand
(name, colors, fonts, texts) comes from brand/marca.json through assets/brand.css and assets/brand.js, and each
lesson only supplies variables (texts). Renders land in <lesson>/edit/graphics/ and are re-rendered only when
their variables or the brand change (the variables are stored next to each render).
"""
from __future__ import annotations

import json
import shutil
import subprocess

from aula_video import marca
from aula_video.config import BRAND, FPS, HYPERFRAMES, TEMPLATES, Lesson

PIECES = ("intro", "chapter", "lowerthird", "callout", "cta", "endcard", "reels_cta", "reels_end", "scene")


def sync_assets() -> None:
    """Each HyperFrames project reads its own assets/ folder (generated, not versioned): keep it identical to brand/
    and write brand.css / brand.js from brand/marca.json."""
    css, js = marca.css(), marca.js()
    for piece in PIECES:
        dst = TEMPLATES / piece / "assets"
        (dst / "fonts").mkdir(parents=True, exist_ok=True)
        for src in [*BRAND.glob("*.png"), BRAND / "gsap.min.js", *(BRAND / "fonts").glob("*")]:
            target = dst / ("fonts" if src.parent.name == "fonts" else "") / src.name
            if not target.exists() or target.stat().st_size != src.stat().st_size \
                    or target.stat().st_mtime < src.stat().st_mtime:
                shutil.copy2(src, target)
        for fname, text in (("brand.css", css), ("brand.js", js)):
            f = dst / fname
            if not f.exists() or f.read_text(encoding="utf-8") != text:
                f.write_text(text, encoding="utf-8")


def _texts(given: dict, defaults: dict) -> dict:
    """Lesson texts win; missing ones come from brand/marca.json."""
    return {**{k: v for k, v in defaults.items() if v is not None}, **given}


def pieces(lesson: Lesson) -> list[dict]:
    """Every graphic the lesson needs: (template, output file, variables)."""
    chapters = lesson.get("chapters", [])
    total = len(chapters)
    presenter = lesson.get("presenter", {})
    out = [{"template": "intro", "out": "intro.mp4",
            "vars": {"kicker": lesson.get("kicker", "AULA PRÁTICA"), "title": lesson.get("title"),
                     "subtitle": lesson.get("subtitle", "")}},
           *([] if lesson.get("mode") == "narrated" else  # narrated lessons have no presenter on screen
             [{"template": "lowerthird", "out": "lowerthird.mov",
               "vars": {"name": presenter.get("name", marca.get("apresentador.nome", "")),
                        "role": presenter.get("role", marca.get("apresentador.cargo", marca.name()))}}]),
           # house rule: every video invites to subscribe/like at the START (this card) and at the END (end card)
           {"template": "cta", "out": "cta_start.mov",
            "vars": _texts({k: v for k, v in lesson.get("cta_start", {}).items() if k in ("kicker", "text")},
                           {"kicker": marca.get("convites.inicio_kicker"), "text": marca.get("convites.inicio_texto")})},
           {"template": "endcard", "out": "endcard.mp4",
            "vars": _texts({k: v for k, v in lesson.get("endcard", {}).items()
                            if k in ("thanks", "code", "question", "service")},
                           {"thanks": marca.get("convites.fim_agradecimento"), "code": marca.get("convites.fim_codigo"),
                            "question": marca.get("convites.fim_pergunta"),
                            # optional service line (empty by default = not shown)
                            "service": marca.get("chamada_servico.tela", "")})}]
    for i, ch in enumerate(chapters, 1):
        out.append({"template": "chapter", "out": f"ch{i}.mp4",
                    "vars": {"num": f"{i:02d}", "kicker": f"CAPÍTULO {i} DE {total}", "title": ch["title"],
                             "subtitle": ch.get("subtitle", "")}})
    accent = {"accent": marca.color("destaque")}
    hook = lesson.get("hook", {}).get("callout")
    if hook:
        out.append({"template": "callout", "out": "co_hook.mov", "vars": _texts(hook, accent)})
    for i, co in enumerate(lesson.get("callouts", []), 1):
        out.append({"template": "callout", "out": f"co_{i:02d}.mov",
                    "vars": _texts({k: co[k] for k in ("kicker", "text", "sub", "accent") if k in co}, accent)})
    return out


def render(lesson: Lesson, force: bool = False) -> None:
    render_pieces(lesson, pieces(lesson), force)


def render_pieces(lesson: Lesson, todo: list[dict], force: bool = False) -> None:
    sync_assets()
    lesson.renders.mkdir(parents=True, exist_ok=True)
    for p in todo:
        target = lesson.renders / p["out"]
        vars_file = lesson.renders / f".vars_{p['out']}.json"
        payload = json.dumps(p["vars"], ensure_ascii=False, sort_keys=True)
        sig_file = lesson.renders / f".brand_{p['out']}.sig"
        same_brand = sig_file.exists() and sig_file.read_text(encoding="utf-8") == marca.signature()
        if target.exists() and vars_file.exists() and vars_file.read_text(encoding="utf-8") == payload and same_brand \
                and not force:
            continue
        vars_file.write_text(payload, encoding="utf-8")  # a file keeps curly quotes and accents intact on Windows
        fmt = "mov" if p["out"].endswith(".mov") else "mp4"
        print(f"  render {p['template']} -> {p['out']}", flush=True)
        r = subprocess.run(
            ["npx", "--yes", HYPERFRAMES, "render", "--quiet", "--format", fmt, "--quality", "delivery",
             "--fps", str(FPS), "--variables-file", str(vars_file), "-o", str(target)],
            cwd=TEMPLATES / p["template"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", shell=True)
        if r.returncode != 0 or not target.exists():
            vars_file.unlink(missing_ok=True)
            raise SystemExit(f"HyperFrames render failed for {p['out']}:\n{(r.stdout + r.stderr)[-1500:]}")
        sig_file.write_text(marca.signature(), encoding="utf-8")
