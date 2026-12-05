"""
page.py — Interactive HTML pages (puzzles) in a fullscreen browser window.

Tk can't show modern HTML, so the page opens in Edge or Chrome as a
borderless app window, fullscreen on a given monitor. No Tk here: the
feature passes in the monitor, measured on the mainloop.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
import webbrowser
from pathlib import Path

CURRENT_OS = platform.system()
PAGE_EXTENSIONS = (".html", ".htm")

# Its own profile: an Edge that is already open would otherwise take the
# page as a normal tab and ignore the flags.
PROFILE_DIR = Path(tempfile.gettempdir()) / "tablescreen-page"


def resolve_page(text: str, pages_dir: Path) -> str:
    """The URL for `html <text>`: a web address, or a file in assets/pages.

    A folder means its index.html, and the .html may be left off.
    Raises ValueError with a message for the console.
    """
    if text.startswith(("http://", "https://")):
        return text
    path = pages_dir / text
    if path.is_dir():
        path = path / "index.html"
    elif not path.suffix and path.with_suffix(".html").is_file():
        path = path.with_suffix(".html")
    if not path.is_file():
        raise ValueError(f"No page {text} in {pages_dir}.")
    if path.suffix.lower() not in PAGE_EXTENSIONS:
        raise ValueError(f"{path.name} is not an HTML page.")
    return path.resolve().as_uri()


def find_browser(configured: str | None = None) -> str | None:
    """Edge or Chrome (Chromium-based: they have app windows), or None."""
    if configured:
        return configured if Path(configured).is_file() or shutil.which(configured) else None
    if CURRENT_OS == "Windows":
        roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        for root in filter(None, roots):
            for exe in ("Microsoft/Edge/Application/msedge.exe",
                        "Google/Chrome/Application/chrome.exe"):
                if (Path(root) / exe).is_file():
                    return str(Path(root) / exe)
        return None
    if CURRENT_OS == "Darwin":
        for app in ("Microsoft Edge", "Google Chrome"):
            exe = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
            if exe.is_file():
                return str(exe)
        return None
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if found := shutil.which(name):
            return found
    return None


def inside_corner(monitor) -> tuple[int, int]:
    """A point just inside the monitor, at the corner nearest the primary.

    The browser reads it in scaled pixels and screeninfo gives physical ones;
    near the shared edge the two still land on the same monitor.
    """
    x = monitor.x + 100 if monitor.x >= 0 else monitor.x + monitor.width - 100
    y = monitor.y + 100 if monitor.y >= 0 else monitor.y + monitor.height - 100
    return x, y


def browser_command(browser: str, url: str, monitor=None) -> list[str]:
    command = [browser, f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
               "--no-default-browser-check", "--hide-crash-restore-bubble"]
    if monitor is not None:
        x, y = inside_corner(monitor)
        command.append(f"--window-position={x},{y}")
    return command + ["--start-fullscreen", f"--app={url}"]


class PageWindow:
    """The one browser window with a page; a new page replaces it."""

    def __init__(self, configured_browser: str | None = None) -> None:
        self.configured = configured_browser
        self.process: subprocess.Popen | None = None
        self.name: str | None = None        # as typed after `html`

    def is_open(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def open(self, url: str, name: str, monitor=None) -> str:
        """Open the page, closing the previous one; returns a console line."""
        self.close()
        browser = find_browser(self.configured)
        if browser is None:
            if self.configured:
                return f"[!] Browser not found: {self.configured} (features.audiowindow browser)."
            webbrowser.open(url)
            return ("[i] No Edge or Chrome found: opened in the default browser."
                    " Move it to the screen and press F11 for fullscreen.")
        try:
            self.process = subprocess.Popen(
                browser_command(browser, url, monitor),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return f"[!] Could not start {browser}: {exc}"
        self.name = name
        return f"[+] Page open: {name}. 'html close' closes it."

    def close(self) -> bool:
        """Close the window; False if there was none (or it was closed by hand)."""
        process, self.process, self.name = self.process, None, None
        if process is None or process.poll() is not None:
            return False
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
        return True

