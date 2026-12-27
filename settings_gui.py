"""Settings window for the webcam alarm.

Edits config.toml in place (keeps your comments and any key it doesn't know about),
and manages the "WebcamAlarm" task in Windows Task Scheduler: start time (one minute
before the alarm), weekdays, on/off, and stop-now.

Uses only the standard library (tkinter). Open it with MoCaiDat.bat.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import tomllib
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.toml"
ALARM = HERE / "alarm.py"
TASK = "WebcamAlarm"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DAYS = [("T2", "Monday"), ("T3", "Tuesday"), ("T4", "Wednesday"), ("T5", "Thursday"),
        ("T6", "Friday"), ("T7", "Saturday"), ("CN", "Sunday")]
DAY_BITS = {"Sunday": 1, "Monday": 2, "Tuesday": 4, "Wednesday": 8,
            "Thursday": 16, "Friday": 32, "Saturday": 64}
VOICES = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]  # suggestions only: a VieNeu preset or .wav path also works
DEFAULT_DEVICE = "(mặc định của Windows)"


# =========================================================================== config file
# A tiny TOML editor: replaces one key's value inside one [section] and leaves every
# other byte (comments, blank lines, unknown keys) untouched.

def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)  # JSON strings are valid TOML strings
    if isinstance(v, list):
        if v and all(isinstance(x, str) for x in v):
            return "[\n" + "".join(f"  {toml_value(x)},\n" for x in v) + "]"
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    raise TypeError(type(v))


def _value_end(text: str, i: int) -> int:
    """Index just past the TOML value starting at text[i] (before any trailing comment)."""
    depth, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            i += 1
            while i < n and text[i] != c:
                i += 2 if (c == '"' and text[i] == "\\") else 1
            i += 1
            continue
        if c == "#":
            if depth == 0:
                return i
            while i < n and text[i] != "\n":  # comment inside a multi-line array
                i += 1
            continue
        if c == "\n" and depth == 0:
            return i
        if c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        i += 1
    return i


def set_value(text: str, section: str, key: str, value) -> str:
    new = toml_value(value)
    sec = re.search(rf"^\[{re.escape(section)}\][ \t]*(#.*)?$", text, re.M)
    if not sec:
        return text.rstrip("\n") + f"\n\n[{section}]\n{key} = {new}\n"
    start = sec.end()
    nxt = re.compile(r"^\[", re.M).search(text, start)
    end = nxt.start() if nxt else len(text)
    m = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[ \t]*", re.M).search(text, start, end)
    if m:
        vstart = m.end()
        old = text[vstart:_value_end(text, vstart)].rstrip()
        return text[:vstart] + new + text[vstart + len(old):]
    ins = len(text[:end].rstrip())  # append after the section's last line
    return text[:ins] + f"\n{key} = {new}" + text[ins:]


# =========================================================================== processes

def _env() -> dict:
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}


def run_alarm(*args: str) -> subprocess.CompletedProcess:
    """Run alarm.py and wait for it, capturing its output."""
    return subprocess.run([sys.executable, str(ALARM), *args], capture_output=True,
                          env=_env(), creationflags=NO_WINDOW, cwd=HERE)


def start_alarm(*args: str) -> None:
    """Start alarm.py and don't wait (preview / test windows)."""
    subprocess.Popen([sys.executable, str(ALARM), *args], env=_env(), cwd=HERE)


def ps(script: str) -> str:
    """Run a PowerShell snippet, return stdout, raise RuntimeError on failure."""
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; " + script],
        capture_output=True, creationflags=NO_WINDOW)
    out = r.stdout.decode("utf-8", "replace").strip()
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or out or "PowerShell error")
    return out


def q(s: str) -> str:
    """Quote for a PowerShell single-quoted string."""
    return "'" + s.replace("'", "''") + "'"


# =========================================================================== scheduled task

def task_info() -> dict | None:
    """{'state': 'Ready'|'Disabled'|'Running', 'start': 'HH:MM', 'days': [...]} or None if missing."""
    try:
        out = ps(f"$t = Get-ScheduledTask -TaskName {q(TASK)}; $g = $t.Triggers | Select-Object -First 1; "
                 "[pscustomobject]@{State=\"$($t.State)\"; Start=\"$($g.StartBoundary)\"; "
                 "Days=$g.DaysOfWeek} | ConvertTo-Json -Compress")
    except Exception:  # task missing (or PowerShell unavailable)
        return None
    d = json.loads(out)
    m = re.search(r"T(\d\d):(\d\d)", d.get("Start") or "")
    bits = d.get("Days")
    days = [en for _, en in DAYS if bits is None or (int(bits) & DAY_BITS[en])]
    return {"state": d.get("State", ""), "start": f"{m[1]}:{m[2]}" if m else "", "days": days}


def _trigger(start: str, days: list[str]) -> str:
    if len(days) == 7:
        return f"New-ScheduledTaskTrigger -Daily -At {q(start)}"
    return f"New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek {','.join(days)} -At {q(start)}"


def set_task_schedule(start: str, days: list[str]) -> None:
    # Only the trigger changes; actions and settings (e.g. "wake the computer") are kept.
    ps(f"$tr = {_trigger(start, days)}; Set-ScheduledTask -TaskName {q(TASK)} -Trigger $tr | Out-Null")


def create_task(start: str, days: list[str]) -> None:
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else Path(sys.executable))
    ps(f"$a = New-ScheduledTaskAction -Execute {q(exe)} -Argument {q(chr(34) + str(ALARM) + chr(34))} "
       f"-WorkingDirectory {q(str(HERE))}; "
       "$s = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
       "-ExecutionTimeLimit (New-TimeSpan -Hours 2); "
       f"$tr = {_trigger(start, days)}; "
       f"Register-ScheduledTask -TaskName {q(TASK)} -Action $a -Trigger $tr -Settings $s | Out-Null")


def start_time_for(alarm: str) -> str:
    """Task starts one minute before the alarm so the model has time to load."""
    h, m = map(int, alarm.split(":"))
    t = max(h * 60 + m - 1, 0)  # don't cross midnight
    return f"{t // 60:02d}:{t % 60:02d}"


# =========================================================================== window

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Báo thức webcam")
        self.resizable(False, False)
        try:
            self.iconbitmap(str(HERE / "TatBaoThuc.ico"))
        except Exception:
            pass
        if not CONFIG.exists():
            shutil.copy(HERE / "config.example.toml", CONFIG)
        self.cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        self.fields: list[tuple[str, str, str, tk.Variable, type]] = []  # sec, key, label, var, type
        self.bed = list(self.get("camera", "bed_region", []))
        self.task: dict | None = None
        self.task_loaded = False

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self._tab_alarm(nb)
        self._tab_camera(nb)
        self._tab_voice(nb)
        self._tab_phone(nb)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        self.status = tk.StringVar()
        ttk.Label(bar, textvariable=self.status, foreground="#555").pack(side="left")
        ttk.Button(bar, text="Lưu", command=self.save).pack(side="right")
        ttk.Button(bar, text="Thử reo một lần", command=self.test_voice).pack(side="right", padx=6)

        self.in_background(task_info, self._show_task)
        self.in_background(self._list_devices, self._show_devices)

    # ---------------------------------------------------------------- helpers
    def get(self, sec, key, default):
        return self.cfg.get(sec, {}).get(key, default)

    def field(self, parent, row, sec, key, label, default, widget="entry", **kw):
        typ = type(default)
        val = self.get(sec, key, default)
        var = tk.BooleanVar(value=bool(val)) if typ is bool else tk.StringVar(value=str(val))
        if typ is bool:
            w = ttk.Checkbutton(parent, text=label, variable=var)
            w.grid(row=row, column=0, columnspan=2, sticky="w", padx=4, pady=3)
        else:
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=4, pady=3)
            if widget == "combo":
                w = ttk.Combobox(parent, textvariable=var, **kw)
            else:
                w = ttk.Entry(parent, textvariable=var, **kw)
            w.grid(row=row, column=1, sticky="we", padx=4, pady=3)
        self.fields.append((sec, key, label, var, typ))
        return w

    def text_box(self, parent, row, label, lines):
        ttk.Label(parent, text=label).grid(row=row, column=0, columnspan=2, sticky="w", padx=4, pady=(6, 0))
        t = tk.Text(parent, width=56, height=4, wrap="word", font=("Segoe UI", 10))
        t.grid(row=row + 1, column=0, columnspan=2, sticky="we", padx=4, pady=3)
        t.insert("1.0", "\n".join(lines))
        return t

    def in_background(self, work, done):
        def run():
            try:
                res, err = work(), None
            except Exception as e:  # shown on the UI thread
                res, err = None, e
            self.after(0, lambda: done(res, err) if err else done(res))
        threading.Thread(target=run, daemon=True).start()

    def say(self, msg):
        self.status.set(msg)

    # ---------------------------------------------------------------- tabs
    def _tab_alarm(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Báo thức")
        self.field(f, 0, "schedule", "alarm_time", "Giờ báo thức (HH:MM)", "07:00", width=8)
        ttk.Label(f, text="Ngày").grid(row=1, column=0, sticky="w", padx=4, pady=3)
        dayf = ttk.Frame(f)
        dayf.grid(row=1, column=1, sticky="w")
        self.day_vars = {}
        for i, (vn, en) in enumerate(DAYS):
            self.day_vars[en] = tk.BooleanVar(value=True)
            ttk.Checkbutton(dayf, text=vn, variable=self.day_vars[en]).grid(row=0, column=i, padx=2)
        self.field(f, 2, "schedule", "repeat_every_minutes", "Nhắc lại mỗi (phút)", 2, width=8)
        self.field(f, 3, "schedule", "left_room_after_minutes", "Vắng bao lâu thì coi là đã ra ngoài (phút)", 3, width=8)
        self.field(f, 4, "schedule", "give_up_after_minutes", "Tự dừng sau (phút)", 90, width=8)
        self.field(f, 5, "schedule", "check_every_seconds", "Nhìn camera mỗi (giây)", 10, width=8)

        ttk.Separator(f).grid(row=6, column=0, columnspan=2, sticky="we", pady=10)
        self.task_label = tk.StringVar(value="Đang đọc lịch hẹn giờ của Windows...")
        ttk.Label(f, textvariable=self.task_label, wraplength=420).grid(row=7, column=0, columnspan=2, sticky="w", padx=4)
        btns = ttk.Frame(f)
        btns.grid(row=8, column=0, columnspan=2, sticky="w", pady=6)
        self.toggle_btn = ttk.Button(btns, text="Tắt báo thức", command=self.toggle_task, state="disabled")
        self.toggle_btn.pack(side="left", padx=4)
        ttk.Button(btns, text="Dừng báo thức đang reo", command=self.stop_task).pack(side="left", padx=4)

    def _tab_camera(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Camera")
        self.field(f, 0, "camera", "index", "Số thứ tự camera", 0, width=8)
        self.field(f, 1, "camera", "min_confidence", "Độ chắc chắn tối thiểu (0-1)", 0.35, width=8)
        self.field(f, 2, "camera", "dark_threshold", "Ngưỡng ảnh tối (0-255, 0 = tắt)", 25, width=8)
        ttk.Label(f, text="Vùng giường").grid(row=3, column=0, sticky="w", padx=4, pady=3)
        self.bed_label = tk.StringVar()
        ttk.Label(f, textvariable=self.bed_label).grid(row=3, column=1, sticky="w", padx=4)
        self._show_bed()
        btns = ttk.Frame(f)
        btns.grid(row=4, column=0, columnspan=2, sticky="w", pady=8)
        ttk.Button(btns, text="Chọn vùng giường", command=self.calibrate).pack(side="left", padx=4)
        ttk.Button(btns, text="Xoá vùng giường", command=self.clear_bed).pack(side="left", padx=4)
        ttk.Button(btns, text="Xem camera", command=self.preview).pack(side="left", padx=4)

    def _tab_voice(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Giọng nói")
        self.msg_box = self.text_box(f, 0, "Câu nhắc khi chưa dậy (mỗi dòng một câu, {time} là giờ hiện tại)",
                                     self.get("voice", "messages", []))
        self.up_box = self.text_box(f, 2, "Câu nhắc khi đã rời giường nhưng còn trong phòng",
                                    self.get("voice", "up_messages", []))
        self.field(f, 4, "voice", "tts_voice", "Giọng đọc", "vi-VN-HoaiMyNeural", widget="combo", values=VOICES)
        dev = self.get("voice", "output_device", "") or DEFAULT_DEVICE
        self.device_var = tk.StringVar(value=dev)
        ttk.Label(f, text="Phát qua loa").grid(row=5, column=0, sticky="w", padx=4, pady=3)
        self.device_box = ttk.Combobox(f, textvariable=self.device_var, values=[DEFAULT_DEVICE])
        self.device_box.grid(row=5, column=1, sticky="we", padx=4, pady=3)
        self.field(f, 6, "voice", "custom_voice_file", "File giọng riêng (để trống = dùng giọng đọc)", "")
        ttk.Button(f, text="Chọn file...", command=self.pick_voice_file).grid(row=7, column=1, sticky="e", padx=4)
        self.field(f, 8, "voice", "play_on_pc", "Phát giọng nói ra loa PC", True)

    def _tab_phone(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Điện thoại")
        ttk.Label(f, text="ntfy", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w", padx=4)
        self.field(f, 1, "ntfy", "enabled", "Gửi qua ntfy", True)
        self.field(f, 2, "ntfy", "server", "Máy chủ", "https://ntfy.sh", width=36)
        self.field(f, 3, "ntfy", "topic", "Topic", "", width=36)
        self.field(f, 4, "ntfy", "priority", "Mức ưu tiên (1-5)", 5, widget="combo",
                   values=["1", "2", "3", "4", "5"], width=6)
        self.field(f, 5, "ntfy", "attach_voice", "Đính kèm file giọng nói", True)
        ttk.Separator(f).grid(row=6, column=0, columnspan=2, sticky="we", pady=10)
        ttk.Label(f, text="Telegram", font=("Segoe UI", 10, "bold")).grid(row=7, column=0, sticky="w", padx=4)
        self.field(f, 8, "telegram", "enabled", "Gửi qua Telegram", False)
        self.field(f, 9, "telegram", "bot_token", "Bot token", "", width=36, show="•")
        self.field(f, 10, "telegram", "chat_id", "Chat ID", "", width=36)

    # ---------------------------------------------------------------- saving
    def collect(self) -> dict | None:
        """Read every field, convert types. Returns {(sec, key): value} or None on bad input."""
        out = {}
        for sec, key, label, var, typ in self.fields:
            raw = var.get()
            try:
                if typ is bool:
                    out[(sec, key)] = bool(raw)
                elif typ is int:
                    out[(sec, key)] = int(str(raw).strip())
                elif typ is float:
                    out[(sec, key)] = float(str(raw).strip().replace(",", "."))
                else:
                    out[(sec, key)] = str(raw).strip()
            except ValueError:
                messagebox.showerror("Giá trị chưa đúng", f"“{label}” cần là một số.")
                return None
        t = out[("schedule", "alarm_time")]
        m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", t)
        if not m:
            messagebox.showerror("Giá trị chưa đúng", "Giờ báo thức cần có dạng HH:MM, ví dụ 07:00.")
            return None
        out[("schedule", "alarm_time")] = f"{int(m[1]):02d}:{m[2]}"
        if not 0 < out[("camera", "min_confidence")] <= 1:
            messagebox.showerror("Giá trị chưa đúng", "Độ chắc chắn tối thiểu cần nằm trong khoảng 0 đến 1.")
            return None
        out[("voice", "messages")] = [s.strip() for s in self.msg_box.get("1.0", "end").splitlines() if s.strip()]
        out[("voice", "up_messages")] = [s.strip() for s in self.up_box.get("1.0", "end").splitlines() if s.strip()]
        if not out[("voice", "messages")]:
            messagebox.showerror("Giá trị chưa đúng", "Cần ít nhất một câu nhắc khi chưa dậy.")
            return None
        dev = self.device_var.get().strip()
        out[("voice", "output_device")] = "" if dev == DEFAULT_DEVICE else dev
        out[("camera", "bed_region")] = self.bed
        return out

    def write_config(self, values: dict) -> None:
        text = CONFIG.read_text(encoding="utf-8")
        for (sec, key), val in values.items():
            text = set_value(text, sec, key, val)
        tomllib.loads(text)  # never write a file alarm.py can't read
        CONFIG.write_text(text, encoding="utf-8")
        self.cfg = tomllib.loads(text)

    def save(self, quiet: bool = False) -> bool:
        values = self.collect()
        if values is None:
            return False
        days = [en for _, en in DAYS if self.day_vars[en].get()]
        if not days:
            messagebox.showerror("Chưa chọn ngày", "Chọn ít nhất một ngày, hoặc bấm Tắt báo thức nếu muốn nghỉ.")
            return False
        try:
            self.write_config(values)
        except Exception as e:
            messagebox.showerror("Không lưu được", str(e))
            return False
        if quiet:
            self.say("Đã lưu cài đặt.")
            return True
        start = start_time_for(values[("schedule", "alarm_time")])
        try:
            if not self.task_loaded:
                self.task = task_info()
            if self.task is None:
                if not messagebox.askyesno("Chưa có lịch hẹn giờ",
                                           f"Windows chưa có task {TASK}. Tạo task chạy lúc {start}?"):
                    self.say("Đã lưu cài đặt, chưa tạo lịch hẹn giờ.")
                    return True
                create_task(start, days)
            else:
                set_task_schedule(start, days)
        except Exception as e:
            messagebox.showerror("Đã lưu cài đặt, nhưng chưa đổi được lịch hẹn giờ", str(e))
            return True
        self.say(f"Đã lưu. Windows sẽ mở báo thức lúc {start}.")
        self.in_background(task_info, self._show_task)
        return True

    # ---------------------------------------------------------------- task actions
    def _show_task(self, info, err=None):
        self.task, self.task_loaded = info, True
        if info is None:
            self.task_label.set(f"Windows chưa có task {TASK}. Bấm Lưu để tạo.")
            self.toggle_btn.config(state="disabled")
            return
        names = [vn for vn, en in DAYS if en in info["days"]]
        days = "mỗi ngày" if len(names) == 7 else ", ".join(names)
        state = {"Disabled": "đang TẮT", "Running": "đang chạy"}.get(info["state"], "đang bật")
        self.task_label.set(f"Lịch hẹn giờ {state}: Windows mở script lúc {info['start']}, {days}.")
        for en, var in self.day_vars.items():
            var.set(en in info["days"])
        self.toggle_btn.config(state="normal",
                               text="Bật báo thức" if info["state"] == "Disabled" else "Tắt báo thức")

    def toggle_task(self):
        if not self.task:
            return
        verb = "Enable" if self.task["state"] == "Disabled" else "Disable"
        try:
            ps(f"{verb}-ScheduledTask -TaskName {q(TASK)} | Out-Null")
        except Exception as e:
            messagebox.showerror("Không đổi được", str(e))
        self.in_background(task_info, self._show_task)

    def stop_task(self):
        try:
            # A chat bot may start alarm.py by itself (--wake), outside the scheduled task, so end every running copy.
            ps("Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | "
               f"Where-Object CommandLine -like {q(f'*{HERE.name}*alarm.py*')} | "
               "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
               f"Stop-ScheduledTask -TaskName {q(TASK)}")
            self.say("Đã dừng báo thức.")
        except Exception as e:
            messagebox.showerror("Không dừng được", str(e))
        self.in_background(task_info, self._show_task)

    # ---------------------------------------------------------------- camera actions
    def _show_bed(self):
        self.bed_label.set(str(self.bed) if len(self.bed) == 4 else "chưa đặt (chỉ xét có người trong phòng)")

    def calibrate(self):
        if not self.save(quiet=True):
            return
        self.say("Kéo khung quanh giường trong cửa sổ camera, rồi bấm Enter.")

        def done(r, err=None):
            m = re.search(r"bed_region = (\[[^\]]*\])", r.stdout.decode("utf-8", "replace")) if r else None
            if not m:
                self.say("Chưa chọn vùng giường.")
                return
            self.bed = json.loads(m[1])
            self.write_config({("camera", "bed_region"): self.bed})
            self._show_bed()
            self.say("Đã lưu vùng giường.")
        self.in_background(lambda: run_alarm("--calibrate"), done)

    def clear_bed(self):
        self.bed = []
        self.write_config({("camera", "bed_region"): []})
        self._show_bed()
        self.say("Đã xoá vùng giường.")

    def preview(self):
        if self.save(quiet=True):
            start_alarm("--preview")
            self.say("Đang mở camera. Bấm q trong cửa sổ camera để đóng.")

    # ---------------------------------------------------------------- voice actions
    @staticmethod
    def _list_devices():
        r = run_alarm("--list-audio")
        return [ln.strip() for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]

    def _show_devices(self, names, err=None):
        self.device_box.config(values=[DEFAULT_DEVICE] + (names or []))

    def pick_voice_file(self):
        p = filedialog.askopenfilename(filetypes=[("Âm thanh", "*.mp3 *.wav *.ogg"), ("Tất cả", "*.*")])
        if p:
            for sec, key, _, var, _ in self.fields:
                if (sec, key) == ("voice", "custom_voice_file"):
                    var.set(p)

    def test_voice(self):
        if self.save(quiet=True):
            start_alarm("--test-voice")
            self.say("Đang reo thử: phát ra loa và gửi về điện thoại.")


if __name__ == "__main__":
    App().mainloop()
