from pathlib import Path

import pytest

from kids_story_factory.video.ffmpeg import (
    FFmpegTools,
    build_final_render_cmd,
    build_kenburns_clip_cmd,
    build_mix_cmd,
    build_music_bed_cmd,
    build_narration_timeline_cmd,
    build_transition_filter,
    kenburns_filter,
    total_duration,
    xfade_offsets,
)

TOOLS = FFmpegTools("ffmpeg", "ffprobe")


def test_xfade_offsets_and_total():
    assert xfade_offsets([10, 5, 8], 1.0) == [0.0, 9.0, 13.0]
    assert total_duration([10, 5, 8], 1.0) == 21.0


@pytest.mark.parametrize("motion", ["slow_zoom_in", "slow_zoom_out", "pan_left", "pan_right", "vertical_up",
                                    "vertical_down"])
def test_kenburns_filter_is_slow_and_sized(motion):
    graph = kenburns_filter(motion=motion, frames=300, width=1920, height=1080, fps=30, supersample=2)
    assert "scale=3840:2160" in graph and "s=1920x1080" in graph and "d=300" in graph and "fps=30" in graph
    assert "cos(PI*on/299)" in graph  # eased progress


def test_kenburns_unknown_motion():
    with pytest.raises(ValueError):
        kenburns_filter(motion="whip_pan", frames=10, width=10, height=10, fps=10)


def test_clip_command():
    cmd = build_kenburns_clip_cmd(TOOLS, image=Path("i.png"), output=Path("o.mp4"), duration=3.4, motion="pan_left",
                                  width=1920, height=1080, fps=30, supersample=2, max_zoom=1.1, pan_zoom=1.1)
    assert cmd[0] == "ffmpeg" and cmd[-1] == "o.mp4"
    assert cmd[cmd.index("-frames:v") + 1] == "102"
    assert "-an" in cmd and "yuv420p" in cmd


def test_transition_filter_crossfade_and_fades():
    graph, label = build_transition_filter(durations=[10, 5, 8], transition="crossfade", transition_seconds=1.0,
                                           fps=30, fade_in=1.0, fade_out=2.0)
    assert label == "vout"
    assert "xfade=transition=fade:duration=1.000:offset=9.000" in graph
    assert "offset=13.000" in graph
    assert "fade=t=out:st=19.000:d=2.000" in graph


def test_transition_filter_none_uses_concat():
    graph, _ = build_transition_filter(durations=[1, 2], transition="none", transition_seconds=0.8, fps=30,
                                       fade_in=0, fade_out=0)
    assert "concat=n=2" in graph and "xfade" not in graph


def test_final_render_is_youtube_ready():
    cmd = build_final_render_cmd(TOOLS, clips=[Path("a.mp4"), Path("b.mp4")], durations=[5, 5], audio=Path("m.m4a"),
                                 output=Path("out.mp4"), transition="crossfade", transition_seconds=1, fps=30,
                                 fade_in=1, fade_out=1, codec="libx264", preset="medium", crf=18, max_bitrate="12M",
                                 buffer_size="24M", audio_codec="aac", audio_bitrate="192k", audio_sample_rate=48000)
    joined = " ".join(cmd)
    assert "-c:v libx264" in joined and "-c:a aac" in joined and "+faststart" in joined
    assert "-pix_fmt yuv420p" in joined and "-map 2:a:0" in joined and "-t 9.000" in joined


def test_narration_timeline_places_audio_without_cutting():
    cmd = build_narration_timeline_cmd(TOOLS, scene_audio=[Path("1.mp3"), Path("2.mp3")], starts=[1.6, 14.25],
                                       total=30.0, output=Path("n.wav"))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "adelay=1600|1600" in graph and "adelay=14250|14250" in graph
    assert "amix=inputs=2:normalize=0" in graph and "apad=whole_dur=30.000" in graph


def test_mix_priority_music_ducked_and_faded():
    cmd = build_mix_cmd(TOOLS, narration=Path("n.wav"), total=60, output=Path("m.m4a"), music=Path("music.mp3"),
                        music_volume_db=-24, music_fade_in=3, music_fade_out=5, ducking=True,
                        sfx=[(Path("s.mp3"), 12.0)], sfx_volume_db=-20, loudness_lufs=-16, true_peak_db=-1.5)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "-stream_loop" in cmd
    assert "volume=-24dB" in graph and "sidechaincompress" in graph
    assert "afade=t=in:st=0:d=3.000" in graph and "afade=t=out:st=55.000:d=5.000" in graph
    assert "volume=-20dB" in graph and "adelay=12000|12000" in graph
    assert "loudnorm=I=-16" in graph
    # narration is the first (reference) input of the mix
    assert "[narr][musd][sfx0]amix=inputs=3:normalize=0:duration=first" in graph


def test_music_bed_loops_with_crossfade_and_normalizes():
    cmd = build_music_bed_cmd(TOOLS, music=Path("song.mp3"), track_seconds=90, total=200, crossfade=4,
                              loudness_lufs=-18, output=Path("bed.flac"))
    graph = cmd[cmd.index("-filter_complex") + 1]
    # 90 + 86 + 86 = 262 s >= 200 s: three copies joined by two crossfades
    assert cmd.count("song.mp3") == 3
    assert graph.count("acrossfade=d=4.000") == 2
    assert "atrim=0:200.000" in graph and "loudnorm=I=-18" in graph


def test_music_bed_single_copy_when_track_covers_story():
    cmd = build_music_bed_cmd(TOOLS, music=Path("song.mp3"), track_seconds=90, total=60, crossfade=4,
                              loudness_lufs=-18, output=Path("bed.flac"))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert cmd.count("song.mp3") == 1 and "acrossfade" not in graph
