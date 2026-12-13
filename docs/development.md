# Building Altly on Windows

[Overview](../README.md) · [User guide](guide.md) · [Release history](https://github.com/brvale97/altly/releases)

For a ready-to-run copy, [download the Windows x64 ZIP](https://github.com/brvale97/altly/releases/latest/download/GroqInsertDictation-win64.zip). To change or build Altly, use Windows x64, PowerShell and **Python 3.13**. Windows 11 is the target for screen capture.

## Run from source

From the repository root, run the following in PowerShell.

```powershell
.\run.ps1
```

[The bootstrap script](../bootstrap.ps1) creates `.venv`, checks Python and installs the pinned [runtime dependencies](../requirements.txt). If you have multiple Python versions and no Python launcher, create the environment with Python 3.13 first.

For a separate test profile, set `$env:GROQ_DICTATION_PROFILE = "qa"` in the current PowerShell session **before** launching. Use a short name containing letters, digits, hyphens or underscores. The profile has its own data folder, keyring entry and single-instance lock. It skips automatic startup and update checks. Global shortcuts are still shared across the desktop. Assign unused keys when running beside an installed copy. Clear the variable in the shell with `Remove-Item Env:GROQ_DICTATION_PROFILE` when done.

### Configuration

Use **Settings** for normal configuration. The [example environment file](../.env.example) documents the optional legacy `.env` fallback. Keep credentials and real recordings out of Git.

| Setting | Purpose |
| --- | --- |
| `GROQ_MODEL` | Speech model, default `whisper-large-v3-turbo`. |
| `GROQ_LANGUAGE` | Language code, default `nl`. An empty value enables automatic detection. |
| `GROQ_PROMPT` | Extra spelling and vocabulary context for transcription. |
| `DICTATION_SHORTCUT` | Main hotkey, default `insert`. |
| `DICTATION_INPUT_DEVICE` | Legacy input selector. Prefer the ordered device list in Settings. |
| `PASTE_AFTER_TRANSCRIPTION` | Set to `false` for clipboard-only dictation. |

Altly uses the Windows certificate store for HTTPS. The local [Silero speech detector](../assets/README.md) ships with the app.

## Run tests

```powershell
.\bootstrap.ps1 -Profile runtime
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_video*.py"
```

The regular suite includes logic and Qt widget tests. Platform-specific tests can skip outside Windows. For an interactive check of the built recorder, run the following command on a Windows desktop after building.

```powershell
.\dist\GroqInsertDictation\GroqInsertDictation.exe --video-self-test
```

The self-test records its own red window, places a blue window over it and supplies a synthetic 440 Hz tone. It checks the decoded frames for isolation, audio timing, the moving demo bar and cancellation. It does not open a real microphone or create a chat draft.

The optional [desktop test](../tests/test_desktop_windows.py) with `GROQ_DESKTOP_E2E=1` and the [packaged desktop checks](../packaging/desktop-e2e.ps1) use real keyboard input and a microphone. Use a dedicated interactive session. [The app-specific checks](../packaging/desktop-e2e-apps.ps1) exercise Word, Edge and Chrome.

## Build and install

```powershell
.\build-app.ps1
```

The [build script](../build-app.ps1) installs the [build dependencies](../requirements-build.txt) and uses [PyInstaller](../packaging/GroqInsertDictation.spec). Existing installers and updaters depend on the original filenames.

| Output in `dist\` | Use |
| --- | --- |
| `GroqInsertDictation\` | Run the EXE here with its adjacent `_internal` and `licenses` folders. |
| `GroqInsertDictation-win64.zip` | Distribute the complete folder build. |
| `GroqInsertDictation.build.json` | Check the version, source hashes and package checksums. |
| `GroqInsertDictation.exe` | Optional standalone bridge for older updaters, built with `.\build-app.ps1 -Bridge`. |

For a per-user installation, quit the installed app from the tray, then run `.\install-app.ps1`. This copies the folder to `%LOCALAPPDATA%\Programs\GroqInsertDictation`, backs up the previous files in a timestamped folder and registers startup at login.

### Updates and sources

The installed app checks GitHub Releases at startup. The updater prefers the ZIP, compares its SHA-256 with the published manifest when provided and unpacks it beside the installation. After exit, a PowerShell helper swaps files and starts the new version. It attempts rollback if the new process exits before confirming startup. Legacy clients through 0.1.27 need the standalone EXE for their first upgrade.

For a given version, use the matching tag and video library source archive on its [release page](https://github.com/brvale97/altly/releases). Consult the [license](../LICENSE) and [third-party notices](../THIRD_PARTY_NOTICES.md) before redistribution.

## Code map

| Area | Entry points |
| --- | --- |
| Tray, settings and tour | [app.py](../app.py), [settings_ui.py](../settings_ui.py), [quick_guide.py](../quick_guide.py), [guide_animation.py](../guide_animation.py) |
| Capture, transcription and cleanup | [engine.py](../engine.py), [speech_detection.py](../speech_detection.py), [text_cleanup.py](../text_cleanup.py) |
| Chat detection, audio and clipboard | [voice_note.py](../voice_note.py), [voice_clipboard.py](../voice_clipboard.py), [windows_paste.py](../windows_paste.py) |
| Video selection, recording and delivery | [video_picker.py](../video_picker.py), [video_capture.py](../video_capture.py), [video_app.py](../video_app.py), [video_delivery.py](../video_delivery.py) |
| Settings, history and playback | [config_store.py](../config_store.py), [history.py](../history.py), [audio_player.py](../audio_player.py) |
| Windows integration | [hotkeys.py](../hotkeys.py), [windows_services.py](../windows_services.py), [updater.py](../updater.py) |

For historical benchmarks, migration notes and the earlier implementation timeline, see the [README at v0.2.18](https://github.com/brvale97/altly/blob/v0.2.18/README.md).
