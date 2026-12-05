"""
audiowindow — Display images, play music, show a puzzle timer and HTML pages.

The original AudioWindowCMD functionality, as a feature. Owns its own image
state, its views, and an audio player; knows nothing about combat, the
battlemap, or any other feature.

Threading, which is the thing to preserve when reading this:

  * ``_do_*`` methods run on the EXECUTOR thread. They may touch this feature's
    plain state and send bus messages. They must never touch a widget.
  * ``_on_message`` runs on the MAINLOOP thread. Widget work — showing the
    slot, rendering, fullscreen — happens there.

Audio is the exception: pygame does not involve Tk, so the audio commands
act directly rather than going through the bus. HTML pages open in a browser
from the mainloop, which knows the window's monitor.
"""

from __future__ import annotations

import platform
import time
from dataclasses import replace

from PIL import Image

from ...core.completion import tab_completion
from ...core.feature import FeatureBase, ShellServices
from ...core.paths import PAGES_DIR
from .audio import AudioPlayer, AUDIO_EXTENSIONS
from .page import PAGE_EXTENSIONS, PageWindow, resolve_page
from .timer import Timer, format_time, parse_duration
from .view import ImageView

CURRENT_OS = platform.system()

TIMER_HELP = """\
timer up             count up from 0:00
timer down <time>    count down from 10:00, 1:30:00 (h:mm:ss) or 90 (seconds)
timer pause          stop the clock; it stays on the screen
timer resume         carry on
timer add <time>     more time; -<time> for less (timer add -0:30)
timer hide           take it off the screen; it keeps counting
timer show           put it back on the screen
timer stop           remove the timer
timer                the current time, in the console"""
TIMER_VERBS = ("pause", "resume", "add", "hide", "show", "stop")


class AudiowindowFeature(FeatureBase):
    """Images on a shared window, plus music playback."""

    name = "audiowindow"

    # __init__ must only set attributes: FEATURE below is constructed at
    # import time, before the Tk root exists.
    def __init__(self) -> None:
        super().__init__()
        self.state: dict = {"image": None, "timer": None}
        self.audio = AudioPlayer()
        self.slot = None
        self.page: PageWindow | None = None

    # ── Build ─────────────────────────────────────────────────────────────

    def build(self, services: ShellServices) -> None:
        self.services = services
        self.page = PageWindow(services.config.get("browser"))

        window_name = services.window_name()
        self.slot = services.slot(window_name)
        view = ImageView(self.slot.frame)
        self.views.append(view)

        # Re-letterbox the image when the window is resized or fullscreened.
        services.windows.get_window(window_name).on_geometry_change(view.rescale)

        services.register_command(
            "show", self._do_show, self._complete_show,
            help_text="show <file> — display an image from assets/images.")
        services.register_command(
            "fullscreen", self._do_fullscreen,
            help_text="fullscreen — fill the monitor the window sits on.")
        services.register_command(
            "restore", self._do_restore,
            help_text="restore — default size; also reopens the window if it was closed.")
        services.register_command(
            "minimize", self._do_minimize,
            help_text="minimize — iconify the window.")
        services.register_command(
            "play", self._do_play, self._complete_play,
            help_text="play <file> — play music from assets/audio.")
        services.register_command(
            "volume", self._do_volume,
            help_text="volume | volume <0-100> — get or set playback volume.")
        services.register_command(
            "stop", self._do_stop,
            help_text="stop — stop playback.")
        services.register_command(
            "timer", self._do_timer, self._complete_timer,
            help_text="timer up | down <time> | pause | resume | add <time> | hide | show"
                      " | stop — a timer over the image.")
        services.register_command(
            "html", self._do_html, self._complete_html,
            help_text="html <file> | close — an HTML page from assets/pages,"
                      " fullscreen in a browser on this window's monitor.")

        services.subscribe(self._on_message)

    def snapshot(self) -> dict:
        return dict(self.state)

    def shutdown(self) -> None:
        self.audio.shutdown()
        if self.page is not None:
            self.page.close()

    # ── Commands (executor thread — state and messages only) ──────────────

    def _do_show(self, arg: str) -> None:
        filename = arg.strip()
        if not filename:
            print("Usage: show <file>")
            return
        self.state["image"] = filename
        self.services.send(self.name, "show")

    def _do_fullscreen(self, arg: str) -> None:
        self.services.send(self.name, "fullscreen")

    def _do_restore(self, arg: str) -> None:
        self.services.send(self.name, "restore")

    def _do_minimize(self, arg: str) -> None:
        self.services.send(self.name, "minimize")

    # Audio does not touch Tk, so these act directly.
    def _do_play(self, arg: str) -> None:
        filename = arg.strip()
        if not filename:
            print("Usage: play <file>")
            return
        self.audio.play(filename)

    def _do_volume(self, arg: str) -> None:
        text = arg.strip()
        if not text:
            print(self.audio.report_volume())
            return
        try:
            value = float(text)
        except ValueError:
            print("[!] Volume must be a number between 0 and 100.")
            return
        print(self.audio.set_volume(value))

    def _do_stop(self, arg: str) -> None:
        self.audio.stop()

    def _do_timer(self, arg: str) -> None:
        words = arg.split()
        timer: Timer | None = self.state["timer"]
        now = time.monotonic()
        verb = words[0].lower() if words else ""

        if not words:
            print(self._timer_status(timer, now))
            return
        if verb == "up" and len(words) == 1:
            self._set_timer(Timer.start("up", 0, now), take_screen=True)
            print("[+] Timer counting up from 0:00.")
            return
        if verb == "down" and len(words) == 2:
            try:
                seconds = parse_duration(words[1])
            except ValueError as exc:
                print(f"[!] {exc}")
                return
            if seconds <= 0:
                print("[!] A countdown needs some time: timer down 10:00.")
                return
            self._set_timer(Timer.start("down", seconds, now), take_screen=True)
            print(f"[+] Timer counting down from {format_time(seconds)}.")
            return
        if verb not in TIMER_VERBS or len(words) != (2 if verb == "add" else 1):
            print(TIMER_HELP)
            return
        if timer is None:
            print("[!] There is no timer: start one with 'timer up' or 'timer down <time>'.")
            return
        if verb == "stop":
            self._set_timer(None)
            print("[+] Timer stopped.")
        elif verb == "hide":
            if timer.hidden:
                print("[i] The timer is already hidden.")
            else:
                self._set_timer(replace(timer, hidden=True))
                still = ("has run out" if timer.ran_out(now) else "stays paused" if timer.paused
                         else "keeps counting")
                print(f"[+] Timer hidden at {timer.shown(now)}; it {still}."
                      f" 'timer show' brings it back.")
        elif verb == "show":
            if not timer.hidden:
                print("[i] The timer is on the screen.")
            else:
                self._set_timer(replace(timer, hidden=False), take_screen=True)
                print(f"[+] Timer shown at {timer.shown(now)}.")
        elif verb == "pause":
            if timer.paused:
                print("[i] The timer is already paused.")
            elif timer.ran_out(now):
                print("[i] The timer has run out.")
            else:
                self._set_timer(timer.pause(now))
                print(f"[+] Timer paused at {timer.shown(now)}.")
        elif verb == "resume":
            if not timer.paused:
                print("[i] The timer is running.")
            else:
                self._set_timer(timer.resume(now))
                print(f"[+] Timer running again from {timer.shown(now)}.")
        else:
            try:
                seconds = parse_duration(words[1], allow_negative=True)
            except ValueError as exc:
                print(f"[!] {exc}")
                return
            timer = timer.add(seconds, now)
            self._set_timer(timer)
            print(f"[+] Timer now at {timer.shown(now)}.")

    def _do_html(self, arg: str) -> None:
        text = arg.strip()
        if not text:
            print(f"[i] Page open: {self.page.name}. 'html close' closes it."
                  if self.page.is_open() else
                  "[i] No page open: 'html <file>' opens one from assets/pages.")
        elif text.lower() == "close":
            self.services.send(self.name, "page", None)
        else:
            try:
                url = resolve_page(text, PAGES_DIR)
            except ValueError as exc:
                print(f"[!] {exc}")
                return
            self.services.send(self.name, "page", (url, text))

    def _set_timer(self, timer: Timer | None, take_screen: bool = False) -> None:
        self.state["timer"] = timer          # a frozen record, replaced whole
        self.services.send(self.name, "timer", take_screen)

    @staticmethod
    def _timer_status(timer: Timer | None, now: float) -> str:
        if timer is None:
            return "[i] No timer: start one with 'timer up' or 'timer down <time>'."
        what = "counting up" if timer.mode == "up" else "counting down"
        flags = [flag for flag, on in (("ran out", timer.ran_out(now)),
                                       ("paused", timer.paused and not timer.ran_out(now)),
                                       ("hidden", timer.hidden)) if on]
        state = f" ({', '.join(flags)})" if flags else ""
        return f"[i] Timer {what}: {timer.shown(now)}{state}."

    # ── Bus consumer (mainloop thread — safe to touch widgets) ────────────

    def _on_message(self, message) -> None:
        window = self.services.windows.get_window(self.services.window_name())

        if message.command == "show":
            self.slot.show()      # takes the screen back from any other slot
            self.refresh()
        elif message.command == "timer":
            if message.arg:       # a new or re-shown timer takes the screen, like show
                self.slot.show()
            self.refresh()
        elif message.command == "page":
            if message.arg is None:
                print("[+] Page closed." if self.page.close() else "[i] No page is open.")
            else:
                url, name = message.arg
                print(self.page.open(url, name, window.monitor()))
        elif message.command == "fullscreen":
            monitor = window.fullscreen()
            print(f"[+] Fullscreen on monitor {monitor}")
        elif message.command == "restore":
            reopened = window.restore()
            print("[+] Reopened the window." if reopened else "[+] Restored window.")
        elif message.command == "minimize":
            window.minimize()
            print("[+] Minimized window.")

    # ── Tab completion ────────────────────────────────────────────────────

    @staticmethod
    def _clean(text: str, line: str) -> str:
        """On Linux, readline hands back only the last token; recover the
        full partial path so directory navigation completes correctly."""
        if CURRENT_OS == "Linux" and len(line.split()) > 1:
            return line.split()[1]
        return text

    def _complete_show(self, text, line, begidx, endidx) -> list[str]:
        return tab_completion(self._clean(text, line),
                              list(Image.registered_extensions()),
                              CURRENT_OS, "image")

    def _complete_timer(self, text, line, begidx, endidx) -> list[str]:
        if len(line[:begidx].split()) != 1:
            return []
        return [w for w in ("up", "down", *TIMER_VERBS) if w.startswith(text)]

    def _complete_html(self, text, line, begidx, endidx) -> list[str]:
        closing = ["close"] if "close".startswith(text) else []
        return closing + tab_completion(self._clean(text, line), list(PAGE_EXTENSIONS),
                                        CURRENT_OS, "page")

    def _complete_play(self, text, line, begidx, endidx) -> list[str]:
        return tab_completion(self._clean(text, line),
                              AUDIO_EXTENSIONS, CURRENT_OS, "audio")


FEATURE = AudiowindowFeature()
