"""Narration QA: transcribe each scene's generated audio and compare it with the script text.

Catches skipped sentences, hallucinated words and badly mispronounced names before publication.
Transcripts are cached by the audio file hash so a re-check never pays twice.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path

from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import Manifest, QualityCheck, StoryInput
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.utils import sha256_parts, tokenize

logger = get_logger(__name__)


def text_similarity(expected: str, heard: str) -> float:
    a, b = tokenize(expected), tokenize(heard)
    if not a and not b:
        return 1.0
    return round(SequenceMatcher(a=a, b=b, autojunk=False).ratio(), 4)


def check_narration_transcripts(ctx: ProductionContext, manifest: Manifest, story: StoryInput) -> QualityCheck:
    cfg = ctx.settings.audio
    critical = cfg.transcript_check_critical
    if not cfg.transcript_check_enabled:
        return QualityCheck(check_type="narration_transcript", status="SKIP", score=1.0, critical=False,
                            details={"reason": "audio.transcript_check_enabled is false"})
    provider = ctx.providers.transcription
    if provider is None:
        return QualityCheck(check_type="narration_transcript", status="SKIP", score=1.0, critical=False,
                            details={"reason": "no transcription provider for the configured TTS"})

    results, low = [], []
    for scene in manifest.story_script.scenes:
        audio = manifest.scene(scene.scene_number).audio
        if audio is None:
            continue
        key = sha256_parts("transcript", cfg.transcript_model_id, audio.file_hash, story.language)
        cached = ctx.cache.get_json("transcript", key)
        if cached is None:
            duration_hours = (audio.duration_seconds or 0) / 3600
            estimate = duration_hours * ctx.settings.pricing.elevenlabs_stt_per_hour
            try:
                ctx.costs.check(manifest, estimate, "narration_transcript")
                cached = call_with_retry(
                    lambda a=audio: provider.transcribe(Path(a.path), model_id=cfg.transcript_model_id,
                                                        language=story.language),
                    ctx.retry_policy, logger=logger, operation="narration transcription", story_id=manifest.story_id)
            except ProviderError as exc:
                hint = (" — enable the 'speech_to_text' permission on the ElevenLabs API key"
                        if exc.status_code in (401, 403) else "")
                return QualityCheck(check_type="narration_transcript", status="WARN", score=0.9, critical=False,
                                    details={"errors": [], "warnings": [f"transcription unavailable: {exc}{hint}"]})
            ctx.costs.record(manifest, stage="narration_transcript", provider=provider.name,
                             model=cfg.transcript_model_id, units=audio.duration_seconds, unit_type="audio_seconds",
                             usd=estimate, request_id=cached.get("request_id"))
            ctx.cache.put_json("transcript", key, cached)
        similarity = text_similarity(scene.narration, cached.get("text", ""))
        entry = {"scene_number": scene.scene_number, "similarity": similarity}
        if similarity < cfg.transcript_min_similarity:
            entry["heard"] = cached.get("text", "")[:400]
            low.append(entry)
        results.append(entry)

    average = round(sum(r["similarity"] for r in results) / max(1, len(results)), 4)
    errors = [f"scene {e['scene_number']}: narration matches script only {e['similarity']:.0%}" for e in low]
    status = "FAIL" if errors and critical else ("WARN" if errors else "PASS")
    return QualityCheck(check_type="narration_transcript", status=status, score=average, critical=critical,
                        details={"errors": errors if critical else [], "warnings": [] if critical else errors,
                                 "min_similarity": cfg.transcript_min_similarity, "scenes": results})
