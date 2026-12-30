"""Narrow checks on the user's words, independent of the model's plan.

Only use these for unambiguous directions. A screen label can identify an
action, but it cannot give, change or cancel an instruction.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .script import Action


POLITE = re.compile(r"^(?:(?:uh+|um+|ah+|oh|okay|ok|so|hey|hi|sight[\s-]?line|please|now|and|then|just|can you|could you|would you|will you|"
                    r"i want you to|i want to)\b[\s,.]*)+", re.I)
_LEAVE = re.compile(r"(?:(?:no|nope|not (?:this|that)(?: one)?|wrong (?:one|level))[\s,.!]+)*"
                    r"(?:(?:go |take me |get )?back|(?:quit|leave|exit|back out of|stop playing)(?: (?:the|this|that|current))?"
                    r" (?:level|round|match|song|game|test)|quit|back out)(?:[\s,.!]+(?:go back|quit|now|please))*[.?!]*$")
_REPLACE = re.compile(r"^(?:(?:stop|cancel|forget|drop|never ?mind|leave) (?:it|that|this|the (?:task|game|test))|"
                      r"stop playing|never ?mind|instead\b|(?:do |try )?something else\b)(?=[\s,.!?]|$)")
_GUIDE = re.compile(r"^(?:only )?(?:(?:show|tell) me (?:where|which|how)\b|where (?:is|are|do i|can i)|"
                    r"which (?:button|control|key|icon|option)|how (?:do|can|should|would) i|guide me|point (?:to|at|out)|"
                    r"walk me through|(?:explain|teach me) how|why (?:are|did|do|were|have|haven't|didn't) you)\b")
_HOVER = re.compile(r"^(?:only )?(?:hover\b|(?:move|put|place|bring|position|rest|keep|drag) (?:the |my |your )?(?:mouse|cursor|pointer)\b)")
_RETARGET = re.compile(r"^(?:(?:no|nope|wrong(?: one)?|i mean|i meant|not (?:that|this)(?: one)?)[\s,.!]+)*"
                       r"(?:(?:the|that|this|other|next|previous|to the|further|more to|over there)\b[^,;.?!]*|wrong(?: one)?)"
                       r"[.!?]*$")
_ALSO = re.compile(r"(?:\b(?:and|then|also|but|afterwards?)\b|[.!?,;])\s*(?:then |please |just |can you |also )*"
                   r"(?:open|go|navigate|click|press|type|enter|paste|write|send|save|close|select|choose|search|look up|find|"
                   r"show|give|tell|list|read|scroll|export|download|play|start|restart|continue|keep|do(?! not)|complete|finish|drag|move)\b")
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”|(?<!\w)\'[^\']*\'(?!\w)|‘[^’]*’')
_LITERAL = re.compile(r"""(?:type|enter|paste)(?: exactly| literally)?\s*:?\s*(?:"([^"]*)"|“([^”]*)”|'([^']*)'|‘([^’]*)’)"""
                      r"(?:\s+(?:exactly|please))?(?:[,.;]?\s+(?:(?:but|and) )?(?:don['’]?t|do not|without) "
                      r"(?:send(?:ing)?|press(?:ing)? (?:enter|return)))?[.!?]*$", re.I)
_NEGATIVE = re.compile(r"\b(?:don'?t|do not|never|without|stop|no more|not to|no)\s+(?:ever |keep |please )?"
                       r"(?:use (?:the )?|using (?:the )?)?"
                       r"(?P<what>search(?:ing)?|googl(?:e|ing)|typ(?:e|ing)|past(?:e|ing)|(?:press(?:ing)?|hit(?:ting)?) (?:the )?(?:enter|return)|"
                       r"send(?:ing)?|submit(?:ting)?|reset(?:ting)?|restart(?:ing)?|retry(?:ing)?|refresh(?:ing)?|reload(?:ing)?|"
                       r"start(?:ing)?|play(?:ing)?|resum(?:e|ing)|"
                       r"click(?:ing)?(?=\s*(?:(?:on )?(?:anything|it|that|this)|yet|please)?\s*(?:$|[.,;!?]|\b(?:but|and|then)\b)))\b")
_LABELS = {
    "close": re.compile(r"\b(?:(?:exit|quit|close) (?:the )?(?:game|app|application|window)|(?:exit|quit) to desktop)\b", re.I),
    "search": re.compile(r"\b(?:search|find|google|address bar)\b", re.I),
    "restart": re.compile(r"\b(?:retry|try again|reset|restart|start over|play again|reload|refresh)\b", re.I),
    "send": re.compile(r"\b(?:send|submit|post|publish)\b", re.I),
    "start": re.compile(r"\b(?:resume|continue|play|start|retry|restart|try again)\b", re.I),
}
_SHORTCUTS = {
    "close": {"alt+f4", "ctrl+w", "cmd+w", "cmd+q", "ctrl+shift+w", "cmd+shift+w"},
    "search": {"ctrl+f", "cmd+f", "ctrl+l", "cmd+l", "ctrl+k", "cmd+k", "win+s", "f3", "/"},
    "restart": {"ctrl+r", "cmd+r", "ctrl+shift+r", "cmd+shift+r", "f5", "ctrl+f5"},
    "send": {"ctrl+enter", "cmd+enter", "ctrl+return", "cmd+return"},
}
_REQUEST = {
    "close": r"close|quit|exit",
    "search": r"search|google", "type": r"type|paste", "enter": r"(?:press|hit) (?:enter|return)",
    "click": r"click", "send": r"send|submit", "restart": r"retry|restart|reset|reload|refresh", "start": r"start|play|resume",
}
CLICK = {"play", "click", "rightclick", "doubleclick", "hold", "drag", "set", "catch", "aim", "pairs", "arrange", "slide", "follow"}
PLAY = {"play", "rhythm", "steer", "catch", "aim", "pairs", "slide", "follow"}


def _limits(text: str) -> set[str]:
    limits = set()
    for match in _NEGATIVE.finditer(text):
        # "Type don't search" is dictation. A separate clause after it can
        # still be an instruction, e.g. "Type hello but don't press Enter".
        clause = re.split(r"[.,;!?]|\b(?:but|and|then)\b", text[:match.start()])[-1].strip()
        if clause.endswith(("why", "don't", "do not", "never")):
            continue
        if not match[0].startswith("without") and re.match(r"(?:type|write|say|enter|search for|tell|message|paste)\b", clause):
            continue
        what = match["what"]
        limits.add("search" if what.startswith(("search", "googl")) else "type" if what.startswith(("typ", "past"))
                   else "enter" if what.startswith(("press", "hit")) else "click" if what.startswith("click")
                   else "send" if what.startswith(("send", "submit")) else "start" if what.startswith(("play", "start", "resum")) else "restart")
    return limits


def _normalized(words: str) -> str:
    return " ".join(_QUOTED.sub("...", POLITE.sub("", words.strip())).lower().replace("’", "'").split())


def _update_limits(limits: set[str], text: str) -> None:
    for kind in tuple(limits):
        if re.match(rf"(?:{_REQUEST[kind]})\b", text):
            limits.remove(kind)                  # a new direct request supersedes the earlier limit
    limits.update(_limits(text))


@dataclass(frozen=True)
class Instructions:
    mode: str = ""
    replace: bool = False
    multiple: bool = False
    limits: frozenset[str] = frozenset()
    literal: str | None = None

    @classmethod
    def read(cls, words: str, during: str = "") -> Instructions:
        text = _normalized(words)
        leave = bool(_LEAVE.fullmatch(text))
        multiple = not leave and not _NEGATIVE.match(text) and bool(_ALSO.search(text))
        replace = leave or bool(_REPLACE.match(text))
        mode = ""
        if leave:
            mode = "leave"
        elif _GUIDE.match(text) and (not multiple or re.match(r"^(?:how|explain|teach me|walk me through|(?:show|tell) me how)\b", text)):
            mode = "guide"
            multiple = False
        elif not multiple and _HOVER.match(text):
            mode = "hover"
        if mode in ("hover", "guide") and (re.search(r"\b(?:just|only|instead)\b", _QUOTED.sub("", words), re.I) or "click" in _limits(text)):
            replace = True
        limits = set()
        if during and not replace:
            parts = during.split(" ... ")
            for part in parts:
                _update_limits(limits, _normalized(part))
            # A different target alone never authorizes a different action.
            if not mode and not multiple and _RETARGET.fullmatch(text):
                for part in reversed(parts):
                    if not _RETARGET.fullmatch(_normalized(part)):
                        prior = cls.read(part)
                        if prior.mode in ("guide", "hover"):
                            mode = prior.mode
                        break
        _update_limits(limits, text)
        if leave:
            limits.update(("start", "restart"))
            if re.search(r"\b(?:back|level|round|match|song|test)\b", text):
                limits.add("close")
        literal = _LITERAL.fullmatch(POLITE.sub("", words.strip()))
        return cls(mode, replace, multiple, frozenset(limits), literal[literal.lastindex] if literal else None)

    def clarified(self, answer: str) -> Instructions:
        """A missing value such as a name doesn't remove earlier constraints."""
        new = Instructions.read(answer)
        if new.replace:
            return new
        limits = set(self.limits)
        _update_limits(limits, _normalized(answer))
        return Instructions(new.mode or self.mode, new.replace, new.multiple or self.multiple, frozenset(limits),
                            new.literal if new.literal is not None else self.literal)

    def guidance(self) -> str:
        rules = []
        if self.mode == "guide":
            rules.append("Give guidance only. Read, mark or explain without operating the app.")
        elif self.mode == "hover":
            rules.append("Only move the pointer with hover. Leave the controls untouched.")
        elif self.mode == "leave":
            rules.append('Leave the current activity. Use Back, Escape or a visible exit by name. Stop there, even if a previous goal is unfinished.')
        if self.limits:
            names = {"enter": "press Enter", "close": "close the app or tab"}
            rules.append("Do not " + " or ".join(names.get(k, k) for k in sorted(self.limits)) + ".")
        if self.literal is not None:
            rules.append("Type exactly the quoted content once, preserving case, spaces and punctuation. No extra Enter.")
        if self.multiple:
            rules.append("Check every requested step in order. Completing the first step alone is insufficient.")
        return " ".join(rules)

    def blocked_label(self, label: str) -> str:
        for kind, pattern in _LABELS.items():
            if kind in self.limits and pattern.search(label):
                return f'the user ruled out {kind}, and that would activate "{label[:80]}"'
        return ""

    def conflict(self, action: Action, scene) -> str:
        """Check before dispatch, including alternative spellings of the same input."""
        v, text, target = action.verb, action.text, action.target
        if self.mode == "guide" or self.mode == "hover" and v != "hover":
            return self.guidance()
        key = text.lower().replace("command+", "cmd+").replace("control+", "ctrl+") if v == "press" else ""
        if "start" in self.limits and v in PLAY:
            return "the user asked not to start or resume"
        if "close" in self.limits and (v == "close" or target and target.role == "close"):
            return "the user only asked to leave this activity. Keep the app and tab open"
        if self.mode == "leave":
            if v in {"open", "type", "undo"}:
                return self.guidance()
            if v in CLICK and (action.more or target and target.point):
                return 'use the visible exit by name, such as click "Back" or click seen "back arrow", instead of guessing a position'
        if self.literal is not None:
            if v == "set" or key in {"ctrl+v", "cmd+v", "shift+insert"}:
                return "use type with the exact quoted text"
            if v == "type" and text != self.literal:
                return "the text differs from the user's exact quotation"
        if "click" in self.limits and (v in CLICK or v == "type" and target):
            return "the user said not to click"
        if "type" in self.limits and (v in {"type", "set"} or key in {"ctrl+v", "cmd+v", "shift+insert"}):
            return "the user said not to type"
        enter = key.split("+")[-1] in ("enter", "return") or v in ("type", "set") and "\n" in text
        if enter and ("enter" in self.limits or self.literal is not None):
            return "the user did not ask for an Enter key"
        if v in ("type", "set") and "send" in self.limits and text.endswith("\n"):
            return "the final Enter could send the draft. Leave it off"
        for kind in self.limits & _SHORTCUTS.keys():
            if key in _SHORTCUTS[kind]:
                return f"that shortcut conflicts with the instruction about {kind}"
        if "search" in self.limits:
            if v == "open" and re.search(r"(?:/search\b|[?&](?:q|query|search)=)", text, re.I):
                return "the user said not to search"
            if v == "type" and not target and not scene.focused:
                return "typing here could start a search. Use a named non-search field"
        if not self.limits:
            return ""
        if v in CLICK or v == "type":
            for spot in (target, *action.more):
                if spot:
                    c = scene.by_id(spot.id) if spot.id else None
                    label = c.name if c else spot.name or ""
                else:
                    label = scene.focused.name if scene.focused else ""
                if reason := self.blocked_label(label):
                    return reason
        if enter or key == "space":
            if scene.focused and (reason := self.blocked_label(scene.focused.name)):
                return reason
        return ""
