"""Visual consistency checks (section 13): the canonical Character Bible and signature traits reach every
scene prompt, reference sheets are used, sizes are uniform and no scene's palette is a wild outlier."""

from __future__ import annotations

import statistics
from pathlib import Path

from PIL import Image, ImageStat

from kids_story_factory.models import Manifest, QualityCheck


def _mean_color(path: Path) -> tuple[float, float, float] | None:
    try:
        with Image.open(path) as image:
            small = image.convert("RGB").resize((64, 36))
            r, g, b = ImageStat.Stat(small).mean
            return r, g, b
    except OSError:
        return None


def check_visual_consistency(manifest: Manifest, *, references_enabled: bool) -> QualityCheck:
    script = manifest.story_script
    bible = manifest.character_bible_model
    errors: list[str] = []
    warnings: list[str] = []
    sizes = set()
    colors: dict[int, tuple[float, float, float]] = {}
    reference_names = {entry["name"] for entry in manifest.character_references}

    for scene in script.scenes:
        image = manifest.scene(scene.scene_number).image
        if image is None:
            errors.append(f"scene {scene.scene_number}: no image")
            continue
        sizes.add((image.width, image.height))
        for name in scene.characters:
            profile = bible.get(name)
            if profile is None:
                errors.append(f"scene {scene.scene_number}: '{name}' missing from character bible")
                continue
            if profile.to_prompt_text() not in image.prompt:
                errors.append(f"scene {scene.scene_number}: prompt does not contain canonical description of {name}")
            for trait in profile.visual_signature:
                if trait not in image.prompt:
                    errors.append(f"scene {scene.scene_number}: signature '{trait}' of {name} missing from prompt")
            if references_enabled and name in reference_names:
                used = image.validation.get("reference_characters", [])
                if name not in used:
                    warnings.append(f"scene {scene.scene_number}: reference sheet of {name} not used")
        if manifest.visual_bible and manifest.visual_bible.art_direction not in image.prompt:
            errors.append(f"scene {scene.scene_number}: visual bible missing from prompt")
        color = _mean_color(Path(image.path))
        if color:
            colors[scene.scene_number] = color

    if len(sizes) > 1:
        errors.append(f"scene images have different sizes: {sorted(sizes)}")
    if len(colors) >= 4:
        for channel in range(3):
            values = [c[channel] for c in colors.values()]
            mean, stdev = statistics.mean(values), statistics.pstdev(values)
            for number, color in colors.items():
                if stdev > 0 and abs(color[channel] - mean) > 2.5 * stdev and abs(color[channel] - mean) > 60:
                    warnings.append(f"scene {number}: color balance is an outlier versus the rest of the story")
                    break
    score = max(0.0, 1.0 - 0.25 * len(errors) - 0.03 * len(warnings))
    return QualityCheck(check_type="visual_consistency", status="FAIL" if errors else ("WARN" if warnings else "PASS"),
                        score=round(score, 3), critical=True,
                        details={"errors": errors, "warnings": sorted(set(warnings)), "scenes": len(script.scenes)})
