"""WASAPI shared-mode loopback on the recording thread's WinRT apartment."""
import ctypes as c
import struct
import time
import uuid
from contextlib import contextmanager, ExitStack

import numpy as np

PTR = c.c_void_p
UINT = c.c_uint32
LOOPBACK = 0x00020000
AUTOCONVERTPCM = 0x80000000
SRC_DEFAULT_QUALITY = 0x08000000
SILENT = 2
TIMESTAMP_ERROR = 4


def guid(value):
    return c.create_string_buffer(uuid.UUID(value).bytes_le)


def method(index, name, *args):
    # ctypes' COM binding passes 'this' and raises OSError for failed HRESULTs.
    return c.WINFUNCTYPE(c.HRESULT, *args)(index, name)


@contextmanager
def loopback(rate):
    """Let the Windows mixer convert the default output to the mic's mono float format."""
    with ExitStack() as cleanup:
        def interface():
            pointer = PTR()

            def release():
                if pointer:
                    c.WINFUNCTYPE(UINT)(2, "Release")(pointer)

            cleanup.callback(release)
            return pointer

        enumerator, device, client, capture = (interface() for _ in range(4))
        create = c.OleDLL("ole32").CoCreateInstance
        create.argtypes = [PTR, PTR, UINT, PTR, PTR]
        create(guid("bcde0395-e52f-467c-8e3d-c4579291692e"), None, 1,
               guid("a95664d2-9614-4f35-a746-de8db63617e6"), c.byref(enumerator))
        method(4, "GetDefaultAudioEndpoint", UINT, UINT, PTR)(enumerator, 0, 0, c.byref(device))
        method(3, "Activate", PTR, UINT, PTR, PTR)(
            device, guid("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2"), 1, None, c.byref(client))
        # WAVEFORMATEX, WAVE_FORMAT_IEEE_FLOAT. Request a one-second capture buffer.
        fmt = struct.pack("<HHIIHHH", 3, 1, rate, rate * 4, 4, 32, 0)
        method(3, "Initialize", UINT, UINT, c.c_int64, c.c_int64, PTR, PTR)(
            client, 0, LOOPBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY, 10_000_000, 0, fmt, None)
        method(14, "GetService", PTR, PTR)(
            client, guid("c8adbd64-e71e-48a0-a4de-185c395cd317"), c.byref(capture))
        method(10, "Start")(client)
        try:
            yield Packets(capture, rate)
        finally:
            # A disconnected device may reject Stop. Still release all interfaces
            # and keep the already encoded recording.
            try:
                method(11, "Stop")(client)
            except OSError:
                pass


class Packets:
    def __init__(self, capture, rate):
        self.capture = capture
        self.rate = rate
        self.acquire = method(3, "GetBuffer", PTR, PTR, PTR, PTR, PTR)
        self.release = method(4, "ReleaseBuffer", UINT)

    def read(self):
        """GetBuffer reports QPC in 100 ns units. Idle outputs can stop sending packets."""
        data, count, flags, stamp = PTR(), UINT(), UINT(), c.c_uint64()
        while True:
            self.acquire(self.capture, c.byref(data), c.byref(count), c.byref(flags), None, c.byref(stamp))
            if not count.value:
                return
            try:
                if flags.value & SILENT:
                    continue
                samples = np.frombuffer(c.string_at(data, count.value * 4), dtype=np.float32)
                start_ns = stamp.value * 100
                if flags.value & TIMESTAMP_ERROR or not start_ns:
                    start_ns = time.perf_counter_ns() - count.value * 1_000_000_000 // self.rate
            finally:
                self.release(self.capture, count)
            yield start_ns, samples
