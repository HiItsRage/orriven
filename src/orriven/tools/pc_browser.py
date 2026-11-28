"""Fast host PC utilities and shared multi-browser hub (Chromium CDP + Mozilla WebDriver BiDi)."""

from __future__ import annotations

import asyncio
import atexit
import base64
import contextlib
import csv
import ctypes
import io
import json
import logging
import os
import platform
import plistlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlparse

import httpx
import websockets

from orriven.agents.comms import Blackboard
from orriven.core.config import SandboxSettings
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.proc import run_subprocess
from orriven.tools.executor import BLOCKED_CMD_PATTERNS, scrubbed_env

logger = logging.getLogger(__name__)

BrowserEngine = Literal["chromium", "mozilla"]

_SENSITIVE_FILENAMES = {
    ".env",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".dockercfg",
}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".jks"}
_SENSITIVE_CONFIG_SUFFIXES = {
    "",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".txt",
    ".env",
}
_FILE_SECRET_PATTERNS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "password",
    "credential",
    "private_key",
)
_MOZILLA_TOKENS = (
    "firefox",
    "mozilla",
    "zen",
    "librewolf",
    "waterfox",
    "floorp",
    "torbrowser",
    "palemoon",
    "seamonkey",
    "mullvad",
    "gecko",
)
_CHROMIUM_TOKENS = (
    "chrome",
    "chromium",
    "msedge",
    "edge",
    "brave",
    "vivaldi",
    "opera",
    "arc",
    "helium",
    "thorium",
    "yandex",
)
_DEFAULT_APP_BINARIES = (
    "chrome",
    "msedge",
    "brave",
    "firefox",
    "zen",
    "librewolf",
    "code",
    "git",
    "python",
    "uv",
    "node",
    "npm",
    "docker",
    "pwsh",
    "powershell",
    "ffmpeg",
)
_CDP_KEYS: dict[str, tuple[str, int]] = {
    "Enter": ("\r", 13),
    "Return": ("\r", 13),
    "Tab": ("\t", 9),
    "Escape": ("", 27),
    "Backspace": ("", 8),
    "Space": (" ", 32),
    "ArrowUp": ("", 38),
    "ArrowDown": ("", 40),
    "ArrowLeft": ("", 37),
    "ArrowRight": ("", 39),
    "PageDown": ("", 34),
    "PageUp": ("", 33),
}
_BIDI_KEYS: dict[str, str] = {
    "Enter": "\ue007",
    "Return": "\ue006",
    "Tab": "\ue004",
    "Escape": "\ue00c",
    "Backspace": "\ue003",
    "Space": " ",
    "ArrowUp": "\ue013",
    "ArrowDown": "\ue015",
    "ArrowLeft": "\ue012",
    "ArrowRight": "\ue014",
    "PageDown": "\ue00f",
    "PageUp": "\ue00e",
}

_LOCK_SHIELD_PRELOAD_JS = """(() => {
  if (window.__orrivenControlGuard) return;
  const STATE = {
    locked: false,
    ownerName: "Orriven",
    windowId: "",
    origTitle: document.title || "",
    toastTimer: null,
  };
  window.__orrivenAllowProtocolInput = false;

  const BLOCKED_EVENTS = [
    "pointerdown", "pointerup", "pointermove",
    "mousedown", "mouseup", "click", "dblclick", "auxclick", "contextmenu",
    "wheel", "touchstart", "touchmove",
    "keydown", "keyup", "keypress", "input", "beforeinput", "paste", "drop", "dragstart"
  ];

  function ensureUI() {
    if (!document.documentElement) return null;
    let host = document.getElementById("__orriven_lock_overlay__");
    if (!host) {
      host = document.createElement("div");
      host.id = "__orriven_lock_overlay__";
      host.setAttribute("aria-hidden", "true");
      host.style.cssText = [
        "position:fixed",
        "inset:0",
        "z-index:2147483647",
        "pointer-events:auto",
        "box-sizing:border-box",
        "border:2px solid rgba(20,184,166,0.78)",
        "box-shadow:inset 0 0 24px rgba(20,184,166,0.14)",
        "background:transparent",
        "user-select:none",
      ].join(";");
      const badge = document.createElement("div");
      badge.id = "__orriven_lock_badge__";
      badge.style.cssText = [
        "position:fixed",
        "top:10px",
        "right:12px",
        "padding:6px 11px",
        "border-radius:999px",
        "background:rgba(15,23,42,0.92)",
        "color:#5eead4",
        "border:1px solid rgba(20,184,166,0.55)",
        "font:600 11.5px/1.2 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace",
        "letter-spacing:0.03em",
        "box-shadow:0 6px 20px rgba(0,0,0,0.35)",
        "pointer-events:none",
      ].join(";");
      host.appendChild(badge);
      document.documentElement.appendChild(host);
    }
    const badge = document.getElementById("__orriven_lock_badge__");
    if (badge) {
      badge.textContent = "LOCKED · Orriven (" + STATE.ownerName + ")";
    }
    host.style.display = STATE.locked ? "block" : "none";
    const allowIn = Boolean(STATE.locked && !window.__orrivenAllowProtocolInput);
    host.style.pointerEvents = allowIn ? "auto" : "none";
    return host;
  }

  function showBlockedFlash() {
    const badge = document.getElementById("__orriven_lock_badge__");
    if (!badge) return;
    badge.textContent = "INPUT LOCKED · Unlock window in Orriven UI to take control";
    badge.style.color = "#fde68a";
    if (STATE.toastTimer) clearTimeout(STATE.toastTimer);
    STATE.toastTimer = setTimeout(() => {
      badge.textContent = "LOCKED · Orriven (" + STATE.ownerName + ")";
      badge.style.color = "#5eead4";
    }, 1600);
  }

  function guardHandler(ev) {
    if (!STATE.locked || window.__orrivenAllowProtocolInput) return;
    const t = ev.target;
    if (t && t.closest && t.closest("#__orriven_lock_overlay__")) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      showBlockedFlash();
      return;
    }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    if (ev.type === "pointerdown" || ev.type === "mousedown" || ev.type === "keydown") {
      showBlockedFlash();
    }
  }

  for (const evName of BLOCKED_EVENTS) {
    window.addEventListener(evName, guardHandler, true);
  }

  function syncTitle() {
    if (!document.title && !STATE.origTitle) return;
    const prefix = "[Orriven Lock] ";
    if (STATE.locked) {
      if (!document.title.startsWith(prefix)) {
        STATE.origTitle = document.title;
        document.title = prefix + STATE.origTitle;
      }
    } else if (document.title.startsWith(prefix)) {
      document.title = document.title.slice(prefix.length);
    }
  }

  window.__orrivenControlGuard = {
    configure(locked, ownerName, windowId) {
      STATE.locked = Boolean(locked);
      if (ownerName) STATE.ownerName = String(ownerName);
      if (windowId) STATE.windowId = String(windowId);
      ensureUI();
      syncTitle();
      return { locked: STATE.locked, ownerName: STATE.ownerName, windowId: STATE.windowId };
    },
    setBypass(flag) {
      window.__orrivenAllowProtocolInput = Boolean(flag);
      const host = document.getElementById("__orriven_lock_overlay__");
      if (host) {
        const allowIn = Boolean(STATE.locked && !window.__orrivenAllowProtocolInput);
        host.style.pointerEvents = allowIn ? "auto" : "none";
      }
      return true;
    },
    status() {
      return { locked: STATE.locked, ownerName: STATE.ownerName, windowId: STATE.windowId };
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      if (STATE.locked) ensureUI();
    }, { once: true });
  }
})()"""

_SNAPSHOT_JS = """((maxChars) => {
  const selector = [
    "a[href]", "button", "input", "textarea", "select",
    "[role='button']", "[role='link']", "[role='tab']", "[contenteditable='true']"
  ].join(",");
  const refs = [];
  let idx = 0;
  for (const el of document.querySelectorAll(selector)) {
    if (idx >= 45) break;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 && rect.height <= 0) continue;
    idx += 1;
    const ref = "e" + idx;
    el.setAttribute("data-orriven-ref", ref);
    const tag = el.tagName.toLowerCase();
    const type = el.getAttribute("type") || "";
    const aria = el.getAttribute("aria-label") || el.getAttribute("placeholder") || "";
    const rawText = (el.innerText || el.value || aria || "").replace(/\\s+/g, " ").trim();
    const label = rawText.slice(0, 70);
    const meta = type ? tag + "[" + type + "]" : tag;
    const disabled = el.disabled ? " (disabled)" : "";
    refs.push("[" + ref + "] <" + meta + ">" + disabled + (label ? ' "' + label + '"' : ""));
  }
  const bodyText = (document.body ? document.body.innerText : "") || "";
  return {
    title: document.title || "",
    url: window.location.href || "",
    scrollY: Math.round(window.scrollY || 0),
    innerHeight: Math.round(window.innerHeight || 0),
    scrollHeight: Math.round(document.documentElement ? document.documentElement.scrollHeight : 0),
    refs,
    text: bodyText.replace(/\\n{3,}/g, "\\n\\n").trim().slice(0, maxChars)
  };
})"""


_EXTRACT_JS = """((mode, maxChars) => {
  const cleanText = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const title = document.title || "";
  const url = window.location.href || "";
  if (mode === "html") {
    const htmlStr = document.documentElement ? document.documentElement.outerHTML : "";
    return {
      title,
      url,
      links: [],
      content: htmlStr.slice(0, maxChars)
    };
  }
  const links = [];
  const seen = new Set();
  for (const a of document.querySelectorAll("a[href]")) {
    if (links.length >= 60) break;
    const href = a.href || a.getAttribute("href") || "";
    if (!href || href.startsWith("javascript:") || seen.has(href)) continue;
    seen.add(href);
    const lbl = cleanText(a.innerText || a.getAttribute("aria-label") || href).slice(0, 90);
    links.push({ label: lbl, href });
  }
  if (mode === "links") {
    const body = links.map((l) => "- " + l.label + ": " + l.href).join("\\n");
    return { title, url, links, content: body.slice(0, maxChars) };
  }
  const root = document.querySelector("main, article, [role='main']") || document.body;
  const raw = root ? (root.innerText || "") : "";
  const content = raw.replace(/\\n{3,}/g, "\\n\\n").trim().slice(0, maxChars);
  return { title, url, links: links.slice(0, 20), content };
})"""


class _WinRECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _win_user32() -> Any | None:
    if os.name != "nt":
        return None
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    u32 = windll.user32
    with contextlib.suppress(Exception):
        c_vp = ctypes.c_void_p
        u32.IsWindowVisible.argtypes = [c_vp]
        u32.EnableWindow.argtypes = [c_vp, ctypes.c_bool]
        u32.GetWindowTextLengthW.argtypes = [c_vp]
        u32.GetWindowTextW.argtypes = [c_vp, ctypes.c_wchar_p, ctypes.c_int32]
        u32.GetClassNameW.argtypes = [c_vp, ctypes.c_wchar_p, ctypes.c_int32]
        u32.GetWindowRect.argtypes = [c_vp, ctypes.POINTER(_WinRECT)]
        u32.GetWindowThreadProcessId.argtypes = [c_vp, ctypes.POINTER(ctypes.c_uint32)]
        u32.EnumWindows.argtypes = [c_vp, c_vp]
        u32.ShowWindow.argtypes = [c_vp, ctypes.c_int32]
        u32.SetWindowPos.argtypes = [
            c_vp,
            c_vp,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_uint32,
        ]
        u32.SystemParametersInfoW.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            c_vp,
            ctypes.c_uint32,
        ]
    return u32


def _win_is_orriven_ui_title(title: str) -> bool:
    low = title.lower()
    return "orriven" in low and "[orriven lock]" not in low


def _win_list_browser_windows(
    title_hint: str = "", pid_hint: int | None = None
) -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    u32 = _win_user32()
    if u32 is None:
        return []
    out: list[dict[str, Any]] = []
    proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    clean_hint = title_hint.strip().lower()

    def _cb(hwnd: int, _lp: int) -> bool:
        if not u32.IsWindowVisible(hwnd):
            return True
        tlen = u32.GetWindowTextLengthW(hwnd)
        if tlen <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(min(tlen + 1, 512))
        u32.GetWindowTextW(hwnd, tbuf, min(tlen + 1, 512))
        title = tbuf.value.strip()
        if not title or _win_is_orriven_ui_title(title):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value
        if cls_name not in ("Chrome_WidgetWin_1", "MozillaWindowClass"):
            return True
        pid = ctypes.c_uint32(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid_hint and pid.value != pid_hint and clean_hint and clean_hint not in title.lower():
            return True
        if clean_hint and clean_hint not in title.lower():
            return True
        rect = _WinRECT()
        u32.GetWindowRect(hwnd, ctypes.byref(rect))
        out.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "class": cls_name,
                "title": title,
                "left": int(rect.left),
                "top": int(rect.top),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
            }
        )
        return True

    cb_ref = proc_t(_cb)
    u32.EnumWindows(cb_ref, 0)
    return out


def _win_set_window_enabled(hwnd: int, enabled: bool) -> bool:
    u32 = _win_user32()
    if u32 is None or not hwnd:
        return False
    with contextlib.suppress(Exception):
        u32.EnableWindow(hwnd, bool(enabled))
        return True
    return False


def _win_desktop_work_area() -> tuple[int, int, int, int]:
    u32 = _win_user32()
    if u32 is None:
        return (0, 0, 1440, 900)
    rect = _WinRECT()
    with contextlib.suppress(Exception):
        if u32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            w = max(640, int(rect.right - rect.left))
            h = max(480, int(rect.bottom - rect.top))
            return (int(rect.left), int(rect.top), w, h)
    return (0, 0, 1440, 900)


def _win_set_bounds(
    hwnd: int,
    *,
    left: int | None = None,
    top: int | None = None,
    width: int | None = None,
    height: int | None = None,
    state: str = "normal",
) -> bool:
    u32 = _win_user32()
    if u32 is None or not hwnd:
        return False
    sw_map = {"normal": 9, "minimized": 6, "maximized": 3}
    with contextlib.suppress(Exception):
        if state in sw_map:
            u32.ShowWindow(hwnd, sw_map[state])
        if all(v is not None for v in (left, top, width, height)):
            u32.SetWindowPos(
                hwnd,
                0,
                int(left or 0),
                int(top or 0),
                max(240, int(width or 960)),
                max(200, int(height or 720)),
                0x0004 | 0x0040,  # SWP_NOZORDER | SWP_SHOWWINDOW
            )
        return True
    return False


@dataclass(frozen=True)
class BrowserInstall:
    """Resolved local Chromium- or Mozilla-based browser installation."""

    name: str
    executable: Path
    engine: BrowserEngine
    source: str


def classify_browser_engine(hint: str | Path) -> BrowserEngine | None:
    """Classify a browser executable, ProgId, or bundle ID as chromium or mozilla."""
    text = str(hint).lower()
    if "tor browser" in text:
        return "mozilla"
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", text) if tok]
    for tok in tokens:
        if any(tok.startswith(m) for m in _MOZILLA_TOKENS):
            return "mozilla"
    for tok in tokens:
        if any(tok.startswith(c) for c in _CHROMIUM_TOKENS):
            return "chromium"
    return None


def _extract_exec_path(command: str) -> Path | None:
    """Extract executable path from a Windows open command or Linux Exec line."""
    raw = command.strip()
    if not raw:
        return None
    if raw.startswith('"'):
        end = raw.find('"', 1)
        cand = raw[1:end] if end > 1 else ""
    else:
        exe_match = re.match(r"(.+?\.exe)(?=\s|$)", raw, flags=re.IGNORECASE)
        cand = exe_match.group(1) if exe_match else raw.split(None, 1)[0]
    if not cand:
        return None
    expanded = os.path.expandvars(cand)
    p = Path(expanded).expanduser()
    if p.is_file():
        return p
    found = shutil.which(expanded)
    return Path(found) if found else None


def _detect_windows_default_browser() -> BrowserInstall | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    prog_id = ""
    for scheme in ("https", "http"):
        subkey = (
            rf"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{scheme}\UserChoice"
        )
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "ProgId")
                if val:
                    prog_id = str(val)
                    break
        except OSError:
            continue
    if not prog_id:
        return None

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command") as key:
            cmd, _ = winreg.QueryValueEx(key, "")
    except OSError:
        return None

    exe = _extract_exec_path(str(cmd))
    if exe is None:
        return None
    engine = classify_browser_engine(prog_id) or classify_browser_engine(exe)
    if engine is None:
        return None
    return BrowserInstall(
        name=exe.stem.lower(),
        executable=exe,
        engine=engine,
        source="os_default",
    )


def _detect_macos_default_browser() -> BrowserInstall | None:
    plist_path = (
        Path.home()
        / "Library"
        / "Preferences"
        / "com.apple.LaunchServices"
        / "com.apple.launchservices.secure.plist"
    )
    bundle_id = ""
    if plist_path.is_file():
        try:
            data = plistlib.loads(plist_path.read_bytes())
            for handler in data.get("LSHandlers", []):
                if handler.get("LSHandlerURLScheme") in ("https", "http"):
                    bundle_id = str(handler.get("LSHandlerRoleAll") or "")
                    if bundle_id:
                        break
        except Exception:
            bundle_id = ""
    if not bundle_id:
        return None

    engine = classify_browser_engine(bundle_id)
    if engine is None:
        return None
    for apps_root in (Path("/Applications"), Path.home() / "Applications"):
        if not apps_root.is_dir():
            continue
        for app_dir in apps_root.glob("*.app"):
            info_plist = app_dir / "Contents" / "Info.plist"
            if not info_plist.is_file():
                continue
            try:
                info = plistlib.loads(info_plist.read_bytes())
                if str(info.get("CFBundleIdentifier") or "").lower() == bundle_id.lower():
                    exe_name = str(info.get("CFBundleExecutable") or "")
                    exe = app_dir / "Contents" / "MacOS" / exe_name
                    if exe.is_file():
                        return BrowserInstall(
                            name=app_dir.stem.lower().replace(" ", "-"),
                            executable=exe,
                            engine=engine,
                            source="os_default",
                        )
            except Exception as exc:
                logger.debug("Skipping unreadable app bundle %s: %s", app_dir, exc)
                continue
    return None


def _read_mimeapps_default_desktop() -> str:
    roots = [
        Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")),
        Path("/etc/xdg"),
    ]
    for cfg_dir in roots:
        mime_file = cfg_dir / "mimeapps.list"
        if not mime_file.is_file():
            continue
        in_default = False
        for raw_line in mime_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if line.startswith("["):
                in_default = line.lower() == "[default applications]"
                continue
            if not in_default or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("x-scheme-handler/https", "x-scheme-handler/http"):
                desktop = v.strip().split(";", 1)[0].strip()
                if desktop:
                    return desktop
    return ""


def _detect_linux_default_browser() -> BrowserInstall | None:
    desktop = _read_mimeapps_default_desktop()
    if not desktop:
        return None
    app_dirs = [
        Path.home() / ".local" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/snapd/desktop/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    ]
    for app_dir in app_dirs:
        candidate = app_dir / desktop
        if not candidate.is_file():
            continue
        for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Exec="):
                cmd = line.split("=", 1)[1].strip()
                cmd = re.sub(r"%[uUfFdDnNickvm]", "", cmd).strip()
                exe = _extract_exec_path(cmd)
                if exe is not None:
                    engine = classify_browser_engine(desktop) or classify_browser_engine(exe)
                    if engine is not None:
                        return BrowserInstall(
                            name=exe.stem.lower(),
                            executable=exe,
                            engine=engine,
                            source="os_default",
                        )
    return None


def _os_default_browser() -> BrowserInstall | None:
    if os.name == "nt":
        return _detect_windows_default_browser()
    if sys.platform == "darwin":
        return _detect_macos_default_browser()
    return _detect_linux_default_browser()


def _known_browser_candidates() -> list[tuple[str, BrowserEngine, Path | str]]:
    items: list[tuple[str, BrowserEngine, Path | str]] = [
        ("chrome", "chromium", "google-chrome"),
        ("chrome", "chromium", "chrome"),
        ("chromium", "chromium", "chromium"),
        ("msedge", "chromium", "msedge"),
        ("brave", "chromium", "brave"),
        ("brave", "chromium", "brave-browser"),
        ("vivaldi", "chromium", "vivaldi"),
        ("opera", "chromium", "opera"),
        ("firefox", "mozilla", "firefox"),
        ("zen", "mozilla", "zen"),
        ("zen", "mozilla", "zen-browser"),
        ("librewolf", "mozilla", "librewolf"),
        ("waterfox", "mozilla", "waterfox"),
        ("floorp", "mozilla", "floorp"),
    ]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        prog = os.environ.get("PROGRAMFILES", "")
        prog86 = os.environ.get("PROGRAMFILES(X86)", "")
        win_paths: list[tuple[str, BrowserEngine, Path]] = []
        for root_str in (prog, prog86, local):
            if not root_str:
                continue
            r = Path(root_str)
            win_paths.extend(
                [
                    ("chrome", "chromium", r / "Google" / "Chrome" / "Application" / "chrome.exe"),
                    ("msedge", "chromium", r / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                    (
                        "brave",
                        "chromium",
                        r / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                    ),
                    ("vivaldi", "chromium", r / "Vivaldi" / "Application" / "vivaldi.exe"),
                    ("firefox", "mozilla", r / "Mozilla Firefox" / "firefox.exe"),
                    ("librewolf", "mozilla", r / "LibreWolf" / "librewolf.exe"),
                    ("waterfox", "mozilla", r / "Waterfox" / "waterfox.exe"),
                    ("floorp", "mozilla", r / "Ablaze Floorp" / "floorp.exe"),
                ]
            )
        if local:
            lr = Path(local)
            win_paths.extend(
                [
                    ("zen", "mozilla", lr / "Programs" / "Zen Browser" / "zen.exe"),
                    ("opera", "chromium", lr / "Programs" / "Opera" / "opera.exe"),
                    ("opera-gx", "chromium", lr / "Programs" / "Opera GX" / "opera.exe"),
                ]
            )
        items.extend(win_paths)
    elif sys.platform == "darwin":
        items.extend(
            [
                (
                    "chrome",
                    "chromium",
                    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                ),
                ("firefox", "mozilla", Path("/Applications/Firefox.app/Contents/MacOS/firefox")),
                ("zen", "mozilla", Path("/Applications/Zen Browser.app/Contents/MacOS/zen")),
                (
                    "brave",
                    "chromium",
                    Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
                ),
                (
                    "msedge",
                    "chromium",
                    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                ),
                ("arc", "chromium", Path("/Applications/Arc.app/Contents/MacOS/Arc")),
            ]
        )
    else:
        items.extend(
            [
                ("chrome", "chromium", Path("/usr/bin/google-chrome")),
                ("chromium", "chromium", Path("/usr/bin/chromium")),
                ("firefox", "mozilla", Path("/usr/bin/firefox")),
                ("librewolf", "mozilla", Path("/usr/bin/librewolf")),
            ]
        )
    return items


def detect_default_browser(
    *,
    preferred: str | None = None,
    engine_override: Literal["auto", "chromium", "mozilla"] = "auto",
) -> BrowserInstall | None:
    """Detect user's configured, OS-default, or installed Chromium/Mozilla browser."""
    if preferred:
        cand = Path(preferred).expanduser()
        exe = cand if cand.is_file() else (Path(w) if (w := shutil.which(preferred)) else None)
        if exe is not None:
            eng: BrowserEngine = (
                engine_override
                if engine_override != "auto"
                else (classify_browser_engine(exe) or "chromium")
            )
            return BrowserInstall(
                name=exe.stem.lower(),
                executable=exe,
                engine=eng,
                source="configured",
            )

    os_default = _os_default_browser()
    if os_default is not None and engine_override in ("auto", os_default.engine):
        return os_default

    for name, eng, target in _known_browser_candidates():
        if engine_override not in ("auto", eng):
            continue
        if isinstance(target, Path):
            if target.is_file():
                return BrowserInstall(name=name, executable=target, engine=eng, source="installed")
        else:
            found = shutil.which(target)
            if found:
                return BrowserInstall(
                    name=name, executable=Path(found), engine=eng, source="installed"
                )
    return None


def _blocked_pc_reason(target: Path) -> str | None:
    """Return a block reason if target looks like a host secret or key store."""
    name = target.name.lower()
    parts = {part.lower() for part in target.parts}
    if ".ssh" in parts or ".aws" in parts or ".gnupg" in parts:
        return "protected user credential directory (.ssh/.aws/.gnupg)"
    if name in _SENSITIVE_FILENAMES:
        return f"sensitive credential file '{target.name}'"
    if name.startswith(".env.") and not name.endswith((".example", ".sample", ".template")):
        return f"environment secret file '{target.name}'"
    if target.suffix.lower() in _SENSITIVE_SUFFIXES:
        return f"private key or keystore '{target.name}'"
    if ".orriven" in parts and (
        name == ".env" or "secret" in name or target.suffix.lower() in _SENSITIVE_SUFFIXES
    ):
        return f"protected Orriven secret '{target.name}'"
    if target.suffix.lower() in _SENSITIVE_CONFIG_SUFFIXES and any(
        pat in name for pat in _FILE_SECRET_PATTERNS
    ):
        return f"sensitive secret config '{target.name}'"
    return None


def _memory_info_gb() -> tuple[float, float] | None:
    """Return (available_gb, total_gb) quickly without spawning a shell."""
    try:
        if os.name == "nt":
            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            windll = getattr(ctypes, "windll", None)
            if windll is not None and windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                div = float(1024**3)
                return (round(stat.ullAvailPhys / div, 2), round(stat.ullTotalPhys / div, 2))
        elif Path("/proc/meminfo").is_file():
            raw = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
            info: dict[str, int] = {}
            for line in raw.splitlines()[:8]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    num = v.strip().split(" ", 1)[0]
                    if num.isdigit():
                        info[k] = int(num)
            if "MemTotal" in info:
                avail = info.get("MemAvailable", info.get("MemFree", 0))
                div = float(1024**2)
                return (round(avail / div, 2), round(info["MemTotal"] / div, 2))
    except Exception:
        return None
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _normalize_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return "about:blank"
    if url in ("about:blank", "chrome://newtab"):
        return url
    parsed = urlparse(url)
    if parsed.scheme:
        return url
    if url.startswith(("localhost", "127.0.0.1", "[::1]")):
        return f"http://{url}"
    return f"https://{url}"


def _resolve_pc_path(raw_path: str, default_dir: Path | None = None) -> Path:
    if not raw_path.strip():
        return (default_dir or Path.home()).resolve()
    expanded = os.path.expandvars(raw_path.strip())
    return Path(expanded).expanduser().resolve()


def _from_bidi_value(remote: Any) -> Any:
    """Decode W3C WebDriver BiDi RemoteValue into plain Python values."""
    if not isinstance(remote, dict):
        return remote
    typ = remote.get("type")
    if typ in ("null", "undefined"):
        return None
    if typ in ("string", "number", "boolean", "bigint"):
        return remote.get("value")
    if typ == "array":
        return [_from_bidi_value(item) for item in (remote.get("value") or [])]
    if typ == "object":
        out: dict[str, Any] = {}
        for entry in remote.get("value") or []:
            if isinstance(entry, (list, tuple)) and len(entry) == 2:
                raw_k, raw_v = entry
                k = _from_bidi_value(raw_k) if isinstance(raw_k, dict) else raw_k
                out[str(k)] = _from_bidi_value(raw_v)
        return out
    return remote.get("value", remote)


class PCTools:
    """Fast, safe host PC inspection and native app launcher for Orriven agents."""

    def __init__(
        self,
        *,
        sandbox: SandboxSettings | None = None,
        project_root: Path | None = None,
    ) -> None:
        self.sandbox = sandbox or SandboxSettings()
        self.project_root = project_root

    def _disabled_reason(self) -> str | None:
        if self.sandbox.mode == "docker" or not self.sandbox.allow_pc_access:
            return (
                "Tool error (pc_inspect): Host PC access is disabled "
                "(sandbox isolation active)."
            )
        return None

    def _exec_disabled_reason(self) -> str | None:
        base = self._disabled_reason()
        if base:
            return base
        if not self.sandbox.allow_pc_exec:
            return (
                "Tool error (pc_inspect): Host PC shell execution and file writes are disabled "
                "(allow_pc_exec=False)."
            )
        return None

    async def inspect(
        self,
        action: str,
        *,
        path: str = "",
        query: str = "",
        start_line: int = 1,
        end_line: int = 200,
        content: str = "",
        target: str = "",
        replacement: str = "",
        command: str = "",
    ) -> str:
        """Dispatch a host PC inspection, edit, shell command, or native launch request."""
        blocked = self._disabled_reason()
        if blocked:
            return blocked

        act = action.strip().lower()
        if act == "system_info":
            return await asyncio.to_thread(self._system_info_sync)
        if act == "find_apps":
            return await asyncio.to_thread(self._find_apps_sync, query)
        if act == "processes":
            return await self._list_processes(query)
        if act == "list_dir":
            return await asyncio.to_thread(self._list_dir_sync, path, query)
        if act == "read_file":
            if not path.strip():
                return "Tool error (pc_inspect): 'path' is required for read_file."
            return await asyncio.to_thread(self._read_file_sync, path, start_line, end_line)
        if act == "search_files":
            pattern = (query or target).strip()
            if not pattern:
                return "Tool error (pc_inspect): 'query' is required for search_files."
            return await asyncio.to_thread(self._search_files_sync, path, pattern)
        if act == "open_target":
            open_arg = (path or query).strip()
            if not open_arg:
                return "Tool error (pc_inspect): 'path' is required for open_target."
            return await asyncio.to_thread(self._open_target_sync, open_arg)

        exec_blocked = self._exec_disabled_reason()
        if exec_blocked:
            return exec_blocked

        if act == "write_file":
            if not path.strip():
                return "Tool error (pc_inspect): 'path' is required for write_file."
            return await asyncio.to_thread(self._write_file_sync, path, content)
        if act == "edit_file":
            if not path.strip():
                return "Tool error (pc_inspect): 'path' is required for edit_file."
            return await asyncio.to_thread(self._edit_file_sync, path, target, replacement)
        if act == "create_dir":
            if not path.strip():
                return "Tool error (pc_inspect): 'path' is required for create_dir."
            return await asyncio.to_thread(self._create_dir_sync, path)
        if act == "delete_file":
            if not path.strip():
                return "Tool error (pc_inspect): 'path' is required for delete_file."
            return await asyncio.to_thread(self._delete_file_sync, path)
        if act == "run_command":
            cmd_text = (command or query).strip()
            if not cmd_text:
                return "Tool error (pc_inspect): 'command' is required for run_command."
            return await self._run_command_host(cmd_text, path)
        if act == "kill_process":
            raw_pid = (query or path).strip()
            return await self._kill_process(raw_pid)

        return (
            f"Tool error (pc_inspect): Unknown action '{action}'. Expected system_info, "
            "find_apps, processes, list_dir, read_file, search_files, write_file, edit_file, "
            "create_dir, delete_file, open_target, run_command, or kill_process."
        )

    def _system_info_sync(self) -> str:
        home = Path.home()
        disk = shutil.disk_usage(home)
        mem = _memory_info_gb()
        browser = detect_default_browser(
            preferred=self.sandbox.browser_executable,
            engine_override=self.sandbox.browser_engine,
        )
        lines = [
            f"OS: {platform.system()} {platform.release()} ({platform.machine()})",
            f"Hostname: {socket.gethostname()}",
            f"CPU cores: {os.cpu_count() or 'unknown'}",
        ]
        if mem is not None:
            lines.append(f"RAM: {mem[0]:.2f} GB free / {mem[1]:.2f} GB total")
        gb = float(1024**3)
        lines.extend(
            [
                f"Disk ({home.anchor or home}): {disk.free / gb:.1f} GB free / "
                f"{disk.total / gb:.1f} GB total",
                f"Python: {sys.version.split()[0]} ({sys.executable})",
                f"Home: {home}",
            ]
        )
        if self.project_root is not None:
            lines.append(f"Workspace root: {self.project_root}")
        if browser is not None:
            lines.append(
                f"Default browser: {browser.name} ({browser.engine}, {browser.source}) -> "
                f"{browser.executable}"
            )
        else:
            lines.append("Default browser: not found")
        return "\n".join(lines)

    def _find_apps_sync(self, query: str) -> str:
        names = (
            [part.strip() for part in query.replace(",", " ").split() if part.strip()]
            if query.strip()
            else list(_DEFAULT_APP_BINARIES)
        )
        default_browser = detect_default_browser(
            preferred=self.sandbox.browser_executable,
            engine_override=self.sandbox.browser_engine,
        )
        installed_map = {}
        for cand_name, _, cand_target in _known_browser_candidates():
            if isinstance(cand_target, Path) and cand_target.is_file():
                installed_map.setdefault(cand_name, str(cand_target))
        rows: list[str] = []
        for name in names[:25]:
            lower = name.lower()
            if lower == "browser":
                path_str = (
                    f"{default_browser.executable} ({default_browser.engine})"
                    if default_browser
                    else "not found"
                )
            else:
                path_str = shutil.which(name) or installed_map.get(lower) or "not found"
            rows.append(f"{name}\t{path_str}")
        return "\n".join(rows)

    async def _list_processes(self, query: str) -> str:
        q = query.strip().lower()
        rows: list[str] = []
        if os.name == "nt":
            res = await run_subprocess(["tasklist", "/FO", "CSV", "/NH"], timeout=5.0)
            if res.timed_out:
                return "Tool error (pc_inspect): Process listing timed out."
            text = res.stdout.decode("utf-8", errors="replace")
            for row in csv.reader(io.StringIO(text)):
                if len(row) < 5:
                    continue
                image_name, pid, mem = row[0], row[1], row[4]
                if q and q not in image_name.lower() and q not in pid:
                    continue
                rows.append(f"{image_name}\tpid={pid}\tmem={mem}")
                if len(rows) >= 40:
                    break
        else:
            res = await run_subprocess(["ps", "-eo", "pid,comm,%mem"], timeout=5.0)
            if res.timed_out:
                return "Tool error (pc_inspect): Process listing timed out."
            for line in res.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
                parts = line.split(None, 2)
                if len(parts) < 3:
                    continue
                pid, comm, mem = parts
                if q and q not in comm.lower() and q not in pid:
                    continue
                rows.append(f"{comm}\tpid={pid}\tmem={mem}%")
                if len(rows) >= 40:
                    break
        return "\n".join(rows) if rows else "(no matching processes)"

    def _list_dir_sync(self, raw_path: str, query: str) -> str:
        target = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(target)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        if not target.is_dir():
            return f"Not a directory: {target}"
        q = query.strip().lower()
        dirs: list[str] = []
        files: list[str] = []
        try:
            items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot list {target}: {exc}"
        for entry in items:
            if _blocked_pc_reason(entry):
                continue
            if q and q not in entry.name.lower():
                continue
            if entry.is_dir():
                dirs.append(f"dir\t{entry.name}/")
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                files.append(f"file\t{entry.name}\t{size}B")
            if len(dirs) + len(files) >= 150:
                break
        combined = dirs + files
        return "\n".join(combined) if combined else "(empty directory)"

    def _read_file_sync(self, raw_path: str, start_line: int, end_line: int) -> str:
        target = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(target)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        if not target.is_file():
            return f"File not found: {target}"
        try:
            with target.open("rb") as fh:
                sample = fh.read(2048)
            if b"\x00" in sample:
                return f"Tool error (pc_inspect): Binary file cannot be displayed as text: {target}"
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot read {target}: {exc}"

        lines = text.splitlines()
        start_idx = max(0, start_line - 1)
        end_idx = min(len(lines), max(start_line, end_line))
        numbered: list[str] = []
        total_bytes = 0
        budget = min(self.sandbox.max_output_bytes, 32_768)
        for i in range(start_idx, end_idx):
            row = f"{i + 1}: {lines[i]}"
            total_bytes += len(row.encode("utf-8")) + 1
            if total_bytes > budget:
                numbered.append("...[truncated]")
                break
            numbered.append(row)
        return "\n".join(numbered) if numbered else "(empty file)"

    def _open_target_sync(self, raw_target: str) -> str:
        parsed = urlparse(raw_target)
        if parsed.scheme in ("http", "https"):
            launch_arg = raw_target
        elif parsed.scheme and len(parsed.scheme) > 1:
            return (
                "Tool error (pc_inspect): Only http/https URLs or local filesystem paths "
                "can be opened."
            )
        else:
            target = _resolve_pc_path(raw_target, default_dir=self.project_root or Path.home())
            reason = _blocked_pc_reason(target)
            if reason:
                return f"Tool error (pc_inspect): Access blocked to {reason}."
            if not target.exists():
                return f"Path not found: {target}"
            launch_arg = str(target)

        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(launch_arg)  # type: ignore[attr-defined]
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen(
                [opener, launch_arg],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        return f"Opened natively on PC: {launch_arg}"

    def _search_files_sync(self, raw_path: str, pattern: str) -> str:
        root = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(root)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        if not root.exists():
            return f"Path not found: {root}"
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return f"Tool error (pc_inspect): Invalid search regex: {exc}"

        skip_dirs = {".git", ".orriven", "node_modules", ".venv", "__pycache__", ".ssh", ".aws"}
        hits: list[str] = []
        scanned = 0
        candidates = [root] if root.is_file() else root.rglob("*")
        for item in candidates:
            if any(part in skip_dirs for part in item.parts):
                continue
            if not item.is_file() or _blocked_pc_reason(item):
                continue
            scanned += 1
            if scanned > 4000:
                break
            try:
                with item.open("rb") as fh:
                    if b"\x00" in fh.read(1024):
                        continue
                text = item.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for idx, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    hits.append(f"{item}:{idx}: {line.strip()[:160]}")
                    if len(hits) >= 60:
                        return "\n".join(hits)
        return "\n".join(hits) if hits else "No matches found."

    def _write_file_sync(self, raw_path: str, content: str) -> str:
        target = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(target)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot write {target}: {exc}"
        return f"Wrote host file {target} ({len(content)} bytes)"

    def _edit_file_sync(self, raw_path: str, target_text: str, replacement: str) -> str:
        file_path = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(file_path)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        if not file_path.is_file():
            return f"File not found: {file_path}"
        if not target_text:
            return "Tool error (pc_inspect): 'target' is required for edit_file."
        try:
            text = file_path.read_text(encoding="utf-8")
            if target_text not in text:
                return f"Target text not found in {file_path}"
            updated = text.replace(target_text, replacement, 1)
            file_path.write_text(updated, encoding="utf-8")
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot edit {file_path}: {exc}"
        return f"Updated host file {file_path}"

    def _create_dir_sync(self, raw_path: str) -> str:
        target = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(target)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot create folder {target}: {exc}"
        return f"Created host folder {target}/"

    def _delete_file_sync(self, raw_path: str) -> str:
        target = _resolve_pc_path(raw_path, default_dir=self.project_root or Path.home())
        reason = _blocked_pc_reason(target)
        if reason:
            return f"Tool error (pc_inspect): Access blocked to {reason}."
        if target.is_dir():
            return f"Tool error (pc_inspect): Refusing to delete directory '{target}'."
        if not target.is_file():
            return f"File not found: {target}"
        try:
            target.unlink()
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot delete {target}: {exc}"
        return f"Deleted host file {target}"

    async def _run_command_host(self, command: str, raw_cwd: str) -> str:
        for pat in BLOCKED_CMD_PATTERNS:
            if re.search(pat, command):
                return f"Tool error (pc_inspect): Blocked unsafe command: {command}"
        cwd = _resolve_pc_path(raw_cwd, default_dir=self.project_root or Path.home())
        if not cwd.is_dir():
            return f"Tool error (pc_inspect): Working directory not found: {cwd}"
        res = await run_subprocess(
            command,
            cwd=cwd,
            env=scrubbed_env(),
            shell=True,
            timeout=self.sandbox.command_timeout_s,
        )
        if res.timed_out:
            return f"Command timed out after {self.sandbox.command_timeout_s}s"
        out = res.stdout.decode("utf-8", errors="replace")
        err = res.stderr.decode("utf-8", errors="replace")
        combined = f"exit={res.returncode}\n{out}\n{err}".strip()
        return combined[: self.sandbox.max_output_bytes]

    async def _kill_process(self, raw_pid: str) -> str:
        try:
            pid = int(raw_pid)
        except ValueError:
            return f"Tool error (pc_inspect): Invalid numeric PID '{raw_pid}'."
        if pid <= 0 or pid == os.getpid():
            return f"Tool error (pc_inspect): Refusing to terminate PID {pid}."
        if os.name == "nt":
            res = await run_subprocess(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=5.0)
            if res.returncode != 0:
                err = (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()
                return f"Tool error (pc_inspect): taskkill failed for {pid}: {err}"
            return f"Terminated process PID {pid}."
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as exc:
            return f"Tool error (pc_inspect): Cannot terminate PID {pid}: {exc}"
        return f"Sent SIGTERM to process PID {pid}."


def _active_chromium_devtools_urls() -> list[str]:
    """Discover localhost CDP URLs written by running Chromium browsers via DevToolsActivePort."""
    candidates: list[Path] = []
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        candidates.extend(
            [
                local / "Google" / "Chrome" / "User Data" / "DevToolsActivePort",
                local / "Microsoft" / "Edge" / "User Data" / "DevToolsActivePort",
                local / "BraveSoftware" / "Brave-Browser" / "User Data" / "DevToolsActivePort",
                local / "Vivaldi" / "User Data" / "DevToolsActivePort",
            ]
        )
    elif sys.platform == "darwin":
        app_sup = Path.home() / "Library" / "Application Support"
        candidates.extend(
            [
                app_sup / "Google" / "Chrome" / "DevToolsActivePort",
                app_sup / "Microsoft Edge" / "DevToolsActivePort",
                app_sup / "BraveSoftware" / "Brave-Browser" / "DevToolsActivePort",
            ]
        )
    else:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        candidates.extend(
            [
                cfg / "google-chrome" / "DevToolsActivePort",
                cfg / "chromium" / "DevToolsActivePort",
                cfg / "microsoft-edge" / "DevToolsActivePort",
                cfg / "BraveSoftware" / "Brave-Browser" / "DevToolsActivePort",
            ]
        )

    urls: list[str] = []
    for port_file in candidates:
        if not port_file.is_file():
            continue
        with contextlib.suppress(OSError):
            first_line = port_file.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            port_str = first_line.strip()
            if port_str.isdigit():
                urls.append(f"http://127.0.0.1:{port_str}")
    return urls


_GLOBAL_LOCKED_HWNDS: set[int] = set()


def _release_all_global_os_locks() -> None:
    """Ensure any Windows browser HWNDs disabled by Orriven are re-enabled at process exit."""
    for hwnd in list(_GLOBAL_LOCKED_HWNDS):
        _win_set_window_enabled(hwnd, True)
        _GLOBAL_LOCKED_HWNDS.discard(hwnd)


atexit.register(_release_all_global_os_locks)


@dataclass
class _TabOwner:
    owner_id: str
    owner_name: str
    note: str = ""
    exclusive: bool = False
    window_id: str = "win_main"


@dataclass
class _BrowserWindowState:
    window_id: str
    title: str = "Orriven Browser Window"
    owned_by_orriven: bool = False
    user_locked: bool = False
    lock_mode: str = "unlocked"
    owner_id: str = ""
    owner_name: str = ""
    note: str = ""
    cdp_window_id: int | None = None
    browser_context_id: str | None = None
    hwnd: int | None = None
    bounds: dict[str, Any] = field(default_factory=dict)
    tab_ids: list[str] = field(default_factory=list)
    active_tab_id: str = ""


class BrowserHub:
    """Shared collaborative PC browser pool supporting Chromium CDP and Mozilla WebDriver BiDi."""

    def __init__(
        self,
        *,
        sandbox: SandboxSettings | None = None,
        blackboard: Blackboard | None = None,
        event_bus: EventBus | None = None,
        task_run_id: str | None = None,
        artifacts_dir: Path | None = None,
    ) -> None:
        self.sandbox = sandbox or SandboxSettings()
        self.blackboard = blackboard
        self.event_bus = event_bus
        self.task_run_id = task_run_id or ""
        self.artifacts_dir = artifacts_dir

        self._engine: BrowserEngine | None = None
        self._browser_name: str = ""
        self._base_url: str | None = None
        self._proc: subprocess.Popen[Any] | None = None
        self._launched_by_us = False
        self._http: httpx.AsyncClient | None = None
        self._init_lock = asyncio.Lock()
        self._tab_locks: dict[str, asyncio.Lock] = {}

        # Chromium CDP pooled per-tab + optional browser-level WebSocket connections
        self._cdp_ws: dict[str, Any] = {}
        self._cdp_urls: dict[str, str] = {}
        self._cdp_ids: dict[str, int] = {}
        self._cdp_domains: dict[str, set[str]] = {}
        self._cdp_browser_ws_url: str | None = None
        self._cdp_browser_ws: Any = None
        self._cdp_browser_id = 0
        self._cdp_browser_lock = asyncio.Lock()

        # Mozilla WebDriver BiDi multiplexed WebSocket session
        self._bidi_ws: Any = None
        self._bidi_send_lock = asyncio.Lock()
        self._bidi_reader_task: asyncio.Task[None] | None = None
        self._bidi_pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._bidi_cmd_id = 0

        self._ownership: dict[str, _TabOwner] = {}
        self._tab_to_window: dict[str, str] = {}
        self._windows: dict[str, _BrowserWindowState] = {}
        self._window_seq = 0
        self._os_locked_hwnds: set[int] = set()
        self._shield_installed_tabs: set[str] = set()
        self._last_tabs: list[dict[str, Any]] = []

    def is_enabled(self) -> bool:
        """Return True when host browser collaboration is permitted by sandbox rules."""
        return self.sandbox.mode != "docker" and self.sandbox.browser_enabled

    def _disabled_reason(self, tool_name: str) -> str | None:
        if not self.is_enabled():
            return (
                f"Tool error ({tool_name}): Host browser access is disabled "
                "(sandbox isolation active)."
            )
        return None

    def _profile_root(self) -> Path:
        return (
            self.sandbox.browser_profile_dir or (Path.home() / ".orriven" / "browser-profiles")
        ).resolve()

    def _state_file(self) -> Path:
        return self._profile_root() / "orriven-browser.json"

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=0.25))
        return self._http

    async def _probe_cdp(self, base_url: str, *, timeout_s: float = 0.2) -> bool:
        try:
            url = f"{base_url.rstrip('/')}/json/version"
            resp = await self._client().get(url, timeout=timeout_s)
            if resp.status_code != 200:
                return False
            with contextlib.suppress(Exception):
                meta = resp.json()
                ws_browser = meta.get("webSocketDebuggerUrl") if isinstance(meta, dict) else None
                if isinstance(ws_browser, str) and ws_browser.startswith(("ws://", "wss://")):
                    self._cdp_browser_ws_url = ws_browser
            return True
        except Exception:
            return False

    async def _connect_bidi(self, ws_url: str, *, open_timeout: float = 0.35) -> None:
        ws = await websockets.connect(ws_url, open_timeout=open_timeout, max_size=8_000_000)
        self._bidi_ws = ws
        self._bidi_pending = {}
        self._bidi_reader_task = asyncio.create_task(self._bidi_reader_loop(ws))
        try:
            await self._bidi_call("session.new", {"capabilities": {"alwaysMatch": {}}}, timeout=4.0)
        except Exception:
            await self._close_bidi()
            raise

    async def _bidi_reader_loop(self, ws: Any) -> None:
        try:
            async for raw in ws:
                msg = json.loads(raw)
                cmd_id = msg.get("id")
                if cmd_id is None:
                    continue
                fut = self._bidi_pending.pop(int(cmd_id), None)
                if fut is None or fut.done():
                    continue
                if msg.get("type") == "error":
                    fut.set_exception(
                        RuntimeError(f"BiDi {msg.get('error')}: {msg.get('message', '')}")
                    )
                else:
                    result = msg.get("result")
                    fut.set_result(result if isinstance(result, dict) else {})
        except Exception as exc:
            for fut in self._bidi_pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError(f"BiDi connection closed: {exc}"))
            self._bidi_pending.clear()
        finally:
            if self._bidi_ws is ws:
                self._bidi_ws = None

    async def _close_bidi(self) -> None:
        task = self._bidi_reader_task
        self._bidi_reader_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        ws = self._bidi_ws
        self._bidi_ws = None
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()
        for fut in self._bidi_pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("BiDi session closed"))
        self._bidi_pending.clear()

    async def _bidi_call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        if self._bidi_ws is None:
            if not self._base_url:
                raise RuntimeError("BiDi connection is not initialized.")
            await self._connect_bidi(self._base_url, open_timeout=3.0)

        ws = self._bidi_ws
        if ws is None:
            raise RuntimeError("BiDi WebSocket unavailable.")
        self._bidi_cmd_id += 1
        cmd_id = self._bidi_cmd_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._bidi_pending[cmd_id] = fut
        payload = json.dumps({"id": cmd_id, "method": method, "params": params or {}})
        try:
            async with self._bidi_send_lock:
                await ws.send(payload)
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._bidi_pending.pop(cmd_id, None)

    async def _try_attach(
        self, url: str, *, expected_engine: Literal["auto", "chromium", "mozilla"]
    ) -> bool:
        clean = url.rstrip("/")
        if clean.startswith(("ws://", "wss://")):
            if expected_engine == "chromium":
                return False
            ws_target = clean if clean.endswith("/session") else f"{clean}/session"
            try:
                await self._connect_bidi(ws_target, open_timeout=0.35)
                self._engine = "mozilla"
                self._base_url = ws_target
                self._browser_name = self._browser_name or "mozilla"
                return True
            except Exception:
                return False

        if expected_engine in ("auto", "chromium") and await self._probe_cdp(clean, timeout_s=0.25):
            self._engine = "chromium"
            self._base_url = clean
            self._browser_name = self._browser_name or "chromium"
            return True

        if expected_engine in ("auto", "mozilla"):
            parsed = urlparse(clean)
            if parsed.hostname and parsed.port:
                ws_target = f"ws://{parsed.hostname}:{parsed.port}/session"
                try:
                    await self._connect_bidi(ws_target, open_timeout=0.3)
                    self._engine = "mozilla"
                    self._base_url = ws_target
                    self._browser_name = self._browser_name or "mozilla"
                    return True
                except Exception:
                    return False
        return False

    async def ensure_connected(self) -> tuple[BrowserEngine, str]:
        """Attach to an active browser remote endpoint or lazily spawn the user's browser."""
        if self._engine is not None and self._base_url is not None:
            return (self._engine, self._base_url)

        async with self._init_lock:
            if self._engine is not None and self._base_url is not None:
                return (self._engine, self._base_url)

            if self.sandbox.browser_remote_url and await self._try_attach(
                self.sandbox.browser_remote_url,
                expected_engine=self.sandbox.browser_engine,
            ):
                self._launched_by_us = False
                return (self._engine, self._base_url)  # type: ignore[return-value]

            install = detect_default_browser(
                preferred=self.sandbox.browser_executable,
                engine_override=self.sandbox.browser_engine,
            )

            state_file = self._state_file()
            if state_file.is_file():
                try:
                    saved = json.loads(state_file.read_text(encoding="utf-8"))
                    saved_url = str(saved.get("url") or "")
                    saved_exe = str(saved.get("executable") or "")
                    same_browser = install is None or saved_exe == str(install.executable)
                    if saved_url and same_browser:
                        self._browser_name = str(saved.get("name") or "")
                        if await self._try_attach(
                            saved_url, expected_engine=self.sandbox.browser_engine
                        ):
                            self._launched_by_us = False
                            return (self._engine, self._base_url)  # type: ignore[return-value]
                except Exception as exc:
                    logger.debug("Saved browser state attach skipped: %s", exc)

            if not self.sandbox.browser_remote_url:
                probe_urls = ["http://127.0.0.1:9222"]
                if self.sandbox.browser_engine in ("auto", "chromium") and (
                    install is None or install.engine == "chromium"
                ):
                    probe_urls.extend(_active_chromium_devtools_urls())
                for cand_url in dict.fromkeys(probe_urls):
                    if await self._try_attach(
                        cand_url, expected_engine=self.sandbox.browser_engine
                    ):
                        self._launched_by_us = False
                        return (self._engine, self._base_url)  # type: ignore[return-value]

            if install is None:
                raise RuntimeError(
                    "No compatible Chromium or Mozilla browser found and no active remote debug "
                    "endpoint responded. Set sandbox.browser_executable or launch your browser "
                    "with --remote-debugging-port=9222."
                )

            profile_root = self._profile_root()
            profile = profile_root / install.name
            profile.mkdir(parents=True, exist_ok=True)
            port = _pick_free_port()

            if install.engine == "chromium":
                args = [
                    str(install.executable),
                    f"--remote-debugging-port={port}",
                    f"--user-data-dir={profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--remote-allow-origins=*",
                ]
                if self.sandbox.browser_headless:
                    args.extend(["--headless=new", "--disable-gpu", "--window-size=1440,900"])
            else:
                args = [
                    str(install.executable),
                    f"--remote-debugging-port={port}",
                    "--profile",
                    str(profile),
                    "--no-remote",
                ]
                if self.sandbox.browser_headless:
                    args.append("--headless")

            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                if not self.sandbox.browser_headless:
                    flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
                kwargs["creationflags"] = flags
            else:
                kwargs["start_new_session"] = True

            proc = await asyncio.to_thread(lambda: subprocess.Popen(args, **kwargs))
            self._proc = proc
            self._launched_by_us = True
            self._browser_name = install.name
            endpoint = (
                f"http://127.0.0.1:{port}"
                if install.engine == "chromium"
                else f"ws://127.0.0.1:{port}/session"
            )

            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                if await self._try_attach(endpoint, expected_engine=install.engine):
                    try:
                        profile_root.mkdir(parents=True, exist_ok=True)
                        state_file.write_text(
                            json.dumps(
                                {
                                    "name": install.name,
                                    "engine": install.engine,
                                    "url": endpoint,
                                    "executable": str(install.executable),
                                    "pid": proc.pid,
                                }
                            ),
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
                    return (install.engine, endpoint)
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.06)

            raise RuntimeError(
                f"Launched {install.name} ({install.engine}) on port {port}, "
                "but remote protocol did not become ready."
            )

    def _next_window_id(self) -> str:
        self._window_seq += 1
        return f"win_{self._window_seq}"

    def _effective_lock_mode(self, override: str | None = None) -> str:
        raw = (override or self.sandbox.browser_lock_mode or "auto").strip().lower()
        if raw in ("off", "unlocked"):
            return "unlocked"
        if raw in ("full", "page", "auto"):
            return raw
        return "auto"

    def _is_tab_locked(self, tab_id: str) -> bool:
        wid = self._tab_to_window.get(tab_id, "")
        win = self._windows.get(wid) if wid else None
        return bool(win and win.user_locked and win.lock_mode != "unlocked")

    def _sync_windows_from_tabs(self, tabs: list[dict[str, Any]]) -> None:
        live_ids = {str(t.get("tab_id", "")) for t in tabs if t.get("tab_id")}
        tab_by_id = {str(t.get("tab_id", "")): t for t in tabs if t.get("tab_id")}
        for win in self._windows.values():
            win.tab_ids = [tid for tid in win.tab_ids if tid in live_ids]
            if win.active_tab_id not in live_ids:
                win.active_tab_id = win.tab_ids[0] if win.tab_ids else ""
            if win.active_tab_id and win.active_tab_id in tab_by_id:
                t_title = str(tab_by_id[win.active_tab_id].get("title") or "").strip()
                if t_title:
                    win.title = t_title[:90]

        for tid in list(self._tab_to_window):
            if tid not in live_ids:
                self._tab_to_window.pop(tid, None)
                self._shield_installed_tabs.discard(tid)

        for tid in live_ids:
            if tid not in self._tab_to_window:
                main_id = "win_main"
                win = self._windows.get(main_id)
                if win is None:
                    owner = self._ownership.get(tid)
                    t_title = str(tab_by_id.get(tid, {}).get("title") or "Primary Browser Window")
                    win = _BrowserWindowState(
                        window_id=main_id,
                        title=t_title[:90],
                        owned_by_orriven=self._launched_by_us,
                        user_locked=bool(
                            self._launched_by_us and self.sandbox.browser_lock_user_input
                        ),
                        lock_mode=(
                            self._effective_lock_mode()
                            if (self._launched_by_us and self.sandbox.browser_lock_user_input)
                            else "unlocked"
                        ),
                        owner_id=owner.owner_id if owner else "",
                        owner_name=owner.owner_name if owner else "",
                        note=owner.note if owner else "",
                        tab_ids=[tid],
                        active_tab_id=tid,
                    )
                    self._windows[main_id] = win
                elif tid not in win.tab_ids:
                    win.tab_ids.append(tid)
                self._tab_to_window[tid] = main_id

        # Drop empty windows (after releasing any OS lock cleanly)
        for wid in [k for k, w in self._windows.items() if not w.tab_ids]:
            dead = self._windows.pop(wid)
            if dead.hwnd and dead.hwnd in self._os_locked_hwnds:
                _win_set_window_enabled(dead.hwnd, True)
                self._os_locked_hwnds.discard(dead.hwnd)
                _GLOBAL_LOCKED_HWNDS.discard(dead.hwnd)

    def _window_dict(
        self, win: _BrowserWindowState, tab_map: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "window_id": win.window_id,
            "title": win.title,
            "browser": self._browser_name or (self._engine or "browser"),
            "engine": self._engine or "unknown",
            "owned_by_orriven": win.owned_by_orriven,
            "user_locked": win.user_locked,
            "lock_mode": win.lock_mode,
            "owner_id": win.owner_id,
            "owner_name": win.owner_name,
            "note": win.note,
            "bounds": dict(win.bounds),
            "tab_ids": list(win.tab_ids),
            "active_tab_id": win.active_tab_id,
            "tabs": [
                {
                    "tab_id": tid,
                    "title": str(tab_map.get(tid, {}).get("title") or ""),
                    "url": str(tab_map.get(tid, {}).get("url") or ""),
                    "owner_name": (
                        self._ownership[tid].owner_name if tid in self._ownership else ""
                    ),
                    "note": self._ownership[tid].note if tid in self._ownership else "",
                }
                for tid in win.tab_ids
            ],
        }

    def snapshot_control_state(self) -> dict[str, Any]:
        """Return live window, tab, and lock state for API & UI workbench controls."""
        tab_map = {str(t.get("tab_id", "")): t for t in self._last_tabs if t.get("tab_id")}
        windows = [self._window_dict(w, tab_map) for w in self._windows.values()]
        tabs_out = []
        for t in self._last_tabs:
            tid = str(t.get("tab_id", ""))
            owner = self._ownership.get(tid)
            wid = self._tab_to_window.get(tid, "")
            win = self._windows.get(wid)
            tabs_out.append(
                {
                    "tab_id": tid,
                    "window_id": wid,
                    "title": str(t.get("title") or "")[:90],
                    "url": str(t.get("url") or "")[:200],
                    "owner_id": owner.owner_id if owner else "",
                    "owner_name": owner.owner_name if owner else "",
                    "note": owner.note if owner else "",
                    "exclusive": owner.exclusive if owner else False,
                    "user_locked": bool(win.user_locked) if win else False,
                }
            )
        return {
            "connected": self._engine is not None,
            "browser": self._browser_name or (self._engine or ""),
            "engine": self._engine or "",
            "launched_by_orriven": self._launched_by_us,
            "windows": windows,
            "tabs": tabs_out,
        }

    def _sync_blackboard(self, tabs: list[dict[str, Any]]) -> None:
        self._sync_windows_from_tabs(tabs)
        if self.blackboard is None:
            return
        tab_map = {str(t.get("tab_id", "")): t for t in tabs if t.get("tab_id")}
        payload = []
        for tab in tabs:
            tid = str(tab.get("tab_id", ""))
            owner = self._ownership.get(tid)
            wid = self._tab_to_window.get(tid, "")
            win = self._windows.get(wid)
            payload.append(
                {
                    "tab_id": tid,
                    "window_id": wid,
                    "browser": self._browser_name or (self._engine or "browser"),
                    "engine": self._engine or "unknown",
                    "title": str(tab.get("title", ""))[:80],
                    "url": str(tab.get("url", ""))[:180],
                    "owner_id": owner.owner_id if owner else "",
                    "owner_name": owner.owner_name if owner else "",
                    "note": owner.note if owner else "",
                    "user_locked": bool(win.user_locked) if win else False,
                }
            )
        self.blackboard.set("browser_tabs", json.dumps(payload, indent=2))
        win_payload = [self._window_dict(w, tab_map) for w in self._windows.values()]
        self.blackboard.set("browser_windows", json.dumps(win_payload, indent=2))

    async def _emit_log(self, agent_id: str, summary: str) -> None:
        if self.event_bus is None or not self.task_run_id:
            return
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=self.task_run_id,
                event_type="log_line",
                source_id=agent_id,
                summary=summary,
            )
        )

    async def _emit_tab_board(self, agent_id: str, agent_name: str, summary: str) -> None:
        if self.event_bus is None or not self.task_run_id:
            return
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=self.task_run_id,
                event_type="blackboard_updated",
                source_id=agent_id,
                summary=summary,
                payload={
                    "key": "browser_tabs",
                    "agent_id": agent_id,
                    "agent_name": agent_name,
                    "windows": [
                        self._window_dict(w, {str(t.get("tab_id", "")): t for t in self._last_tabs})
                        for w in self._windows.values()
                    ],
                },
            )
        )

    def summary(self) -> str:
        """Return a fast non-blocking summary of known shared browser windows and tabs."""
        if not self._last_tabs:
            return ""
        lines: list[str] = []
        if self._windows:
            w_bits = [
                f"{w.window_id}({len(w.tab_ids)} tab(s), "
                f"{'LOCKED' if w.user_locked else 'unlocked'}"
                + (f", owner={w.owner_name}" if w.owner_name else "")
                + ")"
                for w in list(self._windows.values())[:6]
            ]
            lines.append("Windows: " + " | ".join(w_bits))
        for tab in self._last_tabs[:12]:
            tid = str(tab.get("tab_id", ""))
            wid = self._tab_to_window.get(tid, "")
            owner = self._ownership.get(tid)
            owner_txt = (
                f" [owner={owner.owner_name}"
                + (", locked" if self._is_tab_locked(tid) else "")
                + (f": {owner.note}" if owner.note else "")
                + "]"
                if owner
                else ""
            )
            w_prefix = f"[{wid}] " if wid else ""
            lines.append(
                f"- {w_prefix}{tid}: {str(tab.get('title') or '(untitled)')[:50]} | "
                f"{str(tab.get('url') or '')[:90]}{owner_txt}"
            )
        return "\n".join(lines)

    async def _cdp_browser_call(
        self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 6.0
    ) -> dict[str, Any]:
        if not self._cdp_browser_ws_url:
            raise RuntimeError("Browser-level CDP WebSocket URL unavailable.")
        async with self._cdp_browser_lock:
            ws = self._cdp_browser_ws
            if ws is None or getattr(ws, "close_code", None) is not None:
                ws = await websockets.connect(
                    self._cdp_browser_ws_url, open_timeout=3.0, max_size=8_000_000
                )
                self._cdp_browser_ws = ws
            self._cdp_browser_id += 1
            cmd_id = self._cdp_browser_id
            payload = {"id": cmd_id, "method": method, "params": params or {}}
            await ws.send(json.dumps(payload))
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while True:
                rem = deadline - loop.time()
                if rem <= 0:
                    raise TimeoutError(f"CDP browser timeout waiting for {method}")
                raw = await asyncio.wait_for(ws.recv(), timeout=rem)
                msg = json.loads(raw)
                if msg.get("id") == cmd_id:
                    if "error" in msg:
                        err = msg["error"]
                        detail = err.get("message", err) if isinstance(err, dict) else err
                        raise RuntimeError(f"CDP browser {method} failed: {detail}")
                    res = msg.get("result")
                    return res if isinstance(res, dict) else {}

    def _resolve_win_hwnd(self, win: _BrowserWindowState) -> int | None:
        if os.name != "nt" or not win.owned_by_orriven:
            return None
        if win.hwnd:
            return win.hwnd
        pid_hint = self._proc.pid if self._proc is not None else None
        claimed_hwnds = {w.hwnd for w in self._windows.values() if w.hwnd}
        cands = _win_list_browser_windows(win.title, pid_hint=pid_hint)
        if not cands and pid_hint:
            cands = _win_list_browser_windows("", pid_hint=pid_hint)
        for cand in cands:
            h = int(cand["hwnd"])
            if h not in claimed_hwnds and not _win_is_orriven_ui_title(str(cand["title"])):
                win.hwnd = h
                if not win.bounds:
                    win.bounds = {
                        "left": int(cand["left"]),
                        "top": int(cand["top"]),
                        "width": int(cand["width"]),
                        "height": int(cand["height"]),
                        "state": "normal",
                    }
                return h
        return None

    async def _install_shield_on_tab(
        self, tab_id: str, *, locked: bool, owner_name: str, window_id: str
    ) -> None:
        engine, _ = await self.ensure_connected()
        cfg_call = (
            f"{_LOCK_SHIELD_PRELOAD_JS}; "
            "window.__orrivenControlGuard && window.__orrivenControlGuard.configure("
            f"{json.dumps(locked)}, {json.dumps(owner_name or 'Orriven')}, "
            f"{json.dumps(window_id)});"
        )
        if tab_id not in self._shield_installed_tabs:
            self._shield_installed_tabs.add(tab_id)
            if engine == "chromium":
                with contextlib.suppress(Exception):
                    await self._ensure_cdp_domain(tab_id, "Page")
                    await self._cdp_call_unlocked(
                        tab_id,
                        "Page.addScriptToEvaluateOnNewDocument",
                        {"source": _LOCK_SHIELD_PRELOAD_JS},
                        timeout=3.0,
                    )
            else:
                with contextlib.suppress(Exception):
                    await self._bidi_call(
                        "script.addPreloadScript",
                        {"functionDeclaration": f"function() {{ {_LOCK_SHIELD_PRELOAD_JS} }}"},
                        timeout=3.0,
                    )
        with contextlib.suppress(Exception):
            await self._eval_unlocked(tab_id, cfg_call, timeout=2.0)

    async def _apply_window_lock(
        self, win: _BrowserWindowState, *, locked: bool, mode: str | None = None
    ) -> None:
        eff_mode = "unlocked" if not locked else self._effective_lock_mode(mode)
        win.user_locked = eff_mode != "unlocked"
        win.lock_mode = eff_mode

        for tid in list(win.tab_ids):
            owner_name = (
                self._ownership[tid].owner_name
                if tid in self._ownership
                else (win.owner_name or "Orriven")
            )
            await self._install_shield_on_tab(
                tid,
                locked=win.user_locked,
                owner_name=owner_name,
                window_id=win.window_id,
            )

        if win.owned_by_orriven and eff_mode in ("auto", "full"):
            hwnd = self._resolve_win_hwnd(win)
            if hwnd:
                if win.user_locked:
                    if _win_set_window_enabled(hwnd, False):
                        self._os_locked_hwnds.add(hwnd)
                        _GLOBAL_LOCKED_HWNDS.add(hwnd)
                else:
                    _win_set_window_enabled(hwnd, True)
                    self._os_locked_hwnds.discard(hwnd)
                    _GLOBAL_LOCKED_HWNDS.discard(hwnd)
        elif win.hwnd and win.hwnd in self._os_locked_hwnds:
            _win_set_window_enabled(win.hwnd, True)
            self._os_locked_hwnds.discard(win.hwnd)
            _GLOBAL_LOCKED_HWNDS.discard(win.hwnd)

    @contextlib.asynccontextmanager
    async def _agent_input_bypass(self, tab_id: str) -> AsyncIterator[None]:
        is_locked = self._is_tab_locked(tab_id)
        if is_locked:
            with contextlib.suppress(Exception):
                await self._eval_unlocked(
                    tab_id,
                    "window.__orrivenControlGuard && "
                    "window.__orrivenControlGuard.setBypass(true)",
                    timeout=1.5,
                )
        try:
            yield
        finally:
            if is_locked:
                with contextlib.suppress(Exception):
                    await self._eval_unlocked(
                        tab_id,
                        "window.__orrivenControlGuard && "
                        "window.__orrivenControlGuard.setBypass(false)",
                        timeout=1.5,
                    )

    async def _drop_cdp_ws(self, tab_id: str) -> None:
        ws = self._cdp_ws.pop(tab_id, None)
        self._cdp_domains.pop(tab_id, None)
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()

    async def _get_cdp_ws(self, tab_id: str) -> Any:
        ws = self._cdp_ws.get(tab_id)
        if ws is not None and getattr(ws, "close_code", None) is None:
            return ws
        await self._drop_cdp_ws(tab_id)
        ws_url = self._cdp_urls.get(tab_id)
        if not ws_url:
            await self._list_raw_tabs()
            ws_url = self._cdp_urls.get(tab_id)
        if not ws_url:
            raise RuntimeError(f"Tab '{tab_id}' has no CDP WebSocket URL (it may be closed).")
        conn = await websockets.connect(ws_url, open_timeout=4.0, max_size=8_000_000)
        self._cdp_ws[tab_id] = conn
        self._cdp_domains[tab_id] = set()
        return conn

    async def _cdp_call_unlocked(
        self,
        tab_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        for attempt in range(2):
            ws = await self._get_cdp_ws(tab_id)
            cmd_id = self._cdp_ids.get(tab_id, 0) + 1
            self._cdp_ids[tab_id] = cmd_id
            payload = {"id": cmd_id, "method": method, "params": params or {}}
            try:
                await ws.send(json.dumps(payload))
                loop = asyncio.get_running_loop()
                deadline = loop.time() + timeout
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError(f"CDP timeout waiting for {method}")
                    raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    msg = json.loads(raw)
                    if msg.get("id") == cmd_id:
                        if "error" in msg:
                            err = msg["error"]
                            detail = err.get("message", err) if isinstance(err, dict) else err
                            raise RuntimeError(f"CDP {method} failed: {detail}")
                        result = msg.get("result")
                        return result if isinstance(result, dict) else {}
            except Exception as exc:
                await self._drop_cdp_ws(tab_id)
                is_conn_err = isinstance(exc, (OSError, websockets.exceptions.WebSocketException))
                if attempt == 0 and is_conn_err:
                    self._cdp_urls.pop(tab_id, None)
                    continue
                raise
        raise RuntimeError(f"CDP {method} failed after retry")

    async def _ensure_cdp_domain(self, tab_id: str, domain: str) -> None:
        enabled = self._cdp_domains.setdefault(tab_id, set())
        if domain in enabled:
            return
        await self._cdp_call_unlocked(tab_id, f"{domain}.enable", timeout=5.0)
        enabled.add(domain)

    async def _list_raw_tabs(self) -> list[dict[str, Any]]:
        engine, base_url = await self.ensure_connected()
        tabs: list[dict[str, Any]] = []
        if engine == "chromium":
            resp = await self._client().get(f"{base_url}/json/list", timeout=3.0)
            resp.raise_for_status()
            for item in resp.json():
                if item.get("type", "page") != "page" or not item.get("id"):
                    continue
                tid = str(item["id"])
                ws_url = item.get("webSocketDebuggerUrl")
                if ws_url:
                    self._cdp_urls[tid] = str(ws_url)
                tabs.append(
                    {
                        "tab_id": tid,
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("url") or ""),
                    }
                )
        else:
            tree = await self._bidi_call("browsingContext.getTree", {}, timeout=4.0)
            contexts = [c for c in (tree.get("contexts") or []) if c.get("context")]

            async def _describe(ctx: dict[str, Any]) -> dict[str, Any]:
                cid = str(ctx["context"])
                title = str(ctx.get("title") or "")
                if not title and str(ctx.get("url") or "").startswith(("http://", "https://", "file://")):
                    try:
                        val = await self._eval_unlocked(cid, "document.title", timeout=1.0)
                        if isinstance(val, str):
                            title = val
                    except Exception:
                        title = ""
                return {"tab_id": cid, "title": title, "url": str(ctx.get("url") or "")}

            tabs = list(await asyncio.gather(*(_describe(c) for c in contexts)))

        self._last_tabs = tabs
        return tabs

    async def _eval_unlocked(self, tab_id: str, expression: str, *, timeout: float = 8.0) -> Any:
        engine, _ = await self.ensure_connected()
        if engine == "chromium":
            await self._ensure_cdp_domain(tab_id, "Runtime")
            res = await self._cdp_call_unlocked(
                tab_id,
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": True, "awaitPromise": True},
                timeout=timeout,
            )
            exc_details = res.get("exceptionDetails")
            if exc_details:
                desc = (
                    exc_details.get("exception", {}).get("description")
                    or exc_details.get("text")
                )
                raise RuntimeError(f"JS error: {desc}")
            return res.get("result", {}).get("value")

        res = await self._bidi_call(
            "script.evaluate",
            {
                "expression": expression,
                "target": {"context": tab_id},
                "awaitPromise": True,
                "resultOwnership": "none",
            },
            timeout=timeout,
        )
        if res.get("type") == "exception":
            details = res.get("exceptionDetails") or {}
            raise RuntimeError(f"JS error: {details.get('text') or 'exception'}")
        return _from_bidi_value(res.get("result"))

    async def _wait_ready_unlocked(self, tab_id: str, *, max_wait_s: float = 4.0) -> None:
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            try:
                state = await self._eval_unlocked(tab_id, "document.readyState", timeout=1.5)
                if state in ("interactive", "complete"):
                    return
            except Exception as exc:
                logger.debug("Readiness probe deferred: %s", exc)
            await asyncio.sleep(0.06)

    async def _snapshot_unlocked(self, tab_id: str, *, max_chars: int = 3500) -> str:
        snap = await self._eval_unlocked(tab_id, f"{_SNAPSHOT_JS}({int(max_chars)})", timeout=6.0)
        if not isinstance(snap, dict):
            return json.dumps(snap)
        lines = [
            f"Tab: {tab_id} ({self._browser_name or self._engine or 'browser'})",
            f"Title: {snap.get('title', '')}",
            f"URL: {snap.get('url', '')}",
            f"Scroll: {snap.get('scrollY', 0)}px / {snap.get('scrollHeight', 0)}px",
        ]
        refs = snap.get("refs") or []
        if refs:
            lines.append("Interactive elements:")
            lines.extend(str(r) for r in refs)
        text = str(snap.get("text") or "").strip()
        if text:
            lines.append("Visible text:")
            lines.append(text)
        return "\n".join(lines)

    async def _dispatch_mouse_unlocked(
        self,
        tab_id: str,
        x: float,
        y: float,
        *,
        button: Literal["left", "right"] = "left",
        click_count: int = 1,
        move_only: bool = False,
    ) -> None:
        engine, _ = await self.ensure_connected()
        async with self._agent_input_bypass(tab_id):
            if engine == "chromium":
                events: list[tuple[str, str, int]] = [("mouseMoved", "none", 0)]
                if not move_only:
                    for step in range(1, max(1, click_count) + 1):
                        events.append(("mousePressed", button, step))
                        events.append(("mouseReleased", button, step))
                for ev_type, btn, cnt in events:
                    await self._cdp_call_unlocked(
                        tab_id,
                        "Input.dispatchMouseEvent",
                        {
                            "type": ev_type,
                            "x": x,
                            "y": y,
                            "button": btn,
                            "clickCount": cnt,
                        },
                        timeout=3.0,
                    )
                return

            btn_idx = 2 if button == "right" else 0
            actions: list[dict[str, Any]] = [
                {
                    "type": "pointerMove",
                    "x": int(round(x)),
                    "y": int(round(y)),
                    "duration": 0,
                }
            ]
            if not move_only:
                for _ in range(max(1, click_count)):
                    actions.extend(
                        [
                            {"type": "pointerDown", "button": btn_idx},
                            {"type": "pointerUp", "button": btn_idx},
                        ]
                    )
            await self._bidi_call(
                "input.performActions",
                {
                    "context": tab_id,
                    "actions": [
                        {
                            "type": "pointer",
                            "id": "mouse1",
                            "parameters": {"pointerType": "mouse"},
                            "actions": actions,
                        }
                    ],
                },
                timeout=3.0,
            )

    async def _dispatch_click_unlocked(self, tab_id: str, x: float, y: float) -> None:
        await self._dispatch_mouse_unlocked(tab_id, x, y, button="left", click_count=1)

    async def _dispatch_key_unlocked(self, tab_id: str, key_name: str) -> None:
        engine, _ = await self.ensure_connected()
        async with self._agent_input_bypass(tab_id):
            if engine == "chromium":
                text_val, vk = _CDP_KEYS.get(key_name, (key_name if len(key_name) == 1 else "", 0))
                base_params: dict[str, Any] = {
                    "key": key_name,
                    "code": key_name,
                    "windowsVirtualKeyCode": vk,
                    "nativeVirtualKeyCode": vk,
                }
                if text_val:
                    base_params["text"] = text_val
                    base_params["unmodifiedText"] = text_val
                await self._cdp_call_unlocked(
                    tab_id,
                    "Input.dispatchKeyEvent",
                    {"type": "keyDown", **base_params},
                    timeout=3.0,
                )
                await self._cdp_call_unlocked(
                    tab_id, "Input.dispatchKeyEvent", {"type": "keyUp", **base_params}, timeout=3.0
                )
                return

            val = _BIDI_KEYS.get(key_name, key_name[0] if key_name else "\ue007")
            await self._bidi_call(
                "input.performActions",
                {
                    "context": tab_id,
                    "actions": [
                        {
                            "type": "key",
                            "id": "keyboard1",
                            "actions": [
                                {"type": "keyDown", "value": val},
                                {"type": "keyUp", "value": val},
                            ],
                        }
                    ],
                },
                timeout=3.0,
            )

    async def _resolve_tab_id(self, requested_tab_id: str, agent_id: str) -> str:
        tid = requested_tab_id.strip()
        if tid:
            return tid
        tabs = await self._list_raw_tabs()
        owned = [
            t
            for t in tabs
            if (owner := self._ownership.get(str(t["tab_id"]))) and owner.owner_id == agent_id
        ]
        if len(owned) == 1:
            return str(owned[0]["tab_id"])
        if len(tabs) == 1:
            return str(tabs[0]["tab_id"])
        raise RuntimeError(
            "Multiple browser tabs exist and no tab_id was specified; call "
            "browser_tabs(action='list') or pass tab_id."
        )

    def _resolve_window_record(
        self, window_id: str = "", tab_id: str = "", agent_id: str = ""
    ) -> _BrowserWindowState | None:
        wid = window_id.strip()
        if wid and wid in self._windows:
            return self._windows[wid]
        tid = tab_id.strip()
        if tid and tid in self._tab_to_window:
            mapped = self._tab_to_window[tid]
            if mapped in self._windows:
                return self._windows[mapped]
        if agent_id:
            owned = [w for w in self._windows.values() if w.owner_id == agent_id]
            if len(owned) == 1:
                return owned[0]
        if len(self._windows) == 1:
            return next(iter(self._windows.values()))
        return None

    def _check_tab_exclusive_owner(
        self, tab_id: str, *, agent_id: str, mutating: bool
    ) -> str | None:
        if not mutating:
            return None
        owner = self._ownership.get(tab_id)
        if owner and owner.exclusive and owner.owner_id != agent_id:
            return (
                f"Tab {tab_id} is exclusively held by {owner.owner_name}. "
                "Open your own tab/window with browser_tabs(action='open_window') "
                "or browser_tabs(action='claim')."
            )
        return None

    async def _set_window_bounds_unlocked(
        self,
        win: _BrowserWindowState,
        *,
        left: int | None = None,
        top: int | None = None,
        width: int | None = None,
        height: int | None = None,
        window_state: str = "normal",
    ) -> dict[str, Any]:
        bounds_payload: dict[str, Any] = {}
        if left is not None:
            bounds_payload["left"] = int(left)
        if top is not None:
            bounds_payload["top"] = int(top)
        if width is not None:
            bounds_payload["width"] = max(240, int(width))
        if height is not None:
            bounds_payload["height"] = max(200, int(height))
        if window_state in ("normal", "maximized", "minimized"):
            bounds_payload["windowState"] = window_state

        applied = False
        if (
            self._engine == "chromium"
            and win.cdp_window_id is not None
            and self._cdp_browser_ws_url
        ):
            with contextlib.suppress(Exception):
                await self._cdp_browser_call(
                    "Browser.setWindowBounds",
                    {"windowId": win.cdp_window_id, "bounds": bounds_payload},
                    timeout=3.0,
                )
                applied = True
        elif self._engine == "mozilla" and win.active_tab_id and width and height:
            with contextlib.suppress(Exception):
                await self._bidi_call(
                    "browsingContext.setViewport",
                    {
                        "context": win.active_tab_id,
                        "viewport": {
                            "width": max(240, int(width)),
                            "height": max(200, int(height)),
                        },
                    },
                    timeout=3.0,
                )

        if not applied and win.hwnd:
            _win_set_bounds(
                win.hwnd,
                left=left,
                top=top,
                width=width,
                height=height,
                state=window_state,
            )

        if left is not None:
            win.bounds["left"] = int(left)
        if top is not None:
            win.bounds["top"] = int(top)
        if width is not None:
            win.bounds["width"] = max(240, int(width))
        if height is not None:
            win.bounds["height"] = max(200, int(height))
        win.bounds["state"] = window_state
        return dict(win.bounds)

    async def set_window_lock(
        self, window_id: str, *, locked: bool, mode: str | None = None
    ) -> dict[str, Any]:
        """Public async helper to lock or unlock user input on a controlled browser window."""
        win = self._windows.get(window_id)
        if win is None:
            raise KeyError(f"Window not found: {window_id}")
        await self._apply_window_lock(win, locked=locked, mode=mode)
        tabs = await self._list_raw_tabs() if self._engine else list(self._last_tabs)
        self._sync_blackboard(tabs)
        await self._emit_tab_board(
            "orriven",
            "Orriven",
            f"{'Locked' if win.user_locked else 'Unlocked'} user input on window {win.window_id}.",
        )
        tab_map = {str(t.get("tab_id", "")): t for t in tabs if t.get("tab_id")}
        return self._window_dict(win, tab_map)

    async def unlock_all_windows(self) -> int:
        """Immediately unlock all Orriven-controlled browser windows."""
        unlocked = 0
        for win in list(self._windows.values()):
            if win.user_locked:
                await self._apply_window_lock(win, locked=False, mode="unlocked")
                unlocked += 1
        for hwnd in list(self._os_locked_hwnds):
            _win_set_window_enabled(hwnd, True)
            self._os_locked_hwnds.discard(hwnd)
            _GLOBAL_LOCKED_HWNDS.discard(hwnd)
        if self._engine:
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            await self._emit_tab_board(
                "orriven", "Orriven", "Unlocked all Orriven browser windows."
            )
        return unlocked

    async def focus_window(self, window_id: str) -> dict[str, Any]:
        """Bring a tracked browser window and its active tab to foreground."""
        win = self._windows.get(window_id)
        if win is None:
            raise KeyError(f"Window not found: {window_id}")
        tid = win.active_tab_id or (win.tab_ids[0] if win.tab_ids else "")
        if tid and self._engine == "chromium" and self._base_url:
            with contextlib.suppress(Exception):
                await self._client().get(f"{self._base_url}/json/activate/{tid}", timeout=2.0)
                await self._cdp_call_unlocked(tid, "Page.bringToFront", timeout=2.0)
        elif tid and self._engine == "mozilla":
            with contextlib.suppress(Exception):
                await self._bidi_call("browsingContext.activate", {"context": tid}, timeout=3.0)
        tabs = await self._list_raw_tabs() if self._engine else list(self._last_tabs)
        self._sync_blackboard(tabs)
        tab_map = {str(t.get("tab_id", "")): t for t in tabs if t.get("tab_id")}
        return self._window_dict(win, tab_map)

    async def tile_all_windows(self) -> list[dict[str, Any]]:
        """Arrange all tracked Orriven browser windows neatly across the screen work area."""
        targets = [w for w in self._windows.values() if w.owned_by_orriven] or list(
            self._windows.values()
        )
        if not targets:
            return []
        wa_x, wa_y, wa_w, wa_h = _win_desktop_work_area()
        n = len(targets)
        cols = 1 if n == 1 else (2 if n <= 4 else 3)
        rows = (n + cols - 1) // cols
        cell_w = max(320, wa_w // cols)
        cell_h = max(240, wa_h // rows)
        for idx, win in enumerate(targets):
            col = idx % cols
            row = idx // cols
            await self._set_window_bounds_unlocked(
                win,
                left=wa_x + col * cell_w,
                top=wa_y + row * cell_h,
                width=cell_w,
                height=cell_h,
                window_state="normal",
            )
        tabs = await self._list_raw_tabs() if self._engine else list(self._last_tabs)
        self._sync_blackboard(tabs)
        tab_map = {str(t.get("tab_id", "")): t for t in tabs if t.get("tab_id")}
        return [self._window_dict(w, tab_map) for w in self._windows.values()]

    async def close_window_by_id(self, window_id: str) -> bool:
        """Unlock and close every tab belonging to the tracked window."""
        win = self._windows.get(window_id)
        if win is None:
            return False
        await self._apply_window_lock(win, locked=False, mode="unlocked")
        engine, base_url = await self.ensure_connected()
        for tid in list(win.tab_ids):
            self._ownership.pop(tid, None)
            self._tab_to_window.pop(tid, None)
            if engine == "chromium":
                await self._drop_cdp_ws(tid)
                self._cdp_urls.pop(tid, None)
                with contextlib.suppress(Exception):
                    if self._cdp_browser_ws_url:
                        await self._cdp_browser_call("Target.closeTarget", {"targetId": tid})
                    else:
                        await self._client().get(f"{base_url}/json/close/{tid}", timeout=3.0)
            else:
                with contextlib.suppress(Exception):
                    await self._bidi_call("browsingContext.close", {"context": tid}, timeout=4.0)
        self._windows.pop(window_id, None)
        tabs = await self._list_raw_tabs()
        self._sync_blackboard(tabs)
        return True

    async def tabs(
        self,
        action: str,
        *,
        agent_id: str,
        agent_name: str,
        url: str = "",
        tab_id: str = "",
        window_id: str = "",
        note: str = "",
        background: bool = False,
        new_window: bool = False,
        isolated: bool = False,
        lock_user: bool | None = None,
        lock_mode: str | None = None,
        exclusive: bool = False,
        left: int | None = None,
        top: int | None = None,
        width: int | None = None,
        height: int | None = None,
        window_state: str = "normal",
    ) -> str:
        """Manage multi-window & multi-tab collaboration and user-input locks."""
        blocked = self._disabled_reason("browser_tabs")
        if blocked:
            return blocked

        act = action.strip().lower()
        engine, base_url = await self.ensure_connected()

        if act == "list":
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            if not tabs:
                return f"No {self._browser_name or engine} tabs open."
            lines = []
            for tab in tabs:
                tid = str(tab["tab_id"])
                wid = self._tab_to_window.get(tid, "win_main")
                owner = self._ownership.get(tid)
                owner_info = (
                    f"owner={owner.owner_name}"
                    + (", locked" if self._is_tab_locked(tid) else "")
                    + (f" ({owner.note})" if owner.note else "")
                    if owner
                    else ("locked" if self._is_tab_locked(tid) else "unclaimed")
                )
                title_val = tab.get("title") or "(untitled)"
                url_val = tab.get("url") or ""
                lines.append(f"[{wid}] {tid}\t{title_val}\t{url_val}\t[{owner_info}]")
            return "\n".join(lines)

        if act == "windows":
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            if not self._windows:
                return f"No {self._browser_name or engine} windows tracked."
            lines = []
            for w in self._windows.values():
                lock_txt = f"LOCKED({w.lock_mode})" if w.user_locked else "unlocked"
                own_txt = "orriven-window" if w.owned_by_orriven else "shared-window"
                lines.append(
                    f"{w.window_id}\t{own_txt}\t{lock_txt}\ttabs={len(w.tab_ids)}\t"
                    f"owner={w.owner_name or 'shared'}\t{w.title[:60]}"
                )
            return "\n".join(lines)

        if act in ("open", "open_window"):
            target_url = _normalize_url(url)
            wants_new_win = (act == "open_window") or bool(new_window)
            should_lock = (
                bool(lock_user)
                if lock_user is not None
                else (
                    bool(self.sandbox.browser_lock_user_input)
                    and (wants_new_win or self._launched_by_us)
                )
            )
            eff_mode = self._effective_lock_mode(lock_mode) if should_lock else "unlocked"

            target_wid = window_id.strip()
            ref_win = self._windows.get(target_wid) if target_wid else None
            new_id = ""
            cdp_wid: int | None = None
            ctx_id: str | None = ref_win.browser_context_id if ref_win else None

            if engine == "chromium":
                if (wants_new_win or isolated or ctx_id) and self._cdp_browser_ws_url:
                    with contextlib.suppress(Exception):
                        if isolated and not ctx_id:
                            ctx_res = await self._cdp_browser_call(
                                "Target.createBrowserContext", {}, timeout=4.0
                            )
                            ctx_id = str(ctx_res.get("browserContextId") or "") or None
                        create_params: dict[str, Any] = {
                            "url": target_url,
                            "newWindow": bool(wants_new_win),
                            "background": bool(background),
                        }
                        if width:
                            create_params["width"] = max(240, int(width))
                        if height:
                            create_params["height"] = max(200, int(height))
                        if ctx_id:
                            create_params["browserContextId"] = ctx_id
                        t_res = await self._cdp_browser_call(
                            "Target.createTarget", create_params, timeout=6.0
                        )
                        new_id = str(t_res.get("targetId") or "")
                        if new_id:
                            win_info = await self._cdp_browser_call(
                                "Browser.getWindowForTarget", {"targetId": new_id}, timeout=3.0
                            )
                            raw_cw = win_info.get("windowId")
                            cdp_wid = int(raw_cw) if raw_cw is not None else None

                if not new_id:
                    encoded = quote(target_url, safe=":/?&=#+%")
                    resp = await self._client().put(f"{base_url}/json/new?{encoded}", timeout=5.0)
                    if resp.status_code == 405:
                        resp = await self._client().get(
                            f"{base_url}/json/new?{encoded}", timeout=5.0
                        )
                    resp.raise_for_status()
                    created = resp.json()
                    new_id = str(created.get("id", ""))
                    ws_url = str(created.get("webSocketDebuggerUrl") or "")
                    if ws_url:
                        self._cdp_urls[new_id] = ws_url
            else:
                if isolated and not ctx_id:
                    with contextlib.suppress(Exception):
                        uc = await self._bidi_call("browser.createUserContext", {}, timeout=4.0)
                        ctx_id = str(uc.get("userContext") or "") or None
                bidi_params: dict[str, Any] = {
                    "type": "window" if wants_new_win else "tab",
                    "background": background,
                }
                if ctx_id:
                    bidi_params["userContext"] = ctx_id
                if not wants_new_win and ref_win and ref_win.active_tab_id:
                    bidi_params["referenceContext"] = ref_win.active_tab_id
                created = await self._bidi_call("browsingContext.create", bidi_params, timeout=5.0)
                new_id = str(created.get("context", ""))
                if target_url != "about:blank":
                    await self._bidi_call(
                        "browsingContext.navigate",
                        {"context": new_id, "url": target_url, "wait": "interactive"},
                        timeout=10.0,
                    )

            # Resolve or allocate window tracking state
            assigned_wid = ""
            if not wants_new_win and target_wid and target_wid in self._windows:
                assigned_wid = target_wid
                win_obj = self._windows[assigned_wid]
                if new_id and new_id not in win_obj.tab_ids:
                    win_obj.tab_ids.append(new_id)
                win_obj.active_tab_id = new_id
            elif not wants_new_win and cdp_wid is not None:
                existing_win = next(
                    (w for w in self._windows.values() if w.cdp_window_id == cdp_wid), None
                )
                if existing_win is not None:
                    assigned_wid = existing_win.window_id
                    if new_id and new_id not in existing_win.tab_ids:
                        existing_win.tab_ids.append(new_id)
                    existing_win.active_tab_id = new_id

            if not assigned_wid:
                if target_wid and target_wid not in self._windows:
                    assigned_wid = target_wid
                elif not wants_new_win and not self._windows:
                    assigned_wid = "win_main"
                else:
                    assigned_wid = self._next_window_id()
                owned_flag = wants_new_win or self._launched_by_us or bool(lock_user)
                self._windows[assigned_wid] = _BrowserWindowState(
                    window_id=assigned_wid,
                    title=target_url[:80] or "Orriven Window",
                    owned_by_orriven=owned_flag,
                    user_locked=should_lock and (eff_mode != "unlocked"),
                    lock_mode=eff_mode,
                    owner_id=agent_id,
                    owner_name=agent_name,
                    note=note[:100],
                    cdp_window_id=cdp_wid,
                    browser_context_id=ctx_id,
                    tab_ids=[new_id] if new_id else [],
                    active_tab_id=new_id,
                )

            if new_id:
                self._tab_to_window[new_id] = assigned_wid
                self._ownership[new_id] = _TabOwner(
                    owner_id=agent_id,
                    owner_name=agent_name,
                    note=note[:100],
                    exclusive=exclusive,
                    window_id=assigned_wid,
                )

            win_state = self._windows[assigned_wid]
            if any(v is not None for v in (left, top, width, height)):
                await self._set_window_bounds_unlocked(
                    win_state,
                    left=left,
                    top=top,
                    width=width,
                    height=height,
                    window_state=window_state,
                )

            if not background and target_url != "about:blank":
                lock = self._tab_locks.setdefault(new_id, asyncio.Lock())
                async with lock:
                    await self._wait_ready_unlocked(new_id, max_wait_s=4.0)
                    snap = await self._snapshot_unlocked(new_id, max_chars=2500)
            else:
                snap = (
                    f"Opened tab {new_id} in window {assigned_wid} "
                    f"({self._browser_name or engine}) -> {target_url}"
                )

            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)

            if win_state.user_locked or should_lock:
                await self._apply_window_lock(win_state, locked=True, mode=eff_mode)

            lock_badge = f" [LOCKED:{win_state.lock_mode}]" if win_state.user_locked else ""
            await self._emit_tab_board(
                agent_id,
                agent_name,
                f"{agent_name} opened tab {new_id} in {assigned_wid}"
                f"{lock_badge} ({target_url[:60]}).",
            )
            return f"Window: {assigned_wid}{lock_badge}\n{snap}"

        if act == "activate":
            tid = await self._resolve_tab_id(tab_id, agent_id)
            if engine == "chromium":
                await self._client().get(f"{base_url}/json/activate/{tid}", timeout=2.0)
                with contextlib.suppress(Exception):
                    await self._cdp_call_unlocked(tid, "Page.bringToFront", timeout=2.0)
            else:
                await self._bidi_call("browsingContext.activate", {"context": tid}, timeout=3.0)
            wid = self._tab_to_window.get(tid, "")
            if wid and wid in self._windows:
                self._windows[wid].active_tab_id = tid
            if note:
                existing = self._ownership.get(tid)
                self._ownership[tid] = _TabOwner(
                    owner_id=existing.owner_id if existing else agent_id,
                    owner_name=existing.owner_name if existing else agent_name,
                    note=note[:100],
                    exclusive=existing.exclusive if existing else False,
                    window_id=wid or "win_main",
                )
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            return f"Activated tab {tid}."

        if act == "claim":
            tid = await self._resolve_tab_id(tab_id, agent_id)
            wid = self._tab_to_window.get(tid, "win_main")
            self._ownership[tid] = _TabOwner(
                owner_id=agent_id,
                owner_name=agent_name,
                note=note[:100],
                exclusive=exclusive,
                window_id=wid,
            )
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            await self._emit_tab_board(
                agent_id, agent_name, f"{agent_name} claimed tab {tid}: {note[:60]}"
            )
            return f"Claimed tab {tid} for {agent_name}."

        if act == "release":
            tid = await self._resolve_tab_id(tab_id, agent_id)
            self._ownership.pop(tid, None)
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            return f"Released ownership on tab {tid}."

        if act in ("lock", "unlock"):
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            win = self._resolve_window_record(window_id, tab_id, agent_id)
            if win is None:
                return "Tool error (browser_tabs): Specify window_id or tab_id to lock/unlock."
            if act == "lock" and not win.owned_by_orriven:
                win.owned_by_orriven = True
            await self._apply_window_lock(win, locked=(act == "lock"), mode=lock_mode)
            self._sync_blackboard(tabs)
            lock_verb = "locked" if act == "lock" else "unlocked"
            await self._emit_tab_board(
                agent_id,
                agent_name,
                f"{agent_name} {lock_verb} user input on {win.window_id}.",
            )
            return (
                f"{'Locked' if win.user_locked else 'Unlocked'} user control on window "
                f"{win.window_id} (mode={win.lock_mode})."
            )

        if act == "move_window":
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            win = self._resolve_window_record(window_id, tab_id, agent_id)
            if win is None:
                return "Tool error (browser_tabs): No matching tracked window to move."
            new_b = await self._set_window_bounds_unlocked(
                win, left=left, top=top, width=width, height=height, window_state=window_state
            )
            self._sync_blackboard(tabs)
            return f"Updated bounds for window {win.window_id}: {json.dumps(new_b)}"

        if act == "tile_windows":
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            arranged = await self.tile_all_windows()
            return f"Tiled {len(arranged)} browser window(s) side-by-side."

        if act == "close_window":
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            win = self._resolve_window_record(window_id, tab_id, agent_id)
            if win is None:
                return "Tool error (browser_tabs): No matching window found to close."
            wid = win.window_id
            await self.close_window_by_id(wid)
            await self._emit_tab_board(agent_id, agent_name, f"{agent_name} closed window {wid}.")
            return f"Closed window {wid}."

        if act == "close":
            tid = await self._resolve_tab_id(tab_id, agent_id)
            lock = self._tab_locks.setdefault(tid, asyncio.Lock())
            async with lock:
                self._ownership.pop(tid, None)
                self._tab_to_window.pop(tid, None)
                if engine == "chromium":
                    await self._drop_cdp_ws(tid)
                    self._cdp_urls.pop(tid, None)
                    resp = await self._client().get(f"{base_url}/json/close/{tid}", timeout=3.0)
                    if resp.status_code not in (200, 204):
                        resp.raise_for_status()
                else:
                    await self._bidi_call("browsingContext.close", {"context": tid}, timeout=4.0)
            tabs = await self._list_raw_tabs()
            self._sync_blackboard(tabs)
            await self._emit_tab_board(agent_id, agent_name, f"{agent_name} closed tab {tid}.")
            return f"Closed tab {tid}."

        return (
            f"Tool error (browser_tabs): Unknown action '{action}'. "
            "Expected list, windows, open, open_window, activate, claim, release, lock, "
            "unlock, tile_windows, move_window, close, or close_window."
        )

    async def interact(
        self,
        action: str,
        *,
        agent_id: str,
        agent_name: str,
        tab_id: str = "",
        url: str = "",
        selector: str = "",
        ref: str = "",
        text: str = "",
        value: str = "",
        file_paths: list[str] | None = None,
        extract_mode: str = "markdown",
        js: str = "",
        key: str = "",
        wait_ms: int = 150,
        submit: bool = False,
        delta_y: int = 600,
        width: int = 1280,
        height: int = 800,
        full_page: bool = False,
        max_chars: int = 3500,
    ) -> str:
        """Full interactive browser control across CDP and WebDriver BiDi."""
        blocked = self._disabled_reason("browser_interact")
        if blocked:
            return blocked

        engine, _ = await self.ensure_connected()
        tid = await self._resolve_tab_id(tab_id, agent_id)
        act = action.strip().lower()
        mutating = act not in ("snapshot", "extract", "wait", "screenshot")
        conflict = self._check_tab_exclusive_owner(tid, agent_id=agent_id, mutating=mutating)
        if conflict:
            return f"Tool error (browser_interact): {conflict}"

        target_sel = f'[data-orriven-ref="{ref.strip()}"]' if ref.strip() else selector.strip()
        lock = self._tab_locks.setdefault(tid, asyncio.Lock())
        async with lock:
            if act == "navigate":
                if not url.strip():
                    return "Tool error (browser_interact): 'url' is required for navigate."
                norm_url = _normalize_url(url)
                if engine == "chromium":
                    await self._ensure_cdp_domain(tid, "Page")
                    await self._cdp_call_unlocked(
                        tid, "Page.navigate", {"url": norm_url}, timeout=10.0
                    )
                    await self._wait_ready_unlocked(tid, max_wait_s=4.5)
                else:
                    await self._bidi_call(
                        "browsingContext.navigate",
                        {"context": tid, "url": norm_url, "wait": "interactive"},
                        timeout=10.0,
                    )
                if self._is_tab_locked(tid):
                    wid = self._tab_to_window.get(tid, "win_main")
                    await self._install_shield_on_tab(
                        tid, locked=True, owner_name=agent_name, window_id=wid
                    )
                snap = await self._snapshot_unlocked(tid, max_chars=max_chars)
                tabs = await self._list_raw_tabs()
                self._sync_blackboard(tabs)
                await self._emit_log(
                    agent_id, f"{agent_name} navigated tab {tid} -> {norm_url[:70]}"
                )
                return snap

            if act == "snapshot":
                return await self._snapshot_unlocked(tid, max_chars=max_chars)

            if act == "extract":
                lim = max(1000, min(max_chars if max_chars != 3500 else 12000, 32000))
                clean_ext_mode = extract_mode.strip().lower() or "markdown"
                ext = await self._eval_unlocked(
                    tid,
                    f"{_EXTRACT_JS}({json.dumps(clean_ext_mode)}, {lim})",
                    timeout=8.0,
                )
                if not isinstance(ext, dict):
                    return json.dumps(ext)
                header = f"Tab: {tid} | Title: {ext.get('title', '')} | URL: {ext.get('url', '')}"
                links = ext.get("links") or []
                links_txt = ""
                if links and extract_mode.strip().lower() not in ("links", "html"):
                    links_txt = "\nKey links:\n" + "\n".join(
                        f"- {item.get('label', '')}: {item.get('href', '')}" for item in links[:12]
                    )
                return f"{header}\n\n{ext.get('content', '')}{links_txt}".strip()

            if act in ("click", "double_click", "right_click", "hover"):
                if not target_sel:
                    return (
                        f"Tool error (browser_interact): 'ref' or 'selector' is required for {act}."
                    )
                prep_js = f"""(() => {{
                  const el = document.querySelector({json.dumps(target_sel)});
                  if (!el) return {{found: false}};
                  el.scrollIntoView({{block: "center", inline: "center"}});
                  const r = el.getBoundingClientRect();
                  const x = r.left + r.width / 2;
                  const y = r.top + r.height / 2;
                  const topEl = document.elementFromPoint(x, y);
                  const occluded = topEl && !el.contains(topEl) && !topEl.contains(el);
                  const allowDom = {json.dumps(act == 'click')};
                  if (allowDom && (r.width <= 0 || r.height <= 0 || occluded)) {{
                    el.click();
                    return {{found: true, domClick: true}};
                  }}
                  return {{found: true, domClick: false, x, y}};
                }})()"""
                prep = await self._eval_unlocked(tid, prep_js, timeout=4.0)
                if not isinstance(prep, dict) or not prep.get("found"):
                    return f"Tool error (browser_interact): Element not found for '{target_sel}'."
                if not prep.get("domClick"):
                    await self._dispatch_mouse_unlocked(
                        tid,
                        float(prep["x"]),
                        float(prep["y"]),
                        button="right" if act == "right_click" else "left",
                        click_count=2 if act == "double_click" else 1,
                        move_only=(act == "hover"),
                    )
                if wait_ms > 0:
                    await asyncio.sleep(min(wait_ms, 5000) / 1000.0)
                await self._wait_ready_unlocked(tid, max_wait_s=1.5)
                return await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2200))

            if act == "select_option":
                if not target_sel:
                    return (
                        "Tool error (browser_interact): 'ref' or 'selector' is required "
                        "for select_option."
                    )
                pick_val = value if value != "" else text
                sel_js = f"""(() => {{
                  const el = document.querySelector({json.dumps(target_sel)});
                  if (!el || el.tagName !== "SELECT") return {{found: false}};
                  const want = {json.dumps(pick_val)};
                  const opt = Array.from(el.options).find(
                    o => o.value === want || (o.textContent || "").trim() === want
                  );
                  if (!opt) return {{found: true, matched: false}};
                  el.value = opt.value;
                  el.dispatchEvent(new Event("input", {{bubbles: true}}));
                  el.dispatchEvent(new Event("change", {{bubbles: true}}));
                  const lbl = (opt.textContent || "").trim();
                  return {{found: true, matched: true, value: opt.value, label: lbl}};
                }})()"""
                res = await self._eval_unlocked(tid, sel_js, timeout=4.0)
                if not isinstance(res, dict) or not res.get("found"):
                    return (
                        "Tool error (browser_interact): Select element not found "
                        f"for '{target_sel}'."
                    )
                if not res.get("matched"):
                    return (
                        "Tool error (browser_interact): "
                        f"Option '{pick_val}' not found in '{target_sel}'."
                    )
                return f"Selected option '{res.get('value')}' ({res.get('label')}) in {target_sel}."

            if act == "upload_file":
                if not target_sel:
                    return (
                        "Tool error (browser_interact): 'ref' or 'selector' is required "
                        "for upload_file."
                    )
                raw_paths = [str(p).strip() for p in (file_paths or []) if str(p).strip()]
                if not raw_paths:
                    return (
                        "Tool error (browser_interact): 'file_paths' is required for upload_file."
                    )
                resolved_files: list[str] = []
                for rp in raw_paths:
                    p_obj = Path(rp).expanduser().resolve()
                    blocked_reason = _blocked_pc_reason(p_obj)
                    if blocked_reason:
                        return (
                            "Tool error (browser_interact): "
                            f"Blocked sensitive file ({blocked_reason})."
                        )
                    if not p_obj.is_file():
                        return f"Tool error (browser_interact): File not found: {p_obj}"
                    resolved_files.append(str(p_obj))
                if engine == "chromium":
                    await self._ensure_cdp_domain(tid, "DOM")
                    doc = await self._cdp_call_unlocked(
                        tid, "DOM.getDocument", {"depth": 1}, timeout=4.0
                    )
                    root_id = int((doc.get("root") or {}).get("nodeId") or 0)
                    q = await self._cdp_call_unlocked(
                        tid,
                        "DOM.querySelector",
                        {"nodeId": root_id, "selector": target_sel},
                        timeout=4.0,
                    )
                    node_id = int(q.get("nodeId") or 0)
                    if not node_id:
                        return (
                            "Tool error (browser_interact): "
                            f"File input not found for '{target_sel}'."
                        )
                    await self._cdp_call_unlocked(
                        tid,
                        "DOM.setFileInputFiles",
                        {"nodeId": node_id, "files": resolved_files},
                        timeout=4.0,
                    )
                else:
                    loc = await self._bidi_call(
                        "browsingContext.locateNodes",
                        {
                            "context": tid,
                            "locator": {"type": "css", "value": target_sel},
                            "maxNodeCount": 1,
                        },
                        timeout=4.0,
                    )
                    nodes = loc.get("nodes") or []
                    if not nodes:
                        return (
                            "Tool error (browser_interact): "
                            f"File input not found for '{target_sel}'."
                        )
                    await self._bidi_call(
                        "input.setFiles",
                        {"context": tid, "element": nodes[0], "files": resolved_files},
                        timeout=4.0,
                    )
                return f"Attached {len(resolved_files)} file(s) to {target_sel}."

            if act == "type":
                if not target_sel:
                    return (
                        "Tool error (browser_interact): 'ref' or 'selector' is required for type."
                    )
                type_js = f"""(() => {{
                  const el = document.querySelector({json.dumps(target_sel)});
                  if (!el) return {{found: false}};
                  el.scrollIntoView({{block: "center", inline: "center"}});
                  el.focus();
                  if (el.isContentEditable) {{
                    el.innerText = {json.dumps(text)};
                  }} else {{
                    const proto = el.tagName === "TEXTAREA"
                      ? HTMLTextAreaElement.prototype
                      : (
                        el.tagName === "SELECT"
                          ? HTMLSelectElement.prototype
                          : HTMLInputElement.prototype
                      );
                    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                    if (setter) setter.call(el, {json.dumps(text)});
                    else el.value = {json.dumps(text)};
                  }}
                  el.dispatchEvent(new Event("input", {{bubbles: true}}));
                  el.dispatchEvent(new Event("change", {{bubbles: true}}));
                  return {{found: true, tag: el.tagName.toLowerCase()}};
                }})()"""
                res = await self._eval_unlocked(tid, type_js, timeout=4.0)
                if not isinstance(res, dict) or not res.get("found"):
                    return f"Tool error (browser_interact): Element not found for '{target_sel}'."
                if submit:
                    await self._dispatch_key_unlocked(tid, "Enter")
                    if wait_ms > 0:
                        await asyncio.sleep(min(wait_ms, 5000) / 1000.0)
                    await self._wait_ready_unlocked(tid, max_wait_s=2.0)
                return f"Typed into {target_sel}" + (" and pressed Enter" if submit else "") + "."

            if act == "press_key":
                key_name = key.strip() or "Enter"
                await self._dispatch_key_unlocked(tid, key_name)
                if wait_ms > 0:
                    await asyncio.sleep(min(wait_ms, 5000) / 1000.0)
                return f"Pressed key '{key_name}' in tab {tid}."

            if act == "scroll":
                scroll_js = (
                    f"(() => {{ window.scrollBy(0, {int(delta_y)}); "
                    "return Math.round(window.scrollY || 0); }})()"
                )
                pos = await self._eval_unlocked(tid, scroll_js, timeout=3.0)
                snap = await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2000))
                return f"Scrolled to y={pos}px.\n{snap}"

            if act == "wait":
                budget = min(max(wait_ms, 50), 10_000) / 1000.0
                if not target_sel and not text.strip():
                    await asyncio.sleep(budget)
                    return await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2000))
                has_sel = json.dumps(bool(target_sel))
                sel_json = json.dumps(target_sel)
                has_txt = json.dumps(bool(text.strip()))
                txt_json = json.dumps(text)
                wait_js = f"""(() => {{
                  const selOk = {has_sel} ? Boolean(document.querySelector({sel_json})) : true;
                  const txt = document.body?.innerText || "";
                  const txtOk = {has_txt} ? txt.includes({txt_json}) : true;
                  return selOk && txtOk;
                }})()"""
                deadline = time.monotonic() + budget
                while time.monotonic() < deadline:
                    found = await self._eval_unlocked(tid, wait_js, timeout=2.0)
                    if found:
                        return await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2200))
                    await asyncio.sleep(0.08)
                return f"Tool error (browser_interact): Timed out waiting after {wait_ms}ms."

            if act == "eval_js":
                if not js.strip():
                    return "Tool error (browser_interact): 'js' is required for eval_js."
                val = await self._eval_unlocked(tid, js, timeout=10.0)
                return val if isinstance(val, str) else json.dumps(val, indent=2)

            if act == "set_viewport":
                w_px = max(240, min(int(width or 1280), 3840))
                h_px = max(240, min(int(height or 800), 2160))
                if engine == "chromium":
                    await self._cdp_call_unlocked(
                        tid,
                        "Emulation.setDeviceMetricsOverride",
                        {"width": w_px, "height": h_px, "deviceScaleFactor": 1, "mobile": False},
                        timeout=4.0,
                    )
                else:
                    await self._bidi_call(
                        "browsingContext.setViewport",
                        {"context": tid, "viewport": {"width": w_px, "height": h_px}},
                        timeout=4.0,
                    )
                return f"Viewport for tab {tid} set to {w_px}x{h_px}."

            if act == "cookies":
                cookie_act = value.strip().lower() or "get"
                if cookie_act == "clear":
                    if engine == "chromium":
                        await self._ensure_cdp_domain(tid, "Network")
                        await self._cdp_call_unlocked(
                            tid, "Network.clearBrowserCookies", timeout=4.0
                        )
                    else:
                        await self._bidi_call("storage.deleteCookies", {}, timeout=4.0)
                    return "Cleared browser cookies for context."
                if engine == "chromium":
                    await self._ensure_cdp_domain(tid, "Network")
                    res = await self._cdp_call_unlocked(tid, "Network.getCookies", timeout=4.0)
                    raw_cookies = res.get("cookies") or []
                else:
                    res = await self._bidi_call("storage.getCookies", {}, timeout=4.0)
                    raw_cookies = res.get("cookies") or []
                rows = [
                    f"- {c.get('name')} (domain={c.get('domain', '')}, path={c.get('path', '/')}, "
                    f"httpOnly={bool(c.get('httpOnly'))}, secure={bool(c.get('secure'))})"
                    for c in raw_cookies[:30]
                ]
                return "\n".join(rows) if rows else "(no cookies for current context)"

            if act in ("back", "forward"):
                delta = -1 if act == "back" else 1
                if engine == "chromium":
                    fn_js = (
                        "window.history.back(); true;"
                        if delta < 0
                        else "window.history.forward(); true;"
                    )
                    await self._eval_unlocked(tid, fn_js, timeout=3.0)
                    await self._wait_ready_unlocked(tid, max_wait_s=2.0)
                else:
                    await self._bidi_call(
                        "browsingContext.traverseHistory",
                        {"context": tid, "delta": delta},
                        timeout=6.0,
                    )
                return await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2200))

            if act == "reload":
                if engine == "chromium":
                    await self._ensure_cdp_domain(tid, "Page")
                    await self._cdp_call_unlocked(tid, "Page.reload", timeout=10.0)
                    await self._wait_ready_unlocked(tid, max_wait_s=3.0)
                else:
                    await self._bidi_call(
                        "browsingContext.reload",
                        {"context": tid, "wait": "interactive"},
                        timeout=10.0,
                    )
                return await self._snapshot_unlocked(tid, max_chars=min(max_chars, 2200))

            if act == "screenshot":
                if engine == "chromium":
                    await self._ensure_cdp_domain(tid, "Page")
                    shot_params: dict[str, Any] = {"format": "png"}
                    if full_page:
                        shot_params["captureBeyondViewport"] = True
                    res = await self._cdp_call_unlocked(
                        tid, "Page.captureScreenshot", shot_params, timeout=8.0
                    )
                else:
                    bidi_shot: dict[str, Any] = {"context": tid}
                    if full_page:
                        bidi_shot["origin"] = "document"
                    res = await self._bidi_call(
                        "browsingContext.captureScreenshot", bidi_shot, timeout=8.0
                    )
                data_b64 = str(res.get("data") or "")
                raw_bytes = base64.b64decode(data_b64) if data_b64 else b""
                if self.artifacts_dir is not None and raw_bytes:
                    self.artifacts_dir.mkdir(parents=True, exist_ok=True)
                    out_path = self.artifacts_dir / f"browser_{tid}_{int(time.time() * 1000)}.png"
                    out_path.write_bytes(raw_bytes)
                    return f"Saved screenshot ({len(raw_bytes)} bytes) to {out_path}"
                return f"Captured screenshot ({len(raw_bytes)} bytes) for tab {tid}."

        return (
            f"Tool error (browser_interact): Unknown action '{action}'. "
            "Expected navigate, snapshot, extract, click, double_click, right_click, hover, "
            "select_option, upload_file, type, press_key, scroll, wait, eval_js, "
            "set_viewport, cookies, back, forward, reload, or screenshot."
        )

    async def close(self) -> None:
        """Unlock windows, close pooled sockets, and stop headless browsers if needed."""
        for win in list(self._windows.values()):
            if win.user_locked:
                with contextlib.suppress(Exception):
                    await self._apply_window_lock(win, locked=False, mode="unlocked")
        for hwnd in list(self._os_locked_hwnds):
            _win_set_window_enabled(hwnd, True)
            self._os_locked_hwnds.discard(hwnd)
            _GLOBAL_LOCKED_HWNDS.discard(hwnd)

        if self._cdp_browser_ws is not None:
            with contextlib.suppress(Exception):
                await self._cdp_browser_ws.close()
            self._cdp_browser_ws = None

        for tid in list(self._cdp_ws):
            await self._drop_cdp_ws(tid)
        await self._close_bidi()
        if self._http is not None:
            with contextlib.suppress(Exception):
                await self._http.aclose()
            self._http = None

        should_stop = (
            self.sandbox.browser_close_on_exit
            if self.sandbox.browser_close_on_exit is not None
            else self.sandbox.browser_headless
        )
        proc = self._proc
        if should_stop and self._launched_by_us and proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                await asyncio.to_thread(proc.wait, 3.0)
            except Exception:
                with contextlib.suppress(Exception):
                    proc.kill()
            state_file = self._state_file()
            if state_file.is_file():
                with contextlib.suppress(OSError):
                    state_file.unlink()
