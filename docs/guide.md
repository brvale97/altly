# Altly user guide

[Download and setup](../README.md#get-started) · [Dictation](#dictation) · [Voice notes](#voice-notes) · [Screen video](#screen-video) · [Missing files](#recover-a-missing-file) · [Privacy](#privacy-and-storage) · [Troubleshooting](#troubleshooting)

## First recording

Right-click the green microphone in the Windows system tray. If it's hidden, expand the icons next to the clock. Choose **Quick guide** for a short animated tour. It shows the shortcuts registered on your PC. You can reopen it after an update or use **Replay** when Windows animations are off.

To try Altly without a Groq key, open **Settings → Dictation**, switch off **Copy transcript after recording a voice note**, then save. In an empty T3 Code message box, press **Alt+Z**, say a few words, and press **Alt+Z** again. Look for one WAV in the draft. Remove it if you're just testing. A chat service can begin uploading a draft attachment immediately.

![The Dictation page in the Windows release, with separate shortcut fields for dictation, voice notes and screen video.](images/dictate.png)

### Shortcuts and microphones

- **Press once to start and once to stop.** You can release the keys while talking. Click the stop button if you prefer.
- In **Settings → Dictation**, assign free combinations. Clearing the voice or video shortcut leaves the tray action available. Upgrades keep explicit choices. If you already use Alt+X for voice, assign video a different combination.
- **Use the main shortcut for voice notes too** lets both keys control the same voice note. Turn it off to use the main key for dictation again.
- Put your preferred microphone first and add fallbacks under **Microphones**. Include **Windows default** if you want to follow the Windows selection. **Test microphone** records up to ten seconds locally. Use **Stop test** and **Play back** before saving.
- If a microphone disconnects during dictation or a voice note, Altly tries the next device on the list. A brief gap is possible. Watch for the device name above the meter. When a preferred microphone reconnects, Altly can switch back.

## Dictation

1. Under **Settings → Connection**, enter a Groq API key and choose **Test connection**. Under **Recognition**, select a language or leave the field blank for automatic detection. A new profile starts with Dutch.
2. Click the destination text field, press **Insert**, speak, then press **Insert** again. Keep the intended field focused until the text appears.
3. Altly copies the transcript before pasting. If the editor misses the paste, check the text field first, then press **Ctrl+V**. You can disable automatic pasting in Settings.

### Names, corrections and cleanup

Under **Dictionary**, add names or specialist terms as spelling hints. For a recurring mistake, add an exact replacement such as `pie side` → `PySide`. Altly applies replacements locally.

![Dictionary settings showing spelling hints and two example replacements.](images/dictionary.png)

**AI cleanup** is on by default. It sends the transcript and spelling hints to a Groq language model to remove filler words, handle spoken corrections and add punctuation. You can edit the prompt, restore the default, change models or turn cleanup off. If cleanup fails, the original transcription is still available. Check names, numbers and corrections before sharing.

You can also turn off automatic paragraphs or remove the final period. Under **History → Recordings**, play or seek through the original audio and choose **Transcribe again** after a connection problem or a settings change. A retry copies the result to your clipboard and adds it to **Transcripts**.

## Voice notes

Click in the intended chat without selecting text. Press **Alt+Z** to record. Press it again to save, or right-click the recording indicator to discard. A quiet meter can show **Check mic** after five seconds. The one-hour safety limit, a desktop lock or a lost microphone may interrupt a note.

### Choose audio, text or both

| Desired result | Action |
| --- | --- |
| WAV in T3 Code, no automatic transcription | Turn off **Copy transcript after recording a voice note** before you record. Stop with **Alt+Z**. |
| Audio in the draft and text on the clipboard | Enable that setting and configure a Groq key. Wait for **Text copied**. |
| Text in place of the recording | While recording a voice note, press your dictation shortcut. This requires the main key to be assigned to dictation. |
| Text on the clipboard only | Hover over the active recording bar and click **Transcribe**. Paste the result where you need it. |

The optional manual transcription shortcut works during a voice note and for two minutes afterwards. **Transcribe last voice note with Groq** in the tray works for the latest note in this session until you start a new one. Long notes are sent in parts of up to ten minutes. The original WAV stays on disk. Converting a saved note to text leaves any existing attachment in the draft.

If you copied something else while transcription was running, use **Copy voice transcript** in the tray to retrieve the latest result without transcribing twice.

### Other chat apps

**Paste audio files in other chats** is on for new profiles. It controls automatic pasting outside T3 Code. A file attachment may look different from a chat app's native voice message.

| Destination | File Altly tries to paste |
| --- | --- |
| T3 Code | WAV, subject to the [draft limit](#t3-file-limits) |
| WhatsApp, WhatsApp Web and recognized Messenger web threads | Locally encoded MP3 |
| Other recognized chats, including Signal, Slack, Discord, Teams, Telegram and Google Chat | WAV |

Recognition depends on the message box and conversation information Windows exposes. Keep the intended chat open. If automatic paste is unavailable, use **Restore voice note** and check the recipient before attaching the file.

## Screen video

Use Windows 11 with Windows Graphics Capture. A microphone is needed only if you leave it on. Recording a video works outside T3 Code too. Automatic video paste targets T3 Code.

1. For automatic paste, start in the intended T3 Code message box. Press **Alt+X** or choose **Screen video · Start / stop** in the tray.
2. Point at a window, check the outline, then click. The arrow beside **Window** lists other available windows. For an entire display, choose **Screen** and click the display. **Esc** or **Alt+X** dismisses the picker before recording starts.
3. Speak when the timer runs. Drag the timer to move the bar. Drop it against an edge to collapse it, then click the red tab to bring it back.
4. Stop with **Alt+X** or the red stop button. The trash button discards the recording. Check the original draft and the saved-file notice.

**Microphone** and **System audio** start on each time you open the picker. Before choosing a window or screen, click the microphone to leave out your voice or the speaker to leave out playback. Turn both off for video without an audio track. System audio includes all apps playing through the default Windows output, even when you pick a single window. Use headphones to avoid recording speaker sound twice. If you change outputs, start a new recording.

**Window** includes content you open inside the selected window, even a different browser tab. Other windows stay out of the picture. **Screen** includes visible notifications and other windows on the chosen display. Protected content can appear black. Minimizing a window may freeze its picture.

**Demo · Show bar in next video** in the tray includes the moving controls in one recording. Turn it on before picking the source. Choosing a source consumes the option even if you later discard the video. Dismissing the picker leaves it armed.

The MP4 contains H.264 video at up to 15 fps and, when audio is enabled, one mono AAC track. **Screen** recordings fit within 2560 × 1440 to keep small text readable. The limits rotate for portrait displays. **Window** keeps the original size up to 4,194,304 pixels and 2560 pixels on the longest side, rounding down to even dimensions. For example, a 1920 × 2100 window keeps its full resolution. Larger recordings may reach the 50 MiB attachment limit sooner. If the output is unavailable, Altly warns you and continues with the microphone only if you enabled it. Locking Windows, losing the source or reaching 15 minutes interrupts delivery. Check the local file.

## Recover a missing file

Check the original draft first. A slow upload can look like a missed paste. Altly uses the Windows clipboard and checks the focused editor. It cannot confirm every attachment and will not automatically repeat an issued paste.

| What you need | Where to find it |
| --- | --- |
| The attachment you just recorded | Drag the saved notice into the correct message box. This keeps your current clipboard text. |
| An older voice note | In the tray, open **Restore voice note**, choose one of the latest twelve recordings, then **Copy WAV**, **Copy MP3** or **Copy path for T3**. For older files, use **Open voice notes**. |
| A screen recording | Click **Show file** on the notice or open **Video files → Open videos**. You can also copy the latest MP4 or its path from that menu. |
| Dictated text | Open **History → Transcripts** or retry the original recording under **Recordings**. |

### T3 file limits

Altly uses a conservative **50 MiB** limit for automatic T3 paste. A particular T3 connection may accept more.

- **Video** uses the size of the new MP4. Above 50 MiB, Altly supplies the source PC name and full Windows path.
- **Audio** counts the new WAV together with visible WAVs in the draft. Altly also falls back to a path if a visible WAV has an unknown size or file copy fails.

A path identifies a local file. It grants no access. Keep the source PC reachable if your agent can already read it. Otherwise, attach a file the recipient can open. Review paths for sensitive information before sharing. Dragging a saved video notice supplies the actual MP4.

## Privacy and storage

| Action | What happens |
| --- | --- |
| Dictate | A local speech detector checks the recording. Groq receives speech for transcription, along with configured prompt and dictionary hints. AI cleanup, if enabled, also sends text to Groq. |
| Stop a voice note | Altly saves audio locally. With a configured key and automatic transcription enabled, it sends the note to Groq even if you never send the draft or paste fails. Cancelled and interrupted notes skip automatic transcription. |
| Record a video | Capture and encoding run on your PC. Altly does not send the video to Groq. |
| Attach to a draft | Your chat client may upload the attachment before you send. Check the conversation and the file yourself. |

Open `%APPDATA%\GroqInsertDictation` in Explorer to inspect local data.

| Location | Retention |
| --- | --- |
| `recordings\` and `history.json` | Up to 20 dictation recordings and 20 transcripts. **Clear history** removes both collections. |
| `voice-notes\` | WAV originals and any MP3 copies remain until you remove them. Delete both formats when cleaning up. |
| `video-notes\` | Saved MP4s remain until you remove them. |
| `settings.json` | Preferences. Altly uses Windows Credential Manager for the API key when available. The file can contain a fallback key. Keep it private. |

**Keep voice transcripts in Win+V and History** is optional. Windows clipboard history must also be enabled to use **Win+V**. Clear Windows clipboard history separately from Altly history. Clearing either history leaves saved voice notes and videos in their own folders.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Shortcut does nothing | Try the tray action. Check **Settings → Dictation** for a disabled shortcut or another app using the same combination. |
| No microphone found | Connect the device, check Windows microphone permission, and add an available input to the priority list. |
| No speech detected | Listen to the recording in **History**. A short or quiet phrase may need a retry. |
| Unexpected language | Check **Recognition**. For automatic detection, clear the language field. |
| Wrong spelling | Add the name to **Dictionary**. For consistent errors, add a replacement too. |
| No attachment | Follow [Recover a missing file](#recover-a-missing-file). Avoid a second paste until you have checked the draft. |
| Screen video unavailable | Check Windows Graphics Capture support and make sure you extracted the entire ZIP. Finish any microphone test first. |

The tray menu includes **Check for updates** and **Open log file**. Review logs before sharing them. For a reproducible problem, [open an issue](https://github.com/brvale97/altly/issues/new) with the app version, Windows version, steps and expected result. Leave out keys, private messages and personal recordings.
