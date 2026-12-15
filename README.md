# ![Altly | Your voice, three ways](docs/images/altly.png)

**Altly** is a Windows tray app for dictation, voice notes and screen recording. **Press once to start and again to stop.**

**[Download for Windows x64](https://github.com/brvale97/altly/releases/latest/download/GroqInsertDictation-win64.zip)** · [Release notes](https://github.com/brvale97/altly/releases/latest) · [User guide](docs/guide.md) · [Build from source](docs/development.md)

The 0.2.18 download still uses the **Groq Insert Dictation** name. Updates keep your settings.

## Pick a shortcut

| Default | What to do | What you get |
| --- | --- | --- |
| <kbd>Insert</kbd> | Click a text field and speak. | Editable text, also copied to the clipboard. |
| <kbd>Alt+Z</kbd> | Record a voice note. | WAV in T3 Code, MP3 in WhatsApp and supported Messenger web chats. |
| <kbd>Alt+X</kbd> | Pick a window or screen. | An MP4 with your voice, ready for your T3 Code draft. |

![Dictation turns speech into “See you at three!” while a voice note keeps the audio as a file.](docs/images/voice.png)

**Want just the audio?** Turn off **Copy transcript after recording a voice note** in **Settings → Dictation**. Altly can then paste the recording into T3 Code without transcribing it.

**Changed your mind?** Press <kbd>Insert</kbd> during a voice note to paste text instead. This uses the default shortcuts and requires a Groq key. [See the voice note options](docs/guide.md#voice-notes).

## Show a bug in T3 Code

![Focus the T3 Code draft, press Alt+X, choose one window, narrate the bug, then stop and check the MP4.](docs/images/screen-video.gif)

1. Click the intended message box and press <kbd>Alt+X</kbd>. Recording starts **after you choose** a window or screen.
2. Wait for the timer, reproduce the bug and explain what you expected. Drag the bar to an edge to tuck it away.
3. Press the shortcut again. Check the original draft before adding anything manually. If the file is missing, drag the saved recording notice into the draft.

A window recording keeps other windows out of the picture. **System audio** is on by default and includes all apps on the default Windows output. Click the speaker button before choosing a source to record only your mic for that video; it turns back on for the next recording. A full display can include notifications. Above 50 MiB, Altly offers the PC name and file path in T3 Code. [Capture controls and file limits](docs/guide.md#screen-video)

## Get started

1. **Extract the entire ZIP** into a permanent folder. Keep `_internal` beside `GroqInsertDictation.exe` and run the EXE. Use Windows 11 for screen recording.
2. Right-click the green microphone in the system tray. Open **Settings → Dictation** to test your microphone and change shortcuts. Choose **Quick guide** in the tray for a walkthrough.
3. For speech-to-text, enter your Groq API key under **Connection**. In **Recognition**, change the default language from Dutch or clear it for automatic detection.

You can [teach Altly names and technical terms](docs/guide.md#names-corrections-and-cleanup), set a backup microphone, or retry a failed transcription from **History**.

## Know what leaves your PC

- **Dictation** sends speech to Groq. Optional AI cleanup also sends the transcript for editing.
- **Voice notes** go to Groq on stop if you have a key and automatic transcription is on. New profiles enable this setting by default.
- **Video** is encoded locally with microphone audio and, by default, system audio. Altly keeps your MP4 on your PC.

**Only you send the message.** Your chat app may upload an attachment as soon as it enters a draft.

[Privacy and storage](docs/guide.md#privacy-and-storage) · [Recover a missing file](docs/guide.md#recover-a-missing-file) · [Troubleshooting](docs/guide.md#troubleshooting)

## Source and license

Altly is licensed under [GPL-3.0-only](LICENSE). See the [build and test instructions](docs/development.md), [third-party notices](THIRD_PARTY_NOTICES.md) and [release sources](https://github.com/brvale97/altly/releases/latest).
