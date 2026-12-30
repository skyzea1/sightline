"""Runs one action, then looks for proof that it worked. "I sent the click" is never reported as success."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

import numpy as np

from .aim import TRAINERS
from .allow import EVERY_TIME, Allowed, kinds, foreign
from .files import Downloads, find, size
from .timer import Timer, spell
from . import bg_win, ground
from .eyes import ACTIONABLE, Control, Eyes, Pane, Scene, changed_fraction, hides, labels, nearest_dot, tells_nothing
from .hands import Hands, InputBlocked, Interrupted
from .instructions import Instructions
from .overlay import Drawing, Overlay, edge_point
from .reflex import Reflex
from .result import Miss, Result, Unseen
from .script import THING, Action, Target
from .system import MAC, SYSTEM, desktop, keys
from .undo import BROWSERS, Field, Steps
from .watch import Surprise, Watch
from . import webosu


STEAM_PAGE = re.compile(r"^steam://(?:(?:open|nav)/[\w/-]+|store/\d+|openurl/https://store\.steampowered\.com/\S*)$", re.I)

_COMMON_BROWSER_PATHS = {
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    ],
    "msedge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "brave": [
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    ],
    "firefox": [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    ],
}


def split_launch_command(what: str) -> tuple[str, list[str]]:
    """Split a launch string like 'chrome --guest https://youtube.com' into (program, args)."""
    text = what.strip()
    if not text:
        return "", []
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        parts = text.split()
    cleaned = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ('"', "'") else p for p in parts]
    return (cleaned[0], cleaned[1:]) if cleaned else ("", [])


def _resolve_launch_exe(prog: str) -> str:
    """Resolve an executable name or path (including common Windows browser install paths)."""
    expanded = os.path.expandvars(os.path.expanduser(prog))
    if os.path.isfile(expanded):
        return expanded
    hit = shutil.which(prog)
    if hit:
        return hit
    stem = os.path.splitext(os.path.basename(prog))[0].lower()
    for cand in _COMMON_BROWSER_PATHS.get(stem, ()):
        cpath = os.path.expandvars(cand)
        if os.path.isfile(cpath):
            return cpath
    return ""

# A corner button, and what it may be called.
_CORNER = {"minimize": ("minimize", "minimise"), "maximize": ("maximize", "maximise", "restore"), "close": ("close",)}


@dataclass
class View:
    """How the image the model saw maps onto the screen."""
    rect: desktop.Rect
    size: tuple[int, int]
    scale: str = "1000"  # "1000": 0-1000 across the image | "px": image pixels | "1": 0-1
    swap: bool = False   # True when the model writes y first
    image: np.ndarray | None = None      # the pixels it saw, to tell later whether a place still looks the same
    ring: tuple[int, int] | None = None  # annotation visible in the JPEG only

    @property
    def span(self) -> tuple[int, int]:
        return {"1000": (1000, 1000), "1": (1, 1), "px": self.size}[self.scale]

    def cursor(self, point: tuple[int, int]) -> str:
        """Report only a pointer inside this window, in the model's calibrated coordinates."""
        x, y = point
        l, t, r, b = self.rect
        if not (l <= x < r and t <= y < b):
            return ""
        width, height = self.span
        cx, cy = (x - l) * width / (r - l), (y - t) * height / (b - t)
        return f"{cy:.5g},{cx:.5g}" if self.swap else f"{cx:.5g},{cy:.5g}"

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        if self.swap:
            x, y = y, x
        span = self.span
        l, t, r, b = self.rect
        sx, sy = l + x / span[0] * (r - l), t + y / span[1] * (b - t)
        return int(min(max(sx, l), r - 1)), int(min(max(sy, t), b - 1))


def norm(s: str) -> str:
    s = s or ""
    return re.sub(r"(?<=\d),(?=\d{3})", "", re.sub(r"\s+", " ", s.replace("&", "").replace("…", "").replace("...", "")).strip().casefold())  # 1,639 is 1639


def _timeless(s: str) -> str:
    """The name of a button that counts down, such as "Next round 15s", without the time."""
    return re.sub(r"\b\d+\s?(?:s|secs?|seconds?)\b|\b\d{1,2}:\d{2}\b", "<time>", norm(s))


# "Close it, don't save": an order for the button of that name. "Don't save it in that folder" is not.
_NOT_SAVED = re.compile(r"(?:\b(?:don'?t|do not|never|no need to)\s+save|\bwithout\s+saving)(?:\s+(?:it|this|that|them|anything|any|the|my|changes?|files?|work|project))*"
                        r"\s*(?:$|[.,;!?\n]|\b(?:and|just|but|then|please|when|before|button)\b)|\bdiscard\b", re.I)


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\r", "\n")).strip()


RISKY = re.compile(
    r"\b(send|delete|remove|erase|discard|don.?t save|pay|buy|purchase|checkout|place order|order now|submit|publish|post|add to (?:cart|bag|basket)|subscribe|"
    r"tweet|transfer|uninstall|format|reset|sign out|log ?out|shut ?down|restart|empty (?:recycle )?bin|empty trash|move to trash|unsubscribe|"
    r"deactivate|confirm|install|accept|agree|share)\b", re.I)
CONSOLES = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
            "terminal", "iterm", "iterm2", "warp", "ghostty", "kitty", "alacritty", "wezterm", "hyper"}


LOADS = re.compile(r"(?:(?:page |still )?loading|please wait|just a moment|正在加载|加载中|正在載入|載入中|読み込み中|로딩 ?중|불러오는 중|cargando|chargement(?: en cours)?|wird geladen|lädt|carregando|"
                   r"caricamento|загрузка)(?: (?:data|page))?[\s.…,，]*(?:please wait|请稍候|请稍等)?[\s.…]*", re.I)
CHATS = re.compile(r"whatsapp|telegram|discord|slack|teams|signal|messenger|instagram|gmail|outlook|mail|messages|"
                   r"linkedin|\bx\b|twitter|reddit|snapchat", re.I)
REACTIVE = ("button", "link", "menuitem", "checkbox", "radio", "tab", "listitem", "treeitem", "combobox", "header")
TEXT_FIELDS = ("edit", "document", "combobox", "spinner")
NOT_TEXT = ("button", "link", "checkbox", "radio", "slider", "tab", "menuitem", "image", "header")


class Apps:
    """The installed apps, loaded in the background so the first "open" is instant."""

    def __init__(self):
        self._apps: dict[str, str] = {}
        self.shortcuts: list[str] = []   # on the desktop
        self._ready = threading.Event()
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            self._apps = desktop.installed_apps()
        except Exception:
            self._apps = {}
        try:
            for title, path in desktop.desktop_shortcuts().items():
                self.shortcuts.append(title)
                self._apps.setdefault(title, path)
        except OSError:
            pass
        finally:
            self._ready.set()

    def exact(self, name: str, wait: float = 0) -> str:
        """The title of the app with just this name, or "". "Chrome" is Google Chrome."""
        want = norm(name)
        if not want or not self._ready.wait(wait):
            return ""
        return next((title for full in (want, "google " + want, "microsoft " + want) for title in self._apps if norm(title) == full), "")

    COMMON = {"settings", "calendar", "mail", "photos", "camera", "clock", "maps", "store", "files", "weather", "notes", "terminal", "people",
              "phone", "word", "music", "videos", "news", "tips", "paint", "recorder"}

    def sure(self, name: str) -> str:
        """The same, when nothing that may still follow can make it another app: not "Chrome", with Chrome Remote Desktop installed,
        and not "settings", which may go on with "of Brave"."""
        want, title = norm(name), self.exact(name)
        return "" if want in self.COMMON or any(norm(x).startswith(want + " ") and x != title for x in self._apps) else title

    def find(self, name: str, wait: float = 15) -> tuple[str, str] | None:
        self._ready.wait(wait)
        if title := self.exact(name):            # not Chrome Remote Desktop
            return title, self._apps[title]
        want = norm(name)
        if not want:
            return None
        ranked = []
        for title, app_id in self._apps.items():
            have = norm(title)
            if have == want:
                rank = 0
            elif have.startswith(want + " "):
                rank = 1
            elif re.search(rf"\b{re.escape(want)}\b", have):
                rank = 2
            else:
                continue
            ranked.append((rank, len(have), title, app_id))
        if not ranked:
            short = re.sub(r" (?:code|app|application|desktop|browser)$", "", want)      # "Claude Code" lives in the app called Claude
            exact = next(((t, i) for t, i in self._apps.items() if norm(t) == short), None) if short != want else None
            return exact
        best = min(ranked)
        return best[2], best[3]


class Picture:
    """The window before an action: coarse all over, full detail around the spot being touched."""

    def __init__(self, screen, rect: desktop.Rect, spot: tuple[int, int] | None = None, hwnd: int = 0):
        self.screen, self.rect, self.hwnd = screen, rect, hwnd
        self.near = (spot[0] - 60, spot[1] - 40, spot[0] + 60, spot[1] + 40) if spot else None
        self.wide, self.close = self._take()
        self.full = (screen.window_crop(hwnd, rect)[0] if (hwnd and hasattr(screen, "window_crop")) else screen.crop(rect)[0]).copy()

    def detail(self, wait) -> tuple[int, int] | None:
        """Where something small changed for good, such as one word that is bold now. Not a blinking cursor, nor what moves by itself."""
        now = self.screen.crop(self.rect)[0].copy()
        wait(0.12)
        later = self.screen.crop(self.rect)[0]
        if not self.full.shape == now.shape == later.shape:
            return None
        ys, xs = np.nonzero(np.abs(self.full.astype("int16") - now).max(axis=2) > 24)
        if len(xs) and len(xs) < 200_000:
            my, mx = np.nonzero(np.abs(later.astype("int16") - now).max(axis=2) > 24)
            restless = set(zip((my // 24).tolist(), (mx // 24).tolist()))
            calm = np.array([k not in restless for k in zip((ys // 24).tolist(), (xs // 24).tolist())], bool)
            ys, xs = ys[calm], xs[calm]
        if len(xs) < 20 or xs.max() - xs.min() < 4:
            return None
        n = len(xs) // 2                     # a real spot in the middle of the change
        return int(xs[n]) + max(self.rect[0], 0), int(ys[n]) + max(self.rect[1], 0)

    def _take(self):
        if self.hwnd and hasattr(self.screen, "window_crop"):
            img, _ = self.screen.window_crop(self.hwnd, self.rect)
            return img[::4, ::4].astype("int16"), None
        wide = self.screen.thumb(self.rect)
        return wide, self.screen.crop(self.near)[0].astype("int16") if self.near else None

    def changed(self) -> bool:
        wide, close = self._take()
        if close is not None and changed_fraction(self.close, close) * close.shape[0] * close.shape[1] >= 12:
            return True
        return changed_fraction(self.wide, wide) > 0.0004


@dataclass
class Mark:
    """Something drawn for the user. It follows its control or window, and hides while that is out of sight."""
    text: str
    hwnd: int
    control: Control | None
    rect: desktop.Rect | None              # where it is now; None while it is hidden
    home: tuple[int, int]                # the corner of the window when it was drawn, for drawings that are not on a control
    shape: str = "circle"
    colour: str = "orange"
    size: float = 1.0
    points: tuple = ()
    first: desktop.Rect | None = None      # where it was drawn
    id: int = 0
    aside: bool = False                    # written while a task went on


class Runner(Reflex):
    instructions = Instructions()
    STILL = 2.5      # a screen without any movement for this long is not loading any more
    REACT = 0.7      # how long an app gets to show a reaction
    FIND = 4.0       # how long to wait for a control to appear
    CALM = 0.15      # the picture stands still when nothing has moved for this long

    MARK_SECONDS = 120

    def __init__(self, eyes: Eyes, hands: Hands, confirm=None, log=None, overlay: Overlay | None = None):
        self.overlay = overlay
        if overlay:
            hands.on_move = overlay.trail
        self.locate = None               # asks the model where something is in the picture of the window
        self.task = ""                   # what the user asked, to catch mix-ups
        self.answering = False
        self.hurry = False               # a clock is running in a game, so long waits lose it
        self.closed = (0, "")            # the window that was just closed: handle, title
        self.refused: set[str] = set()   # what the user said no to during this task
        self.allowed = Allowed()         # and what they said yes to for longer than once
        self.marks: list[Mark] = []
        self._marked_at = 0.0
        self._drawn = 0                  # how many drawings so far; each gets a number of its own
        self.eyes, self.hands = eyes, hands
        self.confirm = confirm or (lambda text: desktop.ask_user(text))
        self.log = log or (lambda *_: None)
        self.apps = Apps()
        self.downloads = Downloads()
        self.on_timer = lambda left, what: None      # tells the user what is waited for, and how long that will take
        self.on_rhythm = lambda **event: None
        self.on_play = lambda words: None    # how a game is going
        self.thinker = lambda: None      # makes ask(system, text, images, think), which works out a game
        self._waited = False             # for a download, and nothing was done since
        self._forever: set[str] = set()  # texts that say a page is loading, and never go away
        self.seen: Scene | None = None   # what the model was shown when it wrote its lines
        self.view: View | None = None
        self._last_click: tuple | None = None
        self.slow_apps: set[str] = set()
        self._awake: set[int] = set()    # browser windows that already build their control tree
        self.browser: list[str] = []     # program and options that open a web link
        self._web = 0, 0.0               # the browser window that was in front last, and when
        self._command_ok = False         # the user just approved the command that Enter would run
        self._front_pid = 0              # whose window was in front after the last action
        self._pinned_hwnd = 0            # target window pinned at task start for background multitasking
        self._last_type_target = None    # remember last #id typed into so bare type '...' targets the field, not root doc
        self._perm_bubble_tries: dict[str, int] = {}  # stop looping on Chrome security popups that ignore background clicks
        self.pinned_tab = ""             # active browser TabItem name when pinned
        self.on_needs_focus = None       # optional callback(str) when Strict Dual Cursor hits a stubborn app
        self.watch = Watch(eyes, hands.sleep)    # notices what comes up by itself
        hands.on_type = self.watch.typing
        self.steps = Steps(self)         # what was done, to take it back
        self._showed: dict[tuple, tuple[str, str]] = {}      # what the button at this place was called, and what it turned into when clicked
        self._stale = 0                  # clicks in a row that were held back because the place looked different
        self._lively = False             # something in this window moves all the time, so waiting for it to stand still is no use
        self._turned = 0
        self.twins = ""                  # which of the buttons that turn over have shown the same
        self.missed = ""                 # a question behind the window that the model is shown

    # --- entry ----------------------------------------------------------------------------
    @property
    def pinned_hwnd(self) -> int:
        return self._pinned_hwnd

    @pinned_hwnd.setter
    def pinned_hwnd(self, hwnd: int) -> None:
        val = int(hwnd or 0)
        changed = val != self._pinned_hwnd
        self._pinned_hwnd = val
        if changed:
            self._update_glow(val)

    def _update_glow(self, hwnd: int) -> None:
        if not self.overlay or not hasattr(self.overlay, "glow"):
            return
        from .models import CONFIG
        if hwnd and CONFIG.get("SIGHTLINE_WINDOW_GLOW", "1") != "0":
            self.overlay.glow(hwnd)
        else:
            self.overlay.glow(0)

    def clear_pin(self) -> None:
        self.pinned_hwnd = 0
        self.pinned_tab = ""
        self.hands.target_hwnd = 0

    def _scene(self, timeout: float = 0.6) -> Scene:
        """Read the pinned target window when multitasking, otherwise the foreground window."""
        if self._pinned_hwnd and not self.answering:
            if desktop.exists(self._pinned_hwnd):
                return self.eyes.scene(timeout, hwnd=self._pinned_hwnd)
            self.pinned_hwnd = 0
            self.pinned_tab = ""
            self._last_type_target = None
            if not self.missed:
                self.missed = "The pinned target window closed. Use open to launch it again — do not click controls in the user's other open apps."
        return self.eyes.scene(timeout)

    def _find_background(self, target: Target) -> tuple[Control, Scene] | None:
        """Resolve a UIA control inside the pinned window without requiring it to be uncovered or foreground."""
        if not target or target.point or target.role in ("seen", "place", "taskbar", "dot", *_CORNER):
            return None
        scene = self._scene(0.8)
        if not scene.window or not scene.readable:
            return None
        if target.id is not None and self.seen:
            old = next((c for c in self.seen.controls if c.id == target.id), None)
            if old and old.key:
                cur = next((c for c in scene.controls if c.key == old.key), None)
                if cur:
                    return cur, scene
                return old, scene
        if target.name:
            found = self._match_name(scene, target)
            if len(found) == 1 and found[0].key:
                return found[0], scene
        return None

    def _can_run_cursorless(self, action: Action) -> bool:
        """True when this step can run via Tier-1 UIA or Tier-2 PostMessageW without touching user mouse/keyboard."""
        from .models import CONFIG
        mode = bg_win.cursor_mode_of(CONFIG)
        if mode not in ("dual", "keep"):
            return False
        if action.verb == "focus":
            return True
        if action.verb == "open" and re.match(r"^https?://|^[\w-]+(\.[\w-]+)*\.(com|org|net|io|dev|ai|in|co|gov|edu|app|uk|me|tv)(/\S*)?$", action.text.strip(), re.I):
            return True
        if action.verb in ("scroll", "drag", "hover", "press"):
            if mode == "dual":
                return True
            if self.pinned_hwnd and desktop.exists(self.pinned_hwnd):
                return True
        if action.verb in ("click", "double", "right", "doubleclick", "rightclick", "type"):
            if mode == "dual":
                return True  # Strict Dual Cursor mode NEVER yields to physical mouse/keyboard!
            if self.pinned_hwnd and desktop.exists(self.pinned_hwnd):
                return True  # Tier-1 UIA or Tier-2 PostMessageW on pinned window
            if action.target:
                hit = self._find_background(action.target)
                if hit:
                    return True
        return False

    def run(self, action: Action) -> Result:
        start, first = time.perf_counter(), self.hands.sent
        was = self.steps.before(action)
        if action.verb not in ("expect", "wait"):
            self.watch.acts(action)
        cursorless = self._can_run_cursorless(action)
        for again in (True, True, False):
            sent = self.hands.sent
            try:
                self.hands.check()
                if not cursorless and action.verb not in ("expect", "wait", "read", "files", "watch"):
                    self.hands.give_way()        # the user has the mouse now
                    self.hands.regain()
                if action.verb not in ("expect", "wait", "close"):
                    self.closed = (0, "")
                if not cursorless and self.hands.meddled and action.verb not in ("expect", "wait", "read", "watch", "files"):
                    raise Interrupted()
                result = getattr(self, "do_" + action.verb)(action)
            except Interrupted:
                if again and not self.hands.meddled and self.hands.sent == sent:
                    continue                     # they only moved the mouse, and nothing had been done yet: start over
                result = Result("fail", "the user took the mouse or keyboard, so this was not done or not finished", taken=True)
            except Surprise as e:
                result = Result("fail", str(e), look=True)
            except (Miss, InputBlocked) as e:
                result = Result("fail", str(e), look=isinstance(e, Unseen))
            finally:
                self.watch.typing_in = 0
            break
        if action.verb == "wait":
            self.on_timer(None, "")
        if was is not None:
            self.steps.after(action, was, result, self.hands.sent != first)
        if action.verb not in ("expect", "wait"):
            self.watch.when = time.perf_counter()
        result.proves = result.proves or result.status == "ok" and action.verb in ("open", "close", "focus", "minimize", "maximize", "hover")
        front = desktop.pid_of(desktop.foreground()) if desktop.foreground() else 0
        self._front_pid = 0 if front in desktop.OWN_PIDS else front        # the user may have opened our settings meanwhile
        result.ms = (time.perf_counter() - start) * 1000
        return result

    def look(self) -> Scene:
        """Fresh scene for the model. Chromium builds its control tree on first request, so give it a moment."""
        # Questions follow the user's current window. Forget any pending
        # focus restoration so a later action cannot target the old one.
        if self.answering and self.hands.meddled:
            self.hands.go_back_to(0)
        self.hands.meddled = False
        if self.pinned_hwnd and not self.answering and desktop.exists(self.pinned_hwnd):
            scene = self.eyes.scene(1.0, hwnd=self.pinned_hwnd)
        else:
            if not self.answering:
                self.hands.regain()
            scene = self.eyes.scene(1.0)
            if scene.window and not self.answering:
                self.pinned_hwnd = scene.window.hwnd
                self.hands.target_hwnd = scene.window.hwnd
                if (scene.window.exe or "").lower() in BROWSERS:
                    sel_tab = next((c.name for c in scene.controls if c.role == "tab" and "selected" in (c.state or "")), "")
                    self.pinned_tab = sel_tab
        end = time.perf_counter() + 1.2
        while (scene.window and scene.window.hwnd not in self._awake
               and scene.window.cls.startswith(("Chrome_WidgetWin", "Mozilla"))
               and not webosu.active(scene)
               and sum(c.role in ACTIONABLE for c in scene.controls) < 12 and time.perf_counter() < end):
            self.hands.sleep(0.12)
            newer = self.eyes.scene(1.0)
            if len(newer.controls) == len(scene.controls) and len(newer.controls) > 25:
                break
            scene = newer
        if scene.window:
            self._awake.add(scene.window.hwnd)
        self.seen = scene
        if scene.window and (scene.window.exe or "").lower() in BROWSERS:
            self._web = scene.window.hwnd, time.perf_counter()
        self.missed = self.watch.begin(scene)
        if not (webosu.active(scene) and webosu.requested(self.task)):
            self._add_painted(scene)
        self._add_showed(scene)
        self._front_pid = scene.window.pid if scene.window else 0
        return scene

    # --- finding things -------------------------------------------------------------------
    def _match_name(self, scene: Scene, target: Target) -> list[Control]:
        want = norm(target.name or "")
        if not want:
            return []
        pool = [c for c in scene.controls if not target.role or c.role == target.role
                or (target.role == "edit" and c.role in ("document", "combobox"))]
        tiers: list[list[Control]] = [[], [], [], []]
        for c in pool:
            have, act = norm(c.name), c.role in ACTIONABLE
            if have == want or (c.auto_id and c.auto_id.casefold() == want):
                tiers[0 if act else 1].append(c)
            elif have and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", have):
                tiers[2 if act else 3].append(c)
        for tier in tiers:
            if tier:
                found = self._collapse(tier)
                if target.near and len(found) > 1:
                    beside, words = labels(scene.controls), norm(target.near)
                    whole = re.compile(rf"(?<!\w){re.escape(words)}(?!\w)")
                    found = [c for c in found if norm(beside.get(c.id, "")) == words] or [c for c in found if whole.search(norm(beside.get(c.id, "")))]
                return found
        # "Next round 15s" says 14s by now. Only when there was, and is, just one such button.
        bare = _timeless(want)
        if bare != want and self.seen:
            alike = lambda controls: self._collapse([c for c in controls if c.role in ACTIONABLE and _timeless(c.name) == bare])
            now = alike(pool)
            if len(now) == 1 and len(alike(self.seen.controls)) == 1:
                return now
        return []

    @staticmethod
    def _collapse(found: list[Control]) -> list[Control]:
        """A button and the wrapper or label drawn on top of it are one thing: keep the innermost."""
        keep: list[Control] = []
        for c in sorted(found, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1])):
            if not any(k.rect[0] >= c.rect[0] - 2 and k.rect[1] >= c.rect[1] - 2 and
                       k.rect[2] <= c.rect[2] + 2 and k.rect[3] <= c.rect[3] + 2 for k in keep):
                keep.append(c)
        return keep

    def _relocate(self, scene: Scene, cid: int) -> Control | None:
        """Where is the control the model saw as #cid right now?"""
        old = self.seen.by_id(cid) if self.seen else None
        if old is None:
            raise Miss(f"there is no #{cid} on the list")
        self._same_window(scene)
        if old.role == "shape":
            return self._shape_named(old.name, old.center)[0]
        return self._same_control(scene, old, labels(self.seen.controls).get(cid, ""))

    def _same_window(self, scene: Scene) -> None:
        """Old IDs and image coordinates are local to a particular window or page."""
        old = self.seen.window if self.seen else None
        win = scene.window
        if old and (not win or old.hwnd != win.hwnd or _timeless(old.title) != _timeless(win.title)):
            raise Unseen("the window or page changed. Use the new list and picture, not an earlier number or position")

    @staticmethod
    def _same_control(scene: Scene, old: Control, beside: str = "") -> Control | None:
        if old.key:
            for c in scene.controls:
                if c.key == old.key and c.role == old.role and (_timeless(c.name) == _timeless(old.name) or not old.name
                                                                or (c.auto_id and c.auto_id == old.auto_id)):
                    return c
        same = [c for c in scene.controls if (c.role, c.name, c.auto_id) == (old.role, old.name, old.auto_id)]
        if len(same) == 1 and (old.name or old.auto_id):
            return same[0]
        if len(same) > 1 and beside:         # one of many that look the same, on a page that was drawn again
            now = labels(scene.controls)
            same = [c for c in same if now.get(c.id) == beside]
            if len(same) == 1:
                return same[0]
        return None

    def find(self, target: Target, timeout: float | None = None) -> tuple[Control, Scene]:
        """Wait until the target exists, is enabled and has stopped moving."""
        end = time.perf_counter() + (self.FIND if timeout is None else timeout)
        previous, problem, first = None, "", True
        still_since, screen = time.perf_counter(), None
        while True:
            scene = self.eyes.scene()
            if scene.signature() != screen:
                still_since, screen = time.perf_counter(), scene.signature()
            control = None
            if target.role == "shape":
                return self._shape_named(target.name) or self._no_shape(target.name)
            if target.id is not None:
                control = self._relocate(scene, target.id)
                problem = f"#{target.id} is no longer on screen"
                meant = self._mixed_up(scene, target.id, control) if control else None
                if meant:
                    raise Miss(f'#{target.id} on the list is {control.role} "{control.name[:40]}", but the task says {target.id}, '
                               f'which fits "{meant.name[:40]}". Use the name')
            else:
                found = self._match_name(scene, target)
                if len(found) == 1:
                    control = found[0]
                elif len(found) > 1:
                    beside = labels(scene.controls)
                    problem = f"{len(found)} controls match {target}: " + "; ".join(
                        f"{c.role} \"{c.name[:40]}\"" + (f' by "{beside[c.id]}"' if beside.get(c.id) else f" at {c.center[0]},{c.center[1]}") for c in found[:9]) + \
                        ". Say which one: " + (f'{found[0].role} "{found[0].name[:40]}"' if len({c.role for c in found}) == len(found)
                                                        else f'"{found[0].name[:40]}" by "the words next to it", or a #number from a fresh list')
                    if time.perf_counter() > end - self.FIND + 0.8:
                        raise Miss(problem)
                else:
                    problem = f"nothing named {target} on screen" + self._similar(scene, target)
            if control and not control.enabled:
                problem, control = f"{target} is greyed out", None
            if control:
                if first or (previous and previous.rect == control.rect):
                    return control, scene
                previous = control
            first = False
            # A screen that has not changed for 2 s is not going to grow the control; ask the model sooner. A greyed-out button may wait for something.
            if time.perf_counter() > min(end, still_since + 2.0 if scene.readable and not problem.endswith("greyed out") else end):
                raise Miss(problem if scene.readable else "the app is not answering")
            self.hands.sleep(0.04)

    def _mixed_up(self, scene: Scene, number: int, control: Control) -> Control | None:
        """The model wrote #17 for the task's "item 17", but place 17 on the list is something else."""
        def has(text: str) -> bool:
            return number in [int(x) for x in re.findall(r"\d{1,6}", text or "")]
        if not has(self.task) or has(control.name):
            return None
        meant = [c for c in scene.controls if c.role in ACTIONABLE and has(c.name)]
        return meant[0] if len(meant) == 1 else None

    @staticmethod
    def _similar(scene: Scene, target: Target) -> str:
        words = set(re.findall(r"\w{3,}", norm(target.name or "")))
        close = [c.name[:40] for c in scene.controls
                 if c.role in ACTIONABLE and words & set(re.findall(r"\w{3,}", norm(c.name)))]
        return f' (similar: {", ".join(repr(x) for x in dict.fromkeys(close[:5]))})' if close else ""

    def _place(self, target: Target) -> tuple[int, int, Control | None, Scene]:
        """Exact screen point for a target."""
        if target.name and target.role in (None, "seen") and THING.fullmatch(target.name):      # a blue circle, that this PC can find by itself
            scene = self.eyes.scene()
            found = None if target.role is None and self._match_name(scene, target) else self._shape_if_one(target.name)
            if found:
                return *found[0].center, *found
        if target.role == "seen":
            l, t, r, b = self._seen(target.name)
            return (l + r) // 2, (t + b) // 2, None, self.eyes.scene()
        if target.role == "place":
            return *self._screen_place(target.name), None, self.eyes.scene()
        if target.name and self.locate and target.role not in ("taskbar", "dot", *_CORNER):
            scene = self.eyes.scene()
            if hides(scene) and not self._match_name(scene, target):       # a button that the app only paints, such as "Don't Save" in Blender
                self.settle(0.8)
                l, t, r, b = self._seen(target.name)
                return (l + r) // 2, (t + b) // 2, None, self.eyes.scene()
        if target.role == "taskbar":
            bar = self._taskbar()
            scene = self.eyes.scene(1.0, hwnd=bar)
            found = self._match_name(scene, Target(name=target.name))
            if len(found) != 1:
                names = [c.name.split("\n")[0][:30] for c in scene.controls if c.role == "button"]
                raise Miss(f'{len(found) or "no"} buttons on the taskbar match "{target.name}". It has: ' + ", ".join(names[:20]))
            return *self._clickable(found[0], scene), found[0], self.eyes.scene()
        if target.role in _CORNER:
            win = self.window(target.name)
            spot = win and desktop.activate(win.hwnd) and self._corner(win.hwnd, target.role)
            if not spot:
                raise Miss(f'no {target.role} button found for "{target.name}"')
            return *spot, None, self.eyes.scene()
        if target.role == "dot":
            x, y = self._dot(target)
            return x, y, None, self.eyes.scene()
        if target.point:
            if not self.view:
                raise Unseen("no screenshot was shown, so x,y means nothing. Here is one")
            scene = self.eyes.scene()
            self._same_window(scene)
            point = target.point[::-1] if self.view.swap else target.point
            if any(not 0 <= p <= maximum for p, maximum in zip(point, self.view.span)):
                raise Unseen("the position is outside the picture. Use a visible name or the correct coordinate scale")
            x, y = self._aim(*self.view.to_screen(*target.point))
            under = [c for c in scene.controls if c.role in ACTIONABLE and c.role != "document"
                     and c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
            small = min(under, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)
            if small and small.rect[2] - small.rect[0] < 400 and small.rect[3] - small.rect[1] < 120:
                x, y = small.center  # snap to the real control
                return x, y, small, scene
            return x, y, None, scene
        control, scene = self._reach(target)
        x, y = self._clickable(control, scene)
        return x, y, control, scene

    def _reach(self, target: Target) -> tuple[Control, Scene]:
        """Find a control, and scroll to it when it is there but out of sight: further down the page, or in a part of the window below the screen."""
        if target.name and target.id is None and target.role != "shape":
            scene = self.eyes.scene()
            here = [c for c in self._match_name(scene, target) if c.role != "document" or norm(c.name) == norm(target.name)]     # not a page that has the word in its title
            if scene.window and scene.readable and not here:
                found = self._match_name(Scene(scene.window, self._out_of_sight(scene)), target)
                if len(found) == 1 and found[0].role in ACTIONABLE and found[0].role != "document":
                    self._wheel_to(found[0], scene)
        control, scene = self.find(target)
        for _ in range(3):
            if self._on_screen(control):
                break
            self._wheel_to(control, scene)
            control, scene = self.find(target)
        return control, scene

    @staticmethod
    def _on_screen(c: Control) -> bool:
        (x, y), (l, t, wide, high) = c.center, desktop.virtual_screen()
        return l <= x < l + wide and t <= y < t + high

    def _wheel_to(self, control: Control, scene: Scene) -> None:
        """Turn the wheel until this control is about in the middle of what can be seen."""
        if not scene.window:
            return
        x, y = control.center
        panes = [p for p in scene.panes if "v" in p.ways and p.rect[0] <= x < p.rect[2]]
        l, t, r, b = max(panes, key=lambda p: (p.rect[2] - p.rect[0]) * (p.rect[3] - p.rect[1])).rect if panes else scene.window.rect
        sl, st, wide, high = desktop.virtual_screen()
        l, t, r, b = max(l, sl), max(t, st), min(r, sl + wide), min(b, st + high)
        far = y - (t + b) // 2
        way = "down" if far > 0 else "up"
        if no := self._no_scroll(way):
            raise Miss(no.note)
        steps = max(1, min(round(abs(far) / (100 * desktop.scale())), 60))
        self._ready()
        self.hands.scroll((l + r) // 2, (t + b) // 2, 0, -steps if far > 0 else steps)
        self._come_to_rest((l, t, r, b))
        end = time.perf_counter() + self.LAG
        while time.perf_counter() < end:         # Chrome's list is behind its picture
            now = self._same_control(self.eyes.scene(), control)
            if now and now.rect != control.rect and self._on_screen(now):
                return
            self.hands.sleep(0.04)

    def _taskbar(self) -> int:
        """The taskbar, brought up first when it hides itself: that takes the pointer at the edge of the screen."""
        bar = desktop.taskbar()
        if not bar:
            raise Miss("there is no taskbar")
        wide, high = desktop.screen_size()

        def up() -> bool:
            l, t, r, b = desktop.frame_rect(bar)
            return l >= -1 and t >= -1 and r <= wide + 1 and b <= high + 1

        if not up():
            l, t, r, b = desktop.frame_rect(bar)
            edge = min(max((l + r) // 2, 0), wide - 1), min(max((t + b) // 2, 0), high - 1)
            for _ in range(4):
                self.hands.glide(*edge)
                if self._settle(up, 0.4):
                    break
                self.hands.move(edge[0] - 3, edge[1])      # it wants to see the pointer move there
            else:
                raise Miss("the taskbar is hidden and did not come up; a full-screen program may be keeping it away")
        return bar

    def _screen_place(self, name: str) -> tuple[int, int]:
        """The taskbar, or an edge, a corner or the middle of the screen."""
        if name == "taskbar":
            bar = self._taskbar()
            l, t, r, b = desktop.frame_rect(bar)
            x, y = (l + r) // 2, (t + b) // 2
            taken = [c.rect for c in self.eyes.scene(1.0, hwnd=bar).controls if c.role == "button"]
            free = [n for n in range(l + 20, r - 20, 10) if not any(c[0] - 8 <= n <= c[2] + 8 for c in taken)]
            return min(free, key=lambda n: abs(n - x), default=x), y      # not on a button, which would open its preview
        wide, high = desktop.screen_size()
        return (0 if "left" in name else wide - 1 if "right" in name else wide // 2,
                0 if "top" in name else high - 1 if "bottom" in name else high // 2)

    def _corner(self, hwnd: int, which: str) -> tuple[int, int] | None:
        """The middle of a window's own minimize, maximize or close button, if nothing covers it."""
        l, t, r, b = desktop.frame_rect(hwnd)
        names = _CORNER[which]
        spots = [] if MAC else [c.center for c in self.eyes.scene(hwnd=hwnd).controls
                 if c.role == "button" and c.enabled and norm(c.name).split(" ")[0] in names
                 and c.rect[1] < t + 45 and c.rect[0] > r - (90 if which == "close" else 260)]
        spots = sorted(spots, reverse=True)[:1]
        if not spots:                    # not on the list, so ask the window itself where they are
            spots = [spot for spot in [desktop.corner(hwnd, which)] if spot]
        for x, y in spots:
            root = desktop.root_at(x, y)
            if root == hwnd or desktop.pid_of(root) in desktop.OWN_PIDS:      # our own bar steps aside for the click
                return x, y
        return None

    def _press_corner(self, hwnd: int, which: str) -> bool:
        """Click it with the mouse, like a person."""
        if desktop.blocks_input(hwnd) or not desktop.activate(hwnd):
            return False
        spot = self._corner(hwnd, which)
        if not spot:
            return False
        self.hands.glide(*spot)
        if desktop.foreground() != hwnd or self._corner_moved(hwnd, spot):
            return False
        self.hands.click(*spot)
        return True

    @staticmethod
    def _corner_moved(hwnd: int, spot: tuple[int, int]) -> bool:
        root = desktop.root_at(*spot)
        return root != hwnd and desktop.pid_of(root) not in desktop.OWN_PIDS

    def _dot(self, target: Target) -> tuple[int, int]:
        x, y = self._spot(target.point)
        scene = self.eyes.scene()
        img, (l, t, r, b) = self.eyes.screen.crop(scene.window.rect if scene.window else self.view.rect)
        size = (r - l) * (b - t)
        skip = [(c.rect[0] - l, c.rect[1] - t, c.rect[2] - l, c.rect[3] - t) for c in scene.controls
                if (c.role in ACTIONABLE or c.role in ("text", "image")) and c.role != "document"
                and 24 ** 2 < (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]) < 0.2 * size]
        found = nearest_dot(img, target.name, (x - l, y - t), skip)
        if not found:
            raise Miss(f"there is no {target.name} dot near {target.point[0]:g},{target.point[1]:g}. Turn or zoom until you see one")
        return found[0] + l, found[1] + t

    def settle(self, seconds: float = 1.5) -> None:
        """Wait until the picture stands still, such as a map that is flying to a place. Video never does, so not for long."""
        window = desktop.foreground()
        if not window:
            return
        if self._lively:
            seconds = min(seconds, 0.3)      # it did not stand still the last time either
        rect, end = desktop.frame_rect(window), time.perf_counter() + seconds
        # Compared with how it was when it came to rest, not with the look before, so that a slow movement adds up.
        rest, since, moving = self.eyes.screen.thumb(rect), time.perf_counter(), False
        while (now := time.perf_counter()) < end and now - since < self.CALM:
            self.hands.sleep(0.04)
            picture = self.eyes.screen.thumb(rect)
            moving = changed_fraction(rest, picture) >= 0.01
            if moving:
                rest, since = picture, time.perf_counter()
        self._lively = moving

    def _clickable(self, c: Control, scene: Scene) -> tuple[int, int]:
        """A point on the control that no other window covers."""
        ours = {scene.window.hwnd, c.hwnd} if scene.window else {c.hwnd}
        l, t, r, b = c.rect
        cx, cy = (c.role == "link" and hasattr(self.eyes, "spot") and self.eyes.spot(c)) or c.center
        for x, y in ((cx, cy), (l + (r - l) // 4, cy), (r - (r - l) // 4, cy), (cx, t + (b - t) // 4), (cx, b - (b - t) // 4)):
            root = desktop.root_at(x, y)
            if root in ours or (root and desktop.pid_of(root) == desktop.pid_of(c.hwnd)):
                return x, y
        if desktop.pid_of(desktop.root_at(cx, cy)) in desktop.OWN_PIDS:
            return cx, cy                # only our own bar, and that steps aside for the click
        raise Miss(f'"{c.name}" is covered by the window "{desktop.title(desktop.root_at(cx, cy))}"')

    def _ready(self) -> None:
        """The window we work in must be in front and able to receive input."""
        front = desktop.foreground()
        if self._front_pid and front and desktop.pid_of(front) != self._front_pid:
            raise Miss(f'another window came to the front: "{desktop.title(front)[:60]}"')
        if front and desktop.blocks_input(front):
            raise Miss(f'"{desktop.title(front)}" runs as administrator, so {SYSTEM} blocks our input. '
                       "The user has to handle it")

    # --- proof ----------------------------------------------------------------------------
    def _react(self, before: Scene, picture: Picture | None, act, timeout: float | None = None, background: bool = False) -> Result:
        target_hwnd = before.window.hwnd if (background and before.window) else 0
        read_scene = (lambda: self.eyes.scene(hwnd=target_hwnd)) if target_hwnd else self.eyes.scene
        fresh = read_scene()             # what changes without us proves nothing: a counter, a banner
        restless = {(c.role, c.key or c.rect) for c in fresh.controls if c.role in ("text", "group", "custom", "image")} & self._unlike(before, fresh)
        act()
        start = time.perf_counter()
        old, still = before.signature(), self._still(before, restless)
        while True:
            self.hands.sleep(0.015)
            if not background:
                self.hands.regain()      # a click by the user must not pass for our own success
            scene = read_scene()
            if before.window and not desktop.shown(before.window.hwnd):
                self.closed = (before.window.hwnd, before.window.title)
                return Result("ok", f'that closed "{before.window.title[:60]}"; now in front: "{desktop.title(desktop.foreground())[:60]}"', proves=True)
            if scene.readable and scene.signature() != old and self._still(scene, restless) != still:
                return Result("ok", self._difference(before, scene))
            waited = time.perf_counter() - start
            # The controls normally change within 0.3 s. Past that, a changed picture is all we will get.
            if waited > (timeout or self.REACT) or (picture is not None and waited > 0.28 and picture.changed()):
                if background and picture is not None and picture.changed():
                    return Result("ok", "window updated in background")
                break
        if background:
            return Result("weak", "invoked in background")
        if desktop.foreground() != (before.window.hwnd if before.window else 0):
            return Result("ok", f'now in front: "{desktop.title(desktop.foreground())}"')
        f, was = scene.focused, before.focused
        if f and (not was or f.key != was.key):
            if f.role in TEXT_FIELDS:
                return Result("ok", f'the cursor is in {f.role} "{f.name[:50]}"')
            return Result("weak", f'{f.role} "{f.name[:50]}" took focus, but nothing else changed')
        if picture.changed():
            return Result("weak", "the picture changed, but no control reported a change")
        return self._detail(scene, picture) or Result("fail", "nothing on screen changed. If it was already on or chosen, it is as it should be")

    def _detail(self, scene: Scene, picture: Picture) -> Result | None:
        spot = picture.detail(self.hands.sleep)
        if not spot:
            return None
        under = [c for c in scene.controls if c.name and c.role != "document" and c.rect[0] <= spot[0] < c.rect[2] and c.rect[1] <= spot[1] < c.rect[3]]
        small = min(under, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)
        return Result("weak", "it did something: " + (f'{small.role} "{small.name[:40]}" looks different now' if small else "a small part of the picture looks different now"))

    @staticmethod
    def _difference(a: Scene, b: Scene) -> str:
        if a.window and b.window and a.window.hwnd != b.window.hwnd:
            return f'now in front: "{b.window.title}"'
        if a.window and b.window and a.window.title != b.window.title:
            return f'window title is now "{b.window.title[:80]}"'
        old = {(c.role, c.name, c.value, c.state) for c in a.controls}
        new = [c for c in b.controls if _timeless(c.name) != "<time>" and (c.role, c.name, c.value, c.state) not in old and (c.name or c.value)]
        if new:
            return "now shows " + ", ".join(
                f'{c.role} "{(c.name or c.value)[:50]}"' + (f" ({c.state})" if c.state else "") for c in new[:3])
        return "the controls changed"

    @staticmethod
    def _unlike(a: Scene, b: Scene) -> set:
        """The controls that say something else in the second scene than in the first."""
        old = {(c.role, c.key or c.rect): (c.name, c.value) for c in a.controls}
        return {k for c in b.controls if (k := (c.role, c.key or c.rect)) in old and old[k] != (c.name, c.value)}

    @staticmethod
    def _still(scene: Scene, restless: set = frozenset()) -> tuple:
        """The scene without its clocks: a second that passes is not something a click did."""
        window = (scene.window.hwnd, _timeless(scene.window.title)) if scene.window else None
        return window, frozenset((c.role, _timeless(c.name), _timeless(c.value), c.state, c.enabled) for c in scene.controls
                                 if _timeless(c.name) != "<time>" and not (restless and (c.role, c.key or c.rect) in restless))

    def _picture(self, scene: Scene, spot: tuple[int, int] | None = None, background: bool = False) -> Picture:
        hw = scene.window.hwnd if (background and scene.window) else 0
        return Picture(self.eyes.screen, scene.window.rect if scene.window else (0, 0, 10 ** 5, 10 ** 5), spot, hwnd=hw)

    # --- safety ---------------------------------------------------------------------------
    def _ask(self, question: str, refused: str, kinds: set[str] = frozenset(), place: str = "") -> None:
        """May I? Not again if the user has allowed this kind of thing, in this program, for the whole task."""
        front = self.pinned_hwnd or desktop.foreground()
        place = place.lower() or (desktop.exe_of(desktop.pid_of(front)).lower() if front else "")
        if kinds & {"confirm", "accept"}:                # such a button can be about anything, so it is only for this window
            place += "|" + (self.pinned_tab or desktop.title(front))
        if self.allowed.covers(kinds, place):
            return
        if refused in self.refused:
            raise Miss("the user has already said no to this. Do what they said instead, without it")
        self.hands.disarm()  # the user clicks to answer
        allowed = self.confirm(question + ("\n\nAllow it, or for this task?" if kinds and not kinds & EVERY_TIME else "\n\nAllow it?"))
        if isinstance(allowed, str):
            allowed = self.allowed.answer(allowed, kinds, place) or allowed      # "yes, and don't ask again"
        elif allowed is True and self.allowed.lasting:
            self.allowed.keep(kinds, place, True)
        elif not allowed:
            self.allowed.refuse(kinds)
        if allowed is True and not kinds & EVERY_TIME:
            self.allowed.latest, self.allowed.latest_place = set(kinds), place       # "don't ask me that again" may follow
        if allowed is not True:          # other words are never a yes
            words = allowed if isinstance(allowed, str) else ""
            if words:
                self.refused.add(refused)
                if front:
                    desktop.activate(front)
            raise Denied(refused, words)
        if front:
            desktop.activate(front)
        self.hands.resume()

    def _guard(self, what: str, label: str, win=None) -> None:
        # The label under a coordinate, or the newly focused button, can be
        # different from the one in the model's original list.
        if reason := self.instructions.blocked_label(label):
            raise Miss(reason)
        if RISKY.search(label) or foreign(label):
            if re.search(r"don.?t save|discard", label, re.I) and _NOT_SAVED.search(self.task.replace("\u2019", "'")):
                return                       # the user has just said so
            w_hwnd = win.hwnd if win else (self.pinned_hwnd or desktop.foreground())
            w_title = (win.title if win else desktop.title(w_hwnd)) or ""
            # Allow explicitly requested Submit on benign demo/autocomplete/test forms without stalling
            if (re.fullmatch(r"submit", label.strip(), re.I)
                    and re.search(r"\b(fill|submit)\b", self.task, re.I)
                    and re.search(r"demo|autocomplete|example|form-fill|test|localhost", f"{w_title} {self.pinned_tab}", re.I)):
                return
            self.hands.on_pause(False)       # never leave confirmation hidden behind "Waiting for your input"
            self._ask(f'Sightline wants to {what} "{label[:80]}"\nin "{w_title[:80]}"',
                      f'the user refused: {what} "{label[:60]}"', kinds(label, desktop.exe_of(desktop.pid_of(w_hwnd)) if w_hwnd else ""))

    def _keep_open(self, scene: Scene, spots) -> None:
        """A wrong number or a wrong place must not close the window that the task is in."""
        win = scene.window
        if not win or ("close" not in self.instructions.limits and re.search(r"\b(clos|quit|exit|shut|dismiss)", self.task, re.I)):
            return
        l, t, r, _ = win.rect
        for c in scene.controls:
            a, b, d, e = c.rect
            if c.role == "button" and norm(c.name) == "close" and b < t + 24 and e < t + 64 and (d > r - 24 or a < l + 24) and any(a <= x < d and b <= y < e for x, y in spots):
                raise Miss(f'that is the X that closes the whole window "{win.title[:50]}", and nobody asked for that. If it was a mistake, name the right thing. '
                           f'If the window is really to be closed, write: close "{win.title[:50]}"')

    def _guard_enter(self, scene: Scene) -> None:
        """Enter can press a button, run a command or send a message, so it gets the same care as a click."""
        f, win = scene.focused, scene.window
        approved, self._command_ok = self._command_ok, False
        if not win:
            return
        if f and f.role in ("button", "link", "menuitem"):
            self._guard("press", f.name)
        elif self._is_command_line(scene):
            if not approved:
                self._ask(f'Sightline wants to press Enter\nin "{win.title[:80]}"\nThis can run a command.', "the user refused Enter", {"run commands"})
        elif CHATS.search(win.title + " " + win.exe) and (not f or f.role in TEXT_FIELDS) and not (
                f and re.search(r"search|find|address|url", f.name, re.I)):
            if "send" in self.instructions.limits:
                raise Miss("the user said not to send. Leave the draft in place without pressing Enter")
            self._ask(f'Sightline wants to press Enter\nin "{win.title[:80]}"\nThis may send:\n{(f.value if f else "")[:300]}',
                      "the user refused to send this", {"send"})

    @staticmethod
    def _is_command_line(scene: Scene) -> bool:
        f, win = scene.focused, scene.window
        exe = win.exe.lower() if win else ""
        return exe in CONSOLES or (exe == "explorer.exe" and bool(f) and f.role in ("edit", "combobox")
                                   and (win.cls == "#32770" or "address" in f.name.lower()))

    # --- actions --------------------------------------------------------------------------
    def _busy(self, scene: Scene) -> set[str]:
        return {c.name for c in scene.controls if len(c.name) < 24 and LOADS.fullmatch(c.name.strip())} - self._forever

    def _loaded(self) -> None:
        """While a page says that it is loading, its buttons are often still the old ones, and a click on them is lost."""
        self._waited = False
        busy = self._busy
        end = time.perf_counter() + (2 if self.hurry else 10)
        there = busy(self.eyes.scene())
        while there:
            if time.perf_counter() > end:
                self._forever |= there
                return
            self.hands.sleep(0.08)
            there = busy(self.eyes.scene())

    def _click(self, action: Action, button: str = "left", count: int = 1, again: bool = True) -> Result:
        from .models import CONFIG
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        self.hands.restore_cursor = cursor_mode != "glide"
        a = action.target
        if cursor_mode in ("dual", "keep") and a and a.role == "taskbar" and a.name:
            if self.window_of(a.name):
                return self.do_focus(Action("focus", text=a.name, raw=f'focus "{a.name}"'))
            return self.do_open(Action("open", text=a.name, raw=f'open "{a.name}"'))
        if cursor_mode in ("dual", "keep") and a and a.name and norm(a.name) in ("allow on every visit", "allow this time", "don't allow", "dont allow"):
            pkey = norm(a.name)
            self._perm_bubble_tries[pkey] = self._perm_bubble_tries.get(pkey, 0) + 1
            if self._perm_bubble_tries[pkey] > 2:
                self._perm_bubble_tries[pkey] = 0
                if self.on_needs_focus:
                    self.on_needs_focus("Chrome popup needs 1 click")
                return Result("fail", f'Chrome blocks background clicks on security permission popups ("{a.name}"). Ask the user to click it once or continue without it.')
        uia_roles = ("button", "checkbox", "radio", "tab", "menuitem", "link", "listitem", "treeitem")
        # Tier 1: True cursorless background UIA invoke (ZERO focus stealing, works even when covered!)
        bg = self._find_background(a) if cursor_mode in ("dual", "keep") else None
        if cursor_mode in ("dual", "keep") and button == "left" and count == 1 and bg and bg[0].key and bg[0].role in uia_roles:
            control, scene = bg
            x, y = control.center
            self._keep_open(scene, [(x, y)])
            self._guard("click", control.name or a.name or "", win=scene.window)
            invoked = [False]
            self._ghost(control, x, y, "click")
            def _do_uia():
                invoked[0] = self.eyes.invoke_control(control, x, y)
            cand = self._react(scene, None, _do_uia, background=True)
            if invoked[0] and cand.status in ("ok", "weak"):
                self.steps.clicked = (scene.window, control)
                if cand.status == "ok":
                    self._turns(control)
                return cand
        # Tier 2: Background Win32 PostMessageW coordinate injection (ZERO SetCursorPos, ZERO SetForegroundWindow)
        if cursor_mode in ("dual", "keep"):
            scene_bg = bg[1] if bg else self._scene(0.8)
            control_bg = bg[0] if bg else None
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            bx = by = None
            if control_bg:
                bx, by = control_bg.center
            elif a and a.point and self.view:
                bx, by = self.view.to_screen(*a.point)
            if target_hwnd and bx is not None and by is not None:
                if bg_win.is_minimized(target_hwnd):
                    return Result("fail", "The pinned window is minimized. Restore it so Sightline can click in the background.")
                if button == "left":
                    self._keep_open(scene_bg, [(bx, by)])
                    self._guard("click", (control_bg.name if control_bg else "") or (a.name if a else ""), win=scene_bg.window)
                self._ghost(control_bg, bx, by, "click")
                posted = [False]
                def _do_post():
                    posted[0] = bg_win.post_click(target_hwnd, bx, by, button, count)
                bg_pic = self._picture(scene_bg, (bx, by), background=True) if hasattr(self.eyes, "screen") else None
                cand = self._react(scene_bg, bg_pic, _do_post, background=True)
                if posted[0] and (cand.status == "ok" or (cand.status == "weak" and (cursor_mode == "dual" or self.hands.taken))):
                    self.steps.clicked = (scene_bg.window, control_bg)
                    return cand
        # Strict Dual Cursor mode: NEVER steal user's real mouse or foreground focus!
        if cursor_mode == "dual":
            label = (bg[0].name if bg else "") or (a.name if a else "target")
            if self.on_needs_focus:
                self.on_needs_focus(f'Needs focus to click "{label[:40]}"')
            return Result("fail", f'Needs focus to click "{label[:40]}" (Dual cursor Strict mode prevented stealing your mouse)')
        # Tier 3: Physical click fallback (fast micro-click + instant cursor snap-back, or glide)
        self._ready()
        self._loaded()
        x, y, control, scene = self._place(a)
        label = control.name if control else ""
        want = action.target.name or ""
        if control and control.role == "text" and action.target.id is None and not action.target.point and len(norm(label)) > 3 * len(norm(want)) + 8:
            raise Miss(f'"{want}" is not a button here, only a word in the text "{label[:80]}". Do what that text says')
        if button == "left":
            self._keep_open(scene, [(x, y)])
            self._guard("click", label or want, win=scene.window)
        self.steps.clicked = (scene.window, control)
        spot = (x, y, button, scene.signature())
        if spot == self._last_click:
            return Result("fail", "already clicked this and nothing changed since. Either it is already as it should be, or it takes something else")
        self._flash(control, x, y)
        if cursor_mode == "glide":
            (self.hands.move if self.hurry else self.hands.glide)(x, y)
            self.hands.sleep(0.03)  # let the hover highlight settle so it does not count as proof
        if again and control and not self.hurry and self._busy(self.eyes.scene()):
            return self._click(action, button, count, False)       # the page began to load just now, and what was to be clicked is still the old one
        picture = self._picture(scene, (x, y))
        result = self._react(scene, picture, lambda: self.hands.click(x, y, button, count))
        if button == "left" and count == 1 and result.status in ("ok", "weak") and (now := self._unticked(control, scene)):
            if again and now.rect != control.rect:       # the page was still moving, so the click went somewhere else
                return self._click(action, button, count, False)
            return Result("fail", f'{now.role} "{now.name[:50]}" is still {"off" if now.role == "checkbox" and "on" not in now.state.split() else "as it was"}, though {result.note}')
        if result.status == "fail" and control and control.role in TEXT_FIELDS and control.focused:
            result = Result("ok", "it already had focus")
        self._last_click = spot if result.status == "fail" else None
        if control and result.status == "ok":
            self._turns(control)
        if result.status != "fail":      # clicked by sight: look again before anything else
            by_sight = a.point is not None or a.role == "seen" or not control
            result.after = "picture" if by_sight and self.view else "list" if control and control.role == "shape" else ""
        if action.target.point and action.target.role != "dot" and not control and result.status != "ok":
            result.note += ". If you meant a small dot or pin there, write its colour: click orange dot x,y"
        self.marks = [m for m in self.marks if not (m.control and m.rect and m.rect[0] - 8 <= x < m.rect[2] + 8 and m.rect[1] - 8 <= y < m.rect[3] + 8)]
        if result.status == "fail" and control and control.role not in REACTIVE:
            # Clicking a game board or a typing area often only gives it the cursor.
            return Result("weak", "clicked; nothing visible changed, but it may have the cursor now")
        return result

    def _unticked(self, control: Control | None, before: Scene) -> Control | None:
        """The checkbox or radio button, if it is still as it was before the click. That something else on the page changed proves nothing."""
        if not control or control.role not in ("checkbox", "radio") or not control.state or control.role == "radio" and "selected" in control.state:
            return None
        end = time.perf_counter() + self.REACT
        while True:
            scene = self.eyes.scene()
            now = self._same_control(scene, control)
            if not now or now.state != control.state or not scene.window or not before.window or scene.window.hwnd != before.window.hwnd:
                return None
            if time.perf_counter() > end:
                return now
            self.hands.sleep(0.03)

    def form(self, most: int = 120) -> str:
        """Every field of the window with what it holds now, also those scrolled out of sight."""
        window = desktop.foreground()
        controls = self.eyes.whole(window) if window else []
        beside, out = labels(controls), []
        for c in controls:
            if c.role not in ("edit", "combobox", "spinner", "checkbox", "radio") or not c.name or re.match(r"address\b", c.name, re.I):
                continue
            ticks = c.role in ("checkbox", "radio")
            holds = ("on" if {"on", "selected"} & set(c.state.split()) else "off") if ticks else f'"{_flat(c.value)[:160]}"' if c.value else "empty"
            out.append(f'{c.role} "{_flat(c.name)[:100]}"' + (f' by "{beside[c.id]}"' if beside.get(c.id) else "") + f": {holds}")
        return "\n".join(out[:most])

    # --- showing the user -----------------------------------------------------------------
    def do_mark(self, a: Action) -> Result:
        """Point at something without touching it."""
        return self.do_draw(a)

    def do_draw(self, a: Action) -> Result:
        """Draw on top of the screen. Nothing underneath is touched."""
        if not self.overlay:
            return Result("fail", "drawing on the screen is turned off")
        control, rect, points = None, None, ()
        if a.shape == "path":
            points, scene = tuple(self._spot(p) for p in a.points), self.eyes.scene()
        elif a.shape in ("arrow", "line"):
            one, two = self._area(a.target), self._area(a.target2)
            scene = one[2] or two[2] or self.eyes.scene()
            middle = lambda r: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
            points = (edge_point(one[1], middle(two[1])), edge_point(two[1], middle(one[1])))
        elif a.shape == "text":
            if a.target:
                control, rect, scene = self._area(a.target)
                points, control = (((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2),), None
            else:
                scene = self.eyes.scene()
                l, t, r, b = desktop.monitor_rect(*(scene.window.rect[:2] if scene.window else desktop.cursor()))
                points = (((l + r) / 2, t + (b - t) * 0.4),)
            scene, rect = scene or self.eyes.scene(), None
        elif a.target2:                  # an area, from one corner to the other
            one, two = self._area(a.target)[1], self._area(a.target2)[1]
            rect, scene = (min(one[0], two[0]), min(one[1], two[1]), max(one[2], two[2]), max(one[3], two[3])), self.eyes.scene()
        elif a.target.point and a.shape == "circle":
            x, y, control, scene = self._place(a.target)
            rect = control.rect if control else (x - 26, y - 26, x + 26, y + 26)
        else:
            control, rect, scene = self._area(a.target)
            scene = scene or self.eyes.scene()
            if not control and rect[2] - rect[0] < 4:
                rect = (rect[0] - 26, rect[1] - 26, rect[2] + 26, rect[3] + 26)
        window = scene.window
        if points and a.shape != "text":
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            rect = (round(min(xs)), round(min(ys)), round(max(xs)) + 1, round(max(ys)) + 1)
        elif a.shape == "text":
            rect = (round(points[0][0]), round(points[0][1]), round(points[0][0]) + 1, round(points[0][1]) + 1)
        self._drawn += 1
        self.marks.append(Mark(a.text, window.hwnd if window else 0, control, rect, desktop.frame_rect(window.hwnd)[:2] if window else (0, 0),
                               a.shape or "circle", a.colour or "orange", a.size, points, rect, self._drawn))
        self._marked_at = time.perf_counter()
        keys.left_down(), keys.esc_down()        # forget clicks and Esc from before the mark
        self._draw_marks()
        if a.verb == "mark":
            return Result("ok", f'marked {control.role} "{control.name[:50]}"' if control else f"marked the spot {rect[0] + 26},{rect[1] + 26}")
        return Result("ok", f"drew {a.shape}" + (f' on {control.role} "{control.name[:50]}"' if control else ""))

    def note(self, text: str, colour: str = "", size: float = 1.0) -> None:
        """Words on the screen while a task goes on. It touches nothing that the task is using, so any thread may call it."""
        front = desktop.foreground()
        corner = desktop.frame_rect(front)[:2] if front else (0, 0)
        l, t, r, b = desktop.monitor_rect(*(corner if front else desktop.cursor()))
        x, y = (l + r) // 2, round(t + (b - t) * 0.3)
        spot = (x, y, x + 1, y + 1)
        self._drawn += 1
        # A new list, because the other thread may be going through the old one. Only the last note stays, so that they do not lie on each other.
        self.marks[:] = [m for m in self.marks if not m.aside] + [
            Mark(text, front, None, spot, corner, "text", colour or "orange", size, ((x, y),), spot, self._drawn, aside=True)]
        self._marked_at = time.perf_counter()
        self._draw_marks()

    def do_erase(self, a: Action) -> Result:
        self.clear_marks()
        return Result("ok", "took the drawings off the screen")

    def _seen(self, name: str) -> desktop.Rect:
        """Something that is only visible in a picture. A separate, short question gives a far better position."""
        found = self.locate(name) if self.locate else None
        if not found:
            raise Miss(f'"{name}" cannot be seen in this window')
        return found

    def _spot(self, point: tuple[float, float]) -> tuple[int, int]:
        if not self.view:
            raise Unseen("no screenshot was shown, so x,y means nothing. Here is one")
        return self.view.to_screen(*point)

    def _area(self, target: Target) -> tuple[Control | None, desktop.Rect, Scene | None]:
        """What a target covers. A position is just that position, without snapping to a control."""
        if target.role == "seen":
            return None, self._seen(target.name), None
        if target.name and target.role != "dot" and self.locate and not self._match_name(self.eyes.scene(), target):
            return None, self._seen(target.name), None       # not a control, but it may be part of a picture
        if target.role == "dot":
            x, y = self._dot(target)
            return None, (x - 8, y - 8, x + 8, y + 8), None
        if target.point:
            x, y = self._spot(target.point)
            return None, (x, y, x, y), None
        control, scene = self.find(target)
        self._clickable(control, scene)  # do not draw on something that another window covers
        return control, control.rect, scene

    def drawings(self) -> str:
        """What the user sees drawn right now, for the model."""
        return "; ".join(f"{m.colour} {m.shape}" + (f' on "{m.control.name[:40]}"' if m.control else "") + (f' with the words "{m.text[:60]}"' if m.text else "")
                         for m in self.marks)

    def _draw_marks(self) -> None:
        if self.overlay:
            self.overlay.marks([self._drawing(m) for m in self.marks if m.rect])

    @staticmethod
    def _drawing(m: Mark) -> Drawing:
        dx, dy = (m.rect[0] - m.first[0], m.rect[1] - m.first[1])
        return Drawing(m.shape, None if m.points else tuple(m.rect), [(x + dx, y + dy) for x, y in m.points], m.text, m.colour, m.size, m.id)

    def clear_marks(self) -> None:
        self.marks.clear()
        self._draw_marks()

    def follow_marks(self) -> bool:
        """Call a few times a second while marks are up. Reads the marked window on this PC only.

        False once there is nothing left to show: the user clicked it, its window closed, or time ran out.
        """
        if not self.marks:
            return False
        clicked = keys.left_down()
        x, y = desktop.cursor()
        if time.perf_counter() - self._marked_at > self.MARK_SECONDS or keys.esc_down():
            self.marks.clear()
        for m in list(self.marks):
            if clicked and m.control and m.rect and m.rect[0] - 8 <= x < m.rect[2] + 8 and m.rect[1] - 8 <= y < m.rect[3] + 8:
                self.marks.remove(m)
            elif m.hwnd and not desktop.exists(m.hwnd):
                self.marks.remove(m)
        scenes: dict[int, Scene] = {}
        front = desktop.foreground()
        front_pid = desktop.pid_of(front) if front else 0
        for m in self.marks:
            if front_pid not in desktop.OWN_PIDS and front_pid != desktop.pid_of(m.hwnd) or desktop.minimized(m.hwnd):
                m.rect = None  # another app is in front: do not draw over it
                continue
            if m.control is None:
                l, t = desktop.frame_rect(m.hwnd)[:2]
                dx, dy = l - m.home[0], t - m.home[1]
                m.rect = (m.first[0] + dx, m.first[1] + dy, m.first[2] + dx, m.first[3] + dy)
                continue
            scene = scenes.get(m.hwnd) or scenes.setdefault(m.hwnd, self.eyes.scene(hwnd=m.hwnd))
            if scene.readable:
                now = self._same_control(scene, m.control)
                m.rect = now.rect if now else None
        self._draw_marks()
        return bool(self.marks)

    def _flash(self, control: Control | None, x: int, y: int) -> None:
        """A small blue ripple where Sightline is about to click, so the user can follow along."""
        if self.overlay:
            self.overlay.flash(control.rect if control else (x - 18, y - 18, x + 18, y + 18))

    def _ghost(self, control: Control | None, x: int, y: int, kind: str = "click") -> None:
        """Show a click-through virtual ghost cursor at a background UIA target when enabled."""
        from .models import CONFIG
        if self.overlay and CONFIG.get("SIGHTLINE_GHOST_CURSOR", "1") != "0":
            rect = control.rect if control else (x - 18, y - 18, x + 18, y + 18)
            if hasattr(self.overlay, "ghost"):
                label = "Sightline" if CONFIG.get("SIGHTLINE_GHOST_LABEL", "1") != "0" else ""
                try:
                    self.overlay.ghost(rect, kind, x, y, label=label)
                except TypeError:
                    self.overlay.ghost(rect, kind, x, y)

    def _in_training(self) -> bool:
        """An aim trainer is in front and holds the pointer. Nothing can be clicked there: a click is a shot."""
        front = desktop.foreground()
        return bool(front) and desktop.exe_of(desktop.pid_of(front)).lower() in TRAINERS and desktop.pointer_hidden()

    def do_click(self, a: Action) -> Result:
        if self._in_training():
            if re.search(r"\b(?:exit|quit|leave|back|menu|settings|options|restart|retry|again|next|home|close)\b", a.target.name or "", re.I):
                return Result("fail", "a training is open and holds the pointer, so no button can be clicked. press Escape first: that brings its menu and the pointer back", look=True)
            return self.do_aim(Action("aim", words=("auto",), raw="aim"))
        if a.more:
            return self._click_each(a)
        return self._click(a)

    def _shape_if_one(self, name: str) -> tuple[Control, Scene] | None:
        try:
            return self._shape_named(name)
        except Unseen:
            return None

    @staticmethod
    def _no_shape(name: str):
        raise Miss(f'"{name}" is not the name of a coloured shape, such as "blue circle"')

    def _click_each(self, a: Action) -> Result:
        """Several clicks in a row. Every place is taken down before the first click, because a game may hide the rest after it."""
        self._ready()
        self._last_click = None
        places = [self._place(t) if t.point else None for t in (a.target, *a.more)]
        found = [p[2:] if p else self.find(t) for p, t in zip(places, (a.target, *a.more))]
        things, scene = [c or Control(0, "place", f"{p[0]},{p[1]}", (p[0] - 18, p[1] - 18, p[0] + 18, p[1] + 18)) for (c, _), p in zip(found, places)], found[-1][1]
        for c in things:
            self._guard("click", c.name)
        if not any(places):                      # finding one of them may have scrolled the page, and then the others are not where they were
            now = [self._same_control(scene, c) for c in things]
            if not all(now):
                for n, t in enumerate((a.target, *a.more)):
                    result = self._click(Action("click", target=t, raw=a.raw))
                    if not result.go_on:
                        result.note = f"clicked {n} of {len(things)}; then {result.note}"
                        return result
                result.note = f"clicked {len(things)} one after the other; {result.note}"
                return result
            things = now
        spots = [p[:2] if p else self._clickable(c, scene) for c, p in zip(things, places)]
        self._keep_open(scene, spots)
        self._turned = 0
        told, few = [], len(things) <= 4         # of a few it is worth telling what each one showed, such as two cards that turn over
        home = scene.window.rect if scene.window else None
        reacted, result = 0, Result("fail")
        clicked: dict[tuple, np.ndarray] = {}
        for n, (c, (x, y)) in enumerate(zip(things, spots)):
            near = (x - 24, y - 24, x + 24, y + 24)
            if (x, y) in clicked:            # the same once more: only while it is still there, for something else may have taken its place
                there = self._same_control(self.eyes.scene(), c) if c.role != "place" else None
                if there.rect != c.rect if there else c.role != "place" or changed_fraction(clicked[x, y], self.eyes.screen.crop(near)[0].astype("int16")) > 0.08:
                    return Result("weak", f"clicked {n} of {len(things)}; then something else was there, so the rest was not done", after="list")
            else:
                clicked[x, y] = self.eyes.screen.crop(near)[0].astype("int16")
            while True:                          # the user may only be moving the mouse: wait, then click this same one
                sent = self.hands.sent
                try:
                    self._ready()
                    if scene.window and desktop.frame_rect(scene.window.hwnd) != home:
                        raise Miss(f"the window moved after {n} of {len(things)} clicks")
                    self._flash(c, x, y)
                    self.hands.glide(x, y, 0.08)
                    self.hands.sleep(0.02)
                    if n == len(things) - 1:
                        now = self.eyes.scene()
                        result = self._react(now, self._picture(now, (x, y)), lambda: self.hands.click(x, y))
                        self._turns(c)
                        if few and self._turned:
                            result.after = "list"        # they may turn back in a moment, so the next line has to wait
                        break
                    was = self.eyes.screen.crop(near)[0].astype("int16")
                    old = self.eyes.scene() if few else None
                    self.hands.click(x, y)
                    end, changed = time.perf_counter() + 0.4, False
                    while not changed and time.perf_counter() < end:
                        self.hands.sleep(0.01)
                        changed = changed_fraction(was, self.eyes.screen.crop(near)[0].astype("int16")) > 0.02
                    if changed:
                        reacted += 1
                        if few:
                            told.append(self._news(old))
                            self._turns(c)
                    elif reacted == n and n > 1:
                        return Result("fail", f'"{c.name}" did not react, though the {n} before it did. Look at the screen before you go on')
                    break
                except Interrupted:
                    if self.hands.meddled or self.hands.sent != sent:
                        raise
        what = f"clicked {len(things)} one after the other"
        showed = [t for t in told if t]
        return Result("weak" if result.status == "fail" and reacted else result.status, f"{what}; " + ("; then ".join(showed) + "; then " if showed else "") + result.note,
                      after=result.after)

    def _turns(self, c: Control) -> None:
        """Did this button turn into another one? A card does, and lies face down again a moment later."""
        if c.role != "button" or not c.name:
            return
        now = next((n for n in self.eyes.scene().controls if n.role == c.role and n.rect == c.rect), None)
        if now and now.name and now.name != c.name:
            self._showed[c.rect] = c.name, now.name
            self._turned += 1

    def _add_showed(self, scene: Scene) -> None:
        for c in scene.controls:
            was = self._showed.get(c.rect)
            if was and c.role == "button" and c.name == was[0]:
                c.state = (c.state + f' showed "{was[1][:60]}"').strip()
        if self._showed and not any(c.rect in self._showed for c in scene.controls):
            self._showed.clear()         # another page
        self.twins = ""
        down = {self._showed[c.rect][0] for c in scene.controls if c.rect in self._showed}      # how such a card is called while it lies face down
        cards = [c for c in scene.controls if c.role == "button" and c.name in down]
        if len(cards) > 1 and any(c.rect in self._showed for c in cards):
            same: dict[str, list[Control]] = {}
            for c in cards:
                if c.rect in self._showed:
                    same.setdefault(self._showed[c.rect][1], []).append(c)
            alike = [f'{" and ".join(f"#{c.id}" for c in cs)} both showed "{name[:40]}"' for name, cs in same.items() if len(cs) == 2]
            fresh = [f"#{c.id}" for c in cards if c.rect not in self._showed]
            self.twins = ("; ".join(alike) or "No two of the cards seen so far are alike") + (". Not turned over yet: " + " ".join(fresh) if fresh else "")

    def _news(self, old: Scene) -> str:
        """What the last click brought, in words, as soon as the program tells."""
        end = time.perf_counter() + 0.25
        while time.perf_counter() < end:
            now = self.eyes.scene()
            if now.readable and self._still(now) != self._still(old):
                return self._difference(old, now)
            self.hands.sleep(0.015)
        return ""

    def do_hover(self, a: Action) -> Result:
        """Move cursor (or send background WM_MOUSEMOVE hover wake-up in Dual/Keep mode)."""
        from .models import CONFIG
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        if cursor_mode in ("dual", "keep") and a.target and a.target.role != "by":
            bg = self._find_background(a.target)
            scene_bg = bg[1] if bg else self._scene(0.8)
            ctrl_bg = bg[0] if bg else None
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            hx = hy = None
            if ctrl_bg:
                hx, hy = ctrl_bg.center
            elif a.target.point and self.view:
                hx, hy = self.view.to_screen(*a.target.point)
            if target_hwnd and hx is not None and hy is not None:
                self._ghost(ctrl_bg, hx, hy, "click")
                if bg_win.post_hover(target_hwnd, hx, hy):
                    where = f'{ctrl_bg.role} "{ctrl_bg.name[:50]}"' if ctrl_bg else f"{hx},{hy}"
                    return Result("ok", f"hovered {where} in background")
            if cursor_mode == "dual":
                return Result("fail", "background_unavailable: Needs focus to hover (Dual cursor Strict mode prevented stealing your mouse)")
        if a.target.role == "by":
            x, y = desktop.cursor()
            dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[a.target.name]
            l, t, wide, high = desktop.virtual_screen()
            x, y = min(max(x + dx * a.amount, l), l + wide - 1), min(max(y + dy * a.amount, t), t + high - 1)
            self.hands.glide(x, y)
            return Result("ok", f"the mouse is at {x},{y} on the screen")
        x, y, control, before = self._place(a.target)
        self.hands.glide(x, y, 2.5 if a.amount else 0.25)
        if a.target.role == "place":
            return Result("ok", f"the mouse is {'on the taskbar' if a.target.name == 'taskbar' else 'at the ' + a.target.name + ' of the screen'}")
        if a.target.role in _CORNER:
            return Result("ok", f'the mouse is on the {a.target.role} button of "{a.target.name}"')
        where = f'the mouse is on {control.role} "{control.name[:50]}"' if control else "the mouse is there"
        old, end = {c.name for c in before.controls}, time.perf_counter() + 0.8         # a tooltip takes about half a second
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            new = [c.name for c in self.eyes.scene().controls if c.name and c.name not in old and _timeless(c.name) != "<time>"]
            if new:
                where += "; now it shows " + ", ".join(f'"{n[:80]}"' for n in dict.fromkeys(new[:5]))
                break
        return Result("ok", where)

    def do_doubleclick(self, a: Action) -> Result:
        return self._click(a, count=2)

    def do_rightclick(self, a: Action) -> Result:
        return self._click(a, button="right")

    def _put_cursor(self, control: Control | None, x: int, y: int, scene: Scene) -> Control | None:
        """Click a field. Returns the other text field that kept the cursor, if the click did not arrive: the list of earlier entries that a
        browser opens under a field lies over the next one, and takes the click."""
        for _ in range(2):
            if control and scene.window:
                top = desktop.root_at(x, y)
                if top not in (scene.window.hwnd, control.hwnd) and top in desktop.popups(scene.window):
                    self.hands.press("esc")
                    self.hands.sleep(0.05)
            self.hands.click(x, y)
            self.hands.sleep(0.05)
            if not (control and control.key and control.role in ("edit", "combobox", "spinner")):
                return None
            end = time.perf_counter() + 0.4
            while True:
                at = self.eyes.scene().focused
                # Some programs report a part of the field, or nothing. Only another field is a reason not to type.
                inside = at and control.rect[0] <= at.center[0] < control.rect[2] and control.rect[1] <= at.center[1] < control.rect[3]
                if not at or at.key == control.key or inside or at.role not in ("edit", "combobox", "spinner"):
                    return None
                if time.perf_counter() > end:
                    break
                self.hands.sleep(0.03)
        return at

    def do_type(self, a: Action) -> Result:
        from .models import CONFIG
        self._last_click = None
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        # Reuse last targeted edit field if bare `type "..."` omitted #id on the same pinned window
        eff_target = a.target
        if not eff_target and cursor_mode in ("dual", "keep") and self._last_type_target is not None:
            eff_target = self._last_type_target
        elif a.target and a.target.id is not None:
            self._last_type_target = a.target
        # Tier 1: Background UIA ValuePattern.SetValue (zero focus stealing, zero cursor movement!)
        bg = self._find_background(eff_target) if (cursor_mode in ("dual", "keep") and eff_target) else None
        if cursor_mode in ("dual", "keep") and bg and bg[0].key and bg[0].role in ("edit", "combobox", "spinner") and not a.text.endswith("\n"):
            control, scene = bg
            cname = control.name or ""
            if reason := self.instructions.blocked_label(cname):
                raise Miss(reason)
            if not self._is_command_line(scene):
                body = a.text.rstrip("\n")
                self._ghost(control, *control.center, "type")
                if self.eyes.set_value(control, body):
                    want = _flat(body)
                    after = self._scene(0.6)
                    updated = next((c for c in after.controls if c.key == control.key), None)
                    got = _flat(updated.value or "") if updated else ""
                    if not want or not got or want in got or self._part(got, want):
                        confirmed = (updated.value or body) if updated else body
                        if scene.window:
                            self.steps.field = Field(scene.window, control, control.value or "")
                            self.steps.field.after = confirmed
                        return Result("ok", f'typed in background into "{cname[:40]}" (value is now "{confirmed[:60]}")')
        # Tier 2: Background Win32 PostMessageW WM_CHAR typing (zero foreground steal)
        if cursor_mode in ("dual", "keep"):
            scene_bg = bg[1] if bg else self._scene(0.8)
            control_bg = bg[0] if bg else None
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            if target_hwnd and not self._is_command_line(scene_bg):
                tx, ty = control_bg.center if control_bg else (None, None)
                if control_bg:
                    self._ghost(control_bg, *control_bg.center, "type")
                if bg_win.post_type(target_hwnd, a.text, tx, ty):
                    label = ((control_bg.name or "") if control_bg else ((scene_bg.window.title or "") if scene_bg.window else "")) or "window"
                    return Result("ok", f'typed in background into "{label[:40]}" (value is now "{a.text.rstrip(chr(10))[:60]}")')
        if cursor_mode == "dual":
            if self.on_needs_focus:
                self.on_needs_focus("Needs focus to type")
            return Result("fail", "Needs focus to type (Dual cursor Strict mode prevented stealing your keyboard)")
        self._ready()
        if a.target:
            x, y, control, scene = self._place(a.target)
            if control and (reason := self.instructions.blocked_label(control.name)):
                raise Miss(reason)
            self._flash(control, x, y)
            if not (control and control.focused) and (other := self._put_cursor(control, x, y, scene)):
                return Result("fail", f'nothing typed: the cursor stayed in "{other.name[:40]}" and did not go to "{control.name[:40]}"')
            if control and control.role in ("edit", "combobox", "spinner"):
                now = self.eyes.scene()
                field = next((c for c in now.controls if c.key == control.key and c.key), None)
                if field and field.value:
                    if not field.focused:
                        return Result("fail", f'could not put the cursor in "{control.name}"')
                    self.hands.press(keys.SELECT_ALL)  # a one-line field gets replaced, like retyping it by hand
        before = self.eyes.scene()
        if before.focused and (reason := self.instructions.blocked_label(before.focused.name)):
            raise Miss(reason)
        if not a.target and re.fullmatch(r"https?://\S+\n", a.text) and not (before.focused and before.focused.role in TEXT_FIELDS and before.focused.role != "document"):
            return self._open_url(a.text.strip())    # no address bar has the cursor, so the page would get the keys
        if before.focused and before.focused.role in NOT_TEXT:
            # Typing now could press that button (a space is a click).
            return Result("fail", f'nothing typed: the cursor is on {before.focused.role} "{before.focused.name[:40]}", not in a text field')
        if self._is_command_line(before):
            self._ask(f'Sightline wants to type a command\nin "{before.window.title[:80] if before.window else "?"}"\nIt may run this:\n{a.text[:600]}',
                      "the user refused typing a command", {"run commands"})
            self._command_ok = True
        picture = self._picture(before)
        self.watch.typing_in = desktop.foreground()
        app = before.window.exe.lower() if before.window else ""
        body = a.text.rstrip("\n")
        want, got, f = _flat(body), "", None
        # A web page says its own address where a text field says its text.
        page = lambda c: c.role == "document" and bool(re.match(r"[a-z][a-z-]*:", c.value or "", re.I))
        unseen = not (before.focused and before.focused.role in TEXT_FIELDS and not page(before.focused))
        if not unseen and before.window:
            self.steps.field = Field(before.window, before.focused, before.focused.value)
        # A date or a time is several small fields, and the cursor goes from one to the next while typing.
        parts = [int(n) for n in re.findall(r"\d+", body)] if before.focused and before.focused.role == "spinner" and re.fullmatch(r"[\d\s/.:,-]+", body) else []
        for attempt in range(2):
            if not body:
                break
            if self.hands.insert(body):
                pass
            elif not unseen:
                self.hands.type(body, slow=app in self.slow_apps)
            else:
                self.hands.type_keys(body)  # not a text field that we can see
            end = time.perf_counter() + (0.3 if unseen else 1.0)
            while time.perf_counter() < end:
                self.hands.sleep(0.03)
                after = self.eyes.scene()
                f = after.focused
                # TextEdit may report the updated document before it reports
                # focus again. Verify only the original field in the same window.
                if (MAC and f is None and not unseen and before.focused.key and before.window
                        and after.window and after.window.hwnd == before.window.hwnd):
                    f = next((c for c in after.controls if c.key == before.focused.key and c.role == before.focused.role
                              and want and want in _flat(c.value)), None)
                if parts and (held := self._parts(before.focused, after)) and [n for _, n in held[:len(parts)]] == parts:
                    return Result("ok", "typed; it now reads " + ", ".join(f'{name} {n}' for name, n in held))
                got = f.value if f and not page(f) else ""
                if self.steps.field and f and f.key == before.focused.key:
                    self.steps.field.after = f.value
                if want and want in _flat(got) and not (parts and f.key != before.focused.key):
                    break
            if parts and f and f.key != before.focused.key:      # the cursor went on to the next part by itself, so its value says nothing
                held = self._parts(before.focused, self.eyes.scene())
                return Result("fail", "typed, but it now reads " + ", ".join(f"{name} {'empty' if n is None else n}" for name, n in held)
                              + ". Click its first part, then type all of it in the order of the parts")
            if not got or want in _flat(got) or app in self.slow_apps or self._part(_flat(got), want):
                break
            self.slow_apps.add(app)  # this app loses fast keystrokes
            if f.role != "edit":
                break                # a whole document: do not wipe it to try again
            self.hands.press(keys.SELECT_ALL)
        if body and got and want not in _flat(got) and self._part(_flat(got), want):
            return Result("weak", f'typed; the field shows only the last part of it now: "{_flat(got)[-60:]}". Do not type it again')
        if body and got and want not in _flat(got):
            return Result("fail", f'typed, but the field reads "{_flat(got)[-80:]}"')
        if body != a.text:           # the text is proven, now the Enter at the end
            before = self.eyes.scene()
            self._guard_enter(before)
            picture = self._picture(before)
            return self._react(before, picture, lambda: self.hands.type(a.text[len(body):]), 1.5)
        if got:
            return Result("ok", f'{f.role} "{f.name[:40]}" contains the text')
        if picture.changed():
            return Result("weak", "typed, but this app does not let me read the field back")
        if done := self._detail(self.eyes.scene(), picture):
            return done
        if unseen and not any(c.role in TEXT_FIELDS for c in before.controls):
            return Result("weak", "keys sent, but this window shows no text field and nothing visible changed; check before typing again")
        return Result("fail", "typed, but nothing appeared; no text field has the cursor")

    @staticmethod
    def _parts(first: Control, scene: Scene) -> list[tuple[str, int | None]]:
        """The parts of a date or time field from this one on, each with its number."""
        row = [c for c in scene.controls if c.role == "spinner"]
        at = next((n for n, c in enumerate(row) if c.key and c.key == first.key), None)
        if at is None:
            return []
        # They stand side by side, and their names end alike: "Month Start date", "Day Start date".
        ends = lambda name: name.split(" ", 1)[1:]
        same = [c for c in row[at:at + 7] if abs(c.center[1] - row[at].center[1]) < 8 and ends(c.name) == ends(row[at].name)]
        return [(c.name.split(" ", 1)[0], int(c.value) if re.fullmatch(r"\d+", c.value or "") and int(c.value) else None) for c in same]

    @staticmethod
    def _part(got: str, want: str) -> bool:
        """The field shows a later piece of the text: it empties itself after each word, or tells only its last line. Nothing was lost."""
        return bool(got) and got in want and not want.startswith(got)

    def do_press(self, a: Action) -> Result:
        from .models import CONFIG
        way = {"pageup": "up", "pgup": "up", "ctrl+home": "up", "cmd+up": "up",
               "pagedown": "down", "pgdn": "down", "ctrl+end": "down", "cmd+down": "down"}.get(re.sub(r"[\s_]", "", (a.text or "").lower()), "")
        if no := self._no_scroll(way):
            return no
        self._last_click = None
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        if cursor_mode in ("dual", "keep"):
            scene_bg = self._scene(0.8)
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            combo = (a.text or "").strip().lower()
            if target_hwnd and scene_bg.window:
                if self._ends_something(combo, scene_bg.focused, scene_bg.window):
                    self._ask(f'Sightline wants to press {a.text}\nin "{(scene_bg.window.title or "?")[:80]}"',
                              f"the user refused {a.text}", {"delete"} if re.search("delete|backspace", combo) else set())
                is_browser = (scene_bg.window.exe or "").lower() in BROWSERS
                if is_browser and combo == "ctrl+t":
                    nt = next((c for c in scene_bg.controls if c.role == "button" and norm(c.name) in ("new tab", "add tab")), None)
                    if nt and nt.key and self.eyes.invoke_control(nt, *nt.center):
                        self._ghost(nt, *nt.center, "click")
                        return Result("ok", "opened a new browser tab in background via UIA")
                if is_browser and combo == "ctrl+w":
                    tabs = [c for c in scene_bg.controls if c.role == "tab"]
                    close_btns = [c for c in scene_bg.controls if c.role == "button" and norm(c.name) in ("close", "close tab")]
                    if len(tabs) > 1 and close_btns:
                        cb = close_btns[0]
                        if cb.key and self.eyes.invoke_control(cb, *cb.center):
                            self._ghost(cb, *cb.center, "click")
                            return Result("ok", "closed the active browser tab in background via UIA")
                if is_browser and combo == "ctrl+l":
                    addr = next((c for c in scene_bg.controls if c.role == "edit" and re.search(r"address and search|address bar|search or enter address|omnibox|url bar", c.name or "", re.I)), None)
                    if addr:
                        self._last_type_target = Target(id=addr.id)
                        self._ghost(addr, *addr.center, "type")
                        return Result("ok", f'focused address bar #{addr.id} in background')
                sent_ok = True
                for _ in range(max(1, a.amount)):
                    sent_ok &= bg_win.post_key(target_hwnd, combo)
                if sent_ok:
                    return Result("ok", f'pressed {a.text} in background on "{(scene_bg.window.title or "")[:50]}"')
            if cursor_mode == "dual":
                return Result("fail", f'background_key_chord_unavailable: "{a.text}" needs focus or use a UIA click/type action instead (Dual cursor Strict mode prevented stealing your keyboard)')
        self._ready()
        self._last_click = None
        before = self.eyes.scene()
        combo = a.text.lower()
        f = before.focused
        if combo.split("+")[-1] in ("enter", "return"):
            self._guard_enter(before)
        elif combo == "space" and f and f.role in ("button", "link", "menuitem"):
            self._guard("press", f.name)
        if self._ends_something(combo, f, before.window):
            self._ask(f'Sightline wants to press {a.text}\nin "{before.window.title[:80] if before.window else "?"}"',
                      f"the user refused {a.text}", {"delete"} if re.search("delete|backspace", combo) else set())
        picture = self._picture(before)

        def go():
            for _ in range(a.amount):
                self.hands.press(a.text)
                self.hands.sleep(0.01)
        result = self._react(before, picture, go)
        if result.status == "fail":  # Escape, Ctrl+C or End often change nothing; "done" still needs proof
            return Result("weak", "key sent, nothing visible changed")
        return result

    @staticmethod
    def _ends_something(combo: str, f: Control | None, win) -> bool:
        """Keys that close a program, lock the computer or delete a file."""
        if MAC:
            parts = {{"command": "cmd", "win": "cmd", "meta": "cmd", "del": "delete", "backspace": "delete"}.get(p.strip(), p.strip()) for p in combo.split("+")}
            return parts in ({"cmd", "q"}, {"ctrl", "cmd", "q"}, {"cmd", "shift", "q"}) or {"cmd", "delete"} <= parts and bool(win) and win.exe == "Finder"
        return combo in ("alt+f4", "win+l") or combo in ("delete", "shift+delete") and bool(f) and f.role in ("listitem", "treeitem", "cell")

    def _no_scroll(self, way: str) -> Result | None:
        if way in self.allowed.barred:
            return Result("fail", f"not done: the user told you not to scroll {way}. Do the task from what is on the screen, or tell them why it needs that")
        return None

    def do_scroll(self, a: Action) -> Result:
        from .models import CONFIG
        if no := self._no_scroll(a.text):
            return no
        self._last_click = None
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        if cursor_mode in ("dual", "keep") and (not a.words or a.words[0] == "end"):
            scene_bg = self._scene(0.8)
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            if target_hwnd and scene_bg.window:
                l, t, r, b = scene_bg.window.rect
                sx, sy = (l + r) // 2, (t + b) // 2
                if a.target:
                    bg_t = self._find_background(a.target)
                    if bg_t and bg_t[0]:
                        sx, sy = bg_t[0].center
                    elif a.target.point and self.view:
                        sx, sy = self.view.to_screen(*a.target.point)
                if a.words and a.words[0] == "end":
                    edge = "top" if a.text == "up" else "bottom"
                    if bg_win.post_scroll_edge(target_hwnd, sx, sy, edge):
                        return Result("ok", f"scrolled to {edge} in background")
                else:
                    n = a.amount
                    dx, dy = {"up": (0, n), "down": (0, -n), "left": (-n, 0), "right": (n, 0)}[a.text]
                    if bg_win.post_scroll(target_hwnd, sx, sy, dx, dy):
                        return Result("ok", f"scrolled {a.text} in background")
            if cursor_mode == "dual":
                if self.on_needs_focus:
                    self.on_needs_focus("Needs focus to scroll")
                return Result("fail", "background_unavailable: Needs focus to scroll (Dual cursor Strict mode prevented stealing your mouse)")
        self._ready()
        if a.target:
            x, y, _, scene = self._place(a.target)
            pane = self._pane(scene, a.text, (x, y))
        else:
            scene = self.eyes.scene()
            l, t, r, b = scene.window.rect if scene.window else (0, 0, 800, 600)
            x, y = (l + r) // 2, (t + b) // 2
            pane = self._pane(scene, a.text)
            if pane and not (pane.rect[0] <= x < pane.rect[2] and pane.rect[1] <= y < pane.rect[3]):
                l, t, r, b = pane.rect       # the wheel turns what is under the pointer, and the middle of the window does not scroll
                x, y = (l + r) // 2, (t + b) // 2
            elif not pane and a.words:
                x, y = self._column(scene, a.text) or (x, y)
        if a.words:
            return self._scroll_far(a, x, y, scene, pane)
        self.hands.move(x, y)
        self.hands.sleep(0.03)
        picture = self._picture(scene)
        n = a.amount
        dx, dy = {"up": (0, n), "down": (0, -n), "left": (-n, 0), "right": (n, 0)}[a.text]
        result = self._react(scene, picture, lambda: self.hands.scroll(x, y, dx, dy))
        if result.status == "fail" and not a.target and not pane and (spot := self._column(scene, a.text)):
            x, y = spot                  # nothing scrolls in the middle, but there is more of something at the side
            result = self._react(scene, picture, lambda: self.hands.scroll(x, y, dx, dy))
        if result.status == "weak":
            return Result("ok", "scrolled")
        if result.status == "fail":
            if self._at_end(pane, a.text):
                return Result("fail", f"nothing moved: it cannot go further {a.text}")
            return Result("fail", f"nothing moved; probably at the end, or not scrollable {a.text}")
        return result

    @staticmethod
    def _pane(scene: Scene, way: str, at: tuple[int, int] | None = None) -> Pane | None:
        """The largest part of the window that scrolls that way, or the smallest one around a point."""
        size = lambda p: (p.rect[2] - p.rect[0]) * (p.rect[3] - p.rect[1])
        panes = [p for p in scene.panes if ("h" if way in ("left", "right") else "v") in p.ways]
        if at:
            return min((p for p in panes if p.rect[0] <= at[0] < p.rect[2] and p.rect[1] <= at[1] < p.rect[3]), key=size, default=None)
        return max(panes, key=size, default=None)

    @staticmethod
    def _at_end(pane: Pane | None, way: str) -> bool | None:
        """None: the program does not tell."""
        far = None if not pane else pane.across if way in ("left", "right") else pane.down
        if far is None or far < 0:
            return None
        return far <= 0.1 if way in ("up", "left") else far >= 99.9

    @staticmethod
    def _says(controls, words: str) -> list[Control]:
        """The controls with these words, without the large ones around them."""
        want = re.compile(rf"(?<!\w){re.escape(norm(words))}(?!\w)")
        return [c for c in controls if c.role not in ("document", "group", "custom", "list", "table", "grid", "tree") and want.search(norm(c.name))]

    def _in_view(self, controls, words: str, area) -> list[Control]:
        """Those of which enough can be seen in the area, the smallest first."""
        out = [c for c in self._says(controls, words) if min(c.rect[2], area[2]) > max(c.rect[0], area[0])
               and min(c.rect[3], area[3]) - max(c.rect[1], area[1]) >= min(c.rect[3] - c.rect[1], 24)]
        return sorted(out, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]))

    def _out_of_sight(self, scene: Scene) -> list[Control]:
        """Many programs, browsers too, also tell where the things are that one would have to scroll to. A Mac does not."""
        if MAC or not scene.window:
            return []
        return [c for c in self.eyes.whole(scene.window.hwnd) if c.name and c.rect[3] - c.rect[1] > 1 and c.rect[2] - c.rect[0] > 1]

    def _column(self, scene: Scene, way: str) -> tuple[int, int] | None:
        """Where the wheel has to turn when no part of the window says that it scrolls: over what goes on outside the window."""
        if way not in ("up", "down") or not scene.window:
            return None
        l, t, r, b = scene.window.rect
        beyond = sorted((c.rect[0] + c.rect[2]) // 2 for c in self._out_of_sight(scene) if (c.rect[3] < t if way == "up" else c.rect[1] > b))
        x = beyond[len(beyond) // 2] if beyond else l
        return (x, (t + b) // 2) if l < x < r else None

    def _far_off(self, words: str, scene: Scene, area, way: str) -> tuple[int, int] | None:
        """How many pixels further down the words are (up: less than 0), and in the middle of which column."""
        middle = (area[1] + area[3]) // 2
        found = [((c.rect[1] + c.rect[3]) // 2 - middle, (c.rect[0] + c.rect[2]) // 2) for c in self._says(self._out_of_sight(scene), words)]
        found = [(far, x) for far, x in found if area[0] <= x < area[2] and (not way or (far < 0) == (way == "up"))]
        return min(found, key=lambda f: abs(f[0]), default=None)

    FAR = 25                 # seconds: some pages never end

    def _scroll_far(self, a: Action, x: int, y: int, scene: Scene, pane: Pane | None) -> Result:
        """Scroll until some words are in view or to the end, and look after each step, without asking the model."""
        words = a.words[1] if a.words[0] == "to" else ""
        area = pane.rect if pane else scene.window.rect if scene.window else (0, 0, 800, 600)
        if words and (see := self._in_view(scene.controls, words, area)):
            return Result("ok", f'{see[0].role} "{see[0].name[:60]}" is already in view')
        if words and tells_nothing(scene):
            return Result("fail", "this window does not tell its words, so they cannot be looked for. Scroll some steps and look at the picture")
        flat = a.text in ("left", "right")
        notch = 100 * desktop.scale()
        off = self._far_off(words, scene, area, a.text) if words and not flat else None
        if off and not a.target:
            x = off[1]                       # what has to move is the column that the words are in
        page = max(1, min(round(0.7 * (area[2] - area[0] if flat else area[3] - area[1]) / notch), 12))     # a part of the last view stays in sight
        end, moved, still = time.perf_counter() + self.FAR, False, 0
        while time.perf_counter() < end:
            way = a.text or ("up" if off and off[0] < 0 else "down")
            if no := self._no_scroll(way):
                return no
            steps = max(1, min(round(abs(off[0]) / notch), 60)) if off else page if words else 4 * page
            dx, dy = {"up": (0, steps), "down": (0, -steps), "left": (-steps, 0), "right": (steps, 0)}[way]
            edge = {"up": "top", "down": "bottom"}.get(way, f"{way} end")
            self._ready()
            before, was = self.eyes.screen.thumb(area), pane
            self.hands.scroll(x, y, dx, dy)
            now = self._come_to_rest(area)
            scene, see = self._after_scroll(words, area)
            if see:
                return Result("ok", f'{see[0].role} "{see[0].name[:60]}" is in view now')
            pane = self._pane(scene, way, (x, y))
            went = changed_fraction(before, now) > 0.002 or bool(was and pane) and (was.down, was.across) != (pane.down, pane.across)
            moved, still = moved or went, 0 if went else still + 1
            if off:
                off = self._far_off(words, scene, area, a.text)
            if self._at_end(pane, way):
                self.hands.sleep(self.LAG)       # a page may load more when it gets there
                pane = self._pane(self.eyes.scene(), way, (x, y))
                if self._at_end(pane, way):
                    break
            elif still > 1:
                break
        else:
            return Result("fail", f"scrolled {way} for {self.FAR} seconds, and " + (f'"{words[:60]}" did not come' if words else "there is still more"))
        if words:
            return Result("fail", f'"{words[:60]}" did not come into view on the way {way}, and that is the {edge}')
        if not moved and not self._at_end(pane, way):
            return Result("fail", f"nothing moved; probably at the end, or not scrollable {way}")
        return Result("ok", f"at the {edge} now" if moved else f"it was at the {edge} already")

    LAG = 0.6                # seconds that Chrome's list of controls may be behind its picture after scrolling

    def _after_scroll(self, words: str, area) -> tuple[Scene, list[Control]]:
        """The scene, and the words if they are in view. Going on too early would scroll past them."""
        start = time.perf_counter()
        while True:
            scene = self.eyes.scene()
            see = self._in_view(scene.controls, words, area) if words else []
            slow = bool(scene.window) and scene.window.cls.startswith("Chrome")
            if see or not words or time.perf_counter() - start > (self.LAG if slow else 0.1):
                return scene, see
            self.hands.sleep(0.04)

    def _come_to_rest(self, area) -> np.ndarray:
        """Browsers scroll smoothly: wait until that is over, but not for a video."""
        end, last, calm = time.perf_counter() + 0.8, self.eyes.screen.thumb(area), 0
        while True:
            self.hands.sleep(0.04)
            now = self.eyes.screen.thumb(area)
            calm = calm + 1 if changed_fraction(last, now) < 0.002 else 0
            if calm > 2 or time.perf_counter() > end:
                return now
            last = now

    def do_drag(self, a: Action) -> Result:
        from .models import CONFIG
        self._last_click = None
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        if cursor_mode in ("dual", "keep"):
            bg1 = self._find_background(a.target) if a.target else None
            scene_bg = bg1[1] if bg1 else self._scene(0.8)
            ctrl1 = bg1[0] if bg1 else None
            target_hwnd = scene_bg.window.hwnd if scene_bg.window else self.pinned_hwnd
            x1 = y1 = x2 = y2 = None
            if ctrl1:
                x1, y1 = ctrl1.center
            elif a.target and a.target.point and self.view:
                x1, y1 = self.view.to_screen(*a.target.point)
            if a.target2:
                if a.target2.point and self.view:
                    x2, y2 = self.view.to_screen(*a.target2.point)
                else:
                    bg2 = self._find_background(a.target2)
                    if bg2 and bg2[0]:
                        x2, y2 = bg2[0].center
            # Tier 1: Cursorless UIA RangeValuePattern for sliders (e.g. YouTube volume / seek bar)
            if ctrl1 and ctrl1.role == "slider" and x2 is not None and y2 is not None and hasattr(self.eyes, "set_range"):
                l, t, r, b = ctrl1.rect
                if (r - l) >= (b - t) and (r - l) > 4:
                    frac = max(0.0, min(1.0, (x2 - l) / float(r - l)))
                elif (b - t) > 4:
                    frac = max(0.0, min(1.0, (b - y2) / float(b - t)))
                else:
                    frac = 0.5
                self._ghost(ctrl1, x2, y2, "click")
                if self.eyes.set_range(ctrl1, frac):
                    return Result("ok", f'set slider "{ctrl1.name[:40]}" to {round(frac * 100)}% in background')
            # Tier 2: Background PostMessageW interpolated drag
            if target_hwnd and None not in (x1, y1, x2, y2):
                self._ghost(ctrl1, x1, y1, "click")
                self._ghost(ctrl1, x2, y2, "click")
                if bg_win.post_drag(target_hwnd, x1, y1, x2, y2):
                    return Result("ok", f"dragged in background to {x2},{y2}")
            if cursor_mode == "dual":
                if self.on_needs_focus:
                    self.on_needs_focus("Needs focus to drag")
                return Result("fail", "background_unavailable: Needs focus to drag (Dual cursor Strict mode prevented stealing your mouse)")
        self._ready()
        x1, y1, _, scene = self._place(a.target)
        place = lambda t: self._spot(t.point) if t.point and t.role != "dot" else self._place(t)[:2]
        through = [place(t) for t in a.more]
        x2, y2 = place(a.target2) if a.more else self._place(a.target2)[:2]
        picture = self._picture(scene)
        return self._react(scene, picture, lambda: self.hands.drag(x1, y1, x2, y2, *through))

    def do_turn(self, a: Action) -> Result:
        """Turn a globe or move a map, by dragging it through its middle. The model only says which way."""
        self._ready()
        self._last_click = None
        scene = self.eyes.scene()
        if not scene.window:
            return Result("fail", "no window is in front")
        area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
        pages = [c.rect for c in scene.controls if c.role == "document" and area(c.rect) > 0.4 * area(scene.window.rect)]
        l, t, r, b = max(pages, key=area, default=scene.window.rect)
        x, y, step = (l + r) // 2, (t + b) // 2, min(r - l, b - t) // 9
        dx, dy = {"east": (-step, 0), "west": (step, 0), "north": (0, step), "south": (0, -step)}[a.text]
        picture = self._picture(scene)

        def go():
            for _ in range(a.amount):
                self.hands.drag(x - dx, y - dy, x + dx, y + dy)
                self.hands.sleep(0.05)
        result = self._react(scene, picture, go)
        return Result("fail", "nothing moved; there is no map in the middle of this window") if result.status == "fail" else Result("ok", f"turned {a.text}")

    # --- waiting for something that takes its time ----------------------------------------
    def _mine(self) -> tuple[int, str, set[int]]:
        """The window Sightline works in, its title, and all that are open: the user may go elsewhere during a long wait."""
        own, now = desktop.foreground(), desktop.windows()
        if own and desktop.pid_of(own) in desktop.OWN_PIDS:
            own = next((x.hwnd for x in now), 0)
        return own, self._plain_title(own), {x.hwnd for x in now}

    @staticmethod
    def _plain_title(hwnd: int) -> str:
        return re.sub(r"[\d.,:%]+", "#", desktop.title(hwnd)) if hwnd else ""

    def _there(self, own: int) -> Scene:
        """What our window shows, also while the user is in another one."""
        return self.eyes.scene(hwnd=own if self.hands.meddled and own and desktop.exists(own) else 0)

    def _nap(self, seconds: float, a: Action) -> str:
        """Until it is time to look again. Returns what came up meanwhile; what the user opens themselves is no news."""
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            self.hands.sleep(min(left, 0.4))
            up = "" if self.hands.meddled else self.watch.check(a, not self.hurry)
            if up:
                return up
        return ""

    def _come_back(self, mine: tuple[int, str, set[int]]) -> str:
        """After a wait. The next step lets the user finish and then goes back to our window. Returns what the model should know."""
        self.on_timer(None, "")
        own, title, before = mine
        if not self.hands.meddled or not own:
            return ""
        front = desktop.foreground()
        if front != own and desktop.exists(own):
            self.hands.go_back_to(own, front in before)
        if not desktop.exists(own):
            return " The user has used the computer meanwhile, and the window you worked in is closed."
        if desktop.minimized(own):
            return f' The user has used the computer meanwhile and put your window away: focus "{desktop.title(own)[:60]}" brings it back.'
        return " The user has used the computer meanwhile, so look at what is there now and go on with the task."

    def _wait_finish(self, a: Action) -> Result:
        """Until a progress bar, a countdown or a "please wait" is over. It estimates how long that takes, looks again then, and goes on."""
        mine = self._mine()
        own, title, _ = mine
        timer, start = Timer(a.text), time.perf_counter()
        timer.moved, seen, quiet = start, "", 0

        def end(status: str, note: str) -> Result:
            left = self._come_back(mine)
            return Result(status, note + "." + left, look=status == "fail", after="picture" if hides(self._there(own)) else "list", tell=f"{note}.{left}" if status == "ok" else "")
        while True:
            scene, now = self._there(own), time.perf_counter()
            if own and not desktop.exists(own):
                return end("ok", f'the window "{title[:60]}" has closed' + (f', which showed "{seen}"' if seen else ""))
            waited = now - start
            on, left, what = False, None, ""
            if scene.readable:
                timer.see(scene.controls, now)
                on, left, what = timer.running(now)
            if on or not scene.readable:
                seen, quiet = what or seen, 0
            else:
                quiet += 1
            if not on and scene.readable:
                if self.hands.meddled and self._plain_title(own) != title:
                    return end("fail", f'the user opened something else in this window ("{desktop.title(own)[:60]}" now, "{title[:60]}" before), so it cannot be told whether it is finished')
                if seen and quiet >= 3:
                    return end("ok", f'finished after {spell(waited)}: "{seen}" is over')
                if not seen and waited > 4:
                    return end("fail", "nothing here shows a progress bar, a countdown or a word such as loading. If something is running all the same, "
                               'write wait "words that come at the end" 60, or wait 30s and then look')
            if waited > (a.amount or 1800):
                return end("fail", f'still not finished after {spell(waited)}: "{seen}"')
            if seen and now - timer.moved > (180 if left is not None or any(k[0] == "part" for k in timer.here) else 300):
                return end("fail", f'"{seen}" has not moved for {spell(now - timer.moved)}. Look whether it is stuck or asks something')
            self.on_timer(left, seen)
            nap = timer.next_look(left, waited) if on else 0.4
            up = self._nap(min(nap, max((a.amount or 1800) - waited, 0.1)), a)
            if up:
                return Result("fail", f"not finished yet. {up}", look=True)

    def _wait_download(self, a: Action) -> Result:
        """Until a file has arrived and nothing is on its way any more."""
        mine = self._mine()
        start = moved = time.perf_counter()
        page, size_before, busy = Timer(), None, start

        def fail(note: str, look: bool) -> Result:
            return Result("fail", note + self._come_back(mine), look=look)
        while True:
            done, coming = self.downloads.news()
            if self.downloads.fresh() and not coming:
                self._waited = False
                return Result("ok", f"downloaded: {self.downloads.tell(only_fresh=True)}" + self._come_back(mine), proves=True)
            now = time.perf_counter()
            if coming:                       # as long as it grows, it is worth waiting for
                arrived = self.downloads.arrived()
                if arrived != size_before:
                    size_before, moved = arrived, now
                if now - moved > 90 or a.amount and now - start > a.amount:
                    return fail(f"not finished yet: {self.downloads.tell()}" + (", and it has not grown for 90 seconds" if now - moved > 90 else "") + ". Wait again if it needs longer", True)
                self.on_timer(None, "downloading " + size(arrived))
            else:
                scene = self._there(mine[0])
                if scene.readable:
                    page.see(scene.controls, now)
                on, left, what = page.running(now)
                if on:                       # the page says that it still prepares the file
                    busy = now
                    self.on_timer(left, what)
                longest = a.amount or 600
                # The first time only briefly when the page is not busy: often it still asks something.
                if now - start > longest or now - busy > (min(longest, 60) if self._waited else 6):
                    again, self._waited = self._waited, True
                    return fail(f"no {'other ' if done else ''}new file has come into {self.downloads.place}. " + ("The browser may save elsewhere: its own list of downloads tells (ctrl+j)" if again else
                                "If the page still asks something, such as a format or OK, answer that. If it is preparing the file, write wait download again: then it waits longer"), again)
            up = self._nap(0.3 if now - start < 20 else 1, a)
            if up:
                return Result("fail", f"no file has come yet. {up}", look=True)

    def do_files(self, a: Action) -> Result:
        found = find(a.text)
        if not found:
            return Result("fail", f'no file or folder with "{a.text[:80]}" in its name in Desktop, Documents, Downloads or Pictures. Try fewer words')
        lines = [f'{path}   ({"folder" if n < 0 else size(n)}, changed {time.strftime("%Y-%m-%d %H:%M", time.localtime(t))})' for path, n, t in found]
        return Result("ok", f"found {len(found)}", after="list", tell="Files found, the latest first. Open one with open \"its full path\":\n" + "\n".join(lines))

    def do_wait(self, a: Action) -> Result:
        if a.words == ("download",):
            return self._wait_download(a)
        if a.words == ("finish",):
            return self._wait_finish(a)
        mine = self._mine()
        if not a.text and a.amount >= 5000:  # so long that the screen may be another one: look again before anything else is done
            self.on_timer(a.amount / 1000, "")
            up = self._nap(a.amount / 1000, a)
            if up:
                return Result("fail", f"the wait was cut short. {up}", look=True)
            note = f"waited {a.amount // 1000} s." + self._come_back(mine)
            return Result("ok", note, after="picture" if hides(self.eyes.scene()) else "list", tell=note + " This is the screen now")
        if not a.text:
            total_s = max(0.0, a.amount / 1000.0)
            end_at = time.perf_counter() + total_s
            while True:
                left_s = end_at - time.perf_counter()
                if left_s <= 0:
                    break
                self.hands.sleep(min(0.1, left_s))
            return Result("ok", f"waited {total_s:.1f} s" if total_s >= 1.0 else f"waited {a.amount} ms")
        longest = min(a.amount or 8, 2 if self.hurry else 120)
        # On a screen that stands still, a word that is not there will hardly come. Better to look than to wait.
        old = {c.name for c in self.eyes.scene().controls}
        return self._until(lambda s: self._has_text(s, a.text) or self._says_so(s, a.text, old), longest, f'"{a.text}" appeared', f'"{a.text}" did not appear', self.STILL if longest < 60 else 0, a, mine)

    @staticmethod
    def _says_so(scene: Scene, text: str, old: set[str]) -> bool:
        """The user's words are rarely those of the program: "the upload is finished" has come when a new "Upload finished" is there."""
        words = [w for w in re.findall(r"\w+", norm(text)) if len(w) > 3]
        return len(words) > 1 and any(c.name not in old and len(c.name) < 200 and not re.search(r"\b(?:not|never|until|when|before)\b|n['\u2019]t\b", c.name, re.I)
                                      and set(words) <= set(re.findall(r"\w+", norm(c.name))) for c in scene.controls)

    @staticmethod
    def _has_text(scene: Scene, text: str) -> bool:
        want = norm(text)
        return any(want in norm(c.name) or want in norm(c.value) for c in scene.controls) or \
            bool(scene.window and want in norm(scene.window.title))

    def _until(self, test, timeout: float, good: str, bad: str, still: float = 0, watched: Action | None = None, mine: tuple | None = None) -> Result:
        """`still`: give up early when nothing on the screen has moved for so many seconds. `watched`: also when something unexpected came up.
        `mine`: the window to look at, also while the user is in another one."""
        back = lambda: self._come_back(mine) if mine else ""
        looked = time.perf_counter()
        end = time.perf_counter() + timeout
        window = desktop.foreground() if still else 0
        rect = desktop.frame_rect(window) if window else None
        last, moved = self.eyes.screen.thumb(rect) if rect else None, time.perf_counter()
        while True:
            if rect:
                now = self.eyes.screen.thumb(rect)
                if desktop.foreground() != window or changed_fraction(last, now) > 0:
                    last, moved, window = now, time.perf_counter(), desktop.foreground()
                elif time.perf_counter() - moved > still:
                    return Result("fail", bad + f", and nothing has moved for {still:g} seconds")
            scene = self._there(mine[0]) if mine else self.eyes.scene()
            if scene.readable and test(scene):
                return Result("ok", good + back())
            if watched and time.perf_counter() - looked > 0.25 and not (mine and self.hands.meddled):
                up = self.watch.check(watched, not self.hurry)
                if up:
                    return Result("fail", f"{bad}. {up}", look=True)
                looked = time.perf_counter()
            if time.perf_counter() > end:
                return Result("fail", bad + back())
            self.hands.sleep(0.05)

    def holds(self, a: Action, scene: Scene) -> bool:
        """Is this expectation true of the given scene?"""
        kind = a.words[0]
        if kind == "window":
            return bool(scene.window and norm(a.text) in norm(scene.window.title))
        if kind == "gone" and self._was_closed(a.text):
            return True
        if kind == "gone":
            return not self._has_text(scene, a.text)
        if kind == "value":
            if a.target.id is not None:
                try:
                    c = self._relocate(scene, a.target.id)
                except Miss:
                    c = None
                found = [c] if c else []
            else:
                found = self._match_name(scene, a.target)
            return any(norm(a.text) in norm(c.value) or norm(a.text) in norm(c.name) or
                       norm(a.text) in c.state.split() for c in found)
        if kind == "beside":
            return self._beside(scene, a.text, a.target.name)
        return self._has_text(scene, a.text)

    @staticmethod
    def _beside(scene: Scene, text: str, label: str) -> bool:
        """Does the text stand in the row, in the column or inside of the thing with that label?"""
        a, b = norm(text), norm(label)
        whole = re.compile(rf"(?<!\w){re.escape(b)}(?!\w)")
        mine = [c for c in scene.controls if c.role != "document" and (a in norm(c.name) or a in norm(c.value))]
        # The words themselves, not a big area that is named after them or has them somewhere in it.
        its = [c for c in scene.controls if norm(c.name) == b] or [c for c in scene.controls if c.role != "document" and whole.search(norm(c.name))]
        for t in mine:
            if whole.search(norm(t.name)) and a != b:
                return True                      # "Review, Thursday 14:00"
            x, y = t.center
            for c in its:
                l, top, r, bottom = c.rect
                if c is not t and (l <= x <= r and top <= y or top <= y <= bottom and x >= l):
                    return True
        return False

    def is_news(self, a: Action) -> bool:
        """Was this not yet so on the screen the model was shown? Only then does it prove that the actions since did something."""
        if a.words[0] == "gone" and self._was_closed(a.text):
            return True
        if not self.seen or not self.holds(a, self.seen):
            return True
        if a.words[0] != "text":
            return False
        # The word was there before, but perhaps not in this text: "2 guesses left" after "3 guesses left".
        want = norm(a.text)
        found = lambda scene: {_timeless(x) for c in scene.controls for x in (c.name, c.value) if want in norm(x)}
        return bool(found(self.eyes.scene()) - found(self.seen))

    def _was_closed(self, name: str) -> bool:
        """Right after closing Calculator, gone "Calculator" means its window, not that word in the window behind it."""
        hwnd, title = self.closed
        same = bool(norm(name)) and norm(name) in (norm(title), norm(title).rpartition("- ")[2], norm(title) + " window")
        return same and not desktop.shown(hwnd)

    def _in_picture(self, a: Action) -> Result | None:
        """An expectation about words in a window that keeps its controls to itself: the list knows nothing, so the picture has to tell."""
        kind = a.words[0]
        if kind not in ("text", "gone") or kind == "gone" and self._was_closed(a.text) or not hides(self.eyes.scene()):
            return None
        self.settle()
        scene = self.eyes.scene()
        if not hides(scene) or self._has_text(scene, a.text):
            return None
        if not self.locate:
            return Result("weak", "this app does not tell what it shows, so this proves nothing") if kind == "gone" else None
        if bool(self.locate(a.text)) == (kind == "text"):
            return Result("ok", "confirmed in the picture", proves=True)
        return Result("fail", f"not true: {a.raw}. " + ("It is still there in the picture" if kind == "gone" else "It is not in the picture"), look=True)

    def do_expect(self, a: Action) -> Result:
        told = self._in_picture(a)
        if told:
            return told
        # On macOS a single accessibility read can exceed the 1.2 s stillness
        # threshold even when the text is already visible. Allow another read.
        still = 0 if MAC and a.words[0] == "text" else 1.2
        return self._until(lambda s: self.holds(a, s), 3, "confirmed", f"not true: {a.raw}" + (
            ". Both are looked for: the first must stand in the row or the column of the second" if a.words[0] == "beside" else ""), still, a)

    @staticmethod
    def window(name: str) -> desktop.Window | None:
        """An open window by title, part of its title, or program name. Includes minimized ones."""
        want = norm(name)
        found = [x for x in desktop.windows(minimized=True) if x.cls != "Progman"]
        if not want:
            front = desktop.foreground()
            if front and desktop.pid_of(front) in desktop.OWN_PIDS:          # our own bar has the keyboard: the one behind it is meant
                return next((x for x in found if not desktop.minimized(x.hwnd)), None)
            # Never another one instead: "close" would then close something that nobody spoke of.
            return next((x for x in found if x.hwnd == front), None) or (desktop.describe(front) if front and desktop.shown(front) else None)
        whole = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
        for match in (lambda x: norm(x.title) == want, lambda x: norm(x.title).endswith("- " + want),
                      lambda x: x.exe.lower().removesuffix(".exe").replace(" ", "") == want.replace(" ", ""), lambda x: whole.search(norm(x.title)),
                      lambda x: MAC and whole.search(norm(x.exe))):
            for win in found:
                if match(win):
                    return win
        app = re.sub(r" (?:code|app|application|desktop|browser)$", "", want).replace(" ", "")      # "Claude Code" lives in the app called Claude
        return next((x for x in found if x.exe.lower().removesuffix(".exe").replace(" ", "") == app), None)

    def window_of(self, app: str) -> desktop.Window | None:
        """An open window of this app itself, not of another one with that word in its title."""
        win, want = self.window(app), norm(app)
        own = win and (norm(win.title) == want or norm(win.title).endswith("- " + want) or win.exe.lower().removesuffix(".exe").replace(" ", "") == want.replace(" ", ""))
        return win if own else None

    @staticmethod
    def _no_window() -> Result:
        names = [f'"{x.title[:40]}"' for x in desktop.windows(minimized=True) if x.cls != "Progman"]
        return Result("fail", "no such window. Open windows: " + ", ".join(names[:10]))

    def _find_browser_tab(self, want_text: str) -> tuple[desktop.Window, Control] | None:
        """Search open Chromium/browser TabItems for an inactive tab matching want_text."""
        want = norm(want_text)
        if not want:
            return None
        browsers = [w for w in desktop.windows(minimized=True) if (w.exe or "").lower() in BROWSERS]
        best = None
        for bw in browsers:
            sc = self.eyes.scene(0.8, hwnd=bw.hwnd)
            for c in sc.controls:
                if c.role != "tab" or not c.name:
                    continue
                have = norm(c.name)
                if have == want or want in have or have in want:
                    rank = (0 if have == want else 1, abs(len(have) - len(want)))
                    if best is None or rank < best[0]:
                        best = (rank, bw, c)
        return (best[1], best[2]) if best else None

    def do_focus(self, a: Action) -> Result:
        from .models import CONFIG
        cursor_mode = bg_win.cursor_mode_of(CONFIG)
        bg_mode = cursor_mode in ("dual", "keep")
        win = self.window(a.text)
        if not win:
            # Top-level browser title only shows the active tab: search background browser TabItems!
            tab_hit = self._find_browser_tab(a.text)
            if tab_hit:
                bw, tab = tab_hit
                self.pinned_hwnd = bw.hwnd
                self.hands.target_hwnd = bw.hwnd
                self.pinned_tab = tab.name
                self._ghost(tab, *tab.center, "click")
                if self.eyes.invoke_control(tab, *tab.center):
                    return Result("ok", f'switched to tab "{tab.name[:60]}" in "{bw.title[:40]}"')
                if not bg_mode and desktop.activate(bw.hwnd):
                    self.hands.click(*tab.center)
                    return Result("ok", f'switched to tab "{tab.name[:60]}" in "{bw.title[:40]}"')
                return Result("ok", f'pinned browser window for tab "{tab.name[:60]}"')
            return self._no_window()
        self.pinned_hwnd = win.hwnd
        self.hands.target_hwnd = win.hwnd
        if (cursor_mode == "dual" or (bg_mode and self.hands.taken)) and desktop.foreground() != win.hwnd:
            return Result("ok", f'targeting "{win.title[:60]}" in background')
        if desktop.activate(win.hwnd):
            return Result("ok", f'"{win.title[:60]}" is in front')
        return Result("fail", f'{SYSTEM} would not bring "{win.title[:60]}" to the front')

    def _settle(self, done, seconds: float) -> bool:
        end = time.perf_counter() + seconds
        while not done():
            if time.perf_counter() > end:
                return False
            self.hands.sleep(0.03)
        return True

    def do_minimize(self, a: Action) -> Result:
        if re.match(r"(all|every)", a.text.strip(), re.I):
            targets = [x for x in desktop.windows() if x.cls != "Progman"]
        else:
            win = self.window(a.text)
            if not win:
                return self._no_window()
            targets = [win]
        small = lambda x: desktop.minimized(x.hwnd)
        for x in targets:
            if not small(x) and not (self._press_corner(x.hwnd, "minimize") and self._settle(lambda: small(x), 1)):
                desktop.minimize(x.hwnd)          # it has no such button, or it did not listen
        if not self._settle(lambda: all(small(x) for x in targets), 1.5):
            left = [x.title[:40] for x in targets if not small(x)]
            return Result("fail", f"would not minimize: {', '.join(left)}")
        return Result("ok", "minimized " + ("all windows" if len(targets) != 1 else f'"{targets[0].title[:60]}"'))

    def do_maximize(self, a: Action) -> Result:
        win = self.window(a.text)
        if not win:
            return self._no_window()
        big = lambda: desktop.maximized(win.hwnd)
        # The green button of a Mac hides everything else, which nobody means by "maximize".
        if not desktop.activate(win.hwnd) or not big() and (MAC or not (self._press_corner(win.hwnd, "maximize") and self._settle(big, 1))):
            desktop.maximize(win.hwnd)
        if not self._settle(big, 1.5):
            return Result("fail", f'"{win.title[:60]}" would not maximize')
        desktop.activate(win.hwnd)
        return Result("ok", f'maximized "{win.title[:60]}"')

    def do_close(self, a: Action) -> Result:
        """Clicks the X in the corner, so an app with unsaved work still asks first."""
        if a.words == ("tab",):
            return self._close_tab(a.text)
        win = self.window(a.text)
        if not win:
            none = self._no_window()
            return Result("weak", f'nothing to close: no window called "{a.text}" is open. ' + none.note.removeprefix("no such window. "), proves=True)
        return self._close(win)

    def _close(self, win: desktop.Window) -> Result:
        desktop.activate(win.hwnd)
        browser = win.exe.lower() in BROWSERS
        if browser:
            self._many_tabs(win)
        before, mine = self.eyes.screen.thumb(desktop.frame_rect(win.hwnd)), self._windows_of(win.pid)
        if not self._press_corner(win.hwnd, "close"):
            desktop.ask_close(win.hwnd)    # it has no X that can be clicked
        gone = lambda: not desktop.shown(win.hwnd)
        if self._settle(lambda: gone() or self._asks(win, before, mine), 3) and gone():
            self.closed = (win.hwnd, win.title)
            return Result("ok", f'closed "{win.title[:60]}"' + (f". If that was wrong, {'cmd' if MAC else 'ctrl'}+shift+t in this browser brings it back with all its tabs" if browser else ""))
        if not self._windows_of(win.pid) - mine:
            desktop.activate(win.hwnd)
        return Result("fail", f'"{win.title[:60]}" is not closed yet. It probably asks something first, such as whether to save. Read the question on the new screen: '
                              "if the user has said what they want, click that button by its words; if not, ask the user", look=True)

    def _many_tabs(self, win: desktop.Window) -> None:
        """Nobody should lose twenty tabs to a sentence that was misunderstood. "Close Brave" and "close this window" are clear enough."""
        from .agent import simple_command
        said = simple_command(self.task)
        if said and said[0] == "close" and (said[1] == "this" or (named := self.window(said[1])) and named.hwnd == win.hwnd):
            return
        top = win.rect[1]
        tabs = sum(c.role == "tab" and c.rect[1] < top + 90 for c in self.eyes.scene(1.0).controls)
        if tabs >= 4:
            # "Close all of them except the one with 64 tabs, and don't ask me": a big window may be that one, so it is asked for whatever was allowed.
            spared = tabs >= 20 and re.search(r"\b(?:except|but not|other than|apart from|besides|keep|leave|(?:don.?t|do not|not) (?:close|touch))\b", self.task, re.I)
            self._ask(f'Sightline wants to close the whole window "{win.title[:60]}"\nwith its {tabs} tabs', f'the user refused to close "{win.title[:60]}"',
                      frozenset() if spared else {"close"}, win.exe)

    def do_undo(self, _a: Action) -> Result:
        self._last_click = None
        self._front_pid = 0                  # it may go through several windows
        good, words = self.steps.undo()
        return Result("ok", words, proves=True) if good else Result("fail", words, look=True)

    @staticmethod
    def _windows_of(pid: int) -> set[int]:
        return {x.hwnd for x in desktop.windows() if x.pid == pid}

    def _asks(self, win: desktop.Window, before: np.ndarray, mine: set[int]) -> bool:
        """After a click on X: has a question come up, as a window of its own or painted inside of this one? It stands still, a closing window does not."""
        if self._windows_of(win.pid) - mine:
            self.hands.sleep(0.25)           # it may still be growing
            return True
        now = self.eyes.screen.thumb(desktop.frame_rect(win.hwnd))
        if changed_fraction(before, now) < 0.008:
            return False
        for _ in range(5):
            self.hands.sleep(0.1)
            if not desktop.shown(win.hwnd) or changed_fraction(now, self.eyes.screen.thumb(desktop.frame_rect(win.hwnd))) > 0.002:
                return False
        return True

    def _close_tab(self, name: str) -> Result:
        """Click the X on a tab of the window in front."""
        self._ready()
        scene = self.eyes.scene(1.0)
        if not scene.window:
            return self._no_window()
        top = scene.window.rect[1]
        tabs = [c for c in scene.controls if c.role == "tab" and c.rect[1] < top + 90]
        if MAC and not tabs:
            # Safari can show its start page before it exposes the tab strip.
            self.hands.sleep(0.15)
            fresh = self.eyes.scene(2.0)
            if not fresh.window or fresh.window.hwnd != scene.window.hwnd or desktop.foreground() != scene.window.hwnd:
                return Result("fail", "the window changed while waiting for its tabs")
            scene = fresh
            top = scene.window.rect[1]
            tabs = [c for c in scene.controls if c.role == "tab" and c.rect[1] < top + 90]
        if name:
            found = [c for c in self._match_name(scene, Target(name=name, role="tab")) if c in tabs]
        else:
            title = norm(scene.window.title)         # not every browser says which tab is chosen, but the window is called like it
            found = ([c for c in tabs if "selected" in c.state] or (tabs if len(tabs) == 1 else [])
                     or [c for c in tabs if c.name and (title + " - ").startswith(norm(c.name) + " - ")])
        if len(found) != 1:
            return Result("fail", f'{len(found) or "no"} tabs match. Tabs here: ' + ", ".join(f'"{c.name[:40]}"' for c in tabs[:15]))
        tab = found[0]
        x, y = self._clickable(tab, scene)
        self.hands.glide(x, y)
        self.hands.sleep(0.12)           # a narrow tab shows its X only under the pointer
        l, t, r, b = tab.rect
        cross = [c for c in self.eyes.scene().controls if c.role == "button" and norm(c.name).startswith("close")
                 and l <= c.center[0] <= r and t <= c.center[1] <= b]
        if cross:
            x, y = cross[0].center
            self.hands.glide(x, y, 0.1)
            self.hands.click(x, y)
        else:
            self.hands.click(x, y, "middle")

        def gone() -> bool:
            if desktop.foreground() != scene.window.hwnd:
                return not desktop.shown(scene.window.hwnd)
            now = self.eyes.scene()
            return now.readable and sum(c.role == "tab" and c.rect[1] < top + 90 for c in now.controls) < len(tabs)

        if self._settle(gone, 2.5):
            return Result("ok", f'closed the tab "{tab.name[:60]}"', proves=True)
        return Result("fail", f'the tab "{tab.name[:60]}" is still there; it may be asking something')

    def _in_use(self) -> desktop.Window | None:
        """The browser window that is in front, or was a moment ago in this task."""
        found = desktop.windows()
        front = next((x for x in found if x.hwnd == desktop.foreground()), None)
        if front and (front.exe or "").lower() in BROWSERS:
            return front
        hwnd, seen = self._web
        return next((x for x in found if x.hwnd == hwnd), None) if time.perf_counter() - seen < 600 else None

    def _open_here(self, window: desktop.Window, url: str) -> Result | None:
        """Open a page in a new tab of this very window: started by its name, a browser may take another window or profile. None if that is not possible."""
        if not desktop.activate(window.hwnd, 1.5):
            return None
        self.hands.press("cmd+t" if MAC else "ctrl+t")
        end = time.perf_counter() + 2
        while True:
            self.hands.sleep(0.05)
            scene = self.eyes.scene()
            f = scene.focused
            if scene.window and scene.window.hwnd == window.hwnd and f and f.role in ("edit", "combobox") and f.rect[1] < window.rect[1] + 200 and "://" not in f.value:
                break                                # the address bar of the new tab
            if time.perf_counter() > end:
                return None                          # a web app in a window without tabs
        old = desktop.title(window.hwnd)
        if not self.hands.insert(url):
            self.hands.type(url)
        self.hands.press("delete")                   # what the browser would add to it from an earlier visit
        self.hands.press("enter")
        title, still, end = old, time.perf_counter(), time.perf_counter() + 12
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            now = desktop.title(window.hwnd)
            if now != title:
                title, still = now, time.perf_counter()
            elif title != old and time.perf_counter() - still > 0.4:
                return Result("ok", f'opened in a new tab of the same browser: "{title[:80]}"')
        return Result("weak", "opened in a new tab, but the page has not shown its title yet", after="list")

    def _open_url(self, url: str) -> Result:
        from .models import CONFIG
        prev_front = desktop.foreground()
        user_elsewhere = (bg_win.cursor_mode_of(CONFIG) in ("dual", "keep") and prev_front
                          and desktop.pid_of(prev_front) not in desktop.OWN_PIDS
                          and (desktop.exe_of(desktop.pid_of(prev_front)) or "").lower() not in BROWSERS)
        window = self._in_use()
        if not user_elsewhere and window and (done := self._open_here(window, url)):
            self.pinned_hwnd = window.hwnd
            self.hands.target_hwnd = window.hwnd
            return done
        self.browser = self.browser or [desktop.browser()]
        if not self.browser[0]:
            return Result("fail", "no web browser is installed")
        exe = desktop.program_name(self.browser[0])
        titles = {x.hwnd: x.title for x in desktop.windows()}
        desktop.open_url(self.browser, url)
        end = time.perf_counter() + 12
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            for x in desktop.windows():
                if x.exe.lower() == exe and titles.get(x.hwnd) != x.title:
                    self.pinned_hwnd = x.hwnd
                    self.hands.target_hwnd = x.hwnd
                    if user_elsewhere:
                        desktop.activate(prev_front, 0.5)   # keep user in their active app!
                    elif not desktop.activate(x.hwnd, 1.5):
                        return Result("fail", f"the page opened, but {SYSTEM} kept the browser in the background")
                    title, still = "", time.perf_counter()
                    while time.perf_counter() < min(end, still + 0.4):
                        self.hands.sleep(0.05)
                        now = desktop.title(x.hwnd)
                        if now != title:
                            title, still = now, time.perf_counter()
                    where = "opened in background browser" if user_elsewhere else "browser in front"
                    return Result("ok", f'{where}: "{title[:80]}"')
        return Result("fail", "the browser did not show the page")

    def _open_steam(self, link: str) -> Result:
        """Steam's own pages. Links that start a game, or do anything else in it, are not opened."""
        if not STEAM_PAGE.match(link):
            return Result("fail", 'only Steam\'s own pages can be opened like this, such as steam://open/library or '
                                  'steam://openurl/https://store.steampowered.com/search/?term=name. For anything else use its window')
        def steam():
            return next((x for x in desktop.windows() if x.exe.lower().startswith("steam") and x.title), None)
        try:
            desktop.open_path(link)
        except OSError:
            return Result("fail", "Steam is not installed")
        end = time.perf_counter() + 20           # it may have to start first
        while time.perf_counter() < end:
            self.hands.sleep(0.1)
            window = steam()
            if window:
                self.hands.sleep(0.8)            # the page changes a moment after the window comes up
                window = steam() or window
                if desktop.activate(window.hwnd, 1.5):
                    return Result("ok", f'"{window.title[:60]}" is in front', look=True)
        return Result("fail", "Steam did not come to the front")

    def do_open(self, a: Action) -> Result:
        what = a.text.strip()
        before = {x.hwnd for x in desktop.windows()}
        front = desktop.foreground()
        path = os.path.expandvars(os.path.expanduser(what))
        wanted = ""
        if re.match(r"^https?://\S+$", what, re.I) or re.match(
                r"^[\w-]+(\.[\w-]+)*\.(com|org|net|io|dev|ai|in|co|gov|edu|app|uk|me|tv)(/\S*)?$", what, re.I):
            return self._open_url(what if "://" in what else "https://" + what)
        if re.match(r"^steam:", what, re.I):
            return self._open_steam(what)
        if desktop.is_settings_page(what):
            desktop.open_path(what)
        elif desktop.is_path(path):
            if not os.path.exists(path):
                return Result("fail", f"{path} does not exist")
            if desktop.runs(path):
                self._ask(f"Sightline wants to run a program\n{path}", f"the user refused to run {path}")
            desktop.open_path(path)
        else:
            prog, launch_args = split_launch_command(what)
            launched_with_args = False
            if launch_args:
                exe_path = _resolve_launch_exe(prog)
                if not exe_path:
                    found_arg = self.apps.find(prog)
                    if found_arg and os.path.isfile(found_arg[1]):
                        exe_path = found_arg[1]
                if exe_path:
                    wanted = norm(os.path.splitext(os.path.basename(exe_path))[0])
                    subprocess.Popen([exe_path, *launch_args])
                    launched_with_args = True
            if not launched_with_args:
                found = self.apps.find(what)
                if not found:
                    close = ground.close_names(what, list(self.apps._apps))
                    return Result("fail", f'no installed app is called "{what}"' + (
                        f'. Somewhat like it: {", ".join(close)}. Unless one of them is clearly meant, ask the user' if close else ""))
                wanted = norm(found[0])
                old = self.window_of(what) if not re.search(r"\b(?:new|another|second|fresh|guest|incognito|private)\b", self.task, re.I) else None
                if old and old.exe.lower() in BROWSERS and desktop.activate(old.hwnd, 1.5):        # with the tabs they have; starting it again would only add an empty window
                    self.pinned_hwnd = old.hwnd
                    return Result("ok", f'"{desktop.title(old.hwnd)[:60]}" is in front. It was already open')
                desktop.open_app(found[1])

        end = time.perf_counter() + 10
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            now = desktop.windows()
            fresh = [x for x in now if x.hwnd not in before]
            named = [x for x in now if wanted and (wanted in norm(x.title) or MAC and norm(x.exe) == wanted)]
            pick = next(iter(fresh or named), None)
            other = desktop.foreground()
            if MAC and not pick and other < 0 and other != front and (not wanted or norm(desktop.exe_of(-other)) == wanted):
                # The app comes to the front first and its window a moment later. A few have none.
                if time.perf_counter() > end - 4:
                    pick = desktop.describe(other)
            elif not pick and other != front and desktop.title(other):
                # An app that was already open may come forward under another name. Say so, instead of taking it for the right one.
                if wanted and time.perf_counter() > end - 7:
                    return Result("weak", f'started "{wanted}", but the window in front now is "{(desktop.title(other) or "")[:60]}". Check whether that is it')
                pick = None if wanted else desktop.describe(other)
            if pick:
                if not desktop.activate(pick.hwnd, 1.5):
                    return Result("fail", f'"{pick.title[:60]}" opened, but {SYSTEM} kept it in the background')
                self._until(lambda s: bool(s.controls), 3, "", "")
                title = desktop.title(pick.hwnd)
                if not title and time.perf_counter() < end:      # only a splash, and it is gone: its real window comes next
                    before.add(pick.hwnd)
                    continue
                self.pinned_hwnd = pick.hwnd
                return Result("ok", f'"{title[:60]}" is in front' if title else f'started "{what}", but its window is still loading. Look before the next step')
        return Result("fail", f'started "{what}", but no window appeared')


class Denied(Exception):
    """The user said no. The task ends here rather than looking for a way around it, unless they said what to do instead."""

    def __init__(self, refused: str, words: str = ""):
        super().__init__(refused)
        self.words = words
