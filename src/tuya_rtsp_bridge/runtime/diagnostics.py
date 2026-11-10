"""Check native media dependencies without opening a camera or network listener."""

import importlib
import json
import subprocess
import sys

from tuya_rtsp_bridge.runtime.native_libraries import configure_gi

REQUIRED_PLUGINS = (
    "webrtcbin",
    "nicesrc",
    "nicesink",
    "dtlssrtpdec",
    "dtlssrtpenc",
    "sctpenc",
    "sctpdec",
    "appsrc",
    "appsink",
    "rtph264pay",
    "rtph264depay",
    "rtph265pay",
    "rtph265depay",
    "rtppassthroughpay",
    "rtpL16pay",
    "rtpL16depay",
    "rtppcmupay",
    "rtppcmudepay",
    "rtppcmapay",
    "rtppcmadepay",
)


def probe_media() -> list[str]:
    """Load the bindings and instantiate media objects in the worker process."""
    try:
        import gi
    except ImportError as exc:
        raise RuntimeError(
            "PyGObject is unavailable. Run uv sync --locked --extra media."
        ) from exc

    configure_gi(gi)
    for namespace in (
        "Gst",
        "GstApp",
        "GstRtp",
        "GstSdp",
        "GstWebRTC",
        "GstRtsp",
        "GstRtspServer",
    ):
        gi.require_version(namespace, "1.0")
        importlib.import_module(f"gi.repository.{namespace}")

    from gi.repository import Gst, GstRtspServer

    Gst.init(None)
    missing = [name for name in REQUIRED_PLUGINS if not Gst.ElementFactory.find(name)]
    if missing:
        raise RuntimeError("Missing GStreamer plugins: " + ", ".join(missing))
    depay = Gst.ElementFactory.make("rtph265depay", "recovery-check")
    if depay is None or depay.find_property("wait-for-keyframe") is None:
        raise RuntimeError("HEVC recovery requires GStreamer 1.26+ keyframe support.")
    if Gst.ElementFactory.make("webrtcbin", "dependency-check") is None:
        raise RuntimeError("Could not create a WebRTC element.")
    if GstRtspServer.RTSPServer.new() is None:
        raise RuntimeError("Could not create an RTSP server object.")
    return [
        f"Python {sys.version.split()[0]}",
        f"PyGObject {gi.__version__}",
        Gst.version_string(),
        f"All {len(REQUIRED_PLUGINS)} required media plugins are available.",
        "WebRTC and RTSP objects created successfully.",
        "No camera connections or network listeners were started.",
    ]


def check_media() -> dict:
    """Bound native plugin checks so a crash or stalled scan cannot hang the CLI."""
    try:
        result = subprocess.run(
            [sys.executable, "-m", "tuya_rtsp_bridge.runtime.diagnostics"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "messages": ["Media check timed out after 30 seconds."]}
    except OSError as exc:
        return {"ok": False, "messages": [f"Could not start media check: {exc}"]}

    if result.returncode:
        return {
            "ok": False,
            "messages": [
                f"Media check exited unexpectedly (code {result.returncode})."
            ],
        }
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "messages": ["Media check returned an unreadable result."]}
    if result.stderr.strip():
        report["messages"].append(
            "Native library output: " + result.stderr.strip()[-1200:]
        )
    return report


if __name__ == "__main__":
    try:
        report = {"ok": True, "messages": probe_media()}
    except Exception as exc:
        report = {"ok": False, "messages": [f"Media dependencies unavailable: {exc}"]}
    print(json.dumps(report))
