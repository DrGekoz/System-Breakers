from __future__ import annotations

"""DRS desktop control surface.

Uses wxPython (the native toolkit Gooey itself is built on) because Gooey's
stock generated form/output window cannot host DRS's multi-tab live dashboard.
The production execution path remains python/run_queue.py.
"""
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import wx
import wx.adv
import wx.richtext as rt

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(r"C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe")
if not PYTHON.exists():
    PYTHON = Path(sys.executable)
PY_DIR = ROOT / "python"
LOGS = ROOT / "logs"
ERROR_LOG = LOGS / "gui_errors.log"
STATUS_FILE = LOGS / "queue_status.json"
TELEMETRY_FILE = LOGS / "runtime_telemetry.json"
QUEUE_URL = "https://raw.githubusercontent.com/DrGekoz/drs-story-queue/main/queue.json"
COMPLETED_URL = "https://raw.githubusercontent.com/DrGekoz/drs-story-queue/main/completed_episodes.json"


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def batch_environment(upload: bool = False) -> dict[str, str]:
    """Exactly preserve the production .bat environment defaults."""
    env = os.environ.copy()
    env.update({
        "DRS_ALLOW_UPLOAD": "1" if upload else "0",
        "DRS_SYNCTOON_EFFECT_BACKEND": "ffmpeg_cache",
        "DRS_PROGRAMMATIC_RESUME_CACHE": "1",
        "DRS_VERBOSE_NARRATIVE_JSON": "0",
        "DRS_DISABLE_THUMBNAIL_STORY_HOOK": "1",
        "DRS_MUSIC_ALLOW_VALID_RESUME": "0",
        "DRS_SHORTS_RELATED_VIDEO": "1",
        "DRS_HERMES_CLI": str(Path(env.get("APPDATA", Path.home() / "AppData/Roaming")) / "uv/tools/hermes-agent/Scripts/hermes.bat"),
        "DRS_HERMES_PYTHON": str(Path(env.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "hermes/hermes-agent/venv/Scripts/python.exe"),
        "PYTHONUNBUFFERED": "1",
    })
    return env


def build_runner_command(episodes: str = "", through: str = "upload",
                         force_package: bool = False, skip_shorts: bool = False,
                         upload_from: int = 0, start: str = "", end: str = "",
                         prep_ahead: int = 2) -> list[str]:
    """Return the canonical runner invocation; never invokes a side pipeline."""
    cmd = [str(PYTHON), str(PY_DIR / "run_queue.py"), "--through", through]
    episodes = episodes.strip()
    if episodes:
        parsed = [int(part.strip()) for part in episodes.split(",") if part.strip()]
        if not parsed or any(n < 1 for n in parsed):
            raise ValueError("Episode selection must be comma-separated positive numbers.")
        cmd += ["--episodes", ",".join(str(n) for n in parsed)]
    elif start.strip() or end.strip():
        try:
            if start.strip():
                cmd += ["--from", str(int(start.strip()))]
            if end.strip():
                cmd += ["--to", str(int(end.strip()))]
            if start.strip() and int(start.strip()) < 1 or end.strip() and int(end.strip()) < 1:
                raise ValueError
        except ValueError:
            raise ValueError("Episode range values must be positive whole numbers.") from None
    if not 0 <= int(prep_ahead) <= 20:
        raise ValueError("Prep-ahead must be between 0 and 20.")
    cmd += ["--prep-ahead", str(int(prep_ahead))]
    if force_package:
        cmd.append("--force-package")
    if skip_shorts:
        cmd.append("--skip-shorts")
    if upload_from:
        cmd += ["--upload-from", str(int(upload_from))]
    return cmd


def parse_callback_url(callback: str) -> tuple[bool, str]:
    parsed = urlparse(callback.strip())
    if parsed.scheme != "http" or parsed.hostname != "localhost":
        return False, "Paste the full http://localhost/?code=… callback URL from Google."
    params = parse_qs(parsed.query)
    if params.get("error"):
        return False, "Google authorization was denied; choose Allow and retry."
    if not params.get("code", [""])[0]:
        return False, "Callback URL is missing its authorization code."
    return True, ""


def color_for_line(line: str) -> wx.Colour:
    text = line.casefold()
    if any(word in text for word in ("fatal", "traceback", "error", "failed", "[fail]")):
        return wx.Colour(239, 83, 80)
    if any(word in text for word in ("[ok]", "complete", "published", "ready", "success")):
        return wx.Colour(96, 210, 130)
    if any(word in text for word in ("[upload]", "youtube", "discord")):
        return wx.Colour(255, 192, 95)
    if any(word in text for word in ("[queue]", "[drs-runtime]", "[web-queue]")):
        return wx.Colour(100, 190, 245)
    return wx.Colour(255, 255, 255)


def collect_checklist(value, prefix=""):
    """Flatten checklist leaves while preserving only explicit bool evidence."""
    rows = []
    if isinstance(value, dict):
        for key, child in value.items():
            name = f"{prefix}{key}"
            if isinstance(child, bool):
                rows.append((name, child))
            elif isinstance(child, dict):
                if isinstance(child.get("passed"), bool):
                    rows.append((name, child["passed"]))
                else:
                    rows.extend(collect_checklist(child, name + " / "))
            elif isinstance(child, list):
                rows.extend(collect_checklist(child, name + " / "))
    elif isinstance(value, list):
        for index, child in enumerate(value, 1):
            if isinstance(child, dict) and isinstance(child.get("name"), str) and isinstance(child.get("passed"), bool):
                rows.append((prefix + child["name"], child["passed"]))
            else:
                rows.extend(collect_checklist(child, prefix + f"{index}. "))
    return rows


class MainFrame(wx.Frame):
    def __init__(self, smoke=False):
        super().__init__(None, title="Deleted Reddit Stories | Production Studio", size=(1540, 980))
        self.SetMinSize((1180, 760))
        self.SetBackgroundColour(wx.Colour(15, 18, 27))
        self.child = None
        self.child_thread = None
        self.run_started = 0.0
        log_path = LOGS / "llm_stdout.log"
        try:
            log_size = log_path.stat().st_size
        except OSError:
            log_size = 0
        self._llm_log_offset = max(0, log_size - 64 * 1024)
        self._llm_bootstrap_truncated = self._llm_log_offset > 0
        self._stage_metrics_cache = []
        self._stage_metrics_episode = None
        self._stage_metrics_requested = None
        self._stage_metrics_ready_at = 0.0
        self._stage_metrics_busy = False
        self._checklist_cache_key = None
        self.error_count = 0
        self.auth_helper = self._load_auth_helper()
        self.auth_state = "Checking"
        self._build_ui()
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        if not smoke:
            self._timer.Start(1000)
            self._test_youtube_auth(async_mode=True)
            self.refresh_remote_lists()
        self.Centre()

    def _load_auth_helper(self):
        path = ROOT.parent / "youtube_reauth.py"
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("drs_youtube_reauth", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception as exc:
            self.auth_load_error = type(exc).__name__
            return None

    def _build_ui(self):
        panel = wx.Panel(self)
        root_sizer = wx.BoxSizer(wx.VERTICAL)
        header = wx.Panel(panel)
        header.SetBackgroundColour(wx.Colour(22, 27, 40))
        hs = wx.BoxSizer(wx.HORIZONTAL)
        title_stack = wx.BoxSizer(wx.VERTICAL)
        title = wx.StaticText(header, label="DELETED REDDIT STORIES")
        title.SetForegroundColour(wx.Colour(247, 249, 255))
        title.SetFont(wx.Font(17, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD, faceName="Segoe UI Semibold"))
        subtitle = wx.StaticText(header, label="PRODUCTION STUDIO  /  QUEUE · PIPELINE · PUBLISHING")
        subtitle.SetForegroundColour(wx.Colour(142, 157, 184))
        subtitle.SetFont(wx.Font(8, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD, faceName="Segoe UI"))
        title_stack.Add(title, 0, wx.BOTTOM, 2)
        title_stack.Add(subtitle, 0)
        hs.Add(title_stack, 0, wx.LEFT | wx.TOP | wx.BOTTOM | wx.ALIGN_CENTER_VERTICAL, 14)
        self.auth_chip = wx.StaticText(header, label="  YOUTUBE: CHECKING  ")
        self._style_chip(self.auth_chip, wx.Colour(110, 110, 120))
        hs.AddStretchSpacer()
        self.status_chips = {}
        header_labels = {"GENERATING": "RUN", "GEMMA SERVER": "GEMMA", "HIGGS SERVER": "HIGGS", "ACTIVE PROCESS": "PROCESS"}
        for key, short in header_labels.items():
            chip = wx.StaticText(header, label=f" {short}: UNKNOWN ")
            self._style_chip(chip, wx.Colour(72, 82, 101))
            chip.SetToolTip(key)
            self.status_chips[key] = chip
            hs.Add(chip, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 3)
        self.error_chip = wx.StaticText(header, label="  ERRORS: NONE  ")
        self._style_chip(self.error_chip, wx.Colour(38, 145, 84))
        self.error_chip.SetToolTip("No GUI errors recorded this session.")
        self.error_chip.Bind(wx.EVT_LEFT_UP, self._show_error_log)
        hs.Add(self.error_chip, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 6)
        self.auth_chip.Bind(wx.EVT_LEFT_UP, lambda event: self.tabs.SetSelection(0))
        hs.Add(self.auth_chip, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 10)
        header.SetSizer(hs)
        root_sizer.Add(header, 0, wx.EXPAND)

        self.tabs = wx.Notebook(panel)
        self.control_page = wx.Panel(self.tabs)
        self.monitor_page = wx.Panel(self.tabs)
        self.queue_page = wx.Panel(self.tabs)
        self.stage_progress_page = wx.Panel(self.tabs)
        self.tabs.AddPage(self.control_page, "Run & Status")
        self.tabs.AddPage(self.monitor_page, "Live Monitor & Checklist")
        self.tabs.AddPage(self.queue_page, "GitHub Queue & Completed")
        self.tabs.AddPage(self.stage_progress_page, "Stage Progress")
        self.error_page = wx.Panel(self.tabs)
        self.tabs.AddPage(self.error_page, "Error Log")
        self._build_control_page()
        self._build_monitor_page()
        self._build_queue_page()
        self._build_stage_progress_page()
        self._build_error_page()
        self._apply_dark_theme(panel)
        root_sizer.Add(self.tabs, 1, wx.EXPAND | wx.ALL, 7)
        panel.SetSizer(root_sizer)
        self.CreateStatusBar()
        self.SetStatusText(f"Canonical runner: {PY_DIR / 'run_queue.py'}")

    def _apply_dark_theme(self, root):
        bg = wx.Colour(15, 18, 27)
        surface = wx.Colour(23, 29, 42)
        input_bg = wx.Colour(30, 38, 54)
        fg = wx.Colour(246, 248, 252)
        muted = wx.Colour(166, 178, 199)
        font = wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL, faceName="Segoe UI")
        self.SetBackgroundColour(bg)
        pending = [root]
        while pending:
            child = pending.pop()
            pending.extend(child.GetChildren())
            try:
                if isinstance(child, wx.Panel):
                    child.SetBackgroundColour(bg)
                elif isinstance(child, wx.Notebook):
                    child.SetBackgroundColour(surface)
                    child.SetForegroundColour(fg)
                elif isinstance(child, (wx.TextCtrl, rt.RichTextCtrl)):
                    child.SetBackgroundColour(input_bg)
                    child.SetForegroundColour(fg)
                elif isinstance(child, wx.Button):
                    child.SetBackgroundColour(wx.Colour(40, 50, 70))
                    child.SetForegroundColour(fg)
                    child.SetFont(wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_SEMIBOLD, faceName="Segoe UI Semibold"))
                elif isinstance(child, (wx.Choice, wx.SpinCtrl)):
                    child.SetBackgroundColour(input_bg)
                    child.SetForegroundColour(fg)
                else:
                    child.SetForegroundColour(fg if not isinstance(child, wx.StaticText) else muted)
                if not isinstance(child, (wx.Button, wx.StaticText)):
                    child.SetFont(font)
            except Exception:
                pass
        for page in (self.control_page, self.monitor_page, self.queue_page, self.stage_progress_page, self.error_page):
            page.SetBackgroundColour(bg)
        self.tabs.SetBackgroundColour(surface)
        self.tabs.SetForegroundColour(fg)

    def _build_error_page(self):
        sizer = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(self.error_page, label="Errors and exceptions are retained here and appended to logs/gui_errors.log.")
        sizer.Add(note, 0, wx.ALL, 8)
        self.error_output = rt.RichTextCtrl(self.error_page, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.HSCROLL)
        self.error_output.SetBackgroundColour(wx.Colour(30, 36, 48))
        self.error_output.SetForegroundColour(wx.Colour(255, 255, 255))
        self.error_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255), wx.Colour(30, 36, 48)))
        sizer.Add(self.error_output, 1, wx.EXPAND | wx.ALL, 6)
        self.error_page.SetSizer(sizer)
        try:
            if ERROR_LOG.exists():
                content = ERROR_LOG.read_text(encoding="utf-8", errors="replace")[-500_000:]
                self.error_output.SetValue(content)
                self._force_white_text(self.error_output)
                self.error_output.ShowPosition(self.error_output.GetLastPosition())
                self.error_count = content.count("[ERROR]")
                if self.error_count:
                    latest = next((line.partition(": ")[2] for line in reversed(content.splitlines()) if line.startswith("Error: ")), "See Error Log tab")
                    self._update_error_chip(latest)
        except OSError:
            pass

    def _show_error_log(self, _event):
        self.tabs.SetSelection(self.tabs.GetPageIndex(self.error_page))

    def _update_error_chip(self, detail):
        if not hasattr(self, "error_chip"):
            return
        summary = str(detail).replace(chr(13), " ").replace(chr(10), " ").strip()
        self.error_chip.SetLabel(f"  ERRORS: {self.error_count} · {summary[:72]}  ")
        self._style_chip(self.error_chip, wx.Colour(190, 48, 58))
        self.error_chip.SetToolTip(f"Latest error: {summary}\\nClick to open the Error Log tab.")

    def _log_error(self, text, operation="GUI operation", context=None, exception=None):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        detail = f"{type(exception).__name__}: {exception}" if exception is not None else str(text).strip()
        trace = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__)) if exception is not None else ""
        block = f"[{stamp}] [ERROR] Operation: {operation} | Context: {context or 'Not available'}\nError: {detail}\n"
        if trace:
            block += "Traceback / call stack:\n" + trace.rstrip() + "\n"
        block += "Suggested action: inspect the associated process output and episode log; resolve the cause before retrying.\n" + "-" * 72 + "\n"
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            with ERROR_LOG.open("a", encoding="utf-8") as stream:
                stream.write(block)
        except OSError:
            pass
        self.error_count += 1
        self._update_error_chip(detail)
        if hasattr(self, "error_output"):
            self.error_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255), wx.Colour(30, 36, 48)))
            self.error_output.AppendText(block)
            self._force_white_text(self.error_output)
            self.error_output.ShowPosition(self.error_output.GetLastPosition())

    @staticmethod
    def _style_chip(control, colour):
        control.SetBackgroundColour(colour)
        control.SetForegroundColour(wx.WHITE)
        control.SetFont(wx.Font(9, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))

    def _build_control_page(self):
        outer = wx.BoxSizer(wx.VERTICAL)
        body = wx.BoxSizer(wx.HORIZONTAL)
        left = wx.BoxSizer(wx.VERTICAL)
        left.Add(wx.StaticText(self.control_page, label="Pipeline parameters"), 0, wx.ALL, 6)
        grid = wx.FlexGridSizer(0, 2, 10, 12)
        grid.AddGrowableCol(1, 1)
        grid.Add(wx.StaticText(self.control_page, label="Episodes (blank = entire queue)"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.episodes_input = wx.TextCtrl(self.control_page, value="", style=wx.TE_PROCESS_ENTER)
        self.episodes_input.SetHint("e.g. 32 or 32,33")
        grid.Add(self.episodes_input, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self.control_page, label="Range start / end (if no list)"), 0, wx.ALIGN_CENTER_VERTICAL)
        range_row = wx.BoxSizer(wx.HORIZONTAL)
        self.range_start = wx.TextCtrl(self.control_page, size=(70, -1))
        self.range_start.SetHint("from")
        self.range_end = wx.TextCtrl(self.control_page, size=(70, -1))
        self.range_end.SetHint("to")
        range_row.Add(self.range_start, 0, wx.RIGHT, 6)
        range_row.Add(self.range_end, 0)
        grid.Add(range_row, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self.control_page, label="Run through"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.through_choice = wx.Choice(self.control_page, choices=["upload", "gpu", "prep"])
        self.through_choice.SetSelection(0)
        grid.Add(self.through_choice, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self.control_page, label="Do not upload below episode"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.upload_from_input = wx.SpinCtrl(self.control_page, min=0, max=9999, initial=0)
        grid.Add(self.upload_from_input, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self.control_page, label="Prep lane lead (default 2)"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.prep_ahead_input = wx.SpinCtrl(self.control_page, min=0, max=20, initial=2)
        grid.Add(self.prep_ahead_input, 1, wx.EXPAND)
        left.Add(grid, 0, wx.EXPAND | wx.ALL, 10)
        self.force_package = wx.CheckBox(self.control_page, label="Force regenerate package/title")
        self.force_package.SetValue(False)
        left.Add(self.force_package, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.skip_shorts = wx.CheckBox(self.control_page, label="Skip Shorts (default: Shorts enabled)")
        self.skip_shorts.SetValue(False)
        left.Add(self.skip_shorts, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.allow_upload = wx.CheckBox(self.control_page, label="Authorize YouTube upload for this run")
        self.allow_upload.SetValue(False)
        self.allow_upload.Enable(False)
        left.Add(self.allow_upload, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.run_button = wx.Button(self.control_page, label="Start DRS Pipeline")
        self.run_button.SetMinSize((-1, 42))
        self.run_button.Bind(wx.EVT_BUTTON, self.start_run)
        left.Add(self.run_button, 0, wx.EXPAND | wx.ALL, 10)
        self.plan_button = wx.Button(self.control_page, label="Preview resolved queue (no production starts)")
        self.plan_button.Bind(wx.EVT_BUTTON, self.preview_plan)
        left.Add(self.plan_button, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        body.Add(left, 2, wx.EXPAND | wx.ALL, 8)

        right = wx.BoxSizer(wx.VERTICAL)
        auth_box = wx.BoxSizer(wx.VERTICAL)
        auth_box.Add(wx.StaticText(self.control_page, label="YouTube API authorization"), 0, wx.ALL, 6)
        self.auth_detail = wx.StaticText(self.control_page, label="Checking channel authorization…")
        auth_box.Add(self.auth_detail, 0, wx.ALL, 8)
        auth_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.test_auth_button = wx.Button(self.control_page, label="Test YouTube API")
        self.test_auth_button.Bind(wx.EVT_BUTTON, lambda e: self._test_youtube_auth(async_mode=True))
        self.reauth_button = wx.Button(self.control_page, label="Re-Auth / Show Link")
        self.reauth_button.Bind(wx.EVT_BUTTON, self.begin_reauth)
        auth_buttons.Add(self.test_auth_button, 0, wx.RIGHT, 8)
        auth_buttons.Add(self.reauth_button, 0)
        auth_box.Add(auth_buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.auth_url_input = wx.TextCtrl(self.control_page, style=wx.TE_READONLY)
        self.auth_url_input.SetHint("Authorization URL appears here")
        auth_box.Add(self.auth_url_input, 0, wx.EXPAND | wx.ALL, 8)
        self.callback_input = wx.TextCtrl(self.control_page)
        self.callback_input.SetHint("Paste http://localhost/?code=… callback URL here")
        auth_box.Add(self.callback_input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.finish_reauth_button = wx.Button(self.control_page, label="Exchange callback and verify")
        self.finish_reauth_button.Bind(wx.EVT_BUTTON, self.complete_reauth)
        auth_box.Add(self.finish_reauth_button, 0, wx.ALIGN_RIGHT | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        right.Add(auth_box, 0, wx.EXPAND | wx.ALL, 8)

        progress_box = wx.BoxSizer(wx.VERTICAL)
        progress_box.Add(wx.StaticText(self.control_page, label="Evidence-backed queue progress"), 0, wx.ALL, 6)
        self.progress_widgets = {}
        self.progress_colours = {"prep": wx.Colour(80, 190, 255), "gpu": wx.Colour(178, 120, 255), "upload": wx.Colour(255, 178, 72), "active": wx.Colour(65, 220, 150)}
        for lane in ("prep", "gpu", "upload", "active"):
            row = wx.BoxSizer(wx.HORIZONTAL)
            label = wx.StaticText(self.control_page, label=f"{lane.upper():<8}", size=(78, -1))
            bar = wx.Gauge(self.control_page, range=100, size=(-1, 22))
            try:
                bar.SetForegroundColour(self.progress_colours[lane])
            except Exception:
                pass
            text = wx.StaticText(self.control_page, label="0 / 0")
            row.Add(label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
            row.Add(bar, 1, wx.EXPAND | wx.RIGHT, 8)
            row.Add(text, 0, wx.ALIGN_CENTER_VERTICAL)
            progress_box.Add(row, 0, wx.EXPAND | wx.ALL, 6)
            self.progress_widgets[lane] = (bar, text)
        self.active_stage_detail = wx.StaticText(self.control_page, label="No active stage progress reported.")
        progress_box.Add(self.active_stage_detail, 0, wx.ALL, 7)
        right.Add(progress_box, 1, wx.EXPAND | wx.ALL, 8)
        body.Add(right, 3, wx.EXPAND | wx.ALL, 8)
        outer.Add(body, 1, wx.EXPAND)
        self.control_page.SetSizer(outer)

    def _build_monitor_page(self):
        outer = wx.BoxSizer(wx.VERTICAL)
        split = wx.SplitterWindow(self.monitor_page, style=wx.SP_LIVE_UPDATE | wx.SP_3D)
        left = wx.Panel(split)
        right = wx.Panel(split)
        left_sizer = wx.BoxSizer(wx.VERTICAL)
        left_sizer.Add(wx.StaticText(left, label="Live Calls and Process Output"), 0, wx.ALL, 6)
        self.process_output = rt.RichTextCtrl(left, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.HSCROLL)
        self.process_output.SetBackgroundColour(wx.Colour(30, 36, 48))
        self.process_output.SetForegroundColour(wx.Colour(255, 255, 255))
        self.process_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255), wx.Colour(30, 36, 48)))
        left_sizer.Add(self.process_output, 1, wx.EXPAND | wx.ALL, 4)
        left.SetSizer(left_sizer)
        right_sizer = wx.BoxSizer(wx.VERTICAL)
        right_sizer.Add(wx.StaticText(right, label="Gemma stdout (complete responses)"), 0, wx.ALL, 6)
        self.gemma_output = rt.RichTextCtrl(right, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.HSCROLL)
        self.gemma_output.SetBackgroundColour(wx.Colour(30, 36, 48))
        self.gemma_output.SetForegroundColour(wx.Colour(255, 255, 255))
        self.gemma_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255), wx.Colour(30, 36, 48)))
        right_sizer.Add(self.gemma_output, 1, wx.EXPAND | wx.ALL, 4)
        right_sizer.Add(wx.StaticText(right, label="Full current episode checklist"), 0, wx.ALL, 6)
        self.checklist = wx.ListCtrl(right, style=wx.LC_REPORT | wx.BORDER_SUNKEN)
        self.checklist.InsertColumn(0, "Result", width=78)
        self.checklist.InsertColumn(1, "Checklist item", width=480)
        right_sizer.Add(self.checklist, 1, wx.EXPAND | wx.ALL, 4)
        right.SetSizer(right_sizer)
        split.SplitVertically(left, right, 660)
        split.SetMinimumPaneSize(300)
        outer.Add(split, 1, wx.EXPAND | wx.ALL, 6)
        self.monitor_page.SetSizer(outer)

    def _build_queue_page(self):
        outer = wx.BoxSizer(wx.VERTICAL)
        top = wx.BoxSizer(wx.HORIZONTAL)
        refresh = wx.Button(self.queue_page, label="Refresh GitHub data")
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh_remote_lists())
        self.remote_timestamp = wx.StaticText(self.queue_page, label="Not loaded")
        top.Add(refresh, 0, wx.RIGHT, 12)
        top.Add(self.remote_timestamp, 0, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(top, 0, wx.ALL, 8)
        cols = wx.BoxSizer(wx.HORIZONTAL)
        self.queue_list = self._make_episode_list(self.queue_page, "Current GitHub Queue")
        self.completed_list = self._make_episode_list(self.queue_page, "Completed Episodes")
        cols.Add(self.queue_list, 1, wx.EXPAND | wx.ALL, 7)
        cols.Add(self.completed_list, 1, wx.EXPAND | wx.ALL, 7)
        outer.Add(cols, 1, wx.EXPAND)
        self.queue_page.SetSizer(outer)

    def _build_stage_progress_page(self):
        outer = wx.BoxSizer(wx.VERTICAL)
        self.stage_progress_note = wx.StaticText(
            self.stage_progress_page,
            label="Fifteen pipeline meters from the same artifact/receipt accounting used by the DRS Start Menu dashboard.")
        outer.Add(self.stage_progress_note, 0, wx.ALL, 9)
        scroll = wx.ScrolledWindow(self.stage_progress_page, style=wx.VSCROLL | wx.HSCROLL)
        scroll.SetScrollRate(10, 10)
        self.stage_metric_rows = {}
        grid = wx.FlexGridSizer(0, 3, 7, 10)
        grid.AddGrowableCol(1, 1)
        grid.AddGrowableCol(2, 0)
        for name in ("Source + text", "Metadata", "LLM plans", "TTS clips", "Story cards",
                     "Comment assets", "Audio/SFX", "Synctoon", "Geko cache", "FFmpeg FX",
                     "Music bed", "Final render", "Decode/QC", "YT upload", "Post-upload"):
            label = wx.StaticText(scroll, label=name)
            gauge = wx.Gauge(scroll, range=100, size=(-1, 20))
            detail = wx.StaticText(scroll, label="Waiting for episode artifacts")
            grid.Add(label, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(gauge, 1, wx.EXPAND)
            grid.Add(detail, 0, wx.ALIGN_CENTER_VERTICAL)
            self.stage_metric_rows[name] = (gauge, detail)
        scroll.SetSizer(grid)
        outer.Add(scroll, 1, wx.EXPAND | wx.ALL, 5)
        self.stage_progress_page.SetSizer(outer)

    @staticmethod
    def _make_episode_list(parent, title):
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(wx.StaticText(parent, label=title), 0, wx.ALL, 6)
        listing = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.BORDER_SUNKEN)
        listing.InsertColumn(0, "EP", width=58)
        listing.InsertColumn(1, "Title / status", width=530)
        listing.InsertColumn(2, "Stories", width=70)
        box.Add(listing, 1, wx.EXPAND | wx.ALL, 5)
        return listing

    @staticmethod
    def _force_white_text(control):
        white = wx.Colour(255, 255, 255)
        dark = wx.Colour(30, 36, 48)
        control.SetForegroundColour(white)
        control.SetBackgroundColour(dark)
        end = control.GetLastPosition()
        if end:
            attr = rt.RichTextAttr()
            attr.SetTextColour(white)
            attr.SetBackgroundColour(dark)
            control.SetStyle(rt.RichTextRange(0, end), attr)

    @staticmethod
    def _is_at_bottom(control):
        try:
            limit = control.GetScrollRange(wx.VERTICAL)
            position = control.GetScrollPos(wx.VERTICAL)
            thumb = control.GetScrollThumb(wx.VERTICAL)
            return position + thumb >= limit - 2
        except Exception:
            return True

    def _append_colored(self, control, text):
        follow_bottom = self._is_at_bottom(control)
        control.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255), wx.Colour(30, 36, 48)))
        control.AppendText(text.rstrip("\r\n") + "\n")
        self._force_white_text(control)
        end = control.GetLastPosition()
        if end > 500_000:
            control.Remove(0, end - 500_000)
        if follow_bottom:
            control.ShowPosition(control.GetLastPosition())

    def _set_chip(self, key, text, colour):
        chip = self.status_chips[key]
        short = {"GENERATING": "RUN", "GEMMA SERVER": "GEMMA", "HIGGS SERVER": "HIGGS", "ACTIVE PROCESS": "PROCESS"}.get(key, key)
        chip.SetLabel(f" {short}: {text} ")
        self._style_chip(chip, colour)

    def _existing_pipeline_process(self):
        # run_queue's PID lock is authoritative and avoids enumerating the whole
        # Windows process table from the UI thread.
        owner = load_json(LOGS / "queue.lock", {}) or {}
        try:
            pid = int(owner.get("pid") or 0)
            if pid > 0:
                import psutil
                if psutil.pid_exists(pid):
                    return pid
        except Exception:
            return None
        return None

    def start_run(self, _event):
        if self.child is not None and self.child.poll() is None:
            wx.MessageBox("A DRS run is already active in this GUI.", "Run active", wx.OK | wx.ICON_INFORMATION)
            return
        existing_pid = self._existing_pipeline_process()
        if existing_pid:
            wx.MessageBox(f"A DRS pipeline is already running (PID {existing_pid}). The GUI will not start a duplicate.",
                          "Existing run detected", wx.OK | wx.ICON_WARNING)
            return
        if self.through_choice.GetStringSelection() == "upload" and not self.allow_upload.GetValue():
            warning = "Upload authorization is disabled by default, matching the batch file. The runner will block or skip publishing unless you authorize upload. Continue?"
            if wx.MessageBox(warning, "Upload authorization required", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
                return
        try:
            cmd = build_runner_command(
                self.episodes_input.GetValue(), self.through_choice.GetStringSelection(),
                self.force_package.GetValue(), self.skip_shorts.GetValue(), self.upload_from_input.GetValue(),
                self.range_start.GetValue(), self.range_end.GetValue(), self.prep_ahead_input.GetValue())
        except (ValueError, TypeError) as exc:
            wx.MessageBox(str(exc), "Invalid run parameters", wx.OK | wx.ICON_ERROR)
            return
        if wx.MessageBox("Run the canonical DRS queue runner with these settings?\n\n" +
                         subprocess.list2cmdline(cmd[1:]) +
                         "\n\nNo pipeline implementation is bypassed.",
                         "Confirm production run", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION) != wx.YES:
            return
        try:
            self.child = subprocess.Popen(cmd, cwd=str(ROOT), env=batch_environment(self.allow_upload.GetValue()),
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                          stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                                          errors="replace", bufsize=1,
                                          creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except OSError as exc:
            self._log_error("Could not launch the canonical queue runner.", operation="launch runner", context=f"Command: {subprocess.list2cmdline(cmd)}", exception=exc)
            wx.MessageBox(f"Could not start canonical runner: {exc}", "Launch error", wx.OK | wx.ICON_ERROR)
            return
        self.run_started = time.time()
        self.run_button.Disable()
        self.tabs.SetSelection(1)
        self._append_colored(self.process_output, "[GUI] Starting canonical DRS runner: " + subprocess.list2cmdline(cmd))
        self.child_thread = threading.Thread(target=self._read_child_output, args=(self.child,), daemon=True)
        self.child_thread.start()

    def _read_child_output(self, proc):
        try:
            for line in iter(proc.stdout.readline, ""):
                wx.CallAfter(self._append_colored, self.process_output, line)
                if any(token in line.casefold() for token in ("traceback", " fatal", " error", "[fail]", " exception:")):
                    wx.CallAfter(self._log_error, "Runner emitted an error-level diagnostic.", "runner subprocess output", line.rstrip())
            rc = proc.wait()
            wx.CallAfter(self._append_colored, self.process_output, f"[GUI] Runner exited with code {rc}")
            if rc:
                wx.CallAfter(self._log_error, f"Canonical runner exited with non-zero status {rc}.", "queue runner completion", f"return_code={rc}; see logs/queue_status.json and the selected episode log for the failing stage")
        except Exception as exc:
            wx.CallAfter(self._log_error, "Runner output reader failed.", operation="read runner stdout/stderr", context="Subprocess pipe streaming", exception=exc)
            wx.CallAfter(self._append_colored, self.process_output, f"[GUI] Output reader error: {type(exc).__name__}: {exc}")
        finally:
            wx.CallAfter(self.run_button.Enable)
            self.child = None

    def preview_plan(self, _event):
        try:
            cmd = build_runner_command(self.episodes_input.GetValue(), self.through_choice.GetStringSelection(),
                                       self.force_package.GetValue(), self.skip_shorts.GetValue(),
                                       self.upload_from_input.GetValue(), self.range_start.GetValue(),
                                       self.range_end.GetValue(), self.prep_ahead_input.GetValue()) + ["--plan"]
            result = subprocess.run(cmd, cwd=str(ROOT), env=batch_environment(False),
                                    capture_output=True, text=True, timeout=60)
            wx.MessageBox((result.stdout or result.stderr or "No output")[-12000:],
                          "Queue preview (no production started)", wx.OK | wx.ICON_INFORMATION)
        except Exception as exc:
            wx.MessageBox(f"Queue preview failed: {type(exc).__name__}: {exc}", "Preview error", wx.OK | wx.ICON_ERROR)

    def _auth_paths(self):
        if not self.auth_helper:
            raise RuntimeError(f"YouTube auth helper unavailable ({getattr(self, 'auth_load_error', 'unknown')})")
        cfg = self.auth_helper.channel_config("split-node")
        return cfg["credentials"], cfg["secrets_dir"]

    def _test_youtube_auth(self, async_mode=False):
        if async_mode:
            self.auth_detail.SetLabel("Testing YouTube API authorization…")
            self._style_chip(self.auth_chip, wx.Colour(120, 120, 130))
            self.auth_chip.SetLabel("  YOUTUBE: CHECKING  ")
            threading.Thread(target=self._auth_test_worker, daemon=True).start()
        else:
            self._auth_test_worker()

    def _auth_test_worker(self):
        try:
            import requests
            from google.auth.transport.requests import Request
            creds_path, _ = self._auth_paths()
            if not creds_path.is_file():
                result = {"ok": False, "message": "Needs Re-Auth: credentials are not configured."}
            else:
                data = json.loads(creds_path.read_text(encoding="utf-8"))
                creds = self.auth_helper._load_creds(data)
                if not creds.valid:
                    if not creds.refresh_token:
                        result = {"ok": False, "message": "Needs Re-Auth: no refresh token."}
                    else:
                        creds.refresh(Request())
                        result = self._youtube_api_probe(requests, creds.token)
                else:
                    result = self._youtube_api_probe(requests, creds.token)
        except Exception as exc:
            result = {"ok": False, "message": f"Needs Re-Auth / API unavailable: {type(exc).__name__}."}
        wx.CallAfter(self._show_auth_result, result)

    @staticmethod
    def _youtube_api_probe(requests_module, token):
        response = requests_module.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true", "maxResults": 1},
            headers={"Authorization": f"Bearer {token}"}, timeout=15)
        if response.status_code != 200:
            return {"ok": False, "message": f"YouTube API rejected credentials (HTTP {response.status_code})."}
        items = response.json().get("items") or []
        if not items:
            return {"ok": False, "message": "API responded, but no channel is available for this account."}
        channel = items[0].get("snippet", {}).get("title", "YouTube channel")
        return {"ok": True, "message": f"Connected: {channel}"}

    def _show_auth_result(self, result):
        self.auth_state = "Connected" if result["ok"] else "Needs Re-Auth"
        colour = wx.Colour(38, 145, 84) if result["ok"] else wx.Colour(190, 55, 58)
        self.auth_chip.SetLabel("  YOUTUBE: CONNECTED  " if result["ok"] else "  YOUTUBE: NEEDS RE-AUTH  ")
        self._style_chip(self.auth_chip, colour)
        self.allow_upload.Enable(bool(result["ok"]))
        if not result["ok"]:
            self.allow_upload.SetValue(False)
        self.auth_detail.SetLabel(result["message"])

    def begin_reauth(self, _event):
        try:
            url = self.auth_helper.build_auth_url("split-node")
            self.auth_url_input.SetValue(url)
            webbrowser.open(url)
            self.auth_detail.SetLabel("Authorization link opened. Approve access, then paste the localhost callback URL below.")
        except Exception as exc:
            wx.MessageBox(f"Could not create the authorization URL: {type(exc).__name__}: {exc}",
                          "Re-auth error", wx.OK | wx.ICON_ERROR)

    def complete_reauth(self, _event):
        callback = self.callback_input.GetValue().strip()
        valid, message = parse_callback_url(callback)
        if not valid:
            wx.MessageBox(message, "Invalid callback URL", wx.OK | wx.ICON_WARNING)
            return
        self.finish_reauth_button.Disable()
        self.auth_detail.SetLabel("Exchanging authorization callback securely…")
        threading.Thread(target=self._exchange_reauth, args=(callback,), daemon=True).start()

    def _exchange_reauth(self, callback):
        try:
            result = self.auth_helper.exchange_code("split-node", callback)
            wx.CallAfter(self._reauth_finished, bool(result.get("ok")), result)
        except Exception as exc:
            wx.CallAfter(self._reauth_finished, False, {"error": type(exc).__name__})

    def _reauth_finished(self, ok, result):
        self.finish_reauth_button.Enable()
        if ok:
            self._show_auth_result({"ok": True, "message": f"Connected: {result.get('channel_name') or 'YouTube channel'}"})
            self.callback_input.Clear()
        else:
            self._show_auth_result({"ok": False, "message": f"Re-auth failed: {result.get('status') or result.get('error') or 'authorization rejected'}."})

    def refresh_remote_lists(self):
        self.remote_timestamp.SetLabel("Fetching canonical GitHub JSON…")
        threading.Thread(target=self._fetch_remote_lists, daemon=True).start()

    def _fetch_remote_lists(self):
        try:
            qdata = self._fetch_github_json("queue.json")
            cdata = self._fetch_github_json("completed_episodes.json")
            wx.CallAfter(self._populate_remote_lists, qdata, cdata, None)
        except Exception as exc:
            wx.CallAfter(self._populate_remote_lists, None, None, f"GitHub fetch failed: {type(exc).__name__}: {exc}")

    @staticmethod
    def _fetch_github_json(filename):
        # The queue repository is private to the public-web raw endpoint in this
        # setup. Prefer the user's authenticated gh credential store; never read
        # or print the token. Fall back to anonymous raw GitHub for public clones.
        api_path = f"repos/DrGekoz/drs-story-queue/contents/{filename}"
        try:
            gh = subprocess.run(["gh", "api", api_path], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=30, check=False)
        except OSError:
            gh = None
        if gh is not None and gh.returncode == 0:
            import base64
            envelope = json.loads(gh.stdout)
            payload = base64.b64decode(envelope["content"]).decode("utf-8")
            return json.loads(payload)
        import requests
        url = f"https://raw.githubusercontent.com/DrGekoz/drs-story-queue/main/{filename}"
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        return response.json()

    def _populate_remote_lists(self, queue_data, completed_data, error):
        self.queue_list.DeleteAllItems()
        self.completed_list.DeleteAllItems()
        if error:
            self.remote_timestamp.SetLabel(error + " (lists left empty; no local data presented as GitHub)")
            return
        qepisodes = queue_data.get("episodes", []) if isinstance(queue_data, dict) else []
        cepisodes = completed_data.get("episodes", []) if isinstance(completed_data, dict) else []
        for ep in qepisodes:
            n = ep.get("number", ep.get("episode", ""))
            title = str(ep.get("title") or ep.get("label") or ep.get("kind") or "Queued")
            stories = ep.get("stories") or []
            idx = self.queue_list.InsertItem(self.queue_list.GetItemCount(), str(n))
            self.queue_list.SetItem(idx, 1, title)
            self.queue_list.SetItem(idx, 2, str(len(stories)))
        for ep in cepisodes:
            n = ep.get("number", ep.get("episode", ""))
            title = str(ep.get("title") or "Untitled")
            stories = ep.get("stories") or []
            idx = self.completed_list.InsertItem(self.completed_list.GetItemCount(), str(n))
            self.completed_list.SetItem(idx, 1, title)
            self.completed_list.SetItem(idx, 2, str(len(stories)))
        timestamp = queue_data.get("updated_at") or completed_data.get("updated_at") or "GitHub raw source"
        self.remote_timestamp.SetLabel(f"Live GitHub read · queue {len(qepisodes)} entries · completed {len(cepisodes)} entries · {timestamp}")

    def _on_timer(self, _event):
        telemetry = load_json(TELEMETRY_FILE, {}) or {}
        status = load_json(STATUS_FILE, {}) or {}
        self._refresh_status_chips(telemetry)
        self._refresh_progress(status, telemetry)
        self._refresh_checklist(telemetry)
        self._refresh_log_tails(telemetry)
        running = self.child is not None and self.child.poll() is None
        if not running and self.run_button.IsEnabled() is False:
            self.run_button.Enable()

    def _set_chip(self, key, text, colour):
        chip = self.status_chips[key]
        short = {"GENERATING": "RUN", "GEMMA SERVER": "GEMMA", "HIGGS SERVER": "HIGGS", "ACTIVE PROCESS": "PROCESS"}.get(key, key)
        chip.SetLabel(f" {short}: {text} ")
        self._style_chip(chip, colour)

    def _refresh_status_chips(self, telemetry):
        gen = bool(telemetry.get("generating"))
        self._set_chip("GENERATING", "YES" if gen else "NO", wx.Colour(38, 145, 84) if gen else wx.Colour(85, 92, 104))
        model = str(telemetry.get("model") or "").casefold()
        model_state = str(telemetry.get("model_state") or "unloaded").casefold()
        owner = load_json(ROOT / "cache" / "gpu" / "drs_runtime_owner.json", {}) or {}
        try:
            if str(PY_DIR) not in sys.path:
                sys.path.insert(0, str(PY_DIR))
            import drs_runtime
            llm_owner = owner.get("llm") or {}
            gemma = bool(llm_owner and drs_runtime._process_matches(llm_owner, "llm"))
            breeze = any(drs_runtime._process_matches(item, "breeze")
                         for item in (owner.get("breeze") or []) if isinstance(item, dict))
        except Exception:
            # Fall back to current runner state; no process-table scan or HTTP probe.
            gemma = "gemma" in model and model_state in {"starting", "loaded", "generating"}
            breeze = "higgs" in model.casefold() and model_state in {"starting", "loaded", "generating"}
        self._set_chip("GEMMA SERVER", "RUNNING" if gemma else "OFFLINE", wx.Colour(38, 145, 84) if gemma else wx.Colour(175, 62, 62))
        self._set_chip("HIGGS SERVER", "RUNNING" if breeze else "OFFLINE", wx.Colour(38, 145, 84) if breeze else wx.Colour(175, 62, 62))
        active_pid = self._existing_pipeline_process()
        if self.child is not None and self.child.poll() is None:
            proc_name = "GUI RUNNER"
        elif active_pid:
            proc_name = f"RUN_QUEUE PID {active_pid}"
        else:
            proc_name = "IDLE"
        self._set_chip("ACTIVE PROCESS", proc_name, wx.Colour(38, 145, 84) if proc_name != "IDLE" else wx.Colour(85, 92, 104))

    def _refresh_progress(self, status, telemetry):
        episodes = status.get("episodes") or {}
        selected = []
        raw = self.episodes_input.GetValue().strip()
        if raw:
            try:
                selected = [str(int(x.strip())) for x in raw.split(",") if x.strip()]
            except ValueError:
                selected = []
        if not selected:
            selected = list(episodes.keys())
        selected = [n for n in selected if n in episodes]
        for lane in ("prep", "gpu", "upload"):
            done = sum(1 for n in selected if episodes[n].get(lane) in ("done", "held", "skipped_all_stories_deleted"))
            pct = int(100 * done / len(selected)) if selected else 0
            bar, text = self.progress_widgets[lane]
            bar.SetValue(pct)
            text.SetLabel(f"{done} / {len(selected)}")
        active_pct = None
        active_episode = telemetry.get("episode")
        if active_episode:
            match = re.search(r"episode_(\d+)", str(active_episode), re.I)
            if match:
                p = load_json(ROOT / "episodes" / f"episode_{int(match.group(1)):03d}" / "master_pipeline_progress.json", {}) or {}
                if isinstance(p.get("percent"), (int, float)):
                    active_pct = max(0, min(100, int(p["percent"])))
                    detail = f"EP{int(match.group(1)):03d} · {p.get('stage', 'stage')} · {p.get('detail', '')} · {active_pct}% (pipeline-reported)"
                else:
                    detail = f"EP{int(match.group(1)):03d} · {p.get('stage', telemetry.get('stage', 'stage'))} · no numeric progress reported"
            else:
                detail = f"{active_episode} · {telemetry.get('stage', 'idle')}"
        else:
            detail = "No active episode telemetry."
        abar, atxt = self.progress_widgets["active"]
        if active_pct is None and telemetry.get("generating"):
            abar.Pulse()
        else:
            abar.SetValue(active_pct or 0)
        atxt.SetLabel(f"{active_pct}%" if active_pct is not None else "live / unreported")
        self.active_stage_detail.SetLabel(detail[:240])
        self._refresh_stage_metrics(telemetry)

    def _refresh_stage_metrics(self, telemetry):
        episode = str(telemetry.get("episode") or "")
        match = re.search(r"episode_(\d+)", episode, re.I)
        if not match:
            self.stage_progress_note.SetLabel("Waiting for an active episode; stage percentages will only move from real artifacts and pipeline receipts.")
            self._stage_metrics_episode = None
            self._stage_metrics_cache = []
            for gauge, detail in self.stage_metric_rows.values():
                gauge.SetValue(0)
                detail.SetLabel("no active episode")
            return
        ep_number = int(match.group(1))
        ep = ROOT / "episodes" / f"episode_{ep_number:03d}"
        current_key = str(ep.resolve()).casefold()
        if (current_key != self._stage_metrics_episode or
                time.monotonic() - self._stage_metrics_ready_at > 2.0):
            if not self._stage_metrics_busy:
                self._stage_metrics_busy = True
                self._stage_metrics_requested = current_key
                threading.Thread(target=self._compute_stage_metrics, args=(ep, current_key), daemon=True).start()
        if current_key != self._stage_metrics_episode:
            self.stage_progress_note.SetLabel(f"EP{ep_number:03d} · calculating artifact-backed progress off the UI thread…")
            return
        self.stage_progress_note.SetLabel(f"EP{ep_number:03d} · artifact/receipt-backed progress; percentages are not time estimates.")
        for metric in self._stage_metrics_cache:
            row = self.stage_metric_rows.get(metric.get("label"))
            if not row:
                continue
            gauge, detail = row
            gauge.SetValue(max(0, min(100, int(float(metric.get("percent") or 0)))))
            detail.SetLabel(f"{metric.get('percent', 0):.1f}% · {metric.get('detail', '')}")

    def _compute_stage_metrics(self, ep, key):
        try:
            if str(PY_DIR) not in sys.path:
                sys.path.insert(0, str(PY_DIR))
            import drs_start_menu
            metrics = drs_start_menu._episode_progress_metrics(ep)
            result = (key, metrics, None)
        except Exception as exc:
            result = (key, [], f"{type(exc).__name__}: {exc}")
        wx.CallAfter(self._stage_metrics_complete, *result)

    def _stage_metrics_complete(self, key, metrics, error):
        self._stage_metrics_busy = False
        if key != self._stage_metrics_requested:
            return
        if error:
            self.stage_progress_note.SetLabel(f"Could not load canonical DRS stage metrics: {error}")
            return
        self._stage_metrics_episode = key
        self._stage_metrics_cache = metrics
        self._stage_metrics_ready_at = time.monotonic()

    def _refresh_checklist(self, telemetry):
        episode = telemetry.get("episode")
        if not episode:
            if self._checklist_cache_key is not None:
                self.checklist.DeleteAllItems()
                self._checklist_cache_key = None
            return
        match = re.search(r"episode_(\d+)", str(episode), re.I)
        if not match:
            return
        path = ROOT / "episodes" / f"episode_{int(match.group(1)):03d}" / "critical_checklist.json"
        try:
            stat = path.stat()
            cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            cache_key = (str(path), None, None)
        if cache_key == self._checklist_cache_key:
            return
        self._checklist_cache_key = cache_key
        data = load_json(path)
        self.checklist.DeleteAllItems()
        if not isinstance(data, dict):
            idx = self.checklist.InsertItem(0, "WAIT")
            self.checklist.SetItem(idx, 1, "critical_checklist.json not created yet")
            return
        items = collect_checklist(data)
        if not items and isinstance(data.get("gates"), list):
            for gate in data["gates"]:
                if isinstance(gate, dict):
                    items.append((str(gate.get("name") or gate.get("id") or "Checklist gate"), gate.get("passed") is True))
        for i, (name, passed) in enumerate(items):
            idx = self.checklist.InsertItem(i, "PASS" if passed else "PENDING")
            self.checklist.SetItem(idx, 1, name)
            self.checklist.SetItemBackgroundColour(idx, wx.Colour(226, 247, 232) if passed else wx.Colour(255, 240, 220))

    def _refresh_log_tails(self, telemetry):
        streaming = bool(telemetry.get("llm_stream_active") and telemetry.get("llm_stream_text"))
        if not streaming and getattr(self, "_stream_start", None) is not None:
            self.gemma_output.Remove(self._stream_start, self.gemma_output.GetLastPosition())
            self._stream_start = None
            self._last_stream_text = None
        path = LOGS / "llm_stdout.log"
        try:
            stat = path.stat()
            offset = getattr(self, "_llm_log_offset", 0)
            if stat.st_size < offset:
                offset = max(0, stat.st_size - 64 * 1024)
                self._llm_bootstrap_truncated = offset > 0
            if stat.st_size > offset:
                with path.open("r", encoding="utf-8", errors="replace") as stream:
                    stream.seek(offset)
                    data = stream.read(64 * 1024)
                    self._llm_log_offset = stream.tell()
                if data:
                    follow_bottom = self._is_at_bottom(self.gemma_output)
                    if self._llm_bootstrap_truncated:
                        self.gemma_output.AppendText("[Older Gemma transcript omitted; showing the most recent 64 KB.]\n")
                        self._llm_bootstrap_truncated = False
                    self.gemma_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255)))
                    self.gemma_output.AppendText(data)
                    self._force_white_text(self.gemma_output)
                    end = self.gemma_output.GetLastPosition()
                    if end > 500_000:
                        self.gemma_output.Remove(0, end - 500_000)
                    if follow_bottom:
                        self.gemma_output.ShowPosition(self.gemma_output.GetLastPosition())
        except OSError:
            pass
        if streaming:
            text = str(telemetry["llm_stream_text"])
            if getattr(self, "_stream_start", None) is None:
                self.gemma_output.AppendText("\n[STREAMING RESPONSE]\n")
                self._stream_start = self.gemma_output.GetLastPosition()
            if text != getattr(self, "_last_stream_text", None):
                follow_bottom = self._is_at_bottom(self.gemma_output)
                self._last_stream_text = text
                self.gemma_output.Remove(self._stream_start, self.gemma_output.GetLastPosition())
                self.gemma_output.SetDefaultStyle(wx.TextAttr(wx.Colour(255, 255, 255)))
                self.gemma_output.AppendText(text)
                self._force_white_text(self.gemma_output)
                if follow_bottom:
                    self.gemma_output.ShowPosition(self.gemma_output.GetLastPosition())


def main():
    # GooeyParser keeps the launcher compatible with Gooey's argument model;
    # a wxPython dashboard supplies the custom tabs and live telemetry.
    try:
        from gooey import GooeyParser
        parser = GooeyParser(description="DRS Production Pipeline control surface")
    except ImportError:
        parser = argparse.ArgumentParser(description="DRS Production Pipeline control surface")
    parser.add_argument("--self-test", action="store_true", help="Run offline contract checks and exit")
    parser.add_argument("--ui-smoke", action="store_true", help="Construct the wx dashboard without network or production actions")
    args = parser.parse_args()
    if args.ui_smoke:
        app = wx.App(False)
        frame = MainFrame(smoke=True)
        assert frame.tabs.GetPageCount() == 5
        assert frame.queue_list is not None and frame.completed_list is not None
        assert frame.process_output is not None and frame.checklist is not None
        assert len(frame.stage_metric_rows) == 15
        assert len(frame.status_chips) == 4
        assert all(chip.GetParent() is frame.auth_chip.GetParent() for chip in frame.status_chips.values())
        assert frame.error_chip.GetParent() is frame.auth_chip.GetParent()
        tick_started = time.perf_counter()
        frame._on_timer(None)
        tick_seconds = time.perf_counter() - tick_started
        assert tick_seconds < 0.4, f"status refresh blocked the UI for {tick_seconds:.2f}s"
        frame.Show()
        wx.CallLater(750, frame.Close)
        app.MainLoop()
        print(f"DRS desktop GUI smoke: PASS (5 tabs, 4 persistent status chips, 15 stage meters, live tick {tick_seconds:.3f}s)")
        return 0
    if args.self_test:
        single = build_runner_command("32", "upload", False, False, 0)
        assert single[2:] == ["--through", "upload", "--episodes", "32", "--prep-ahead", "2"]
        ranged = build_runner_command("", "gpu", True, True, 32, "32", "34", 4)
        assert ranged[2:] == ["--through", "gpu", "--from", "32", "--to", "34", "--prep-ahead", "4", "--force-package", "--skip-shorts", "--upload-from", "32"]
        env = batch_environment(False)
        assert env["DRS_ALLOW_UPLOAD"] == "0" and env["DRS_SYNCTOON_EFFECT_BACKEND"] == "ffmpeg_cache"
        assert env["DRS_DISABLE_THUMBNAIL_STORY_HOOK"] == "1" and env["DRS_MUSIC_ALLOW_VALID_RESUME"] == "0"
        assert env["DRS_PROGRAMMATIC_RESUME_CACHE"] == "1" and env["DRS_VERBOSE_NARRATIVE_JSON"] == "0"
        assert build_runner_command("", "upload", True, True)[-4:] == ["--prep-ahead", "2", "--force-package", "--skip-shorts"]
        batch = (ROOT / "DRS Production Pipeline.bat").read_text(encoding="utf-8")
        assert "EPISODE_ARGS=--episodes %EPISODES%" in batch and "%EPISODE_ARGS%" in batch
        assert collect_checklist({"gates": {"a": True, "b": False}}) == [("gates / a", True), ("gates / b", False)]
        assert parse_callback_url("http://localhost/?code=abc&scope=x")[0]
        assert not parse_callback_url("http://evil.example/?code=abc")[0]
        assert not parse_callback_url("http://localhost/?error=access_denied")[0]
        assert not parse_callback_url("http://localhost/")[0]
        print("DRS GUI contracts: PASS")
        return 0
    app = wx.App(False)
    frame = MainFrame()
    frame.Show()
    app.MainLoop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())