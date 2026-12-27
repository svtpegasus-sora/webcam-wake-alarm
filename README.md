# Webcam wake-up alarm

[Tiếng Việt](README.vi.md)

An alarm clock that checks whether you actually got up. At the set time it looks through the PC's webcam, and while you are still in bed it speaks a Vietnamese wake-up line on the speakers and pushes a loud notification to your phone. It stops by itself once you have left the room.

I built it for myself and use it on Windows 11. All image processing is local: no frame is ever saved or sent anywhere.

## How it works

```mermaid
flowchart TD
    A[Task Scheduler starts alarm.py] --> B[Wait until alarm_time]
    B --> C[Grab one webcam frame]
    C --> D{YOLO11n: person?}
    D -- "no, and frame is bright" --> E{Absent for 3 min?}
    E -- yes --> F[Done]
    E -- no --> C
    D -- "in bed / in room / too dark to tell" --> G{2 min since last ring?}
    G -- no --> C
    G -- yes --> H[Make voice clip] --> I[Push to phone] --> J[Wake screen, play on speakers] --> C
```

It gives up after `give_up_after_minutes` in any case.

## Problems worth solving

| Problem | What the code does |
|---|---|
| Detectors are trained mostly on upright people and miss someone lying down | If nobody is found, retry on the frame rotated 90° both ways and map the boxes back |
| Dark room or camera error: is anyone there? | Fail safe: treat it as "still in bed" and keep ringing |
| The free online voice service sometimes closes the connection without audio | Fall back from offline CPU voice, to online voice, to the last saved clip |
| Monitor speakers disappear from Windows while the monitor sleeps | Wake the screen, wait for the audio device to come back, else use the default device |
| A desk inside the bed area looks like "in bed" | `--wake` also reads real mouse/keyboard activity, ignoring the script's own fake input |

## Setup

Needs Windows, a webcam and Python 3.11+.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.toml config.toml
```

Then double-click `MoCaiDat.bat` to open the settings window (its labels are in Vietnamese): alarm time, weekdays, bed area, voice, speakers, phone push. It also creates the Task Scheduler entry. `TatBaoThuc.bat` stops a ringing alarm.

For phone push, install the [ntfy](https://ntfy.sh) app and subscribe to a hard-to-guess topic; anyone who knows the name can read it. Telegram works too.

```powershell
python alarm.py --preview      # live camera window with detections
python alarm.py --test-voice   # ring once, no camera
python alarm.py --now          # run the whole routine right away
python alarm.py --wake         # check now and wake me if I'm here
```

`--wake` lets another program, such as a chat bot, wake you on request. It prints `STATE=in_bed|in_room|dark|absent|no_camera`, then `RESULT=up|asleep` if it had to keep calling. Whoever can trigger it learns whether you are in the room, so connect it only to people you trust.

### Voices

- `vi-VN-HoaiMyNeural`, `vi-VN-NamMinhNeural`: Microsoft voices through `edge-tts` (online).
- [VieNeu](https://pypi.org/project/vieneu/) on the CPU, offline after the first model download: `pip install vieneu`, then set `tts_voice` to a preset name or to a 3-8 second `.wav` sample to clone. Only clone your own voice or one you have permission to use.

## Privacy

- Frames stay in RAM on the PC. Only the alarm text (and its audio) goes out, to the voice and push services you enable.
- `config.toml`, `alarm.log`, voice clips and samples are git-ignored: they hold tokens and show when you are home and asleep.

## Tests

```powershell
pip install pytest
pytest
```

The tests cover the logic without a camera, speakers or network: box mapping, voice fallbacks, the wake loop, input detection and the config editor.

## Limits

- The PC must be on or asleep (not shut down), with the user logged in.
- Phones do not auto-play the attached voice clip; the PC speakers do the waking.
- One person per room: it detects a person, not who it is.

## Credits and license

Person detection by [Ultralytics YOLO11](https://github.com/ultralytics/ultralytics). Licensed under [AGPL-3.0](LICENSE), as Ultralytics is. Built with help from an AI coding assistant (Claude).
