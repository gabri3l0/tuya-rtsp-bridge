"""Camera audio formats, PCM conversion, and direct RTP relay pipeline."""


def audio_format(audio: dict) -> dict:
    codec, rate, channels = audio["codecType"], audio["sampleRate"], audio["channels"]
    if rate <= 0 or channels <= 0:
        raise ValueError("Camera audio rate and channels must be positive.")
    if codec == 101:
        if audio["dataBit"] != 16:
            raise ValueError("Only 16-bit camera PCM audio is supported.")
        encoding, payload, swap = "L16", 97, True
    elif codec in (105, 106):
        if rate != 8000 or channels != 1:
            raise ValueError("Camera G.711 audio requires 8 kHz mono.")
        encoding, payload, swap = (
            ("PCMU", 0, False) if codec == 105 else ("PCMA", 8, False)
        )
    else:
        raise ValueError("Unsupported camera audio codec.")
    return {
        "encoding": encoding,
        "payload_type": payload,
        "clock_rate": rate,
        "channels": channels,
        "swap_samples": swap,
    }


def swap_pcm_samples(payload: bytes, channels: int) -> bytes:
    """Convert complete 16-bit PCM frames to network byte order."""
    if len(payload) % (2 * channels):
        raise ValueError("Incomplete PCM audio sample frame.")
    swapped = bytearray(len(payload))
    swapped[0::2], swapped[1::2] = payload[1::2], payload[0::2]
    return bytes(swapped)


def rtsp_pipeline(audio: dict, *, max_buffers: int, max_bytes: int) -> str:
    enc = audio["encoding"]
    if enc not in ("L16", "PCMU", "PCMA"):
        raise ValueError("Unsupported RTSP audio encoding.")
    rate, channels, pt = (
        audio["clock_rate"],
        audio["channels"],
        audio["payload_type"],
    )
    # Preserve the camera's audio RTP clock and packetization, as Go does.
    # appsrc arrival timestamps schedule forwarding only; the passthrough
    # payloader must not regenerate RTP timestamps from them.
    return (
        "appsrc name=audio_src is-live=true format=time "
        "do-timestamp=true block=false "
        f"max-buffers={max_buffers} max-bytes={max_bytes} "
        f'caps="application/x-rtp,media=audio,encoding-name={enc},'
        f"clock-rate={rate},payload={pt},channels={channels},"
        f'encoding-params=(string){channels}" '
        f"! rtppassthroughpay name=pay1 pt={pt} "
    )
