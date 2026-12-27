import ctypes
import datetime as dt
import sys
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import alarm


def test_spoken_time():
    assert alarm.spoken_time(dt.datetime(2026, 1, 1, 7, 0)) == "7 giờ"
    assert alarm.spoken_time(dt.datetime(2026, 1, 1, 9, 5)) == "9 giờ 5"


# ------------------------------------------------------------------ detection

def detector(bed=None, dark=25, detect=lambda img: []):
    d = object.__new__(alarm.Detector)  # skip loading YOLO
    d.bed, d.dark, d._detect = bed, dark, detect
    return d


BRIGHT = np.full((100, 200, 3), 200, np.uint8)


def test_states():
    box = [(0.1, 0.6, 0.3, 0.8, 0.9)]
    bed = (0, 0.5, 0.5, 1)
    assert detector(bed, detect=lambda i: box).classify(BRIGHT)[0] == alarm.IN_BED
    assert detector((0.5, 0, 1, 1), detect=lambda i: box).classify(BRIGHT)[0] == alarm.IN_ROOM
    assert detector(bed).classify(BRIGHT)[0] == alarm.ABSENT
    assert detector(bed).classify(BRIGHT * 0)[0] == alarm.DARK
    assert detector(bed).classify(None)[0] == alarm.DARK  # camera failed: keep ringing


@pytest.mark.parametrize("turn", [1, 2])  # person found only in the clockwise / counterclockwise frame
def test_rotated_boxes_map_back(turn):
    frame = BRIGHT.copy()
    frame[20:40, 100:160] = 0  # the "person"
    calls = []

    def detect(img):
        calls.append(1)
        if len(calls) != turn + 1:
            return []
        ys, xs = np.where(img[..., 0] == 0)
        h, w = img.shape[:2]
        return [(xs.min() / w, ys.min() / h, (xs.max() + 1) / w, (ys.max() + 1) / h, 0.9)]

    [box] = detector(detect=detect).people(frame)
    assert box[:4] == pytest.approx((0.5, 0.2, 0.8, 0.4))


# ------------------------------------------------------------------ voice

@pytest.fixture
def voice(tmp_path, monkeypatch):
    monkeypatch.setattr(alarm, "HERE", tmp_path)
    broken, used = set(), []

    def speak(text, voice, path, vieneu_python=""):
        used.append(voice)
        if voice in broken:
            raise RuntimeError("down")
        path.write_bytes(voice.encode())

    monkeypatch.setattr(alarm, "speak", speak)
    return broken, used


def test_clip_is_cached(voice):
    clip = alarm.make_audio("7 giờ", {"tts_voice": "Minh Triết"})
    assert alarm.make_audio("7 giờ", {"tts_voice": "Minh Triết"}) == clip
    assert voice[1] == ["Minh Triết"]


def test_voice_fallbacks(voice):
    broken, used = voice
    broken.add("Minh Triết")
    clip = alarm.make_audio("7 giờ", {"tts_voice": "Minh Triết"})
    assert clip.read_bytes() == b"vi-VN-NamMinhNeural"
    broken.add("vi-VN-NamMinhNeural")
    assert alarm.make_audio("7 giờ 2", {"tts_voice": "Minh Triết"}) == clip  # last saved clip


def test_no_voice_at_all(voice):
    voice[0].update(("Minh Triết", "vi-VN-NamMinhNeural"))
    assert alarm.make_audio("7 giờ", {"tts_voice": "Minh Triết"}) is None


# ------------------------------------------------------------------ on-demand wake, on a fake clock

@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(alarm, "time", types.SimpleNamespace(
        time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    return now


@pytest.mark.parametrize("wrap", [0, 0xFFFFFFFF - 1_005_000])  # second case: the 32-bit tick wraps mid-test
def test_at_pc_ignores_our_own_input(clock, monkeypatch, wrap):
    last = [0]
    tick = lambda: (int(clock[0] * 1000) + wrap) & 0xFFFFFFFF

    def last_input(ref):
        ref._obj.dwTime = last[0]
        return 1

    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(
        user32=types.SimpleNamespace(GetLastInputInfo=last_input),
        kernel32=types.SimpleNamespace(GetTickCount=tick)), raising=False)
    monkeypatch.setattr(alarm, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(alarm, "_fake_input", (tick() - 10**7) & 0xFFFFFFFF)
    last[0] = tick()
    clock[0] += 10
    assert alarm.at_pc()
    clock[0] += 25
    assert not alarm.at_pc()  # idle for too long
    alarm._fake_input = last[0] = tick()
    clock[0] += 5
    assert not alarm.at_pc()  # only our own nudge
    last[0] = tick()
    assert alarm.at_pc()


def run_wake(clock, monkeypatch, capsys, state, using_pc):
    start, rings = clock[0], []

    class FakeDetector:
        bed = (0, 0, 1, 1)

        def __init__(self, cfg): ...

        def classify(self, frame):
            return state(clock[0] - start), []

    def ring(cfg, n, state):
        rings.append(cfg["voice"]["messages"])
        clock[0] += 30

    monkeypatch.setattr(alarm, "Detector", FakeDetector)
    monkeypatch.setattr(alarm, "grab_frame", lambda i: BRIGHT)
    monkeypatch.setattr(alarm, "ring", ring)
    monkeypatch.setattr(alarm, "at_pc", lambda: using_pc(clock[0] - start))
    alarm.wake({"schedule": {}, "camera": {}, "voice": {"wake_message": "hi"}})
    return capsys.readouterr().out.split(), rings


@pytest.mark.parametrize("state, using_pc, out, rings", [
    (lambda t: "in_bed", lambda t: False, ["STATE=in_bed", "RESULT=asleep"], 5),
    (lambda t: "in_bed", lambda t: True, ["STATE=in_room"], 1),
    (lambda t: "in_bed", lambda t: t > 35, ["STATE=in_bed", "RESULT=up"], 1),
    (lambda t: "in_bed", lambda t: 35 < t < 45, ["STATE=in_bed", "RESULT=asleep"], 5),  # one bump of the mouse
    (lambda t: "in_bed" if t < 60 else "absent", lambda t: False, ["STATE=in_bed", "RESULT=up"], 1),
    (lambda t: "absent", lambda t: False, ["STATE=absent"], 0),
])
def test_wake(clock, monkeypatch, capsys, state, using_pc, out, rings):
    got, calls = run_wake(clock, monkeypatch, capsys, state, using_pc)
    assert got == out
    assert calls == [["hi"]] * rings


# ------------------------------------------------------------------ config

ROOT = Path(alarm.__file__).resolve().parent


def test_example_config_loads():
    cfg = alarm.load_config(ROOT / "config.example.toml")
    for text in cfg["voice"]["messages"] + cfg["voice"]["up_messages"]:
        text.format(time="7 giờ")


def test_set_value_keeps_comments():
    gui = pytest.importorskip("settings_gui")
    text = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    new = gui.set_value(text, "voice", "messages", ["một # hai", 'ba "bốn"'])
    new = gui.set_value(new, "camera", "index", 2)
    cfg = alarm.tomllib.loads(new)
    assert cfg["voice"]["messages"] == ["một # hai", 'ba "bốn"'] and cfg["camera"]["index"] == 2
    assert [l for l in text.splitlines() if l.startswith("#")] == [l for l in new.splitlines() if l.startswith("#")]
