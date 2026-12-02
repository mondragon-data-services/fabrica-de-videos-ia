"""The HyperFrames engine inside the pipeline: the motion-graphics plan is made, the project is built from the
produced story, and a failing HyperFrames render falls back to the ffmpeg render instead of blocking the story."""

import os
import shutil

import pytest

from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.providers.mock import MockTextProvider
from kids_story_factory.video.hyperframes import HyperFramesError, HyperFramesRenderer
from tests.conftest import FFMPEG, documentary_input
from tests.integration.test_documentary_e2e import _ctx, assets_project  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")


def test_failed_hyperframes_render_falls_back_to_ffmpeg(assets_project, monkeypatch):  # noqa: F811
    built = {}

    def failing_render(self, manifest, story, timeline, plan, paths, stage="render_video"):
        built["page"] = (self.build_project(manifest, story, timeline, plan, paths.video_dir / "hyperframes")
                         ).read_text(encoding="utf-8")
        raise HyperFramesError("node exploded")

    monkeypatch.setattr(HyperFramesRenderer, "render", failing_render)
    text = MockTextProvider()
    ctx = _ctx(assets_project, overrides={"video": {"engine": "hyperframes"}}, text=text)
    manifest = PipelineOrchestrator(ctx).run_story(documentary_input())

    assert manifest.status in (S.QUALITY_CHECKED, S.READY_TO_UPLOAD), manifest.error_message
    assert "documentary_motion_graphics" in text.calls
    assert manifest.motion_graphics.overlays, manifest.motion_graphics.dropped
    assert manifest.video.engine == "ffmpeg" and "node exploded" in manifest.video.validation["engine_fallback"]
    page = built["page"]
    assert 'class="clip cap"' in page and 'id="mix"' in page and 'class="chapter"' in page


@pytest.mark.skipif(not (os.environ.get("KSF_TEST_HYPERFRAMES") and shutil.which("npx")),
                    reason="real HyperFrames render (Node.js, minutes): set KSF_TEST_HYPERFRAMES=1")
def test_real_hyperframes_render(assets_project):  # noqa: F811
    ctx = _ctx(assets_project, overrides={"video": {"engine": "hyperframes", "width": 1920, "height": 1080, "fps": 10},
                                          "hyperframes": {"quality": "draft", "fallback_to_ffmpeg": False}})
    manifest = PipelineOrchestrator(ctx).run_story(documentary_input())
    assert manifest.status in (S.QUALITY_CHECKED, S.READY_TO_UPLOAD), manifest.error_message
    assert manifest.video.engine == "hyperframes"
