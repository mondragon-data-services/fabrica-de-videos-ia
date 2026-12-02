"""YouTube metadata (sections 25, 56, 57): natural titles, factual descriptions, relevant tags, kids settings.

Sheet overrides (youtube_* columns) always win over generated values. The description embeds an
idempotency marker used to detect an already-uploaded video after a crash.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from kids_story_factory.config import Mode, Settings
from kids_story_factory.models import ContentType, Manifest, StoryInput
from kids_story_factory.profiles import profile_for
from kids_story_factory.story.prompts import PromptError, PromptLibrary

TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
TAGS_MAX_CHARS = 500
PUBLICATION_TO_PRIVACY = {"PRIVATE": "private", "UNLISTED": "unlisted", "PUBLISHED": "public"}


@dataclass
class YouTubeMetadata:
    title: str
    description: str
    tags: list[str]
    category_id: str
    default_language: str
    default_audio_language: str
    privacy_status: str
    made_for_kids: bool
    contains_synthetic_media: bool
    marker: str
    publish_at: str | None = None
    playlist_id: str = ""
    notes: list[str] = field(default_factory=list)
    # What was produced: decides whether made_for_kids must be true (kids) or false (documentary)
    content_type: str = ContentType.KIDS.value

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_api_body(self) -> dict[str, Any]:
        status: dict[str, Any] = {
            "privacyStatus": self.privacy_status,
            "selfDeclaredMadeForKids": self.made_for_kids,
            "containsSyntheticMedia": self.contains_synthetic_media,
            "embeddable": True,
            "license": "youtube",
        }
        if self.publish_at:
            status["publishAt"] = self.publish_at
        return {
            "snippet": {
                "title": self.title,
                "description": self.description,
                "tags": self.tags,
                "categoryId": self.category_id,
                "defaultLanguage": self.default_language,
                "defaultAudioLanguage": self.default_audio_language,
            },
            "status": status,
        }


def _by_language(mapping: dict[str, Any], language: str, default: Any) -> Any:
    base = language.split("-")[0].lower()
    return mapping.get(language) or mapping.get(base) or default


def clean_title(text: str) -> str:
    text = re.sub(r"[<>]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def build_title(script_title: str, suffix: str) -> str:
    title = clean_title(script_title)
    full = f"{title} | {suffix}" if suffix else title
    return full if len(full) <= TITLE_MAX else title[:TITLE_MAX].rstrip()


def limit_tags(tags: list[str]) -> list[str]:
    result, total, seen = [], 0, set()
    for tag in tags:
        tag = re.sub(r"[<>,]", "", tag).strip()
        key = tag.lower()
        if not tag or key in seen:
            continue
        cost = len(tag) + (2 if " " in tag else 0) + (1 if result else 0)
        if total + cost > TAGS_MAX_CHARS:
            break
        result.append(tag)
        seen.add(key)
        total += cost
    return result


def make_marker(manifest: Manifest) -> str:
    return f"ksf:{manifest.story_id}:{manifest.input_hash[:12]}"


def resolve_privacy(story: StoryInput, settings: Settings, notes: list[str]) -> str:
    requested = story.youtube_privacy or PUBLICATION_TO_PRIVACY.get(story.publication_status.upper(), "")
    privacy = requested or settings.youtube.default_privacy
    if settings.mode is not Mode.PRODUCTION and privacy != "private":
        notes.append(f"{settings.mode} mode forces privacy 'private' (requested '{privacy}')")
        privacy = "private"
    if privacy != "private" and not settings.youtube.api_project_verified:
        notes.append("API project not verified by Google: uploads are locked to private; requesting 'private'")
        privacy = "private"
    return privacy


def build_metadata(manifest: Manifest, story: StoryInput, settings: Settings, prompts: PromptLibrary) -> YouTubeMetadata:
    """Title suffix, description template, tags, category, playlist and made_for_kids come from the content
    profile of what was produced (the manifest), so a documentary is never labelled a bedtime story."""
    script = manifest.story_script
    cfg = settings.youtube
    profile = profile_for(settings, manifest.content_type)
    language = story.youtube_language or story.language or cfg.default_language
    notes: list[str] = []
    marker = make_marker(manifest)

    suffix = _by_language(profile.youtube_title_suffix_by_language, language, profile.youtube_title_suffix)
    title = clean_title(story.youtube_title)[:TITLE_MAX] if story.youtube_title else build_title(script.title, suffix)

    if story.youtube_description:
        description = story.youtube_description.strip()
    else:
        attributions = []
        music = manifest.audio.music or {}
        if music.get("attribution_required"):
            attributions.append(music.get("attribution_text") or f"Music: {music.get('file')} ({music.get('license')})")
        for sfx in manifest.audio.sfx:
            if sfx.get("attribution_required"):
                attributions.append(sfx.get("attribution_text") or f"Sound: {sfx.get('file')} ({sfx.get('license')})")
        variables = {
            "logline": script.logline,
            "age_min": story.age_min,
            "age_max": story.age_max,
            "moral": script.moral,
            "character_names": ", ".join(c.name for c in script.characters),
            "ai_disclosure": _by_language(profile.youtube_ai_disclosure_by_language, language,
                                          profile.youtube_ai_disclosure),
            "attributions": "\n".join(attributions),
        }
        base = language.split("-")[0].lower()
        family = profile.prompt("youtube_description")
        template_name = f"{family}_{base}" if f"{family}_{base}" in prompts.specs else family
        try:
            _, description = prompts.render(template_name, variables)
        except PromptError as exc:
            raise ValueError(f"cannot render YouTube description: {exc}") from exc
        description = re.sub(r"\n{3,}", "\n\n", description).strip()
    # Optional (app.service_cta): videos that are not made for kids may also mention your service
    service = settings.app.service_cta.strip()
    if (service and not profile.made_for_kids
            and not any(m in description.lower() for m in settings.app.service_cta_markers)):
        description = f"{description}\n\n{service}"
    description = f"{description}\n\n{marker}"

    if story.youtube_tags:
        tags = [t.strip() for t in story.youtube_tags.split(",")]
    else:
        tags = list(_by_language(profile.youtube_default_tags_by_language, language, profile.youtube_default_tags))
    tags = limit_tags(tags)

    privacy = resolve_privacy(story, settings, notes)
    publish_at = None
    if story.scheduled_at:
        scheduled = story.scheduled_at if story.scheduled_at.tzinfo else story.scheduled_at.replace(tzinfo=UTC)
        if scheduled > datetime.now(UTC):
            if privacy != "private":
                notes.append("scheduled publication requires an initial 'private' upload; privacy set to private")
                privacy = "private"
            publish_at = scheduled.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        else:
            notes.append("scheduled_at is in the past; ignored")
    if publish_at and settings.mode is not Mode.PRODUCTION:
        notes.append(f"{settings.mode} mode never schedules public releases; publishAt dropped")
        publish_at = None

    return YouTubeMetadata(
        title=title, description=description, tags=tags,
        category_id=story.youtube_category_id or profile.youtube_category_id,
        default_language=language, default_audio_language=story.language or language,
        privacy_status=privacy, made_for_kids=profile.made_for_kids,
        contains_synthetic_media=cfg.contains_synthetic_media, marker=marker, publish_at=publish_at,
        playlist_id=story.youtube_playlist_id or profile.youtube_playlist_id, notes=notes,
        content_type=manifest.content_type.value,
    )


def _made_for_kids_errors(meta: YouTubeMetadata) -> list[str]:
    """Both directions matter: a kids story not flagged for kids breaks COPPA; a documentary flagged for kids
    loses comments, notifications and personalised recommendations."""
    if meta.content_type == ContentType.KIDS.value:
        return [] if meta.made_for_kids is True else ["children's channel content must be declared made for kids"]
    return [] if meta.made_for_kids is False else [
        "documentaries are not made for kids and must not be declared made for kids"]


def validate_metadata(meta: YouTubeMetadata) -> list[str]:
    errors = []
    if not meta.title.strip():
        errors.append("title is empty")
    if len(meta.title) > TITLE_MAX:
        errors.append(f"title longer than {TITLE_MAX} characters")
    if re.search(r"[<>]", meta.title + meta.description):
        errors.append("title/description contain '<' or '>'")
    if len(meta.description.encode("utf-8")) > DESCRIPTION_MAX_BYTES:
        errors.append(f"description larger than {DESCRIPTION_MAX_BYTES} bytes")
    if meta.marker not in meta.description:
        errors.append("idempotency marker missing from description")
    if sum(len(t) for t in meta.tags) > TAGS_MAX_CHARS:
        errors.append("tags exceed 500 characters")
    if not meta.category_id.isdigit():
        errors.append("category_id must be numeric")
    if meta.privacy_status not in {"private", "unlisted", "public"}:
        errors.append(f"invalid privacy {meta.privacy_status}")
    if meta.publish_at and meta.privacy_status != "private":
        errors.append("publishAt requires privacyStatus=private")
    if not meta.default_language:
        errors.append("default language missing")
    errors.extend(_made_for_kids_errors(meta))
    words = re.findall(r"\w+", meta.title.lower())
    if words and max(words.count(w) for w in set(words)) > 3:
        errors.append("title looks keyword-stuffed")
    return errors
