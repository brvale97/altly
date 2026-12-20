"""Decode real MP4 files using a synthetic window, two tones and a simulated clock."""
import os
import unittest
from contextlib import ExitStack, nullcontext
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch


@unittest.skipUnless(os.name == "nt" and find_spec("winrt"), "Windows video only")
class TrackTests(unittest.TestCase):
    def test_independent_audio_sources(self):
        import av
        import numpy as np
        from video_capture import Recording

        rate = 48000

        def tone(hz):
            return (.2 * np.sin(2 * np.pi * hz * np.arange(rate) / rate)).astype("float32")

        for mic, system in product((False, True), repeat=2):
            with self.subTest(mic=mic, system=system), TemporaryDirectory() as tmp, ExitStack() as stack:
                # Cover a full desktop and a tall window snapped to half a 4K display.
                screen = mic and system
                if screen:
                    width, height = 3840, 2160
                elif mic:
                    width, height = 1920, 2100
                else:
                    width, height = 320, 180
                session = Recording(mic_enabled=mic, system_audio=system, screen=screen)
                clock = stack.enter_context(patch("video_capture.time"))
                duration = 1 if mic else 5  # Go past the missing-audio startup check.
                clock.monotonic.return_value = 0
                clock.perf_counter_ns.side_effect = lambda: int(clock.monotonic() * 1e9)

                def advance(_):
                    clock.monotonic.return_value += .1
                    if clock.monotonic() >= duration - .001:
                        session.stop.set()

                session.stop.wait = advance
                stack.enter_context(patch("winrt.runtime.init_apartment"))
                stack.enter_context(patch("winrt.runtime.uninit_apartment"))
                stack.enter_context(patch("winrt.windows.graphics.directx.direct3d11.interop.create_direct3d11_device"))
                factory = stack.enter_context(patch("winrt.windows.graphics.capture.Direct3D11CaptureFramePool"))
                bitmap = stack.enter_context(patch("winrt.windows.graphics.imaging.SoftwareBitmap"))
                item = Mock(size=SimpleNamespace(width=width, height=height))
                pool = factory.create_free_threaded.return_value.__enter__.return_value
                pool.try_get_next_frame.return_value.content_size = item.size
                image = bitmap.create_copy_from_surface_async.return_value.get.return_value.__enter__.return_value
                image.pixel_width, image.pixel_height = width, height
                image.copy_to_buffer.side_effect = lambda pixels: pixels.fill(192)

                microphone = Mock()
                stream = microphone.return_value
                stream.samplerate = rate
                stream.start.side_effect = lambda: session.samples(tone(440)[:, None], rate, None, None)
                packets = Mock()
                packet = iter([(0, tone(730))])
                packets.read.side_effect = lambda: list(packet)
                loopback = stack.enter_context(patch("video_loopback.loopback", return_value=nullcontext(packets)))
                path = session.record(item, Path(tmp), microphone)
                self.assertEqual(microphone.call_count, int(mic))
                self.assertEqual(loopback.call_count, int(system))
                with av.open(str(path)) as clip:
                    video = clip.streams.video[0]
                    self.assertGreater(video.frames, 1)
                    self.assertEqual((video.width, video.height), (2560, 1440) if screen else (width, height))
                    self.assertEqual(len(clip.streams.audio), int(mic or system))
                    if not (mic or system):
                        continue
                    data = np.concatenate([frame.to_ndarray().ravel() for frame in clip.decode(audio=0)])
                    self.assertAlmostEqual(len(data) / rate, duration, delta=.04)
                    if not mic:
                        self.assertLess(abs(data[2*rate:]).max(), .001)
                    levels = abs(np.fft.rfft(data[:rate], n=rate)) / rate
                    for hz, enabled in ((440, mic), (730, system)):
                        if enabled:
                            self.assertGreater(levels[hz], .05)
                        else:
                            self.assertLess(levels[hz], .001)
