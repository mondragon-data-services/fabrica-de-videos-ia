"""Pre-production estimates (cost, images, narration quota) shared by the CLI dry-run and the Streamlit app."""

from __future__ import annotations

from dataclasses import dataclass

from kids_story_factory.config import Settings
from kids_story_factory.database import Database
from kids_story_factory.models import StoryInput
from kids_story_factory.story.planner import plan_story


@dataclass(frozen=True)
class StoryEstimate:
    story_id: str
    scene_count: int
    target_words: int
    images: int
    text_calls: int
    tts_characters_sent: int
    quota_characters: int
    usd: float
    exceeds_budget: bool


def billed_characters_per_minute(db: Database | None) -> float | None:
    """Average ElevenLabs characters actually billed per narrated minute in past productions (None if no history)."""
    if db is None:
        return None
    rows = db._query(
        """SELECT u.story_id, SUM(u.units) AS chars FROM api_usage u
           WHERE u.provider = 'elevenlabs' AND u.stage != 'generate_music' AND u.cached = 0
             AND u.units > 0 GROUP BY u.story_id""")
    ratios = []
    for row in rows:
        story = db.get_story(row["story_id"])
        if not story or not story.get("manifest_path"):
            continue
        try:
            import json
            from pathlib import Path

            manifest = json.loads(Path(story["manifest_path"]).read_text(encoding="utf-8"))
            minutes = (manifest.get("audio", {}).get("narration_duration_seconds") or 0) / 60
            regenerations = max(1, sum(1 for e in manifest.get("history", []) if e.get("stage") == "generate_audio"
                                       and e.get("status") == "SUCCESS"))
        except (OSError, ValueError):
            continue
        if minutes > 0:
            ratios.append(row["chars"] / regenerations / minutes)
    return sum(ratios) / len(ratios) if ratios else None


def estimate_story(story: StoryInput, settings: Settings, db: Database | None = None) -> StoryEstimate:
    pricing = settings.pricing
    plan = plan_story(story, settings)
    separator = ";" if ";" in story.supporting_characters else ","
    characters = 1 + len([c for c in story.supporting_characters.split(separator) if c.strip()])
    refs = characters if settings.openai.use_character_references else 0
    images = plan.scene_count + refs + (1 if settings.thumbnail.generate_with_ai else 0)
    tts_chars = int(plan.target_words * 5.8)
    per_minute = billed_characters_per_minute(db)
    quota_chars = int(per_minute * story.duration_minutes * 1.15) if per_minute else tts_chars
    text_calls = 4 + (2 if settings.quality.llm_safety_review else 0)
    text_usd = (text_calls * 3000 * pricing.openai_text_input_per_1m_tokens
                + (plan.target_words * 2.5 + 3000) * pricing.openai_text_output_per_1m_tokens) / 1e6
    image_usd = (plan.scene_count * pricing.image_price(settings.openai.image_quality)
                 + refs * pricing.image_price(settings.openai.reference_quality)
                 + plan.scene_count * min(characters, settings.openai.max_reference_images_per_scene)
                 * pricing.openai_image_reference_input_per_image * (1 if refs else 0)
                 + pricing.image_price(settings.openai.thumbnail_quality))
    tts_usd = (quota_chars if per_minute else tts_chars) / 1000 * pricing.elevenlabs_per_1k_characters
    if settings.providers.music == "elevenlabs":
        # Worst case: no cached track for this mood yet. Music draws on the same ElevenLabs credit pool.
        generation = settings.music.generation
        music_credits = int(generation.estimated_credits_per_minute * generation.track_seconds / 60)
        quota_chars += music_credits
        tts_usd += music_credits / 1000 * pricing.elevenlabs_per_1k_characters
    usd = round(text_usd + image_usd + tts_usd, 4)
    return StoryEstimate(story_id=story.story_id, scene_count=plan.scene_count, target_words=plan.target_words,
                         images=images, text_calls=text_calls, tts_characters_sent=tts_chars,
                         quota_characters=quota_chars, usd=usd, exceeds_budget=usd > settings.budget.max_story_cost_usd)


def elevenlabs_quota(settings: Settings) -> dict[str, object] | None:
    """Remaining ElevenLabs characters (read-only, free endpoint). None when unavailable."""
    import datetime

    import requests

    key = settings.secrets.elevenlabs_api_key
    if settings.providers.tts != "elevenlabs" or key is None:
        return None
    try:
        response = requests.get(f"{settings.elevenlabs.base_url}/v1/user/subscription", timeout=15,
                                headers={"xi-api-key": key.get_secret_value()})
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    data = response.json()
    limit = int(data.get("character_limit") or 0)
    used = int(data.get("character_count") or 0)
    reset = data.get("next_character_count_reset_unix")
    return {"limit": limit, "used": used, "remaining": max(0, limit - used), "tier": data.get("tier", ""),
            "resets_at": datetime.datetime.fromtimestamp(reset) if reset else None}
