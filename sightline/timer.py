"""How long will it still take? Reads progress bars, percentages, "3 min left" and countdowns, and works out when to look again.

It goes by what the numbers do, not by the language of the page: a number that falls by one each second is a countdown,
and a percentage that rises gives a speed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_UNITS = ((3600, r"hours?|hrs?|h|小时|小時|時間|시간|horas?|heures?|stunden?|std"), (60, r"minutes?|mins?|min|m|分钟|分鐘|分|분|minutos?|minuten"),
          (1, r"seconds?|secs?|sec|s|秒钟|秒|초|segundos?|secondes?|sekunden?|sek"))
_AMOUNT = re.compile("|".join(rf"(?P<u{n}>\d+(?:[.,]\d+)?)\s*(?:{words})(?![a-z])" for n, words in _UNITS), re.I)
_LEFT = re.compile(r"\b(?:left|remaining|remains?|to go|eta|until|wait|starts? in|ready in|available in|again in|resend|restante|restantes|verbleibend|übrig|noch)\b|"
                   r"\bin (?:about |approximately |~)?\d+\s*(?:s|sec|seconds?|min|minutes?)\b|剩余|剩餘|还剩|還剩|还需|秒后|秒後|分钟后|残り|남음|남은|осталось", re.I)
_ENDED = re.compile(r"\bago\b|\belapsed\b|\bpassed\b|前$", re.I)
_CLOCK = re.compile(r"(?<![\d:.-])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")
_PERCENT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)\s*[%％]")
_SIZE = r"(\d+(?:[.,]\d+)?)\s*([KMGT]?i?B|bytes)?"
_OF = re.compile(rf"{_SIZE}\s*(?:/|of|von|de|sur|из|共)\s*{_SIZE}", re.I)
_BUSY = re.compile(r"(?:down|up)loading|installing|updating|preparing|processing|exporting|importing|rendering|generating|converting|copying|extracting|compressing|"
                   r"syncing|saving|loading|connecting|scanning|buffering|verifying|please wait|正在|准备中|準備中|处理中|處理中|下载中|下載中|上传中|上傳中|生成中|导出中|加载中|"
                   r"请稍候|请稍等|読み込み中|処理中|처리 ?중|다운로드 ?중|descargando|cargando|chargement|téléchargement en cours|wird geladen|загрузка", re.I)
_POWER = {"": 0, "B": 0, "BYTES": 0, "K": 1, "M": 2, "G": 3, "T": 4}


def _number(s: str) -> float:
    return float(s.replace(",", "."))


def _bytes(n: str, unit: str | None) -> float:
    unit = (unit or "").upper().replace("IB", "B")
    return _number(n) * 1000 ** _POWER.get(unit if unit in ("", "B", "BYTES") else unit[0], 0)


def said(words: str) -> float | None:
    """Seconds, when the words themselves tell how long it takes: "about 2 min 30 s left"."""
    if not _LEFT.search(words) or _ENDED.search(words):
        return None
    found = [(int(m.lastgroup[1:]), _number(m[m.lastgroup])) for m in _AMOUNT.finditer(words)]
    if found:
        return sum(unit * n for unit, n in found)
    m = _CLOCK.search(words)
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def part(words: str) -> float | None:
    """How much is done, from 0 to 1: "45%" or "12 MB of 50 MB"."""
    if (m := _PERCENT.search(words)) and _number(m[1]) <= 100:
        return _number(m[1]) / 100
    if m := _OF.search(words):
        if not m[4] and m[2]:
            return None
        done, all_ = _bytes(m[1], m[2] or m[4]), _bytes(m[3], m[4])
        return done / all_ if 0 <= done <= all_ and all_ else None
    return None


def _falling(words: str) -> float | None:
    """A number that may be a countdown. Only what it does next tells."""
    if m := _CLOCK.search(words):
        return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
    numbers = re.findall(r"\d+", words)
    return float(numbers[0]) if len(numbers) == 1 and len(numbers[0]) < 5 else None


def spell(seconds: float) -> str:
    seconds = max(round(seconds), 1)
    return f"{seconds} s" if seconds < 90 else f"{seconds / 60:.0f} min"


@dataclass
class Track:
    """One thing on the screen, and what its number did."""
    words: str = ""
    seen: list[tuple[float, float]] = field(default_factory=list)       # when, how much
    changed: float = 0.0

    def add(self, now: float, value: float, words: str) -> None:
        if not self.seen or self.seen[-1][1] != value:
            self.changed = now
            self.seen.append((now, value))
            del self.seen[1:-12]             # the first one gives the average speed, the last ones the speed now
        self.words = words


class Timer:
    """Shown the screen now and then, it says whether something is still running and for how long."""

    def __init__(self, about: str = ""):
        self.about = about.casefold()
        self.tracks: dict[tuple, Track] = {}
        self.here: set[tuple] = set()        # those that were there at the last look
        self.busy = ""                       # words such as "Exporting…", or a bar without a number
        self.moved = 0.0                     # when a number last changed

    def see(self, controls, now: float) -> None:
        self.here, self.busy, times = set(), "", {}
        near = [c.rect for c in controls if self.about and self.about in f"{c.name} {c.value}".casefold()]
        for c in controls:
            words = (c.value or c.name if c.role == "progress" else c.name or "").strip()
            if self.about and not any(c.rect[1] < r[3] + 60 and c.rect[3] > r[1] - 60 for r in near):
                continue
            if c.role == "progress" and part(words) is None:
                self.busy = self.busy or c.name or "a progress bar"
            if not words or len(words) > 160 or c.role in ("edit", "document", "slider", "combobox"):
                continue
            if c.role != "progress" and len(words) < 80 and _BUSY.search(words):
                self.busy = self.busy or words
            for kind, value in (("left", said(words)), ("part", part(words)), ("count", _falling(words))):
                if value is None:
                    continue
                same = (kind, c.role, re.sub(r"\d+(?:[.,:]\d+)*", "#", words) if c.role != "progress" else c.name)
                times[same] = times.get(same, 0) + 1
                key = (*same, times[same])
                track = self.tracks.setdefault(key, Track())
                before = track.changed
                track.add(now, value, words if c.role != "progress" else f"{c.name} {words}".strip())
                if len(track.seen) > 1 and track.changed != before:
                    self.moved = now
                self.here.add(key)
                break

    def _left(self, key: tuple, now: float) -> float | None:
        """Seconds until this one is over. None: it is no timer, or cannot be told yet."""
        track = self.tracks[key]
        (t0, v0), (t1, v1) = track.seen[0], track.seen[-1]
        if key[0] == "left":
            return max(v1 - (now - t1), 0.5) if v1 else 0
        if key[0] == "part":
            if v1 >= 1:
                return 0
            if len(track.seen) < 2 or v1 <= v0:
                return None
            tb, vb = track.seen[-min(len(track.seen), 6)]
            speed = (v1 - vb) / (t1 - tb) if v1 > vb and t1 > tb else (v1 - v0) / (t1 - t0)
            return max((1 - v1) / speed - (now - t1), 0.5)
        if len(track.seen) < 3 or not 0.6 < (v0 - v1) / max(t1 - t0, 0.01) < 1.7:
            return None                      # a countdown loses one each second
        return max(v1 - (now - t1), 0.5) if v1 else 0

    def running(self, now: float) -> tuple[bool, float | None, str]:
        """Is something still going on? For how many seconds more, as far as that can be told, and what it is."""
        best, going = None, ""
        for key in self.here:
            left, track = self._left(key, now), self.tracks[key]
            if left:
                best = max(best or (0, ""), (left, track.words))
            elif left is None and key[0] == "part" and (key[1] == "progress" or len(track.seen) > 1 or _BUSY.search(track.words)):
                going = track.words
        if best:
            return True, best[0], best[1][:80]
        return bool(going or self.busy), None, (going or self.busy)[:80]

    @staticmethod
    def next_look(left: float | None, waited: float) -> float:
        """Most of the time that is left, then look again: an estimate gets better the nearer the end is."""
        return min(max(left * 0.6, 0.3), 20) if left is not None else min(0.4 + waited * 0.1, 3)
