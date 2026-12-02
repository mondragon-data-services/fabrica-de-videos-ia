"""Story generation (RF03): structured script + length adjustment after real audio measurement."""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import ValidationError

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, StoryInput, StoryScript
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import profile_for
from kids_story_factory.story.planner import StoryPlan, adjustment_factor, plan_story
from kids_story_factory.story.structured import SchemaValidationError, StructuredOutput, StructuredTextService
from kids_story_factory.story.validator import ScriptValidationReport, validate_script

logger = get_logger(__name__)


class ScriptGenerationError(RuntimeError):
    pass


@dataclass
class GeneratedScript:
    script: StoryScript
    report: ScriptValidationReport
    output: StructuredOutput
    attempts: int
    plan: StoryPlan


class StoryGenerator:
    # Kids prompt names; a documentary uses its profile's variant (profiles.ContentProfile.prompt)
    PROMPT = "story_generation"
    ADJUST_PROMPT = "story_length_adjustment"

    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.structured = StructuredTextService(ctx)

    def _prompt(self, story: StoryInput, name: str) -> str:
        return profile_for(self.ctx.settings, story.content_type).prompt(name)

    def _sfx_ids(self) -> str:
        from kids_story_factory.audio.mixer import AssetLibrary

        library = AssetLibrary.load(self.ctx.settings.path(self.ctx.settings.sfx.library))
        ids = [a.id for a in library.commercial_assets()]
        return ", ".join(ids) if ids else "(none available — always use an empty list)"

    def variables(self, story: StoryInput, plan: StoryPlan) -> dict[str, object]:
        variables = self._base_variables(story, plan)
        if not story.is_kids:
            # Only documentaries get these: the kids variables (and so their rendered prompt) stay identical
            variables.update({
                "audience": story.audience or "general audience",
                "hook": story.hook or "(none given: write your own striking opening)",
                "narrative_structure": story.narrative_structure or "(none given: follow the beats below)",
                "key_facts": story.key_facts or "(none given: use only well-established scientific consensus)",
                "visual_direction": story.visual_direction or "(none given)",
            })
        return variables

    def _base_variables(self, story: StoryInput, plan: StoryPlan) -> dict[str, object]:
        return {
            "language": story.language,
            "title_seed": story.title_seed,
            "theme": story.theme,
            "age_min": story.age_min,
            "age_max": story.age_max,
            "protagonist": story.protagonist,
            "supporting_characters": story.supporting_characters or "none",
            "setting": story.setting,
            "moral": story.moral,
            "music_mood": story.music_mood,
            "target_seconds": round(plan.window.target_seconds),
            "target_words": plan.target_words,
            "min_words": plan.min_words,
            "max_words": plan.max_words,
            "scene_count": plan.scene_count,
            "words_per_scene": plan.words_per_scene,
            "words_per_second": round(plan.words_per_second, 2),
            "beats": plan.beats_text(),
            "sfx_ids": self._sfx_ids(),
        }

    def _parse(self, data: dict[str, object], prompt: str = PROMPT) -> StoryScript:
        try:
            return StoryScript.model_validate(data)
        except ValidationError as exc:
            raise SchemaValidationError(prompt, [str(e["msg"]) for e in exc.errors()]) from exc

    def generate(self, input_data: StoryInput, manifest: Manifest, *, stage: str = "generate_story") -> GeneratedScript:
        plan = plan_story(input_data, self.ctx.settings)
        variables = self.variables(input_data, plan)
        prompt = self._prompt(input_data, self.PROMPT)
        forbidden = self.ctx.styles.forbidden
        feedback: str | None = None
        last_error = ""
        short_fallback: GeneratedScript | None = None
        max_attempts = max(1, self.ctx.settings.story.max_script_attempts)
        for attempt in range(1, max_attempts + 1):
            try:
                output = self.structured.run(prompt, variables, manifest=manifest, stage=stage, feedback=feedback)
                script = self._parse(output.data, prompt)
            except SchemaValidationError as exc:
                last_error = str(exc)
                feedback = "\n".join(f"- {e}" for e in exc.errors[:15])
                log_event(logger, f"script attempt {attempt} invalid JSON/schema: {exc}", story_id=manifest.story_id,
                          stage=stage, attempt=attempt)
                continue
            report = validate_script(script, input_data, plan, self.ctx.settings, forbidden)
            if report.ok:
                generated = GeneratedScript(self.with_subscribe_cta(script, input_data), report, output, attempt, plan)
                too_short = self._too_short(input_data, report, plan)
                if not too_short or attempt == max_attempts:
                    return generated
                # Valid but short: one more try now is far cheaper than narrating it all and rewriting it later
                short_fallback, feedback = generated, too_short
                log_event(logger, f"script attempt {attempt} too short: {too_short}", story_id=manifest.story_id,
                          stage=stage, attempt=attempt)
                continue
            last_error = "; ".join(report.errors)
            feedback = report.feedback()
            log_event(logger, f"script attempt {attempt} failed validation: {last_error}", story_id=manifest.story_id,
                      stage=stage, attempt=attempt)
            if output.cached:
                self.ctx.cache.invalidate("text", output.input_hash, "json")
        if short_fallback is not None:
            # A valid script that is only short never stops production: the duration stage stretches it
            return short_fallback
        raise ScriptGenerationError(f"script generation failed after {max_attempts} attempts: {last_error}")

    @staticmethod
    def _too_short(story: StoryInput, report: ScriptValidationReport, plan: StoryPlan) -> str:
        """Feedback when a documentary script is valid but below the planned words, else "".

        Measured on DOC001 (three real runs): the model wrote ~87% of the words asked for. Caught here it costs
        one more script call; caught after narration it costs a rewrite plus narrating everything again.
        Kids stories keep their established behaviour (the duration stage adjusts them)."""
        if story.is_kids or report.word_count >= plan.min_words:
            return ""
        return (f"- the narration has {report.word_count} words in total but must have at least {plan.min_words} "
                f"(aim for about {plan.target_words}, about {plan.words_per_scene} per scene): expand every scene "
                "with concrete details, comparisons and examples drawn from the producer facts, without new claims")

    def adjust_length(self, input_data: StoryInput, manifest: Manifest, measured_seconds: float,
                      *, stage: str = "duration_adjustment") -> GeneratedScript:
        script = manifest.story_script
        plan = plan_story(input_data, self.ctx.settings)
        factor = adjustment_factor(measured_seconds, plan.window.target_seconds)
        target_words = round(script.word_count * factor)
        variables = {
            "measured_seconds": round(measured_seconds, 1),
            "target_seconds": round(plan.window.target_seconds),
            "min_seconds": round(plan.window.min_seconds),
            "max_seconds": round(plan.window.max_seconds),
            "current_words": script.word_count,
            "factor": factor,
            "target_words": target_words,
            "language": input_data.language,
            "script_json": json.dumps(script.model_dump(mode="json"), ensure_ascii=False),
        }
        if not input_data.is_kids:
            # A documentary may only grow with verified facts
            variables["key_facts"] = input_data.key_facts or "(none given: use only well-established scientific consensus)"
        prompt = self._prompt(input_data, self.ADJUST_PROMPT)
        # Validation window follows the real speaking rate measured from the audio.
        real_wpm = script.word_count / (measured_seconds / 60.0) if measured_seconds > 0 else plan.words_per_minute
        adjusted_plan = StoryPlan(
            window=plan.window, words_per_minute=real_wpm, target_words=target_words,
            min_words=round(plan.window.min_seconds / 60 * real_wpm), max_words=round(plan.window.max_seconds / 60 * real_wpm),
            scene_count=len(script.scenes), words_per_scene=max(15, target_words // max(1, len(script.scenes))),
            beat_allocation=[s.beat for s in script.scenes], beats=plan.beats,
        )
        feedback = None
        last_error = ""
        for attempt in range(1, max(1, self.ctx.settings.story.max_script_attempts) + 1):
            try:
                output = self.structured.run(prompt, variables, manifest=manifest, stage=stage, feedback=feedback)
                new_script = self._parse(output.data, prompt)
            except SchemaValidationError as exc:
                last_error, feedback = str(exc), "\n".join(f"- {e}" for e in exc.errors[:15])
                continue
            report = validate_script(new_script, input_data, adjusted_plan, self.ctx.settings, self.ctx.styles.forbidden)
            if len(new_script.scenes) != len(script.scenes):
                report.errors.append("scene count changed during length adjustment")
            if report.ok:
                log_event(logger, f"script length adjusted x{factor} ({script.word_count} -> {new_script.word_count} words)",
                          story_id=manifest.story_id, stage=stage)
                return GeneratedScript(self.with_subscribe_cta(new_script, input_data), report, output, attempt,
                                       adjusted_plan)
            last_error, feedback = "; ".join(report.errors), report.feedback()
        raise ScriptGenerationError(f"length adjustment failed: {last_error}")

    def with_subscribe_cta(self, script: StoryScript, story: StoryInput) -> StoryScript:
        """Documentaries always end inviting the viewer to subscribe and like, and then saying that this kind of
        video is a service on offer (the service line is optional: documentary.service_cta, empty by default).
        Each sentence is appended only when the closing scene has none yet. Kids stories never get a narrated call to action (made-for-kids content: only a visual card for the
        parents) and never the service line."""
        if story.is_kids:
            return script
        cfg = self.ctx.settings.documentary
        last = script.scenes[-1]
        base = story.language.split("-")[0].lower()
        added = []
        if not any(marker in last.narration.lower() for marker in cfg.subscribe_cta_markers):
            added.append(cfg.subscribe_cta.get(base) or cfg.subscribe_cta.get("pt", ""))
        if not any(marker in last.narration.lower() for marker in self.ctx.settings.app.service_cta_markers):
            added.append(cfg.service_cta.get(base, ""))
        added = [sentence.strip() for sentence in added if sentence.strip()]
        if not added:
            return script
        last.narration = " ".join([last.narration.rstrip(), *added])
        script.ending = " ".join(added)
        return script
