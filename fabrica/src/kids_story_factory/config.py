"""Typed configuration loaded from config/*.yaml + environment (.env).

Precedence (lowest -> highest): settings.yaml, modes.<MODE> overlay, explicit
overrides passed by code/CLI, mode safety rules (which can only make things safer).
Secrets only ever come from the environment.
"""

from __future__ import annotations

import copy
import os
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from kids_story_factory import PIPELINE_VERSION
from kids_story_factory.cofre import carregar_do_cofre


class Mode(StrEnum):
    DEV = "DEV"
    STAGING = "STAGING"
    PRODUCTION = "PRODUCTION"


class ApprovalMode(StrEnum):
    AUTO = "AUTO"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"


class _Cfg(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCfg(_Cfg):
    name: str = "kids_story_video_factory"
    version: str = PIPELINE_VERSION


class PathsCfg(_Cfg):
    input: str = "input/stories.xlsx"
    database: str = "data/database.sqlite"
    manifests: str = "data/manifests"
    output: str = "output"
    cache: str = "cache"
    logs: str = "logs"
    assets: str = "assets"
    secrets: str = "secrets"


class StoryCfg(_Cfg):
    default_language: str = "pt-BR"
    min_duration_minutes: float = 1
    max_duration_minutes: float = 30
    duration_tolerance_ratio: float = 0.09375
    duration_tolerance_min_seconds: float = 15
    seconds_per_scene: float = 32
    min_scenes: int = 3
    max_scenes: int = 36
    max_script_attempts: int = 3
    max_duration_adjustments: int = 2
    words_per_minute: dict[str, float] = Field(default_factory=lambda: {"default": 130})

    def wpm_for(self, language: str) -> float:
        return wpm_lookup(self.words_per_minute, language)


def wpm_lookup(table: dict[str, float], language: str, fallback: float = 130) -> float:
    """Exact language, then same base language (pt-PT -> pt-BR), then 'default'."""
    if language in table:
        return table[language]
    base = language.split("-")[0]
    for key, value in table.items():
        if key.split("-")[0] == base:
            return value
    return table.get("default", fallback)


class ProvidersCfg(_Cfg):
    text: Literal["openai", "mock"] = "openai"
    image: Literal["openai", "mock"] = "openai"
    tts: Literal["elevenlabs", "mock"] = "elevenlabs"
    # library = only the licensed files in music.library; elevenlabs/mock = generate a track per mood or story
    music: Literal["elevenlabs", "library", "mock"] = "library"
    youtube: Literal["youtube", "mock"] = "youtube"
    instagram: Literal["instagram", "mock"] = "instagram"
    moderation: Literal["openai", "mock", "none"] = "openai"


class OpenAICfg(_Cfg):
    text_model: str
    image_model: str
    image_edit_model: str = ""
    moderation_model: str = "omni-moderation-latest"
    image_size: str = "1536x1024"
    thumbnail_size: str = "1536x1024"
    image_quality: str = "medium"
    thumbnail_quality: str = "high"
    image_output_format: str = "png"
    use_character_references: bool = False
    reference_size: str = "1536x1024"
    reference_quality: str = "high"
    max_reference_images_per_scene: int = 4
    timeout_seconds: float = 300
    max_output_tokens: int = 16000

    @field_validator("image_size", "thumbnail_size", "reference_size")
    @classmethod
    def _valid_size(cls, value: str) -> str:
        try:
            width, height = (int(x) for x in value.lower().split("x"))
        except ValueError as exc:
            raise ValueError(f"image size must look like 1920x1088, got {value!r}") from exc
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid image size {value!r}")
        return value

    @property
    def edit_model(self) -> str:
        return self.image_edit_model or self.image_model

    @field_validator("text_model", "image_model")
    @classmethod
    def _no_placeholder(cls, value: str) -> str:
        if not value or value.startswith("<"):
            raise ValueError("model id must be configured in config/settings.yaml (placeholder found)")
        return value


class VoiceSettingsCfg(_Cfg):
    stability: float = 0.5
    similarity_boost: float = 0.75
    style: float = 0.0
    use_speaker_boost: bool = True
    speed: float = 1.0


class NarratorCfg(_Cfg):
    """One narrator voice: its measured pace and how much its audio is sped up after it is generated.

    eleven_v3 ignores voice_settings.speed (measured 2026-10-11: the same text came out in 22.4 s, 25.4 s and
    23.4 s at 1.0, 1.1 and 1.2), so a faster narrator is made with FFmpeg's atempo: same pitch, shorter audio, and
    the per-character timings divided by the same factor so captions stay on the word."""

    name: str = ""
    tempo: float = Field(default=1.0, ge=0.8, le=1.3)
    # the voice's natural pace at tempo 1.0; the script is sized with words_per_minute x tempo
    words_per_minute: float | None = None


class ElevenLabsCfg(_Cfg):
    base_url: str = "https://api.elevenlabs.io"
    model_id: str
    voice_id: str = ""
    output_format: str = "mp3_44100_128"
    expected_sample_rate: int = 44100
    timeout_seconds: float = 180
    max_characters_per_request: int = 9000
    use_request_stitching: bool = True
    # Models that accept `language_code` (eleven_multilingual_v2 does not)
    language_code_models: list[str] = Field(
        default_factory=lambda: ["eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_v3"]
    )
    # Models that reject previous_text/next_text (verified: eleven_v3 returns 400 unsupported_model)
    stitching_unsupported_models: list[str] = Field(default_factory=lambda: ["eleven_v3"])
    voice_settings: VoiceSettingsCfg = Field(default_factory=VoiceSettingsCfg)
    # per-voice pace and tempo, by voice id (a voice that is not listed is used exactly as generated)
    voices: dict[str, NarratorCfg] = Field(default_factory=dict)
    # POST /with-timestamps (same price): per-character timings let captions and motion graphics land on the
    # exact word. Verified with eleven_v3 on 2026-09-25. Cached narration from before has no timings and falls
    # back to proportional timing.
    word_timestamps: bool = True

    def supports_stitching(self, model_id: str) -> bool:
        return self.use_request_stitching and model_id not in self.stitching_unsupported_models


class AudioCfg(_Cfg):
    scene_lead_in_seconds: float = 0.6
    scene_tail_seconds: float = 1.1
    loudness_target_lufs: float = -16
    true_peak_db: float = -1.5
    music_volume_db: float = -24
    music_fade_in_seconds: float = 3.0
    music_fade_out_seconds: float = 5.0
    music_ducking: bool = True
    sfx_volume_db: float = -20
    clipping_threshold_db: float = -0.05
    max_clipped_sample_ratio: float = 0.001
    scene_duration_tolerance_ratio: float = 0.6
    # Narration QA: transcribe each scene (ElevenLabs Scribe) and compare with the script text
    transcript_check_enabled: bool = False
    transcript_model_id: str = "scribe_v2"
    transcript_min_similarity: float = 0.85
    transcript_check_critical: bool = False


class MusicGenerationCfg(_Cfg):
    """Eleven Music (POST /v1/music): an instrumental bed generated once and looped under the narration."""

    model_id: str = "music_v2_5"
    output_format: str = "mp3_44100_128"
    # mood = one track per music_mood, reused by every story with that mood; story = one track per story
    scope: Literal["mood", "story"] = "mood"
    track_seconds: float = 90
    force_instrumental: bool = True
    timeout_seconds: float = 300
    # Budget pre-check only; the recorded cost uses the "character-cost" header when the API sends it
    estimated_credits_per_minute: float = 900
    license: str = "Generated with ElevenLabs Eleven Music on the account's paid API plan (ElevenLabs Terms)"
    commercial_use: bool = True
    prompt_template: str = (
        "Instrumental background music for a children's animated story video (ages {age_min}-{age_max}). "
        "Mood: {mood}. {context}Warm, simple and friendly melody, no vocals, no lyrics, no sudden loud hits, "
        "steady energy from start to end so it can loop softly under a narrator's voice."
    )
    story_context_template: str = "The story is about: {theme}. Setting: {setting}. "
    mood_descriptions: dict[str, str] = Field(default_factory=dict)

    def describe_mood(self, mood: str) -> str:
        key = (mood or "calm").strip().lower()
        return self.mood_descriptions.get(key, key)


class MusicCfg(_Cfg):
    library: str = "assets/music/library.json"
    required: bool = False
    # Every bed (library or generated) is looped with this crossfade and normalized to music_loudness_lufs,
    # so audio.music_volume_db means the same thing for any track
    loop_crossfade_seconds: float = 4.0
    music_loudness_lufs: float = -18
    generation: MusicGenerationCfg = Field(default_factory=MusicGenerationCfg)


class SfxCfg(_Cfg):
    library: str = "assets/sfx/library.json"
    enabled: bool = True
    max_per_scene: int = 1


class VideoCfg(_Cfg):
    width: int = 1920
    height: int = 1080
    fps: int = 30
    video_codec: str = "libx264"
    audio_codec: str = "aac"
    pixel_format: str = "yuv420p"
    preset: str = "medium"
    crf: int = 18
    max_bitrate: str = "12M"
    buffer_size: str = "24M"
    audio_bitrate: str = "192k"
    audio_sample_rate: int = 48000
    transition: Literal["crossfade", "fade", "none"] = "crossfade"
    transition_seconds: float = 0.8
    fade_in_seconds: float = 1.0
    fade_out_seconds: float = 1.5
    max_zoom: float = 1.12
    pan_zoom: float = 1.10
    supersample: int = 2
    motion_sequence: list[str] = Field(
        default_factory=lambda: ["slow_zoom_in", "pan_right", "slow_zoom_out", "pan_left", "vertical_up"]
    )
    ffmpeg_timeout_seconds: float = 7200
    duration_tolerance_seconds: float = 0.5
    # hyperframes: HTML motion-graphics render (captions, data overlays, particles) on the same timeline and mix
    # ffmpeg: the original Ken Burns render, also the automatic fallback when HyperFrames fails
    engine: Literal["hyperframes", "ffmpeg"] = "hyperframes"


class HyperFramesProfileCfg(_Cfg):
    """What each content type gets on screen."""
    captions: bool = True
    progress_bar: bool = True
    data_overlays: bool = True
    particles: bool = False
    title_card: bool = False
    end_card: bool = False
    caption_max_chars: int = 42
    accent_color: str = "#ffd400"
    # Subscribe/like call to action (project default: every video). viewer = animated button after the hook and at the
    # end; parents = a calm end card line for the parents (made-for-kids content); none = off
    subscribe_cta: Literal["viewer", "parents", "none"] = "viewer"


class HyperFramesCfg(_Cfg):
    # Pinned CLI for NEW videos; bump deliberately after `npx hyperframes@latest upgrade --check`. Each story keeps
    # the version it was first rendered with (VideoInfo.package), so a bump never re-renders or restyles old videos.
    package: str = "hyperframes@0.8.94"
    # version of every video rendered before per-story pinning existed (2026-09-30): those stories keep it forever
    legacy_package: str = "hyperframes@0.8.77"
    npx: str = "npx"
    quality: Literal["draft", "standard", "delivery"] = "delivery"
    check_before_render: bool = True
    render_timeout_seconds: float = 7200
    fallback_to_ffmpeg: bool = True
    # GSAP runtime; empty = the copy shipped inside the package (the render never depends on a CDN)
    gsap_file: str = ""
    kids: HyperFramesProfileCfg = Field(default_factory=lambda: HyperFramesProfileCfg(
        captions=False, progress_bar=False, data_overlays=False, particles=True, title_card=True, end_card=True,
        accent_color="#ffe9a8", subscribe_cta="parents"))
    documentary: HyperFramesProfileCfg = Field(default_factory=HyperFramesProfileCfg)


class ThumbnailCfg(_Cfg):
    width: int = 1280
    height: int = 720
    generate_with_ai: bool = True
    title_mode: Literal["ai", "overlay", "none"] = "overlay"
    verify_title_text: bool = True
    title_max_attempts: int = 3
    fallback_to_overlay: bool = True
    title_max_lines: int = 3
    overlay_title: bool = True
    max_title_words: int = 7
    font_file: str = "assets/fonts/thumbnail.ttf"
    max_file_bytes: int = 2_000_000
    min_contrast_stddev: float = 35


class QualityCfg(_Cfg):
    min_score: float = 0.85
    llm_safety_review: bool = True
    originality_max_similarity: float = 0.80
    image_min_stddev: float = 10.0
    forbidden_style_check: bool = True
    safety_terms_file: str = "config/safety.yaml"


class YouTubeCfg(_Cfg):
    default_privacy: Literal["private", "unlisted", "public"] = "private"
    category_id: str = "22"
    made_for_kids: bool = True
    contains_synthetic_media: bool = True
    default_language: str = "pt-BR"
    playlist_id: str = ""
    api_project_verified: bool = False
    # upload: videos.insert/thumbnails.set · readonly: videos.list polling · force-ssl: playlistItems.insert
    scopes: list[str] = Field(default_factory=lambda: [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
        "https://www.googleapis.com/auth/youtube.force-ssl",
    ])
    token_path: str = "secrets/youtube_token.json"
    client_secrets_file: str = "secrets/client_secret.json"
    chunk_size_mb: int = 8
    processing_poll_seconds: float = 30
    processing_timeout_minutes: float = 180
    title_suffix: str = ""
    title_suffix_by_language: dict[str, str] = Field(default_factory=dict)
    ai_disclosure: str = ""
    ai_disclosure_by_language: dict[str, str] = Field(default_factory=dict)
    default_tags: list[str] = Field(default_factory=list)
    default_tags_by_language: dict[str, list[str]] = Field(default_factory=dict)


class InstagramCfg(_Cfg):
    """Instagram Reels of the channel's profile, published from the app.

    Uses the Instagram API with Facebook Login: it is the only official flow that takes a local file (resumable
    upload to rupload.facebook.com). With Instagram Login the video would have to sit on a public URL first.
    Needs a professional Instagram account linked to a Facebook Page and a Page access token (see docs/instagram.md).
    """

    # the only profile the app accepts a token for (without @); empty = the single profile the token reaches
    username: str = ""
    graph_host: str = "https://graph.facebook.com"
    upload_host: str = "https://rupload.facebook.com"
    api_version: str = "v25.0"
    token_path: str = "secrets/instagram_token.json"
    share_to_feed: bool = True
    # project default: every video invites to like and follow; added at the end of a caption that does not yet
    caption_footer: str = "👍 Curtiu? Deixe o seu like e siga o perfil para não perder os próximos vídeos!"
    follow_markers: list[str] = Field(default_factory=lambda: ["segue", "siga", "seguir", "follow"])
    # optional call to your own service at the end of the caption (empty = off); added only when the text has
    # none of app.service_cta_markers yet
    service_footer: str = ""
    request_timeout_seconds: float = 60
    upload_timeout_seconds: float = 1800
    poll_seconds: float = 15
    processing_timeout_minutes: float = 15
    # Real API (10/2026): the upload host often answers 400 ProcessingFailedError after ~30 s although the file
    # arrived; the container turns FINISHED moments later. Seconds to keep asking before calling it a failure.
    upload_grace_seconds: float = 90
    # Where the file is hosted for a few minutes so Instagram downloads it (`video_url`), which has no such limit:
    # none = direct upload (only light videos go through) · azure_blob = private container + expiring read link
    staging: Literal["none", "azure_blob", "mock"] = "none"
    staging_container: str = "instagram-reels"
    staging_sas_minutes: int = 120
    # Limits Meta documents for Reels published through the API
    min_duration_seconds: float = 3
    max_duration_seconds: float = 900
    max_file_mb: float = 300
    caption_max_chars: int = 2200
    max_hashtags: int = 30
    max_mentions: int = 20
    token_warning_days: int = 10  # the connections page turns yellow when the token is this close to expiring


class GoogleSheetsCfg(_Cfg):
    token_path: str = "secrets/google_sheets_token.json"
    scopes: list[str] = Field(default_factory=lambda: ["https://www.googleapis.com/auth/spreadsheets"])
    # Tab of the kids stories. Documentaries have their own tab: documentary.worksheet
    worksheet: str = "Stories"


class DocumentaryYouTubeCfg(_Cfg):
    """YouTube defaults for documentaries. They are NEVER made for kids (see profiles.py); every other
    field falls back to the youtube section when left empty, and the row's youtube_* columns win."""

    category_id: str = "27"
    playlist_id: str = ""
    title_suffix: str = ""
    title_suffix_by_language: dict[str, str] = Field(default_factory=dict)
    ai_disclosure: str = ""
    ai_disclosure_by_language: dict[str, str] = Field(default_factory=dict)
    default_tags: list[str] = Field(default_factory=list)
    default_tags_by_language: dict[str, list[str]] = Field(default_factory=dict)


class DocumentaryCfg(_Cfg):
    """Documentaries (not for kids): read from their own tab, written as science communication for a
    general audience, narrated by an adult voice and published as normal YouTube videos."""

    enabled: bool = True
    worksheet: str = "Documentarios"
    # Briefs pasted as Markdown files: every .md in this folder is one documentary (besides the sheet's tab)
    markdown_folder: str = "input/roteiros"
    min_age: int = 0
    max_age: int = 120
    # Empty = the elevenlabs.voice_id default (the kids narrator), which is rarely what you want here
    voice_id: str = ""
    # An adult explainer narrates faster than a bedtime reader
    words_per_minute: dict[str, float] = Field(default_factory=lambda: {"default": 150})
    seconds_per_scene: float = 35
    default_style: str = "documentary_natural_history"
    default_music_mood: str = "documentary"
    safety_terms_file: str = "config/safety_documentary.yaml"
    music_prompt_template: str = (
        "Instrumental underscore for a science documentary video. Mood: {mood}. {context}"
        "Cinematic but restrained, no vocals, no lyrics, no sudden loud hits, steady energy from start to end "
        "so it can loop under a narrator's voice without competing with it."
    )
    music_mood_descriptions: dict[str, str] = Field(default_factory=dict)
    youtube: DocumentaryYouTubeCfg = Field(default_factory=DocumentaryYouTubeCfg)
    # Every documentary invites the viewer to subscribe and like (project default). The prompt asks for it;
    # this sentence is appended to the closing scene when the script comes back without one.
    subscribe_cta: dict[str, str] = Field(default_factory=lambda: {
        "pt": "Se esse vídeo te prendeu até aqui, se inscreva no canal e deixe seu like para não perder os próximos.",
        "en": "If this video kept you watching, subscribe and hit like so you don't miss the next ones.",
        "es": "Si este video te atrapó, suscríbete y deja tu like para no perderte los próximos.",
    })
    subscribe_cta_markers: list[str] = Field(default_factory=lambda: ["inscrev", "subscribe", "suscr"])
    # Optional (off by default): after the invitation, the narrator also mentions your own service or product.
    # Appended to the closing scene when it has none of app.service_cta_markers. Only the languages listed here
    # get it, e.g. {"pt": "E se você quer vídeos como este na sua empresa, é só chamar a Sua Marca no Instagram."};
    # an empty dict turns it off.
    service_cta: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ages(self) -> DocumentaryCfg:
        if not 0 <= self.min_age <= self.max_age:
            raise ValueError("documentary.min_age must be >= 0 and <= documentary.max_age")
        return self


class AppCfg(_Cfg):
    """Streamlit operator app (non-technical user)."""

    operator_name: str = "Equipe"  # who operates the app: greeting and the "approved by" field
    production_mode: Literal["DEV", "STAGING", "PRODUCTION"] = "STAGING"
    # How videos go to YouTube after approval: private first (review in YouTube) or public right away
    default_upload_privacy: Literal["private", "public"] = "private"
    refresh_seconds: int = 5
    quota_safety_margin: float = 1.2
    manual_path: str = "docs/manual-do-app.html"
    # Project default: every video invites viewers to subscribe and like. Finished one-off videos can't get an on-screen
    # card, so the invitation goes at the end of the YouTube description (the operator can edit it before sending).
    standalone_footer: str = ("👍 Curtiu? Deixe o seu like e se inscreva no canal para não perder os próximos vídeos!")
    # Optional (off by default): every video that is NOT made for kids also tells viewers about your own service or
    # product, once, at the end. Text for descriptions (service_cta) and the short line shown at the end of the video
    # (service_cta_screen). It is added only when the text has none of service_cta_markers. Empty = off.
    service_cta: str = ""
    service_cta_screen: str = ""
    service_cta_markers: list[str] = Field(default_factory=lambda: ["na sua empresa"])


class LessonsCfg(_Cfg):
    """Technical lessons (aulas técnicas): recorded and edited outside the factory, published through the app.

    Each lesson is a subfolder of `root`; a finished edit leaves a package in <lesson>/<package_dir>/
    (the video, youtube.json and optionally capa.jpg) that the app offers to bring in for review."""

    root: str = "../aulas"  # relative to the fabrica/ folder, or absolute
    package_dir: str = "edit/publicar"
    category_id: str = "28"  # Ciência e tecnologia
    playlist_id: str = ""    # optional playlist of the channel that collects the lessons
    language: str = "pt-BR"
    default_tags: list[str] = Field(default_factory=list)
    description_footer: str = ""


class PipelineCfg(_Cfg):
    max_retries: int = 3
    retry_base_seconds: float = 2
    retry_max_delay_seconds: float = 60
    enable_upload: bool = False
    approval_mode: ApprovalMode = ApprovalMode.HUMAN_APPROVAL
    script_approval_mode: ApprovalMode = ApprovalMode.AUTO
    max_parallel_stories: int = 1
    max_stories_per_batch: int = 0
    write_back_spreadsheet: bool = True


class CloudExtraCfg(_Cfg):
    """A folder of finished files rendered outside the app that also goes to the archive."""

    root: str  # relative to the project root (or absolute)
    pattern: str = "*.mp4"  # glob below root
    prefix: str  # folder in the container


class DownloadsCfg(_Cfg):
    """Videos saved from YouTube links (downloads.py), to use later. The library is yt-dlp."""

    root: str = "data/downloads"
    default_height: int = 1080  # quality the app offers first (the best one at or below it)
    max_minutes: int = 240      # refuse longer videos: a 10-hour stream would fill the disk and the archive

    @field_validator("max_minutes", "default_height")
    @classmethod
    def _positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be positive")
        return value


class CloudCfg(_Cfg):
    """Video archive in the cloud (cloud.py): a copy of every finished video in Azure Blob Storage.

    The account (infra/videos/*.bicep) has key access switched off: the app signs in with the Azure CLI login of
    this computer, so there is no secret to store."""

    provider: Literal["none", "azure", "mock"] = "none"
    account_url: str = ""
    container: str = "videos"
    index: str = "data/cloud_archive.json"  # what this computer already sent (lets the app show it offline)
    # false (project default when the cloud is on): the cloud is where videos LIVE. A video file exists on this computer only
    # while a task needs it; once it is in the cloud and checked identical, the local file is deleted.
    keep_local_videos: bool = False
    playback_minutes: int = 120  # how long a link the app plays a video from stays valid
    # folders of throw-away video files (render caches) emptied after a finished task when videos are not kept
    video_caches: list[str] = Field(default_factory=lambda: ["cache/clips"])
    max_concurrency: int = 4
    extra: list[CloudExtraCfg] = Field(default_factory=list)


class ConcurrencyCfg(_Cfg):
    openai_text: int = 2
    openai_image: int = 3
    elevenlabs: int = 2
    youtube: int = 1


class BudgetCfg(_Cfg):
    max_story_cost_usd: float = 2.0
    max_batch_cost_usd: float = 50.0


class PricingCfg(_Cfg):
    openai_text_input_per_1m_tokens: float = 0.0
    openai_text_output_per_1m_tokens: float = 0.0
    openai_image_per_image: dict[str, float] = Field(default_factory=dict)
    openai_image_reference_input_per_image: float = 0.0
    # Token prices for gpt-image models: real usage from the API is billed with these
    openai_image_text_input_per_1m_tokens: float = 0.0
    openai_image_image_input_per_1m_tokens: float = 0.0
    openai_image_output_per_1m_tokens: float = 0.0
    elevenlabs_per_1k_characters: float = 0.0
    elevenlabs_stt_per_hour: float = 0.0
    moderation_per_call: float = 0.0

    def image_price(self, quality: str) -> float:
        return self.openai_image_per_image.get(quality, max(self.openai_image_per_image.values(), default=0.0))


class LoggingCfg(_Cfg):
    level: str = "INFO"
    max_bytes: int = 10_000_000
    backup_count: int = 5


class Secrets(BaseModel):
    """Secrets from the environment. SecretStr never prints its value."""

    openai_api_key: SecretStr | None = None
    openai_org_id: str | None = None
    openai_project_id: str | None = None
    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_default_voice_id: str | None = None
    youtube_client_id: SecretStr | None = None
    youtube_client_secret: SecretStr | None = None
    # Meta app of the Instagram connection: only used to turn a pasted token into a long-lived one
    instagram_app_id: str | None = None
    instagram_app_secret: SecretStr | None = None
    # Storage account that hosts files for a few minutes (Instagram downloads the Reel from there)
    azure_staging_connection_string: SecretStr | None = None

    def secret_values(self) -> list[str]:
        values = []
        for field in ("openai_api_key", "elevenlabs_api_key", "youtube_client_id", "youtube_client_secret",
                      "instagram_app_secret", "azure_staging_connection_string"):
            secret = getattr(self, field)
            if secret is not None and secret.get_secret_value():
                values.append(secret.get_secret_value())
        return values


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    project: ProjectCfg = Field(default_factory=ProjectCfg)
    mode: Mode = Mode.DEV
    paths: PathsCfg = Field(default_factory=PathsCfg)
    story: StoryCfg = Field(default_factory=StoryCfg)
    providers: ProvidersCfg = Field(default_factory=ProvidersCfg)
    openai: OpenAICfg
    elevenlabs: ElevenLabsCfg
    audio: AudioCfg = Field(default_factory=AudioCfg)
    music: MusicCfg = Field(default_factory=MusicCfg)
    sfx: SfxCfg = Field(default_factory=SfxCfg)
    video: VideoCfg = Field(default_factory=VideoCfg)
    hyperframes: HyperFramesCfg = Field(default_factory=HyperFramesCfg)
    thumbnail: ThumbnailCfg = Field(default_factory=ThumbnailCfg)
    quality: QualityCfg = Field(default_factory=QualityCfg)
    youtube: YouTubeCfg = Field(default_factory=YouTubeCfg)
    instagram: InstagramCfg = Field(default_factory=InstagramCfg)
    google_sheets: GoogleSheetsCfg = Field(default_factory=GoogleSheetsCfg)
    documentary: DocumentaryCfg = Field(default_factory=DocumentaryCfg)
    app: AppCfg = Field(default_factory=AppCfg)
    lessons: LessonsCfg = Field(default_factory=LessonsCfg)
    downloads: DownloadsCfg = Field(default_factory=DownloadsCfg)
    cloud: CloudCfg = Field(default_factory=CloudCfg)
    pipeline: PipelineCfg = Field(default_factory=PipelineCfg)
    concurrency: ConcurrencyCfg = Field(default_factory=ConcurrencyCfg)
    budget: BudgetCfg = Field(default_factory=BudgetCfg)
    pricing: PricingCfg = Field(default_factory=PricingCfg)
    logging: LoggingCfg = Field(default_factory=LoggingCfg)
    modes: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # Runtime (not from YAML)
    root: Path = Path(".")
    config_dir: Path = Path("config")
    secrets: Secrets = Field(default_factory=Secrets)
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None

    @model_validator(mode="after")
    def _apply_mode_safety(self) -> Settings:
        # Safety rules per mode can only restrict, never enable.
        if self.mode is Mode.DEV:
            self.pipeline.enable_upload = False
        if self.mode is Mode.STAGING:
            self.youtube.default_privacy = "private"
        if self.audio.scene_tail_seconds < self.video.transition_seconds and self.video.transition != "none":
            raise ValueError("audio.scene_tail_seconds must be >= video.transition_seconds so narration is never covered")
        if self.documentary.worksheet.strip().lower() == self.google_sheets.worksheet.strip().lower():
            raise ValueError("documentary.worksheet must be a different tab from google_sheets.worksheet")
        return self

    def path(self, relative: str | Path) -> Path:
        candidate = Path(relative)
        return candidate if candidate.is_absolute() else (self.root / candidate)

    @property
    def pipeline_version(self) -> str:
        return self.project.version

    def effective_dict(self) -> dict[str, Any]:
        """Configuration snapshot without secrets or runtime-only fields."""
        data = self.model_dump(mode="json", exclude={"secrets", "modes", "root", "config_dir"})
        return data


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"configuration file not found: {path}")
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping at top level")
    return data


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in (overlay or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def _secret(name: str) -> SecretStr | None:
    value = _env(name)
    return SecretStr(value) if value else None


def find_project_root(start: Path | None = None) -> Path:
    env_root = _env("KSF_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "config" / "settings.yaml").exists():
            return candidate
    # Fallback: the repository layout (src/kids_story_factory/config.py -> project root)
    return Path(__file__).resolve().parents[2]


def load_settings(
    root: Path | None = None,
    mode: str | Mode | None = None,
    overrides: dict[str, Any] | None = None,
    use_mocks: bool | None = None,
    load_env_file: bool = True,
) -> Settings:
    project_root = (root or find_project_root()).resolve()
    if load_env_file:
        load_dotenv(project_root / ".env", override=False)
        carregar_do_cofre()  # no-op sem KSF_KEYVAULT_NAME; ver cofre.py

    config_dir = Path(_env("KSF_CONFIG_DIR") or project_root / "config")
    raw = load_yaml(config_dir / "settings.yaml")

    selected_mode = Mode(str(mode or _env("KSF_MODE") or raw.get("mode", "DEV")).upper())
    merged = deep_merge(raw, (raw.get("modes") or {}).get(selected_mode.value, {}) or {})
    if overrides:
        merged = deep_merge(merged, overrides)
    merged["mode"] = selected_mode.value

    mocks = use_mocks if use_mocks is not None else (_env("KSF_USE_MOCKS") or "").lower() in {"1", "true", "yes"}
    if mocks:
        merged["providers"] = {"text": "mock", "image": "mock", "tts": "mock", "music": "mock", "youtube": "mock",
                               "instagram": "mock", "moderation": "mock"}
        if (merged.get("instagram") or {}).get("staging") == "azure_blob":  # offline runs never reach Azure
            merged["instagram"]["staging"] = "none"
        if (merged.get("cloud") or {}).get("provider") == "azure":  # a folder in the cache plays the container
            merged["cloud"]["provider"] = "mock"

    secrets = Secrets(
        openai_api_key=_secret("OPENAI_API_KEY"),
        openai_org_id=_env("OPENAI_ORG_ID"),
        openai_project_id=_env("OPENAI_PROJECT_ID"),
        elevenlabs_api_key=_secret("ELEVENLABS_API_KEY"),
        elevenlabs_default_voice_id=_env("ELEVENLABS_DEFAULT_VOICE_ID"),
        youtube_client_id=_secret("YOUTUBE_CLIENT_ID"),
        youtube_client_secret=_secret("YOUTUBE_CLIENT_SECRET"),
        instagram_app_id=_env("INSTAGRAM_APP_ID"),
        instagram_app_secret=_secret("INSTAGRAM_APP_SECRET"),
        azure_staging_connection_string=_secret("AZURE_STAGING_CONNECTION_STRING"),
    )
    if _env("KSF_INPUT"):
        merged.setdefault("paths", {})["input"] = _env("KSF_INPUT")
    if _env("YOUTUBE_TOKEN_PATH"):
        merged.setdefault("youtube", {})["token_path"] = _env("YOUTUBE_TOKEN_PATH")

    return Settings(
        **merged,
        root=project_root,
        config_dir=config_dir,
        secrets=secrets,
        ffmpeg_path=_env("FFMPEG_PATH"),
        ffprobe_path=_env("FFPROBE_PATH"),
    )


def validate_api_keys(settings: Settings) -> list[str]:
    """Return human-readable problems for providers that need credentials."""
    problems: list[str] = []
    needs_openai = "openai" in {settings.providers.text, settings.providers.image, settings.providers.moderation}
    if needs_openai and not settings.secrets.openai_api_key:
        problems.append("OPENAI_API_KEY is not set (required by the configured OpenAI providers)")
    if settings.providers.tts == "elevenlabs" and not settings.secrets.elevenlabs_api_key:
        problems.append("ELEVENLABS_API_KEY is not set (required by the ElevenLabs TTS provider)")
    if settings.providers.music == "elevenlabs" and not settings.secrets.elevenlabs_api_key:
        problems.append("ELEVENLABS_API_KEY is not set (required by the Eleven Music provider)")
    if settings.pipeline.enable_upload and settings.providers.youtube == "youtube":
        has_client_file = settings.path(settings.youtube.client_secrets_file).exists()
        has_env_client = settings.secrets.youtube_client_id and settings.secrets.youtube_client_secret
        if not (has_client_file or has_env_client):
            problems.append(
                "YouTube upload enabled but no OAuth client: set YOUTUBE_CLIENT_ID/YOUTUBE_CLIENT_SECRET "
                f"or provide {settings.youtube.client_secrets_file}"
            )
    return problems
