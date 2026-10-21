"""Combine camera video and audio format selection."""

from tuya_rtsp_bridge.cameras.camera_config import parse_skill
from tuya_rtsp_bridge.media.audio import audio_format
from tuya_rtsp_bridge.media.video import select_video


def select_media(skill_text: str, resolution: str) -> dict:
    """Combine selected video and audio formats without guessing missing metadata."""
    if resolution not in ("hd", "sd"):
        raise ValueError("Camera resolution must be hd or sd.")
    skill = parse_skill(skill_text)
    formats = select_video(skill["videos"], resolution)
    formats["audio"] = audio_format(skill["audios"][0]) if skill["audios"] else None
    return formats
