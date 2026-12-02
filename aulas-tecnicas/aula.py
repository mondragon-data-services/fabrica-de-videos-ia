"""Aulas técnicas — uma linha de comando para todo o fluxo das aulas (gravadas e narradas), na sua marca.

    python aula.py new        <lesson folder>          create edit/ and edit/lesson.json from the template
    python aula.py prepare    <lesson folder>          deck images + Scribe transcript + phrases + contact sheets + scan
    python aula.py plan       <lesson folder>          cut list summary and program (hook, intro, chapters, end card)
    python aula.py graphics   <lesson folder> [--force] render the HyperFrames pieces that changed
    python aula.py build      <lesson folder> [stage ...] [--force]   segments base audio captions final
    python aula.py package    <lesson folder>          capa.jpg + youtube.json (after build)
    python aula.py all        <lesson folder>          graphics + build + package
    python aula.py reels      <lesson folder>          Instagram Reels / Shorts cut (lesson.json "reels"): vertical ~60 s

  narrated lessons (lesson.json "mode": "narrated" — AI voice + HyperFrames scenes, no screen recording; STYLE.md §9):
    python aula.py voices     <lesson folder> [--force] ElevenLabs narration per scene (cached) with word timings
    python aula.py preview    <lesson folder> [scene id ...]   snapshots of each scene (layout check, no video)
    python aula.py scenes     <lesson folder> [--force] [scene id ...]   render the HyperFrames scenes that changed
    (plan / graphics / build / package / all work the same; `all` also runs voices + scenes)

  marca (brand/marca.json; logo e fontes em brand/):
    python aula.py marca-audio [--sintetico] [--force]   trilha, vinheta e whoosh da marca (brand/audio/)

Python: o ambiente da fábrica (fabrica/.venv) já tem tudo (numpy, Pillow, requests). FFmpeg e Node.js no PATH.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from aula_video import analyze, audio_marca, build, config, edl, graphics, narrated, package, reels  # noqa: E402


def cmd_new(folder: Path) -> None:
    edit = folder / "edit"
    edit.mkdir(parents=True, exist_ok=True)
    target = edit / "lesson.json"
    if target.exists():
        print(f"  {target} already exists")
        return
    videos = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in (".mp4", ".mov", ".mkv"))
    data = json.loads((config.TOOLKIT / "lesson.template.json").read_text(encoding="utf-8"))
    data["source"] = videos[0] if videos else "<gravacao.mp4>"
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  {target} (source: {data['source']})")


def main(argv: list[str]) -> None:
    if argv[:1] == ["marca-audio"]:
        audio_marca.generate(force="--force" in argv, synthetic_only="--sintetico" in argv)
        return
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, folder = argv[0], Path(argv[1]).resolve()
    rest = [a for a in argv[2:] if not a.startswith("--")]
    force = "--force" in argv
    if cmd == "new":
        cmd_new(folder)
        return
    lesson = config.load(folder)
    if cmd == "prepare":
        analyze.extract_deck(lesson)
        analyze.transcribe(lesson)
        analyze.pack(lesson)
        analyze.sheets(lesson)
        analyze.scan(lesson)
    elif cmd == "plan":
        if build.narrated_mode(lesson):
            items = build.program(lesson)
            for it in items:
                print(f"  {it['out_start']:8.2f}  {it['dur']:6.2f}s  {it.get('scene') or it['file']} {it.get('chapter', '')}")
            print(f"  total {items[-1]['out_end'] / 60:.2f} min, {len(items)} items")
            return
        print(edl.summary(lesson, edl.build(lesson)))
        items = build.program(lesson)
        for it in items:
            if it["kind"] == "gfx" or it.get("hook"):
                print(f"  {it['out_start']:8.2f} {it.get('file') or 'HOOK'} {it.get('chapter', '')}")
        print(f"  total {items[-1]['out_end'] / 60:.2f} min, {len(items)} items")
    elif cmd == "voices":
        narrated.voices(lesson, force)
    elif cmd == "preview":
        narrated.preview_scenes(lesson, rest or None)
    elif cmd == "scenes":
        narrated.render_scenes(lesson, force, rest or None)
    elif cmd == "graphics":
        graphics.render(lesson, force)
    elif cmd == "build":
        build.run_stages(lesson, rest, force)
    elif cmd == "package":
        package.thumbnail(lesson)
        package.youtube_json(lesson)
    elif cmd == "reels":
        reels.run(lesson)
    elif cmd == "all":
        graphics.render(lesson, force)
        if build.narrated_mode(lesson):
            narrated.voices(lesson)
            narrated.render_scenes(lesson, force)
        build.run_stages(lesson, [], force)
        package.thumbnail(lesson)
        package.youtube_json(lesson)
    else:
        raise SystemExit(f"unknown command {cmd!r}\n{__doc__}")


if __name__ == "__main__":
    main(sys.argv[1:])
