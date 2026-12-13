# Third-party notices

Groq Insert Dictation v0.2.18 is licensed under the GNU GPL version 3 only.
See GPL-3.0.txt in the distribution or LICENSE in the application source.
It comes without warranty. The components below retain their own licenses.

Groq Insert Dictation bundles Python and the packages listed in
`requirements.txt`. The license files that ship with each package are copied
next to this file in the Windows build (`licenses\<package>-<version>`).

## Qt for Python (PySide6) and Qt

The user interface uses Qt for Python (PySide6 Essentials 6.11.2) and the Qt 6
libraries it contains. PyPI lists PySide6 as "available under both Open Source
(LGPLv3 or GPLv2 or GPLv3) and commercial license"
(https://pypi.org/project/PySide6/, checked 2026-10-06). This app uses it
under the GNU Lesser General Public License version 3; the full texts of the
LGPLv3 and the GPLv3 it refers to are included as `LGPL-3.0.txt` and
`GPL-3.0.txt`.

The app is distributed as a folder build: the Qt and PySide6 libraries are
separate, unmodified DLLs and Python extension modules in `_internal\PySide6`
and `_internal\shiboken6`, so they can be replaced with compatible versions.
Source code for Qt for Python is available from https://code.qt.io/ and
https://download.qt.io/official_releases/QtForPython/.

## Local video recording

Python/WinRT connects to Windows Graphics Capture. PyAV and its bundled
FFmpeg DLLs encode MP4 locally using libx264 and AAC. The Windows wheel also
includes libx265. This distribution includes GPL components. The upstream
patch to FFmpeg's configure script is included with the build scripts.

Get the application source and Video-sources-0.2.18.zip from
https://github.com/brvale97/groq-windows/releases/tag/v0.2.18 .
The archive contains PyAV 19.1.0, FFmpeg 9.1, the Windows codec sources and
the pyav-ffmpeg 9.1-2 recipes and patches. See its README for details.

Application build on x64 Windows with Python 3.13 and PowerShell

    .\build-app.ps1 -Bridge

Upstream build inputs

- https://github.com/PyAV-Org/PyAV/tree/v19.1.0
- https://github.com/PyAV-Org/pyav-ffmpeg/tree/9.1-2
- https://ffmpeg.org/
- https://www.videolan.org/developers/x264.html
- https://github.com/Multicorewareinc/x265

## Other components

The replaceable lameenc extension encodes WhatsApp attachments locally.
Its license is bundled under licenses/lameenc-1.9.0. Sources for the binding
and LAME are at https://github.com/chrisstaite/lameenc and https://lame.sourceforge.io/.

Python (PSF License), NumPy, Pillow, sounddevice/PortAudio, groq, keyring,
pyautogui, pyperclip and truststore are bundled under their own licenses;
see the `licenses` folder.

Local speech detection uses the Silero VAD model (MIT) through ONNX Runtime
(MIT). Silero's license ships with the model in `_internal\assets`; ONNX Runtime
and its dependencies' license texts are included in the `licenses` folder.
