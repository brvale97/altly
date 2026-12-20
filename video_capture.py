"""One Windows Graphics Capture item with independently optional microphone and system audio."""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack
from datetime import timedelta
from fractions import Fraction
from math import sqrt
from pathlib import Path

FPS = 15
MAX_SECONDS = 15 * 60


def dimensions(width, height, *, screen=False):
    # A short-edge cap would blur tall, half-desktop windows on a 4K monitor.
    # Give windows a pixel budget while keeping the desktop's 1440p bounds.
    limit = 1440 / min(width, height) if screen else sqrt(2048**2 / (width * height))
    scale = min(1, 2560 / max(width, height), limit)
    return max(2, int(width * scale) & ~1), max(2, int(height * scale) & ~1)


def unpainted_growth(bgra, old_width, old_height):
    height, width = bgra.shape[:2]
    if width <= old_width and height <= old_height:
        return False
    alpha = bgra[:, :, 3]
    # The previous surface may occupy the top left or a contiguous prefix.
    old_count = old_width * old_height
    return ((not alpha[:, old_width:].any() and not alpha[old_height:, :].any())
            or (old_count < width * height and not alpha.reshape(-1)[old_count:].any()))


def with_controls(pixels, overlay):
    """Blend a single immutable strip snapshot, constrained to the source."""
    import numpy as np

    x, y, bar = overlay
    height, width = pixels.shape[:2]
    h, w = bar.shape[:2]
    if h > height or w > width:
        scale = min(height / h, width / w)
        h, w = max(1, int(h * scale)), max(1, int(w * scale))
        bar = bar[(np.arange(h) / scale).astype(int)[:, None], (np.arange(w) / scale).astype(int)]
    x, y = min(max(0, x), width - w), min(max(0, y), height - h)
    result = pixels.copy()
    region = result[y:y+h, x:x+w, :3]
    alpha = bar[:, :, 3:].astype(np.uint16)
    region[:] = (bar[:, :, :3] * alpha + region * (255 - alpha) + 127) // 255
    return result


def microphone(settings, callback):
    import sounddevice as sd

    config = json.loads(settings.read_text(encoding="utf-8-sig")) if settings.exists() else {}
    devices = sd.query_devices()
    for selector in config.get("input_devices") or [""]:
        if selector.startswith("wasapi:"):
            candidates = [i for host in sd.query_hostapis() if host["name"] == "Windows WASAPI"
                          for i in host["devices"] if devices[i]["name"] == selector[7:]]
        elif selector.isdigit():
            candidates = [int(selector)]
        elif selector:
            candidates = [i for i, d in enumerate(devices) if selector.lower() in d["name"].lower()]
        else:
            candidates = [sd.default.device[0]]
        for index in candidates:
            if not 0 <= index < len(devices) or not devices[index]["max_input_channels"]:
                continue
            try:
                return sd.InputStream(device=index, channels=1, samplerate=devices[index]["default_samplerate"],
                                      callback=callback, dtype="float32")
            except sd.PortAudioError:
                continue
    raise RuntimeError("Microphone unavailable")


class AudioMix:
    """Place timestamped loopback packets on the continuous audio timeline."""

    def __init__(self, rate, origin_ns):
        self.rate = rate
        self.origin_ns = origin_ns
        self.packets = deque()
        self.end = None

    def add(self, stamp_ns, block):
        start = round((stamp_ns - self.origin_ns) * self.rate / 1e9)
        # Smooth clock jitter within a run, but keep real gaps between sounds.
        if self.end is not None and abs(start - self.end) < self.rate * .002:
            start = self.end
        self.packets.append((start, block))
        self.end = start + len(block)

    def mix(self, position, mic):
        import numpy as np

        end = position + mic.shape[1]
        while self.packets:
            start, block = self.packets[0]
            if start >= end:
                break
            left, right = max(position, start), min(end, start + len(block))
            if left < right:
                mic[0, left-position:right-position] += .8 * block[left-start:right-start]
            if start + len(block) > end:
                break
            self.packets.popleft()
        np.clip(mic, -1, 1, out=mic)


class Recording:
    """A session cannot change sources. Only an explicit stop enables delivery."""

    def __init__(self, *, mic_enabled=True, system_audio=False, screen=False):
        self.screen = screen
        self.mic_enabled = mic_enabled
        self.system_audio = system_audio
        self.audio_failed = False
        self.overlay = None
        self.stop = threading.Event()
        self.discard = threading.Event()
        self.closed = threading.Event()
        self.started = None
        self.level = 0.0
        self.interrupted = False
        self.audio = queue.Queue(maxsize=512)

    def cancel(self):
        self.discard.set()
        self.stop.set()

    def samples(self, data, frames, timing, status):
        if self.stop.is_set():
            return
        try:
            self.audio.put_nowait(data.T.copy())
            self.level = float(abs(data).max())
        except queue.Full:
            self.interrupted = True
            self.stop.set()

    def open_loopback(self, cleanup, rate):
        if not self.system_audio:
            return None
        from video_loopback import loopback
        try:
            return cleanup.enter_context(loopback(rate))
        except OSError:
            logging.exception("Cannot open system audio")
            self.audio_failed = True
            return None

    def record(self, item, directory, stream_factory):
        import av
        import winrt.runtime as rt
        from winrt.windows.graphics.capture import Direct3D11CaptureFramePool
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device

        rt.init_apartment(rt.ApartmentType.MULTI_THREADED)
        part = directory / (uuid.uuid4().hex + ".part")
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with ExitStack() as cleanup:
                token = item.add_closed(lambda *_: self.closed.set())
                cleanup.callback(item.remove_closed, token)
                device = create_direct3d11_device()
                cleanup.callback(device.close)
                fmt = DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED
                size = item.size
                pool = cleanup.enter_context(Direct3D11CaptureFramePool.create_free_threaded(device, fmt, 2, size))
                session = cleanup.enter_context(pool.create_capture_session(item))
                session.include_secondary_windows = False
                session.min_update_interval = timedelta(seconds=1 / FPS)
                stream = stream_factory(self.samples) if self.mic_enabled else None
                if stream is not None:
                    cleanup.callback(stream.close)
                rate = int(stream.samplerate) if stream is not None else 48000
                if self.stop.is_set():
                    return None
                with av.open(str(part), "w", format="mp4") as output:
                    source = self.open_loopback(cleanup, rate)
                    has_audio = stream is not None or source is not None
                    self.encode(output, stream, session, pool, device, fmt, size, source, rate)
            if self.discard.is_set() or not part.exists():
                return None
            # A damaged or empty recording must never be pasted.
            with av.open(str(part)) as check:
                if not check.streams.video or not check.streams.video[0].frames:
                    raise RuntimeError("Missing video")
                if has_audio and not (check.streams.audio and check.streams.audio[0].frames):
                    raise RuntimeError("Missing audio")
            return part.rename(part.with_suffix(".mp4"))
        finally:
            rt.uninit_apartment()
            part.unlink(missing_ok=True)

    def encode(self, output, stream, session, pool, device, fmt, size, source, rate):
        import av
        import numpy as np
        from winrt.windows.graphics.imaging import SoftwareBitmap

        video = output.add_stream("libx264", rate=FPS)
        video.width, video.height = dimensions(size.width, size.height, screen=self.screen)
        video.pix_fmt = "yuv420p"
        video.options = {"preset": "veryfast", "crf": "23", "tune": "zerolatency"}
        video.codec_context.thread_count = 4
        audio = None
        if stream is not None or source is not None:
            audio = output.add_stream("aac", rate=rate)
            audio.layout = "mono"
            audio.bit_rate = 96000
        samples = 0
        pending = deque()

        def write_audio(final=False):
            nonlocal samples, source
            if audio is None:
                return
            if source is not None:
                try:
                    for stamp, block in source.read():
                        mix.add(stamp, block)
                except OSError:
                    logging.exception("Lost system audio")
                    source = None
                    self.audio_failed = True
            # Without a mic, the recording clock provides silence between
            # loopback packets. WASAPI may deliver nothing while apps are idle.
            limit = (time.perf_counter_ns() - mix.origin_ns) * rate // 1_000_000_000
            if source is not None and not final:
                limit -= int(.08 * rate)
            if stream is None:
                remaining = limit - samples
                while remaining > 0:
                    count = min(1024, remaining)
                    pending.append(np.zeros((1, count), dtype=np.float32))
                    remaining -= count
            else:
                while not self.audio.empty():
                    pending.append(self.audio.get_nowait())
            while pending:
                if source is not None and not final and samples + pending[0].shape[1] > limit:
                    break
                data = pending.popleft()
                if mix.packets:
                    mix.mix(samples, data)
                if stream is None:
                    self.level = float(abs(data).max())
                frame = av.AudioFrame.from_ndarray(data, format="flt", layout="mono")
                frame.sample_rate = rate
                frame.time_base = Fraction(1, rate)
                frame.pts = samples
                samples += frame.samples
                output.mux(audio.encode(frame))

        last = None
        tick = -1
        pixels = None
        growth = None

        def convert(image):
            # The source window can resize while the MP4 dimensions stay fixed.
            scaled = image.shape[:2] != (video.height, video.width)
            return av.VideoFrame.from_ndarray(image, format="bgra").reformat(
                video.width, video.height, "yuv420p", interpolation="LANCZOS" if scaled else None)

        # Keep a clean source for the demo even when a static window sends
        # no new frames. Normal recordings reuse their converted video frame.
        demo = self.overlay is not None
        session.start_capture()
        try:
            if self.stop.is_set():
                return
            mix = AudioMix(rate, time.perf_counter_ns())
            if stream is not None:
                stream.start()
            self.started = time.monotonic()
            while not self.stop.is_set():
                elapsed = time.monotonic() - self.started
                if self.closed.is_set() or (stream is not None and not stream.active) or elapsed >= MAX_SECONDS:
                    self.interrupted = True
                    break
                write_audio()
                if elapsed > 4 and (last is None or (audio is not None and samples == 0)):
                    raise RuntimeError("No audio or picture")
                now = int(elapsed * FPS)
                if now > tick:
                    incoming = pool.try_get_next_frame()
                    if incoming is not None:
                        with incoming:
                            actual = incoming.content_size
                            if actual == size:
                                with SoftwareBitmap.create_copy_from_surface_async(incoming.surface).get() as bmp:
                                    # The reported content size can lead the actual GPU surface.
                                    if (bmp.pixel_width, bmp.pixel_height) != (size.width, size.height):
                                        continue
                                    if pixels is None:
                                        pixels = np.zeros((size.height, size.width, 4), dtype=np.uint8)
                                    bmp.copy_to_buffer(pixels.reshape(-1))
                                # On growth WGC sometimes returns the old image padded
                                # to the new size with transparent rows or columns.
                                if not growth or not unpainted_growth(pixels, *growth[:2]):
                                    growth = None
                                    last = pixels.copy() if demo else convert(pixels)
                        if actual != size and actual.width > 0 and actual.height > 0:
                            growth = (size.width, size.height, elapsed)
                            size, pixels = actual, None
                            pool.recreate(device, fmt, 2, size)
                    # A deliberately transparent window might never repaint.
                    if growth and pixels is not None and elapsed - growth[2] >= .4:
                        growth = None
                        last = pixels.copy() if demo else convert(pixels)
                    if last is not None:
                        rendered = convert(with_controls(last, self.overlay)) if demo else last
                        rendered.pts = 0 if tick < 0 else now
                        output.mux(video.encode(rendered))
                        tick = now
                self.stop.wait(.008 if last is None else min(.025, max(.002, (tick+1)/FPS - elapsed)))
        finally:
            if stream is not None:
                stream.stop()
            session.close()
        if not self.discard.is_set():
            write_audio(final=True)
            output.mux(video.encode())
            if audio is not None:
                output.mux(audio.encode())
