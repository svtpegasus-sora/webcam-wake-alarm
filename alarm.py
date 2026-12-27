"""Webcam wake-up alarm.

Every morning: look through the webcam, and while you are still in bed / in the room,
speak a wake-up line on the PC speakers and push it to your phone (ntfy / Telegram).
Stops once nobody has been in frame for a few minutes (you left the room).

All image processing happens locally. No frame is ever saved or sent anywhere;
only the alarm text (and its TTS audio) goes out.

Usage:
    python alarm.py               # wait until alarm_time, then run
    python alarm.py --now         # start right away (for testing)
    python alarm.py --wake        # look now: if you're here, wake you; prints STATE=/RESULT= (for a chat bot)
    python alarm.py --preview     # live camera window with detections
    python alarm.py --calibrate   # drag a box around your bed, prints bed_region
    python alarm.py --test-voice  # generate + play + push one alarm, no camera
    python alarm.py --list-audio  # list speaker names for voice.output_device
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import logging
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import cv2
import requests

HERE = Path(__file__).resolve().parent
os.chdir(HERE)  # Task Scheduler starts in System32 by default; keep model/cache/log here
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

log = logging.getLogger("alarm")

ABSENT, IN_BED, IN_ROOM, DARK = "absent", "in_bed", "in_room", "dark"


# --------------------------------------------------------------------------- config

def load_config(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# --------------------------------------------------------------------------- camera

def grab_frame(index: int):
    """Open the camera, let auto-exposure settle, return one frame, close it again."""
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    try:
        if not cap.isOpened():
            return None
        frame = None
        for _ in range(15):  # first frames are often dark/blurry
            ok, f = cap.read()
            if ok:
                frame = f
        return frame
    finally:
        cap.release()


# --------------------------------------------------------------------------- detection

class Detector:
    def __init__(self, cfg: dict):
        from ultralytics import YOLO  # imported here so --test-voice works without it

        self.model = YOLO("yolo11n.pt")  # ~5 MB, downloaded on first run
        self.conf = float(cfg.get("min_confidence", 0.35))
        self.dark = float(cfg.get("dark_threshold", 25))
        bed = cfg.get("bed_region") or []
        self.bed = tuple(float(v) for v in bed) if len(bed) == 4 else None

    def _detect(self, img) -> list[tuple[float, float, float, float, float]]:
        h, w = img.shape[:2]
        res = self.model.predict(img, classes=[0], conf=self.conf, verbose=False)[0]
        return [(x1 / w, y1 / h, x2 / w, y2 / h, c)
                for (x1, y1, x2, y2), c in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist())]

    def people(self, frame) -> list[tuple[float, float, float, float, float]]:
        """Person boxes as normalized (x1, y1, x2, y2, conf).

        Someone lying in bed is often missed by a detector trained mostly on upright
        people, so if nothing is found we also try the frame rotated 90° both ways.
        """
        boxes = self._detect(frame)
        if boxes:
            return boxes
        # (rotation, map a normalized point of the rotated image back to the original)
        for rot, back in ((cv2.ROTATE_90_CLOCKWISE, lambda x, y: (y, 1 - x)),
                          (cv2.ROTATE_90_COUNTERCLOCKWISE, lambda x, y: (1 - y, x))):
            for x1, y1, x2, y2, c in self._detect(cv2.rotate(frame, rot)):
                (ax, ay), (bx, by) = back(x1, y1), back(x2, y2)
                boxes.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), c))
            if boxes:
                return boxes
        return boxes

    def classify(self, frame) -> tuple[str, list]:
        if frame is None:
            return DARK, []  # camera failed: fail safe, keep ringing
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        boxes = self.people(frame)
        if not boxes:
            # Too dark to see anyone -> we can't tell, so assume still in bed.
            return (DARK if gray.mean() < self.dark else ABSENT), boxes
        if self.bed is None:
            return IN_ROOM, boxes
        if any(in_region(b, self.bed) for b in boxes):
            return IN_BED, boxes
        return IN_ROOM, boxes


def in_region(box, region) -> bool:
    """True if the box's center lies inside the region (all normalized)."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]


# --------------------------------------------------------------------------- voice

def spoken_time(now: dt.datetime) -> str:
    return f"{now.hour} giờ" if now.minute == 0 else f"{now.hour} giờ {now.minute}"


# VieNeu v3 Turbo runs on the CPU in a child process: its RAM is freed after each ring,
# and it may live in another venv (voice.vieneu_python).
VIENEU_CODE = """
import sys
import soundfile as sf
from vieneu import Vieneu
text, voice, out = sys.argv[1:]
tts = Vieneu(backend="onnx", precision="fp32")
who = {"ref_audio": voice, "denoise": True} if voice.lower().endswith(".wav") else {"voice": voice}
audio = tts.infer(text, **who)
sf.write(out, audio * (0.95 / abs(audio).max()), tts.sample_rate, format="MP3")
"""


def speak(text: str, voice: str, path: Path, vieneu_python: str = "") -> None:
    """Write `text` to an mp3: edge-tts for "vi-VN-..." voices, else VieNeu (.wav sample to clone, or a preset name)."""
    if voice.startswith("vi-VN-"):
        import edge_tts

        asyncio.run(edge_tts.Communicate(text, voice).save(str(path)))
        return
    r = subprocess.run([vieneu_python or sys.executable, "-c", VIENEU_CODE, text, voice, str(path)], capture_output=True, timeout=180,
                       env={**os.environ, "PYTHONUTF8": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-400:] or f"exit code {r.returncode}")


def make_audio(text: str, vcfg: dict) -> Path | None:
    custom = vcfg.get("custom_voice_file", "")
    if custom:
        p = Path(custom)
        return p if p.exists() else None
    cache = HERE / "voice_cache"
    cache.mkdir(exist_ok=True)
    voice = vcfg.get("tts_voice", "vi-VN-HoaiMyNeural")
    for v in dict.fromkeys((voice, "vi-VN-NamMinhNeural")):  # edge-tts is the backup when VieNeu fails
        path = cache / (hashlib.md5(f"{v}|{text}".encode()).hexdigest()[:12] + ".mp3")
        if path.exists():
            return path
        try:
            t0 = time.time()
            speak(text, v, path, vcfg.get("vieneu_python", ""))
            log.info("Voice ready in %.0f s (%s)", time.time() - t0, v)
            return path
        except Exception as e:
            log.warning("TTS failed (%s): %s", v, e)
            path.unlink(missing_ok=True)
    # Both failed: an older clip (with an older time) still beats silence.
    old = max(cache.glob("*.mp3"), key=lambda f: f.stat().st_mtime, default=None)
    if old:
        log.info("Using the last voice clip instead: %s", old.name)
    return old


def output_devices() -> list[str]:
    """Names of the audio output devices SDL (pygame) can see."""
    import pygame
    import pygame._sdl2.audio as sdl2_audio

    pygame.mixer.init()
    try:
        return list(sdl2_audio.get_audio_device_names(False))  # False = output devices
    finally:
        pygame.mixer.quit()


def pick_device(wanted: str) -> str | None:
    """First output device whose name contains `wanted` (case-insensitive), else None."""
    if not wanted:
        return None
    try:
        names = output_devices()
    except Exception as e:
        log.warning("Could not list audio devices: %s", e)
        return None
    for name in names:
        if wanted.lower() in name.lower():
            return name
    log.info("Audio device %r not found yet. Available: %s", wanted, names)
    return None


_fake_input = 0  # Windows tick of our own last fake mouse/key input


def at_pc(seconds: float = 30) -> bool:
    """True if someone really used the mouse/keyboard in the last `seconds` (our own fake input doesn't count)."""
    if sys.platform != "win32":
        return False
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("dwTime", ctypes.c_uint32)]

    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return False
    tick = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    idle, since_fake = ((tick - t) & 0xFFFFFFFF for t in (info.dwTime, _fake_input))  # ms; the tick wraps at 32 bits
    return idle < seconds * 1000 and idle + 500 < since_fake


SPEAKER_TIMEOUT = 40  # seconds to keep trying to bring back a monitor's speakers


def wake_screen() -> None:
    """Ask Windows to turn the monitor back on. Windows only; does nothing elsewhere.

    Fakes user input (1px mouse nudge, F15 key) and also asks the display directly.
    None of this can switch on a monitor that was turned off with its own button.
    """
    global _fake_input
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]

        MOUSEEVENTF_MOVE, VK_F15, KEYEVENTF_KEYUP = 0x0001, 0x7E, 0x0002
        ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x1, 0x2
        HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, MONITOR_ON = 0xFFFF, 0x0112, 0xF170, -1
        user32 = ctypes.windll.user32
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        desktop = user32.OpenInputDesktop(0, False, 0x0100)
        if desktop:
            user32.CloseDesktop(desktop)
        sent = 0
        for dx in (1, -1):
            inp = INPUT(type=0, mi=MOUSEINPUT(dx, 0, 0, MOUSEEVENTF_MOVE, 0, 0))
            sent += user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        user32.keybd_event(VK_F15, 0, 0, 0)
        user32.keybd_event(VK_F15, 0, KEYEVENTF_KEYUP, 0)
        ctypes.windll.kernel32.SetThreadExecutionState(ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, MONITOR_ON)
        _fake_input = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        log.info("Asked the screen to wake (input accepted: %d/2, Windows locked: %s)", sent, "no" if desktop else "YES")
    except Exception as e:
        log.warning("Could not wake the screen: %s", e)


def wake_speakers(wanted: str, wait_seconds: float) -> str | None:
    """Wake the screen (it may carry the speakers over HDMI/DP) until `wanted` shows up; None = use Windows default."""
    if wait_seconds <= 0:
        return pick_device(wanted)
    deadline = time.time() + SPEAKER_TIMEOUT
    wake_screen()
    time.sleep(wait_seconds)
    while True:
        device = pick_device(wanted)
        if device or not wanted:
            return device
        if time.time() >= deadline:
            log.warning("%r never came back: monitor switched off or unplugged? Playing on the Windows default", wanted)
            return None
        wake_screen()
        time.sleep(4)


def play_on_pc(path: Path, output_device: str = "", wake_wait: float = 0) -> None:
    device = wake_speakers(output_device, wake_wait)
    try:
        import pygame

        if pygame.mixer.get_init():
            pygame.mixer.quit()
        if device:
            log.info("Playing on: %s", device)
            pygame.mixer.init(devicename=device)
        else:
            pygame.mixer.init()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.2)
        pygame.mixer.music.unload()
        pygame.mixer.quit()
    except Exception as e:
        log.warning("Playback failed: %s", e)


# --------------------------------------------------------------------------- push

def push_ntfy(text: str, audio: Path | None, c: dict) -> None:
    url = f"{c.get('server', 'https://ntfy.sh').rstrip('/')}/{c['topic']}"
    params = {"title": "Báo thức", "priority": str(c.get("priority", 5)), "tags": "alarm_clock"}
    if audio and c.get("attach_voice", True):
        params |= {"message": text, "filename": "bao-thuc" + audio.suffix}
        r = requests.put(url, data=audio.read_bytes(), params=params, timeout=20)
    else:
        r = requests.post(url, data=text.encode("utf-8"), params=params, timeout=20)
    r.raise_for_status()


def push_telegram(text: str, audio: Path | None, c: dict) -> None:
    base = f"https://api.telegram.org/bot{c['bot_token']}"
    if audio:
        with open(audio, "rb") as f:
            r = requests.post(f"{base}/sendAudio", data={"chat_id": c["chat_id"], "caption": text},
                              files={"audio": (audio.name, f)}, timeout=30)
    else:
        r = requests.post(f"{base}/sendMessage", data={"chat_id": c["chat_id"], "text": text}, timeout=20)
    r.raise_for_status()


# --------------------------------------------------------------------------- alarm

UP_MESSAGES = ["Dậy rồi thì ra khỏi phòng luôn đi!", "Đừng nằm lại nữa, ra ngoài thôi!"]


def ring(cfg: dict, n: int, state: str) -> None:
    vcfg = cfg.get("voice", {})
    if state == IN_ROOM and cfg["camera"].get("bed_region"):
        msgs = vcfg.get("up_messages") or UP_MESSAGES  # awake but still in the room
    else:
        msgs = vcfg.get("messages") or ["Mau dậy đi, {time} rồi!"]
    text = msgs[n % len(msgs)].format(time=spoken_time(dt.datetime.now()))
    log.info("RING #%d (%s): %s", n + 1, state, text)

    audio = make_audio(text, vcfg)
    for name, fn in (("ntfy", push_ntfy), ("telegram", push_telegram)):
        c = cfg.get(name, {})
        if c.get("enabled"):
            try:
                fn(text, audio, c)
            except Exception as e:
                log.warning("%s push failed: %s", name, e)
    if audio and vcfg.get("play_on_pc", True):
        play_on_pc(audio, vcfg.get("output_device", ""), float(vcfg.get("wake_screen_seconds", 6)))


def wait_until(hhmm: str) -> None:
    h, m = map(int, hhmm.split(":"))
    target = dt.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    secs = (target - dt.datetime.now()).total_seconds()
    if secs > 0:
        log.info("Waiting until %s (%.0f min)", hhmm, secs / 60)
        time.sleep(secs)


def run(cfg: dict, now: bool) -> None:
    s, cam = cfg["schedule"], cfg["camera"]
    if not now:
        wait_until(s["alarm_time"])
    det = Detector(cam)

    start = time.time()
    deadline = start + s.get("give_up_after_minutes", 90) * 60
    left_after = s.get("left_room_after_minutes", 3) * 60
    repeat = s.get("repeat_every_minutes", 2) * 60
    last_seen, last_ring, rings = start, float("-inf"), 0

    while time.time() < deadline:
        state, _ = det.classify(grab_frame(cam.get("index", 0)))
        t = time.time()
        log.info("state=%s", state)
        if state != ABSENT:
            last_seen = t
        elif t - last_seen >= left_after:
            log.info("Out of frame for %d min: you left the room. Done.", left_after // 60)
            return
        # Always ring once at alarm time (you may be hidden under the blanket),
        # then keep ringing while you're still seen.
        if (state != ABSENT or rings == 0) and t - last_ring >= repeat:
            ring(cfg, rings, state)
            rings, last_ring = rings + 1, time.time()
        time.sleep(s.get("check_every_seconds", 10))
    log.info("Gave up after %d min.", s.get("give_up_after_minutes", 90))


WAKE_MESSAGE = "Dậy đi! Có người đang gọi bạn dậy nè! " * 3
WAKE_MINUTES = 10    # stop nagging after this long
UP_SECONDS = 30      # out of bed or using the PC this long = awake (one missed detection is not enough)


def wake(cfg: dict) -> None:
    """On-demand check, e.g. for a chat bot. Stdout: STATE=<state|no_camera>, later RESULT=up|asleep."""
    s, cam = cfg["schedule"], cfg["camera"]
    det = Detector(cam)
    for _ in range(3):  # camera may be busy, and a person under a blanket is easily missed
        frame = grab_frame(cam.get("index", 0))
        state = "no_camera" if frame is None else det.classify(frame)[0]
        if state in (IN_BED, IN_ROOM):
            break
        time.sleep(2)
    using_pc = at_pc()  # the desk can be inside bed_region, so the camera alone calls this "in bed"
    if using_pc:
        state = IN_ROOM
    log.info("wake: state=%s, using the PC: %s", state, using_pc)
    print(f"STATE={state}", flush=True)
    if state in (ABSENT, "no_camera"):
        return

    vcfg = cfg.get("voice", {})
    message = vcfg.get("wake_message") or WAKE_MESSAGE
    cfg["voice"] = vcfg | {"messages": [message], "up_messages": [message]}
    ring(cfg, 0, state)
    if using_pc or (state == IN_ROOM and det.bed):
        return  # already out of bed, one call is enough
    rings, last_ring, up_since = 1, time.time(), None
    deadline = time.time() + WAKE_MINUTES * 60
    while time.time() < deadline:
        time.sleep(s.get("check_every_seconds", 10))
        state, _ = det.classify(grab_frame(cam.get("index", 0)))
        t = time.time()
        using_pc = at_pc()
        log.info("wake: state=%s, using the PC: %s", state, using_pc)
        if using_pc or state == ABSENT or (state == IN_ROOM and det.bed):
            up_since = up_since or t
            if t - up_since >= UP_SECONDS:
                print("RESULT=up", flush=True)
                return
            continue
        up_since = None
        if t - last_ring >= s.get("repeat_every_minutes", 2) * 60:
            ring(cfg, rings, state)
            rings, last_ring = rings + 1, time.time()
    print("RESULT=asleep", flush=True)


# --------------------------------------------------------------------------- tools

def preview(cfg: dict) -> None:
    cam = cfg["camera"]
    det = Detector(cam)
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(cam.get("index", 0), backend)
    print("Press q to quit.")
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        state, boxes = det.classify(frame)
        h, w = frame.shape[:2]
        if det.bed:
            x1, y1, x2, y2 = det.bed
            cv2.rectangle(frame, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (255, 0, 0), 2)
        for x1, y1, x2, y2, c in boxes:
            cv2.rectangle(frame, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (0, 255, 0), 2)
            cv2.putText(frame, f"{c:.2f}", (int(x1 * w), int(y1 * h) - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        cv2.putText(frame, state, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)
        cv2.imshow("webcam-alarm preview", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
    cap.release()
    cv2.destroyAllWindows()


def calibrate(cfg: dict) -> None:
    frame = grab_frame(cfg["camera"].get("index", 0))
    if frame is None:
        sys.exit("Could not read from the camera.")
    print("Drag a box around your bed, then press Enter (c to cancel).")
    x, y, w, h = cv2.selectROI("Select bed", frame, showCrosshair=False)
    cv2.destroyAllWindows()
    if w == 0 or h == 0:
        sys.exit("Cancelled.")
    H, W = frame.shape[:2]
    r = [round(x / W, 3), round(y / H, 3), round((x + w) / W, 3), round((y + h) / H, 3)]
    print(f"\nCopy this line into config.toml under [camera]:\n\nbed_region = {r}\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="Webcam wake-up alarm")
    ap.add_argument("--config", default=str(HERE / "config.toml"))
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--now", action="store_true", help="start immediately")
    g.add_argument("--wake", action="store_true", help="check now and wake you if you're here (for a chat bot)")
    g.add_argument("--preview", action="store_true", help="live camera window")
    g.add_argument("--calibrate", action="store_true", help="select the bed region")
    g.add_argument("--test-voice", action="store_true", help="ring once, no camera")
    g.add_argument("--list-audio", action="store_true", help="list audio output devices")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        handlers=[logging.FileHandler(HERE / "alarm.log", encoding="utf-8")]
        + ([logging.StreamHandler()] if sys.stderr else []),  # pythonw has no console
    )
    if args.list_audio:
        for name in output_devices():
            print(name)
        return
    cfg = load_config(Path(args.config))
    if args.wake:
        wake(cfg)
    elif args.preview:
        preview(cfg)
    elif args.calibrate:
        calibrate(cfg)
    elif args.test_voice:
        ring(cfg, 0, IN_BED)
    else:
        run(cfg, now=args.now)


if __name__ == "__main__":
    main()
