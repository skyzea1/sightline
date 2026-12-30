"""Ties the user's words to what is really on the screen, whatever model is used.

Speech writes "six shot" for "Sixshot", and a model can pick the right button in the wrong row. Both can be checked here, on this PC, before
a click. Nothing in here clicks: it only finds candidates and doubts."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .eyes import ACTIONABLE, Control, Scene, labels
from .instructions import POLITE

SURE = 0.86             # so alike that only the spelling differs: "motion shots" and "Motionshot"
CLEAR = 0.08            # and by so much better than the next one
SOUNDS = 0.6            # "brain" and "Brave": enough to ask about, never to act on

_KIND = r"(?:button|link|tab|tile|icon|option|checkbox|check box|menu|item|field|box)"
_CLICK = re.compile(r"^(?:left[- ]?)?(?:click|tap)(?: on)?(?: the)? (.+?)$", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:please|for me|now|right now))+$", re.I)
# Words that point at a thing without naming it: a model has to look at the screen for these.
_POINTS = re.compile(r"\b(?:it|this|that|these|those|here|there|one|ones|first|second|third|last|next to|left|right|top|bottom|above|below|under|beside|"
                     r"times?|twice|until|every|all|both|each|and|or|then|if|when)\b", re.I)
_COMMON = {"the", "and", "for", "with", "from", "this", "that", "into", "onto", "open", "click", "press", "show", "make", "please", "can", "you", "want", "need",
           "add", "put", "set", "get", "give", "tell", "what", "which", "where", "when", "how", "does", "are", "was", "has", "have", "one", "some", "all", "about", "its",
           "button", "link", "file", "page", "item", "list", "app", "window", "cart", "details", "share", "delete", "save", "play", "start", "choose", "select", "take", "find",
           "their", "there", "your", "mine", "now", "just", "only"}


def fold(text: str) -> str:
    """Only the letters and digits: "Six-shot" is "sixshot"."""
    return "".join(ch for ch in (text or "").casefold() if ch.isalnum())


def alike(a: str, b: str) -> float:
    a, b = fold(a), fold(b)
    if not a or not b:
        return 0.0
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):      # Level 1 and Level 2 are never the same thing
        return 0.0
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def named(task: str) -> str:
    """What a request for one click names: "Click on the six shot button" names "six shot button". Empty for all other requests."""
    text = _TAIL.sub("", POLITE.sub("", task.strip().rstrip(".!? "))).strip()
    m = _CLICK.match(text)
    return "" if not m or re.search(r"[.,;!?]\s", m[1]) else m[1].strip(' "')


def _things(scene: Scene) -> list[Control]:
    return [c for c in scene.controls if c.role in ACTIONABLE and c.role != "document" and c.name]


def spelled(said: str, scene: Scene) -> Control | None:
    """The one control that has this name, give or take how speech is written. None when there is any doubt."""
    from .runner import Runner
    words = {said, re.sub(rf"\s+{_KIND}$", "", said, flags=re.I)}
    if len(fold(said)) < 3:
        return None
    ranked = sorted(((max(alike(w, c.name) for w in words), c) for c in _things(scene)), key=lambda x: -x[0])
    if not ranked or ranked[0][0] < SURE:
        return None
    best, name = ranked[0][0], fold(ranked[0][1].name)
    if best < 1 and _POINTS.search(said):        # "the first shot" is not a spelling of "First shots"
        return None
    if any(score > best - CLEAR and fold(c.name) != name and not (best == 1 and score < 1) for score, c in ranked[1:]):
        return None
    same = Runner._collapse([c for _, c in ranked if fold(c.name) == name])
    return same[0] if len(same) == 1 and same[0].enabled else None


def _words(text: str) -> set[str]:
    """Words that tell things apart, without their endings."""
    return {re.sub(r"(?:'s|s)$", "", w) for w in re.findall(r"[^\W_]{3,}|\d+", text.casefold()) if w not in _COMMON}


def likely(task: str, scene: Scene, most: int = 4) -> list[Control]:
    """The controls whose own name, or the words beside them, have words of the task. Best first."""
    beside, wanted = labels(scene.controls), _words(task)
    everything = {re.sub(r"s$", "", w) for w in re.findall(r"[^\W_]{3,}", task.casefold())}
    joined = fold(task)
    ranked = []
    for c in _things(scene):
        own = {re.sub(r"s$", "", w) for w in re.findall(r"[^\W_]{3,}", c.name.casefold())}
        row = _words(beside.get(c.id, ""))
        score = 2 * len(own & everything) / (len(own) or 1) + 2 * len(row & wanted)
        if len(fold(c.name)) > 4 and fold(c.name) in joined:         # "grid shot" has Gridshot
            score += 2
        if score:
            ranked.append((-score, c.id, c))
    return [c for score, _, c in sorted(ranked)[:most] if score <= 0.5 * min(ranked)[0]]


def twin(task: str, scene: Scene, chosen: Control) -> Control | None:
    """The same button in the row that the task names, when the chosen one stands in a row that has nothing to do with it."""
    beside, wanted = labels(scene.controls), _words(task) - _words(chosen.name)
    if chosen.id not in beside or not wanted:
        return None
    fits = {c.id: len(wanted & _words(beside[c.id])) for c in scene.controls if c.id in beside and (c.role, c.name) == (chosen.role, chosen.name)}
    if fits.get(chosen.id) or not fits:
        return None
    best = max(fits.values())
    found = [n for n, score in fits.items() if score == best]
    return scene.by_id(found[0]) if best and len(found) == 1 else None


def unrelated(said: str, scene: Scene, chosen: Control) -> bool:
    """Neither the name of this control nor the words beside it have anything of what the user called it."""
    around = f"{chosen.name} {chosen.value} {labels(scene.controls).get(chosen.id, '')}"
    if alike(said, chosen.name) >= SOUNDS:
        return False
    return not any(alike(a, b) >= 0.75 for a in _words(said) or {said} for b in _words(around) or {around})


def sounds_like(said: str, names: list[str]) -> str:
    """The one name that may have been misheard as this, only to ask about it."""
    # Speech seldom gets the first sound wrong: "brain" is Brave sooner than Paint, although both share three letters with it.
    ranked = sorted(((alike(said, n) >= SOUNDS, alike(said, n) + 0.1 * (fold(n)[:1] == fold(said)[:1]), n)
                     for n in {fold(n): n for n in reversed(names) if n}.values()), reverse=True)
    ranked = [(score, n) for enough, score, n in ranked if enough]
    if not ranked or len(ranked) > 1 and ranked[1][0] == ranked[0][0]:
        return ""
    return ranked[0][1]


def close_names(said: str, names: list[str], most: int = 3) -> list[str]:
    """Names that are somewhat like it, or that are one of its words, best first: for "Word Sam", Word."""
    words = {fold(w) for w in said.split()}
    ranked = sorted(((max(alike(said, n), 0.9 if fold(n) in words else 0), n) for n in names), key=lambda x: (-x[0], x[1]))
    return [n for score, n in ranked if score >= SOUNDS][:most]
