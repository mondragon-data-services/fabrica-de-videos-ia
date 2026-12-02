"""Deterministic offline providers for tests, demos and DEV runs. No network, no cost."""

from __future__ import annotations

import io
import json
import math
import random
import re
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from kids_story_factory.models import (
    ImageResult,
    ModerationResult,
    MusicResult,
    ProcessingStatus,
    TextResult,
    TTSResult,
    UploadResult,
)
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.providers.base import (
    ImageProvider,
    InstagramProvider,
    ModerationProvider,
    MusicProvider,
    TextProvider,
    TTSProvider,
    YouTubeProvider,
)
from kids_story_factory.utils import atomic_write_json, count_words, read_json, sha256_text, utc_now_iso

BEATS = ["introduction", "character_introduction", "small_problem", "discovery", "attempt", "small_challenge",
         "resolution", "calm_closing"]

_SENTENCES = {
    "pt": [
        "{p} olhou para o céu e sorriu devagar.",
        "O vento soprava baixinho entre as folhas, como uma canção de ninar.",
        "{s} chegou perto, com passos leves e um brilho gentil nos olhos.",
        "Juntos, eles respiraram fundo e sentiram o cheirinho doce da noite.",
        "Cada estrela parecia piscar só para eles.",
        "{p} pensou um pouquinho e teve uma ideia muito carinhosa.",
        "A lua desenhava caminhos prateados na grama macia.",
        "Tudo ficou calmo, quentinho e cheio de paz.",
        "{s} deu uma risadinha e segurou a patinha de {p}.",
        "Com calma e paciência, eles seguiram em frente, lado a lado.",
        "Os grilos cantavam uma melodia tranquila e bonita.",
        "{p} descobriu que pedir ajuda também é um jeito de ser corajoso.",
    ],
    "en": [
        "{p} looked up at the sky and slowly smiled.",
        "A gentle breeze whispered through the leaves like a lullaby.",
        "{s} came closer with soft steps and a kind sparkle in the eyes.",
        "Together they took a deep breath and smelled the sweet night air.",
        "Every star seemed to twinkle just for them.",
        "{p} thought for a moment and had a very caring idea.",
        "The moon drew silver paths across the soft grass.",
        "Everything became calm, cozy and peaceful.",
        "{s} giggled and held {p}'s little paw.",
        "Calmly and patiently, they kept going side by side.",
        "The crickets sang a quiet and lovely tune.",
        "{p} learned that asking for help is also a way to be brave.",
    ],
}


def _names(text: str, fallback: str) -> list[str]:
    names = []
    for chunk in re.split(r"[;\n]", text or ""):
        head = re.split(r"[,(:]", chunk.strip())[0].strip()
        if head:
            names.append(head.split()[0].strip())
    return names or [fallback]


def _narration(rng: random.Random, words: int, lang: str, protagonist: str, supporting: str) -> str:
    bank = _SENTENCES["pt" if lang.startswith("pt") else "en"]
    sentences: list[str] = []
    while count_words(" ".join(sentences)) < words:
        sentences.append(rng.choice(bank).format(p=protagonist, s=supporting))
    return " ".join(sentences)


class MockTextProvider(TextProvider):
    name = "mock"

    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[str] = []
        self._fail_times = fail_times
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return "mock-text-1"

    def generate_json(self, *, system: str, user: str, schema: dict[str, Any], schema_name: str,
                      variables: dict[str, Any] | None = None, images: list[bytes] | None = None) -> TextResult:
        with self._lock:
            self.calls.append(schema_name)
            if self._fail_times > 0:
                self._fail_times -= 1
                raise ProviderError("mock transient failure", provider="mock", status_code=503)
        variables = variables or {}
        from kids_story_factory.profiles import DOCUMENTARY_BEATS, DOCUMENTARY_PROMPT_PREFIX

        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "story_generation": self._story,
            "story_length_adjustment": self._adjust,
            "character_bible": self._bible,
            "safety_review": lambda v: {"safe": True, "score": 0.98, "issues": []},
            "thumbnail_text_check": lambda v: {"text_found": str(v.get("title", "")), "matches_title": True,
                                               "spelling_issues": [], "extra_text": False, "readable_small": True,
                                               "misleading": False, "characters_match": True,
                                               "character_issues": [], "score": 0.95},
        }
        # Documentaries answer the same way, except the script follows the documentary beats
        handlers.update({f"{DOCUMENTARY_PROMPT_PREFIX}{name}": handler for name, handler in handlers.items()})
        handlers[f"{DOCUMENTARY_PROMPT_PREFIX}story_generation"] = lambda v: self._story(v, DOCUMENTARY_BEATS)
        handlers[f"{DOCUMENTARY_PROMPT_PREFIX}motion_graphics"] = self._motion_graphics
        if schema_name not in handlers:
            raise ProviderError(f"mock has no handler for {schema_name}", provider="mock", retryable=False)
        data = handlers[schema_name](variables)
        return TextResult(data=data, model=self.model, provider=self.name,
                          input_tokens=len(system + user) // 4, output_tokens=len(json.dumps(data)) // 4)

    @staticmethod
    def _motion_graphics(v: dict[str, Any]) -> dict[str, Any]:
        """A lower third anchored to the first words of scene 1 and a chapter card on scene 2."""
        first = next((line for line in str(v.get("scenes", "")).splitlines() if line.startswith("1.")), "")
        narration = first.split(": ", 1)[1] if ": " in first else ""
        blank = {"variant": "", "at_phrase": "", "duration": 4.0, "num": "", "title": "", "sub": "", "home": "", "away": "",
                 "home_score": 0, "away_score": 0, "meta": "", "big": "", "small": "", "value": 0, "suffix": "",
                 "label": "", "items": []}
        overlays = [{**blank, "scene": 2, "type": "chapter", "num": "01", "title": "Capítulo"}]
        if narration:
            overlays.append({**blank, "scene": 1, "type": "lower", "at_phrase": " ".join(narration.split()[:3]),
                             "title": "Mock", "sub": "lower third"})
        return {"keywords": narration.split()[:1], "overlays": overlays}

    def _story(self, v: dict[str, Any], beat_set: tuple[Any, ...] | None = None) -> dict[str, Any]:
        rng = random.Random(sha256_text(str(v.get("title_seed")) + str(v.get("theme"))))
        lang = str(v.get("language", "pt-BR"))
        protagonist = _names(str(v.get("protagonist", "")), "Lilo")[0]
        supporting = _names(str(v.get("supporting_characters", "")), "Tuco")
        scene_count = int(v.get("scene_count", 8))
        words = int(v.get("words_per_scene", 60))
        wps = float(v.get("words_per_second", 2.1))
        from kids_story_factory.profiles import KIDS_BEATS
        from kids_story_factory.story.planner import allocate_beats

        beats = allocate_beats(scene_count, beat_set or KIDS_BEATS)
        scenes = []
        for index in range(scene_count):
            beat = beats[index]
            narration = _narration(rng, words, lang, protagonist, supporting[index % len(supporting)])
            present = [protagonist] + ([supporting[index % len(supporting)]] if index % 2 else [])
            scenes.append({
                "scene_number": index + 1,
                "beat": beat,
                "purpose": f"{beat.replace('_', ' ')} moment",
                "narration": narration,
                "emotion": "calm wonder" if index % 2 == 0 else "gentle joy",
                "visual_description": f"{protagonist} in a quiet {beat.replace('_', ' ')} moment under a starry sky",
                "characters": present,
                "environment": "enchanted forest clearing at dusk, fireflies, soft moonlight",
                "composition": "wide cinematic shot, protagonist at lower third" if index % 2 == 0 else "medium shot",
                "sound_effects": ["sparkle"] if index == 2 else [],
                "estimated_duration_seconds": round(count_words(narration) / wps, 1),
            })
        title = str(v.get("title_seed") or f"{protagonist} and the Stars")
        characters = [{"name": protagonist, "role": "protagonist", "species": "rabbit",
                       "short_description": "small white rabbit with a blue backpack"}]
        characters += [{"name": name, "role": "supporting", "species": "firefly",
                        "short_description": "tiny glowing firefly with round glasses"} for name in supporting]
        return {
            "title": title[:80],
            "logline": f"{protagonist} discovers, with friends, that kindness lights the way home.",
            "moral": str(v.get("moral") or "friendship makes us brave"),
            "opening": scenes[0]["narration"].split(".")[0] + ".",
            "characters": characters,
            "scenes": scenes,
            "ending": scenes[-1]["narration"].split(".")[-2].strip() + "." if "." in scenes[-1]["narration"] else "Fim.",
        }

    def _adjust(self, v: dict[str, Any]) -> dict[str, Any]:
        script = json.loads(str(v["script_json"]))
        factor = float(v.get("factor", 1.0))
        rng = random.Random(42)
        lang = str(v.get("language", "pt-BR"))
        protagonist = script["characters"][0]["name"]
        for scene in script["scenes"]:
            target = max(10, round(count_words(scene["narration"]) * factor))
            if factor >= 1:
                extra = _narration(rng, target - count_words(scene["narration"]), lang, protagonist, protagonist)
                scene["narration"] = (scene["narration"] + " " + extra).strip()
            else:
                words = scene["narration"].split()
                scene["narration"] = " ".join(words[:target]).rstrip(",;") + "."
            scene["estimated_duration_seconds"] = round(count_words(scene["narration"]) / 2.1, 1)
        return script

    def _bible(self, v: dict[str, Any]) -> dict[str, Any]:
        characters = json.loads(str(v.get("characters_json", "[]")))
        palette = [["white", "sky blue"], ["amber", "soft green"], ["brown", "cream"], ["lavender", "silver"]]
        result = []
        for index, character in enumerate(characters):
            result.append({
                "name": character["name"],
                "role": character.get("role", "supporting"),
                "species": character.get("species", "rabbit"),
                "age_appearance": "young child",
                "fur": "soft white fur" if index == 0 else "warm amber glow",
                "eyes": "large warm brown eyes",
                "clothing": "small blue backpack" if index == 0 else "tiny round glasses",
                "body": "small rounded proportions",
                "personality": "curious, kind and gentle",
                "color_palette": palette[index % len(palette)],
                "visual_signature": ["blue backpack", "white fur"] if index == 0 else ["amber glow", "round glasses"],
            })
        return {"characters": result}


class MockImageProvider(ImageProvider):
    name = "mock"

    def __init__(self) -> None:
        self.calls = 0

    @property
    def model(self) -> str:
        return "mock-image-1"

    def generate(self, prompt: str, *, size: str = "1536x1024", quality: str = "medium") -> ImageResult:
        self.calls += 1
        width, height = (int(x) for x in size.lower().split("x"))
        seed = int(sha256_text(prompt)[:8], 16)
        rng = random.Random(seed)
        hue = rng.random()
        top = _hsv(hue, 0.55, 0.35)
        bottom = _hsv((hue + 0.12) % 1, 0.45, 0.85)
        image = Image.new("RGB", (width, height))
        draw = ImageDraw.Draw(image)
        for y in range(height):
            t = y / max(1, height - 1)
            draw.line([(0, y), (width, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
        for _ in range(60):
            x, y, r = rng.randrange(width), rng.randrange(int(height * 0.6)), rng.randint(2, 6)
            draw.ellipse([x - r, y - r, x + r, y + r], fill=(255, 250, 220))
        hill = [(0, height)] + [(x, int(height * 0.72 + math.sin(x / width * math.pi * 2 + hue * 6) * height * 0.05))
                                for x in range(0, width + 1, max(1, width // 40))] + [(width, height)]
        draw.polygon(hill, fill=_hsv((hue + 0.3) % 1, 0.5, 0.3))
        cx, cy = int(width * (0.35 + rng.random() * 0.3)), int(height * 0.62)
        radius = height // 7
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(248, 248, 250))
        draw.ellipse([cx - radius // 2, cy - radius * 2, cx - radius // 5, cy - radius // 2], fill=(248, 248, 250))
        draw.ellipse([cx + radius // 5, cy - radius * 2, cx + radius // 2, cy - radius // 2], fill=(248, 248, 250))
        draw.rounded_rectangle([cx - radius, cy, cx - radius // 3, cy + radius], radius=12, fill=(70, 120, 210))
        image = image.filter(ImageFilter.GaussianBlur(0.6))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return ImageResult(image_bytes=buffer.getvalue(), model=self.model, provider=self.name, size=size,
                           quality=quality, request_id=f"mock-{seed:08x}")

    def edit(self, prompt: str, *, reference_images: list[bytes], size: str = "1536x1024",
             quality: str = "medium") -> ImageResult:
        self.edit_calls = getattr(self, "edit_calls", 0) + 1
        result = self.generate(prompt + f"|refs={len(reference_images)}", size=size, quality=quality)
        return result.model_copy(update={"model": "mock-image-edit-1"})


def _hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    import colorsys

    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


class MockTTSProvider(TTSProvider):
    """Synthesizes a speech-like modulated tone whose length follows the word count (needs ffmpeg)."""

    name = "mock"

    def __init__(self, ffmpeg_tools: Any, words_per_minute: float = 130.0) -> None:
        self.tools = ffmpeg_tools
        self.words_per_minute = words_per_minute
        self.calls = 0

    def synthesize(self, text: str, *, voice_id: str, model_id: str, voice_settings: dict[str, Any],
                   output_format: str, language: str | None = None, previous_text: str | None = None,
                   next_text: str | None = None) -> TTSResult:
        from kids_story_factory.video.ffmpeg import build_tone_cmd, run_ffmpeg

        self.calls += 1
        speed = float(voice_settings.get("speed", 1.0) or 1.0)
        duration = max(1.0, count_words(text) / (self.words_per_minute / 60.0) / speed)
        sample_rate = int(output_format.split("_")[1]) if output_format.count("_") >= 1 else 44100
        base = 170 + int(sha256_text(voice_id)[:2], 16) % 60
        expression = (f"0.22*sin(2*PI*{base}*t)*(0.55+0.45*sin(2*PI*3.1*t))*(0.6+0.4*sin(2*PI*0.37*t))"
                      f"+0.05*sin(2*PI*{base * 2}*t)")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "speech.mp3"
            run_ffmpeg(build_tone_cmd(self.tools, output=output, duration=duration, expression=expression,
                                      sample_rate=sample_rate), timeout=120, description="mock tts")
            audio = output.read_bytes()
        return TTSResult(audio_bytes=audio, model=model_id or "mock-tts", provider=self.name, voice_id=voice_id,
                         output_format=output_format, characters=len(text), request_id=f"mock-tts-{self.calls}",
                         character_cost=len(text))


class MockMusicProvider(MusicProvider):
    """A soft looping chord of the requested length (needs ffmpeg)."""

    name = "mock"

    def __init__(self, ffmpeg_tools: Any) -> None:
        self.tools = ffmpeg_tools
        self.calls = 0

    def compose(self, prompt: str, *, length_ms: int, model_id: str, force_instrumental: bool,
                output_format: str) -> MusicResult:
        from kids_story_factory.video.ffmpeg import build_tone_cmd, run_ffmpeg

        self.calls += 1
        root = 196 + int(sha256_text(prompt)[:2], 16) % 90
        expression = f"0.2*(sin(2*PI*{root}*t)+sin(2*PI*{root * 1.25}*t)+sin(2*PI*{root * 1.5}*t))/3"
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "music.mp3"
            run_ffmpeg(build_tone_cmd(self.tools, output=output, duration=length_ms / 1000, expression=expression),
                       timeout=120, description="mock music")
            audio = output.read_bytes()
        return MusicResult(audio_bytes=audio, model=model_id or "mock-music", provider=self.name,
                           output_format=output_format, length_ms=length_ms, request_id=f"mock-music-{self.calls}",
                           credit_cost=0)


class MockModerationProvider(ModerationProvider):
    name = "mock"
    FLAG_WORDS = ("kill", "blood", "matar", "sangue")

    def moderate(self, texts: list[str]) -> ModerationResult:
        joined = " ".join(texts).lower()
        flagged = any(word in joined for word in self.FLAG_WORDS)
        return ModerationResult(flagged=flagged, categories={"violence": flagged}, provider=self.name,
                                model="mock-moderation")


class MockYouTubeProvider(YouTubeProvider):
    """Simulated channel persisted to a JSON file so idempotency can be exercised across runs."""

    name = "mock"

    def __init__(self, state_file: Path, processing_polls: int = 1) -> None:
        self.state_file = state_file
        self.processing_polls = processing_polls
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if self.state_file.exists():
            return read_json(self.state_file)
        return {"videos": {}, "counter": 0}

    def _save(self, state: dict[str, Any]) -> None:
        atomic_write_json(self.state_file, state)

    def upload_video(self, video_path: Path, body: dict[str, Any], *, chunk_size_bytes: int,
                     progress: Callable[[float], None] | None = None) -> UploadResult:
        if not video_path.exists():
            raise ProviderError(f"video not found: {video_path}", provider="mock", retryable=False)
        with self._lock:
            state = self._load()
            state["counter"] += 1
            video_id = f"MOCK{state['counter']:07d}"
            privacy = body.get("status", {}).get("privacyStatus", "private")
            state["videos"][video_id] = {"body": body, "polls": 0, "privacy": privacy, "thumbnail": False,
                                         "playlists": []}
            self._save(state)
        if progress:
            progress(1.0)
        return UploadResult(video_id=video_id, url=f"https://www.youtube.com/watch?v={video_id}",
                            privacy_status=privacy, upload_status="uploaded", raw={"id": video_id})

    def get_processing_status(self, video_id: str) -> ProcessingStatus:
        with self._lock:
            state = self._load()
            video = state["videos"].get(video_id)
            if video is None:
                return ProcessingStatus(video_id=video_id, processing_status="not_found")
            video["polls"] += 1
            self._save(state)
        done = video["polls"] > self.processing_polls
        return ProcessingStatus(video_id=video_id, processing_status="succeeded" if done else "processing",
                                upload_status="processed" if done else "uploaded", privacy_status=video["privacy"])

    def set_thumbnail(self, video_id: str, image_path: Path) -> None:
        with self._lock:
            state = self._load()
            state["videos"][video_id]["thumbnail"] = True
            self._save(state)

    def upload_captions(self, video_id: str, caption_path: Path, language: str, name: str) -> None:
        if not caption_path.exists():
            raise ProviderError(f"captions not found: {caption_path}", provider="mock", retryable=False)
        with self._lock:
            state = self._load()
            state["videos"][video_id].setdefault("captions", []).append(language)
            self._save(state)

    def add_to_playlist(self, video_id: str, playlist_id: str) -> None:
        with self._lock:
            state = self._load()
            state["videos"][video_id]["playlists"].append(playlist_id)
            self._save(state)

    def set_privacy(self, video_id: str, privacy_status: str) -> str:
        with self._lock:
            state = self._load()
            state["videos"][video_id]["privacy"] = privacy_status
            state["videos"][video_id]["body"].setdefault("status", {})["privacyStatus"] = privacy_status
            self._save(state)
        return privacy_status

    def find_video_by_marker(self, marker: str, max_results: int = 50) -> str | None:
        state = self._load()
        for video_id, video in state["videos"].items():
            if marker in video["body"].get("snippet", {}).get("description", ""):
                return video_id
        return None


class MockInstagramProvider(InstagramProvider):
    """Simulated profile persisted to a JSON file: containers, their processing and the published posts."""

    name = "mock"

    def __init__(self, state_file: Path, processing_polls: int = 1, username: str = "seu_perfil",
                 quota_total: int = 100) -> None:
        self.state_file = state_file
        self.processing_polls = processing_polls
        self.username = username
        self.quota_total = quota_total
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if self.state_file.exists():
            return read_json(self.state_file)
        return {"containers": {}, "media": [], "counter": 0}

    def _save(self, state: dict[str, Any]) -> None:
        atomic_write_json(self.state_file, state)

    def account(self) -> dict[str, Any]:
        return {"id": "17840000000000000", "username": self.username}

    def publishing_quota(self) -> dict[str, int]:
        return {"used": len(self._load()["media"]), "total": self.quota_total}

    def create_reel_container(self, *, caption: str, share_to_feed: bool, thumb_offset_ms: int,
                              video_url: str | None = None) -> str:
        with self._lock:
            state = self._load()
            state["counter"] += 1
            container_id = f"MOCKCONTAINER{state['counter']:04d}"
            # with a URL the profile "downloads" the file itself: nothing is uploaded afterwards
            state["containers"][container_id] = {"caption": caption, "share_to_feed": share_to_feed,
                                                 "thumb_offset_ms": thumb_offset_ms, "uploaded": bool(video_url),
                                                 "polls": 0, "status": "IN_PROGRESS", "bytes": 0,
                                                 "video_url": video_url}
            self._save(state)
        return container_id

    def upload_video(self, container_id: str, video_path: Path, *,
                     progress: Callable[[float], None] | None = None) -> None:
        if not video_path.exists():
            raise ProviderError(f"video not found: {video_path}", provider="mock", retryable=False)
        with self._lock:
            state = self._load()
            container = state["containers"][container_id]
            container["uploaded"], container["bytes"] = True, video_path.stat().st_size
            self._save(state)
        if progress:
            progress(1.0)

    def container_status(self, container_id: str) -> tuple[str, str]:
        with self._lock:
            state = self._load()
            container = state["containers"].get(container_id)
            if container is None:
                return "EXPIRED", "container not found"
            if container["status"] == "IN_PROGRESS" and container["uploaded"]:
                container["polls"] += 1
                if container["polls"] > self.processing_polls:
                    container["status"] = "FINISHED"
                self._save(state)
        return container["status"], container["status"].title()

    def publish(self, container_id: str) -> str:
        with self._lock:
            state = self._load()
            container = state["containers"].get(container_id)
            if container is None or container["status"] != "FINISHED":
                raise ProviderError("the media is not ready to be published", provider="mock", status_code=400,
                                    retryable=False)
            media_id = f"MOCKMEDIA{len(state['media']) + 1:04d}"
            container["status"] = "PUBLISHED"
            state["media"].insert(0, {"id": media_id, "caption": container["caption"], "container": container_id,
                                      "permalink": f"https://www.instagram.com/reel/{media_id}/",
                                      "timestamp": utc_now_iso()})
            self._save(state)
        return media_id

    def media_info(self, media_id: str) -> dict[str, Any]:
        for media in self._load()["media"]:
            if media["id"] == media_id:
                return media
        raise ProviderError(f"media {media_id} not found", provider="mock", status_code=404, retryable=False)

    def recent_media(self, limit: int = 10) -> list[dict[str, Any]]:
        return self._load()["media"][:limit]
