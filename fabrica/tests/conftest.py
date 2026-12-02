"""Shared fixtures. Tests never call paid APIs: every provider is a mock or a fake HTTP client."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kids_story_factory.config import Settings, load_settings

__all__ = ["FFMPEG", "SERVICE_ON", "Settings", "documentary_input", "load_settings", "make_settings",
           "requires_ffmpeg", "story_input"]
from kids_story_factory.models import StoryInput

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _ffmpeg_available() -> bool:
    from kids_story_factory.video.ffmpeg import FFmpegNotFound, resolve_tools

    try:
        resolve_tools()
        return True
    except FFmpegNotFound:
        return False


FFMPEG = _ffmpeg_available()
requires_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg/ffprobe not installed")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KSF_MODE", "KSF_USE_MOCKS", "KSF_CONFIG_DIR", "KSF_PROJECT_ROOT", "OPENAI_API_KEY",
                 "ELEVENLABS_API_KEY", "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "ELEVENLABS_DEFAULT_VOICE_ID",
                 "INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET", "INSTAGRAM_ACCESS_TOKEN",
                 "AZURE_STAGING_CONNECTION_STRING"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A throwaway project root with the real config files."""
    shutil.copytree(PROJECT_ROOT / "config", tmp_path / "config")
    return tmp_path


FAST_VIDEO = {
    "video": {"width": 320, "height": 180, "fps": 10, "preset": "ultrafast", "crf": 30, "supersample": 1,
              "transition_seconds": 0.5, "fade_in_seconds": 0.5, "fade_out_seconds": 0.5,
              # the Node-based HyperFrames engine has its own tests; the e2e suite stays fast and offline
              "engine": "ffmpeg"},
    "thumbnail": {"min_contrast_stddev": 5},
    # the plain TTS endpoint; /with-timestamps has its own tests
    "elevenlabs": {"word_timestamps": False},
    "pipeline": {"retry_base_seconds": 0.0, "retry_max_delay_seconds": 0.0, "write_back_spreadsheet": True},
    "story": {"min_duration_minutes": 1, "min_scenes": 3, "seconds_per_scene": 20},
    # The cloud archive ships switched off (cloud.provider: none). Tests run as an installation that turned it on:
    # with mocks, "azure" becomes a folder in the cache playing the container, so nothing reaches Azure.
    "cloud": {"provider": "azure"},
}


# The call to your own service ships switched off (empty texts in config/settings.yaml). Tests of that feature turn
# it on with these example texts.
SERVICE_ON = {
    "app": {"service_cta": "🎬 Quer vídeos como este na sua empresa? Fale com a Sua Marca no Instagram: @seu_perfil",
            "service_cta_screen": "Quer vídeos assim na sua empresa? Fale com a gente: @seu_perfil"},
    "instagram": {"service_footer": "🎬 Quer vídeos como este na sua empresa? É só me chamar aqui no direct!"},
    "documentary": {"service_cta": {"pt": "E se você quer vídeos como este na sua empresa, é só chamar a Sua Marca "
                                          "no Instagram."}},
}


def make_settings(root: Path, overrides: dict | None = None, mode: str = "DEV") -> Settings:
    from kids_story_factory.config import deep_merge

    return load_settings(root=root, mode=mode, overrides=deep_merge(FAST_VIDEO, overrides or {}), use_mocks=True,
                         load_env_file=False)


@pytest.fixture
def settings(project: Path) -> Settings:
    return make_settings(project)


def story_input(**overrides: object) -> StoryInput:
    data = {
        "story_id": "T01",
        "title_seed": "Lilo e a Estrela Perdida",
        "theme": "amizade",
        "age_min": 4,
        "age_max": 6,
        "duration_minutes": 1.5,
        "protagonist": "Lilo, uma coelhinha curiosa",
        "supporting_characters": "Tuco, um vaga-lume",
        "setting": "floresta encantada",
        "moral": "pedir ajuda nos torna corajosos",
        "language": "pt-BR",
        "voice_id": "voice-test",
        "visual_style": "cinematic_3d_storybook",
        "music_mood": "calm",
    }
    data.update(overrides)
    return StoryInput(**data)


def documentary_input(**overrides: object) -> StoryInput:
    """A documentary row like DOC001 of the real 'Documentarios' tab, shortened."""
    data = {
        "story_id": "DOC01",
        "content_type": "DOCUMENTARY",
        "title_seed": "Do Lobo ao Border Collie",
        "theme": "evolução dos canídeos e domesticação do cão",
        "audience": "família: a partir de 9 anos, adolescentes e adultos",
        "age_min": 9,
        "age_max": 99,
        "duration_minutes": 1.5,
        "protagonist": "Nina, uma Border Collie adulta realista, pelagem preta e branca",
        "supporting_characters": "Hesperocyon, pequeno canídeo de 40 milhões de anos",
        "setting": "florestas do Eoceno e a estepe gelada da Era do Gelo",
        "moral": "todo cachorro carrega um lobo dentro de si",
        "hook": "Close no olho de Nina encarando as ovelhas.",
        "narrative_structure": "Gancho, a árvore da família, a domesticação, a volta para Nina.",
        "key_facts": "Hesperocyon viveu há cerca de 40 milhões de anos. EVITAR: dizer que o cão veio do lobo-guará.",
        "visual_direction": "pintura digital semi-realista de história natural",
        "language": "pt-BR",
        "voice_id": "voice-doc",
        "visual_style": "documentary_natural_history",
        "music_mood": "documentary",
    }
    data.update(overrides)
    return StoryInput(**data)


def pytest_collection_modifyitems(config, items):
    """Tudo em tests/integration sobe o app inteiro ou roda o pipeline de ponta a ponta (~8 min no total): marca como `slow`.

    Verificação rápida (segundos):  pytest -m "not slow and not paid"      Tudo:  pytest
    """
    for item in items:
        if "integration" in item.path.parts:
            item.add_marker(pytest.mark.slow)
