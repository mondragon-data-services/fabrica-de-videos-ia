"""Domain models: spreadsheet input, script, bibles, assets and the per-story manifest."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from kids_story_factory.utils import count_words, sha256_json, utc_now_iso


class StoryStatus(StrEnum):
    PENDING = "PENDING"
    VALIDATED = "VALIDATED"
    SCRIPT_GENERATED = "SCRIPT_GENERATED"
    SCRIPT_APPROVED = "SCRIPT_APPROVED"
    VISUAL_BIBLE_CREATED = "VISUAL_BIBLE_CREATED"
    AUDIO_GENERATED = "AUDIO_GENERATED"
    IMAGES_GENERATED = "IMAGES_GENERATED"
    VIDEO_RENDERED = "VIDEO_RENDERED"
    THUMBNAIL_GENERATED = "THUMBNAIL_GENERATED"
    QUALITY_CHECKED = "QUALITY_CHECKED"
    READY_TO_UPLOAD = "READY_TO_UPLOAD"
    UPLOADING = "UPLOADING"
    UPLOADED = "UPLOADED"
    YOUTUBE_PROCESSING = "YOUTUBE_PROCESSING"
    PUBLISHED = "PUBLISHED"
    # Error states
    FAILED = "FAILED"
    RETRY_PENDING = "RETRY_PENDING"
    BLOCKED = "BLOCKED"


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    DURATION_OUT_OF_RANGE = "DURATION_OUT_OF_RANGE"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    SAFETY_BLOCKED = "SAFETY_BLOCKED"
    ORIGINALITY_BLOCKED = "ORIGINALITY_BLOCKED"
    QUALITY_GATE_FAILED = "QUALITY_GATE_FAILED"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    UPLOAD_UNCERTAIN = "UPLOAD_UNCERTAIN"
    YOUTUBE_PROCESSING_FAILED = "YOUTUBE_PROCESSING_FAILED"
    YOUTUBE_QUOTA_EXCEEDED = "YOUTUBE_QUOTA_EXCEEDED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ContentType(StrEnum):
    """What a row produces. Each type has its own sheet tab and its own ContentProfile (profiles.py)."""

    KIDS = "KIDS"
    DOCUMENTARY = "DOCUMENTARY"


# ---------------------------------------------------------------------------
# Spreadsheet input
# ---------------------------------------------------------------------------

CREATIVE_INPUT_FIELDS = (
    "title_seed",
    "theme",
    "age_min",
    "age_max",
    "duration_minutes",
    "protagonist",
    "supporting_characters",
    "setting",
    "moral",
    "language",
    "visual_style",
    "music_mood",
)

# Extra creative fields of non-kids rows. They are hashed ONLY for those rows: adding them to
# CREATIVE_INPUT_FIELDS would change every kids story's hash and rewind unfinished ones to PENDING.
DOCUMENTARY_CREATIVE_FIELDS = (
    "content_type",
    "audience",
    "hook",
    "narrative_structure",
    "key_facts",
    "visual_direction",
)


class StoryInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    story_id: str
    content_type: ContentType = ContentType.KIDS
    title_seed: str
    theme: str
    age_min: int
    age_max: int
    duration_minutes: float
    protagonist: str
    supporting_characters: str = ""
    setting: str
    moral: str
    language: str
    voice_id: str = ""
    visual_style: str = ""
    music_mood: str = ""
    publication_status: str = "PENDING"
    scheduled_at: datetime | None = None

    # Optional YouTube metadata overrides (sheet columns youtube_*)
    youtube_title: str = ""
    youtube_description: str = ""
    youtube_tags: str = ""
    youtube_category_id: str = ""
    youtube_playlist_id: str = ""
    youtube_privacy: str = ""
    youtube_language: str = ""
    approval_mode: str = ""

    # Documentary-only creative direction (sheet tab "Documentarios"); empty on kids rows
    audience: str = ""
    hook: str = ""
    narrative_structure: str = ""
    key_facts: str = ""
    visual_direction: str = ""
    # Which diagrams / motion graphics to draw (Markdown briefs, section "Gráficos"); hashed only when filled
    graphics_direction: str = ""

    row_number: int | None = None

    @property
    def duration_target_seconds(self) -> float:
        return float(self.duration_minutes) * 60.0

    @property
    def is_kids(self) -> bool:
        return self.content_type is ContentType.KIDS

    def creative_hash(self) -> str:
        """Hash of fields that change the creative output (not status/scheduling columns).

        Kids rows hash exactly the fields they always did, so existing manifests keep their hash.
        """
        fields = CREATIVE_INPUT_FIELDS if self.is_kids else CREATIVE_INPUT_FIELDS + DOCUMENTARY_CREATIVE_FIELDS
        values = {field: getattr(self, field) for field in fields}
        if not self.is_kids:
            values["content_type"] = self.content_type.value
            if self.graphics_direction:
                values["graphics_direction"] = self.graphics_direction
        return sha256_json(values)


# ---------------------------------------------------------------------------
# Script (structured story)
# ---------------------------------------------------------------------------

# The allowed beats depend on the content type (profiles.py): the prompt's JSON schema constrains
# what the model may return and story/validator.py checks the sequence, so the field is plain text.


class ScriptCharacter(BaseModel):
    name: str
    role: Literal["protagonist", "supporting"]
    species: str
    short_description: str


class Scene(BaseModel):
    scene_number: int
    beat: str
    purpose: str
    narration: str
    emotion: str
    visual_description: str
    characters: list[str] = Field(default_factory=list)
    environment: str
    composition: str
    sound_effects: list[str] = Field(default_factory=list)
    estimated_duration_seconds: float

    @property
    def word_count(self) -> int:
        return count_words(self.narration)


class StoryScript(BaseModel):
    title: str
    logline: str
    moral: str
    opening: str
    characters: list[ScriptCharacter]
    scenes: list[Scene]
    ending: str

    @property
    def word_count(self) -> int:
        return sum(scene.word_count for scene in self.scenes)

    @property
    def full_narration(self) -> str:
        return "\n\n".join(scene.narration for scene in self.scenes)

    @property
    def protagonist(self) -> ScriptCharacter | None:
        return next((c for c in self.characters if c.role == "protagonist"), self.characters[0] if self.characters else None)


# ---------------------------------------------------------------------------
# Bibles
# ---------------------------------------------------------------------------


class CharacterProfile(BaseModel):
    name: str
    role: Literal["protagonist", "supporting"]
    species: str
    age_appearance: str
    fur: str
    eyes: str
    clothing: str
    body: str
    personality: str
    color_palette: list[str] = Field(default_factory=list)
    visual_signature: list[str] = Field(default_factory=list)

    def to_prompt_text(self) -> str:
        return (
            f"{self.name} ({self.role}): {self.age_appearance} {self.species}. "
            f"Fur/hair/surface: {self.fur}. Eyes: {self.eyes}. Clothing/accessories: {self.clothing}. "
            f"Body: {self.body}. Personality shown in pose: {self.personality}. "
            f"Palette: {', '.join(self.color_palette)}. "
            f"MUST SHOW visual signature: {'; '.join(self.visual_signature)}."
        )


class CharacterBible(BaseModel):
    characters: list[CharacterProfile]

    def get(self, name: str) -> CharacterProfile | None:
        lowered = name.strip().lower()
        return next((c for c in self.characters if c.name.strip().lower() == lowered), None)

    def content_hash(self) -> str:
        return sha256_json(self.model_dump(mode="json"))


class VisualBible(BaseModel):
    style_key: str
    label: str
    art_direction: str
    palette: str
    lighting: str
    composition: str
    lens: str
    depth_of_field: str
    proportions: str
    detail_level: str
    backgrounds: str
    expressions: str
    atmosphere: str
    negative: str
    extra_notes: str = ""
    styles_version: str = "1.0.0"

    def to_prompt_text(self) -> str:
        lines = [
            self.art_direction,
            f"Palette: {self.palette}.",
            f"Lighting: {self.lighting}.",
            f"Composition: {self.composition}.",
            f"Lens: {self.lens}.",
            f"Depth of field: {self.depth_of_field}.",
            f"Proportions: {self.proportions}.",
            f"Detail: {self.detail_level}.",
            f"Backgrounds: {self.backgrounds}.",
            f"Expressions: {self.expressions}.",
            f"Atmosphere: {self.atmosphere}.",
        ]
        if self.extra_notes:
            lines.append(f"Additional art direction: {self.extra_notes}.")
        lines.append(f"Avoid: {self.negative}.")
        return "\n".join(lines)

    def content_hash(self) -> str:
        return sha256_json(self.model_dump(mode="json"))


# ---------------------------------------------------------------------------
# Assets & provider results
# ---------------------------------------------------------------------------


class Asset(BaseModel):
    """Any persisted artifact with full provenance (section 47)."""

    type: str
    path: str
    hash: str
    provider: str
    model: str = ""
    prompt_version: str = ""
    pipeline_version: str = ""
    input_hash: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    size_bytes: int = 0
    request_id: str | None = None
    cached: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class TextResult(BaseModel):
    data: dict[str, Any]
    model: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0
    request_id: str | None = None
    cached: bool = False


class ImageResult(BaseModel):
    image_bytes: bytes
    model: str
    provider: str
    size: str
    quality: str
    request_id: str | None = None
    revised_prompt: str | None = None
    # Real token usage reported by the API (None when the provider does not report it)
    text_input_tokens: int | None = None
    image_input_tokens: int | None = None
    output_tokens: int | None = None


class TTSResult(BaseModel):
    audio_bytes: bytes
    model: str
    provider: str
    voice_id: str
    output_format: str
    characters: int
    request_id: str | None = None
    character_cost: int | None = None
    # Start time (seconds) of every character of `text`, from the /with-timestamps endpoint; None when unavailable
    char_starts: list[float] | None = None


class MusicResult(BaseModel):
    audio_bytes: bytes
    model: str
    provider: str
    output_format: str
    length_ms: int
    request_id: str | None = None
    credit_cost: int | None = None


class ModerationResult(BaseModel):
    flagged: bool
    categories: dict[str, bool] = Field(default_factory=dict)
    scores: dict[str, float] = Field(default_factory=dict)
    provider: str = ""
    model: str = ""


class UploadResult(BaseModel):
    video_id: str
    url: str
    privacy_status: str
    upload_status: str = ""
    uploaded_at: str = Field(default_factory=utc_now_iso)
    raw: dict[str, Any] = Field(default_factory=dict)


class ProcessingStatus(BaseModel):
    video_id: str
    processing_status: str  # processing | succeeded | failed | terminated
    upload_status: str = ""
    privacy_status: str = ""
    failure_reason: str = ""
    rejection_reason: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Manifest (source of truth for one production)
# ---------------------------------------------------------------------------


class ScriptInfo(BaseModel):
    path: str | None = None
    hash: str | None = None
    provider: str = ""
    model: str = ""
    prompt_version: str = ""
    input_hash: str = ""
    generated_at: str | None = None
    attempts: int = 0
    duration_adjustments: int = 0
    approved: bool = False
    approved_by: str = ""
    approved_at: str | None = None
    validation: dict[str, Any] = Field(default_factory=dict)
    data: StoryScript | None = None


class BibleInfo(BaseModel):
    path: str | None = None
    hash: str | None = None
    provider: str = ""
    model: str = ""
    prompt_version: str = ""
    input_hash: str = ""
    generated_at: str | None = None


class SceneAudioInfo(BaseModel):
    path: str
    hash: str
    file_hash: str = ""
    characters: int
    duration_seconds: float
    sample_rate: int = 0
    codec: str = ""
    provider: str
    model: str
    voice_id: str
    output_format: str
    request_id: str | None = None
    cached: bool = False
    validated: bool = False
    validation: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)
    # Start time of every character of the narration (seconds into this scene's audio); None = not available
    char_starts: list[float] | None = None


class SceneImageInfo(BaseModel):
    path: str
    raw_path: str
    prompt: str
    prompt_hash: str
    prompt_version: str
    provider: str
    model: str
    size: str
    quality: str
    width: int
    height: int
    file_hash: str = ""
    request_id: str | None = None
    cached: bool = False
    validated: bool = False
    validation: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class SceneProduction(BaseModel):
    scene_number: int
    status: str = "PENDING"
    audio: SceneAudioInfo | None = None
    image: SceneImageInfo | None = None
    timeline: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class AudioInfo(BaseModel):
    narration_path: str | None = None
    narration_duration_seconds: float | None = None
    mix_path: str | None = None
    mix_duration_seconds: float | None = None
    music: dict[str, Any] | None = None
    sfx: list[dict[str, Any]] = Field(default_factory=list)
    duration_check: dict[str, Any] = Field(default_factory=dict)
    total_characters: int = 0
    validated: bool = False


class MotionGraphicsInfo(BaseModel):
    """On-screen graphics planned for the HyperFrames render (documentaries: AI-planned, fact-checked overlays)."""
    overlays: list[dict[str, Any]] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    # Overlays the validator removed, with the reason (an unverified number, a phrase not in the narration...)
    dropped: list[dict[str, Any]] = Field(default_factory=list)
    input_hash: str | None = None
    provider: str = ""
    model: str = ""
    prompt_version: str = ""
    generated_at: str | None = None


class VideoInfo(BaseModel):
    path: str | None = None
    render_hash: str | None = None
    file_hash: str | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    size_bytes: int | None = None
    rendered_at: str | None = None
    validated: bool = False
    validation: dict[str, Any] = Field(default_factory=dict)
    # "hyperframes" or "ffmpeg" (the fallback records why in validation["engine_fallback"])
    engine: str = "ffmpeg"
    # HyperFrames CLI this video was rendered with; the story keeps it on every later re-render (None = legacy)
    package: str | None = None


class ThumbnailInfo(BaseModel):
    path: str | None = None
    raw_path: str | None = None
    prompt: str | None = None
    prompt_hash: str | None = None
    provider: str = ""
    model: str = ""
    source: str = ""  # ai | scene_image
    width: int | None = None
    height: int | None = None
    size_bytes: int | None = None
    created_at: str | None = None
    validated: bool = False
    validation: dict[str, Any] = Field(default_factory=dict)


class YouTubeInfo(BaseModel):
    upload_state: str = "NOT_STARTED"  # NOT_STARTED | UPLOADING | UPLOADED | PROCESSED | FAILED
    marker: str | None = None
    video_id: str | None = None
    url: str | None = None
    privacy_status: str | None = None
    publish_at: str | None = None
    upload_status: str | None = None
    processing_status: str | None = None
    failure_reason: str | None = None
    thumbnail_set: bool = False
    playlist_item_added: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    upload_started_at: str | None = None
    uploaded_at: str | None = None
    last_checked_at: str | None = None


class QualityCheck(BaseModel):
    check_type: str
    status: Literal["PASS", "WARN", "FAIL", "SKIP"]
    score: float = 1.0
    critical: bool = True
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class QualityInfo(BaseModel):
    checks: list[QualityCheck] = Field(default_factory=list)
    score: float | None = None
    passed: bool | None = None
    blocked_reasons: list[str] = Field(default_factory=list)
    checked_at: str | None = None


class CostItem(BaseModel):
    stage: str
    provider: str
    model: str = ""
    units: float = 0
    unit_type: str = ""
    usd: float = 0.0
    estimated: bool = True
    at: str = Field(default_factory=utc_now_iso)


class CostInfo(BaseModel):
    total_usd: float = 0.0
    items: list[CostItem] = Field(default_factory=list)

    def add(self, item: CostItem) -> None:
        self.items.append(item)
        self.total_usd = round(sum(i.usd for i in self.items), 6)


class StageEvent(BaseModel):
    stage: str
    status: str
    started_at: str
    finished_at: str | None = None
    duration_ms: int | None = None
    error: str | None = None


class Approval(BaseModel):
    approved: bool = False
    approved_by: str = ""
    approved_at: str | None = None
    notes: str = ""


class Manifest(BaseModel):
    story_id: str
    # Manifests written before documentaries existed have no field and are kids stories
    content_type: ContentType = ContentType.KIDS
    pipeline_version: str
    prompt_version: str
    status: StoryStatus = StoryStatus.PENDING
    status_before_error: StoryStatus | None = None
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = 0
    title: str = ""
    language: str = ""
    target_age: dict[str, int] = Field(default_factory=dict)
    duration_target_seconds: float = 0
    input: dict[str, Any] = Field(default_factory=dict)
    input_hash: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    started_at: str | None = None
    completed_at: str | None = None
    script: ScriptInfo = Field(default_factory=ScriptInfo)
    character_bible: BibleInfo = Field(default_factory=BibleInfo)
    characters: list[CharacterProfile] = Field(default_factory=list)
    visual_bible: VisualBible | None = None
    visual_bible_info: BibleInfo = Field(default_factory=BibleInfo)
    character_references: list[dict[str, Any]] = Field(default_factory=list)
    scenes: list[SceneProduction] = Field(default_factory=list)
    audio: AudioInfo = Field(default_factory=AudioInfo)
    images: list[dict[str, Any]] = Field(default_factory=list)
    video: VideoInfo = Field(default_factory=VideoInfo)
    motion_graphics: MotionGraphicsInfo = Field(default_factory=MotionGraphicsInfo)
    thumbnail: ThumbnailInfo = Field(default_factory=ThumbnailInfo)
    youtube: YouTubeInfo = Field(default_factory=YouTubeInfo)
    quality: QualityInfo = Field(default_factory=QualityInfo)
    approval: Approval = Field(default_factory=Approval)
    cost: CostInfo = Field(default_factory=CostInfo)
    history: list[StageEvent] = Field(default_factory=list)

    def scene(self, scene_number: int) -> SceneProduction:
        for production in self.scenes:
            if production.scene_number == scene_number:
                return production
        production = SceneProduction(scene_number=scene_number)
        self.scenes.append(production)
        self.scenes.sort(key=lambda s: s.scene_number)
        return production

    @property
    def story_script(self) -> StoryScript:
        if self.script.data is None:
            raise RuntimeError(f"story {self.story_id}: script not generated yet")
        return self.script.data

    @property
    def character_bible_model(self) -> CharacterBible:
        return CharacterBible(characters=self.characters)
