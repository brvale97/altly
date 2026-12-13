"""Interactive Windows smoke test. Never open a microphone or a display capture."""
import time
from threading import Thread, Event

import numpy as np
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import Qt
from winrt.windows.graphics.capture.interop import create_for_window

from video_capture import Recording


class Tone:
    samplerate = 48000
    active = False

    def __init__(self, callback):
        self.callback = callback
        self.done = Event()

    def start(self):
        self.active = True
        self.thread = Thread(target=self.emit)
        self.thread.start()

    def emit(self):
        data = (.25 * np.sin(np.arange(2400) * (440 * 2 * np.pi / self.samplerate))).astype("float32")
        start = time.monotonic()
        index = 0
        while not self.done.is_set():
            self.callback(data[:, None], len(data), None, None)
            index += 1
            self.done.wait(max(0, start + index / 20 - time.monotonic()))

    def stop(self):
        self.active = False
        self.done.set()
        self.thread.join()

    def close(self):
        if self.active:
            self.stop()


def run(app, directory, cancel=False, demo=False):
    screen = QLabel()
    screen.setWindowFlags(Qt.WindowType.FramelessWindowHint)
    screen.setGeometry(120, 120, 640, 360)
    screen.setAlignment(Qt.AlignmentFlag.AlignCenter)
    screen.setStyleSheet("background:#ee3322;color:white;font: bold 38px 'Segoe UI'")
    screen.show()
    cover = QLabel("This blue window must never appear")
    cover.setGeometry(180, 180, 300, 180)
    cover.setStyleSheet("background:blue")
    cover.show()
    app.processEvents()
    item = create_for_window(int(screen.winId()))
    recording = Recording()
    if demo:
        from video_strip import RecordingStrip
        from video_picker import Window
        strip = RecordingStrip()
        source = Window(int(screen.winId()), 0, "Test")
        assert strip.begin()
        strip.move(145, 145)
        recording.overlay = strip.overlay(source)
    result = []
    worker = Thread(target=lambda: result.append(recording.record(item, directory, Tone)))
    worker.start()
    start = time.monotonic()
    while worker.is_alive():
        elapsed = time.monotonic() - start
        screen.setText(f"Video test    {elapsed:04.1f}")
        if elapsed > 1.8:
            screen.resize(720, 405)
        if demo:
            strip.update_level(int(elapsed), .25)
            if elapsed > 2:
                strip.move(400, 310)
            recording.overlay = strip.overlay(source)
        if cancel and elapsed > .8:
            recording.cancel()
        if elapsed > 4:
            recording.stop.set()
        app.processEvents()
        time.sleep(.025)
    worker.join()
    assert len(result) == 1
    assert not list(directory.glob("*.part"))
    if cancel:
        assert result[0] is None
        print("cancel OK")
    else:
        import av
        with av.open(str(result[0])) as parsed:
            audio, video = parsed.streams.audio[0], parsed.streams.video[0]
            print(audio.frames, video.frames, parsed.duration, result[0])
            assert video.frames > 20 and audio.frames > 40 and not recording.interrupted
            assert abs(float(video.duration*video.time_base - audio.duration*audio.time_base)) < .25
            positions = []
            for frame in parsed.decode(video=0):
                rgb = frame.to_ndarray(format="rgb24")
                assert not np.any((rgb[:,:,2] > 170) & (rgb[:,:,0] < 60) & (rgb[:,:,1] < 60))
                if demo:
                    # Moving mint level meter from the actual MP4, not a GUI screenshot.
                    y, x = np.where((rgb[:, :, 1] > 165) & (rgb[:, :, 0] < 180) & (rgb[:, :, 2] > 130))
                    if len(x) > 40:
                        positions.append(float(x.mean()))
                else:
                    assert np.mean(rgb[:,:,0] > 200) > .95
            if demo:
                assert len(positions) > 20 and max(positions) - min(positions) > 80, positions
                strip.close()
        print("window isolation OK")
    screen.close()
    cover.close()
