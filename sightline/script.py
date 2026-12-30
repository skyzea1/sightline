"""The small language a model writes. One action per line, so each line can run the moment it arrives."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

VERBS = {"open", "focus", "close", "minimize", "maximize", "click", "doubleclick", "rightclick", "type", "press", "scroll", "drag", "turn", "hover", "wait",
         "expect", "mark", "draw", "write", "erase", "undo", "look", "goal", "say", "ask", "ignore", "done",
         "catch", "aim", "hold", "set", "watch", "read", "steer", "think", "arrange", "slide", "pairs", "follow", "rhythm", "play", "files", "show", "todo", "finished"}
ALIASES = {"findfile": "files", "find": "files", "dblclick": "doubleclick", "double_click": "doubleclick", "right_click": "rightclick", "key": "press",
           "hotkey": "press", "launch": "open", "activate": "focus", "screenshot": "look", "answer": "done",
           "finish": "done", "point": "mark", "sketch": "draw", "clear": "erase", "minimise": "minimize", "maximise": "maximize", "quit": "close",
           "exit": "close", "move": "hover", "mousemove": "hover", "longpress": "hold", "chase": "catch", "select": "set", "choose": "set", "record": "watch", "sort": "arrange", "reorder": "arrange"}


def _seconds(words: str) -> int:
    """"90", "90 s" or "10 min", at most an hour. 0: nothing was said."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(m(?:in(?:ute)?s?)?\b)?", words, re.I)
    return int(min(float(m[1]) * (60 if m[2] else 1), 3600)) if m else 0


# What a painted thing may be called: click "red circle", catch blue squares 12
THING = re.compile(r"(?:the |a |every |all )*(?:(?:moving|small|big|bright) )*(red|orange|yellow|green|cyan|blue|purple|violet|pink|magenta|brown|black|gr[ae]y)"
                   r"(?:[ -](circle|disc|disk|ball|dot|box|square|rectangle|shape|thing|one|blob|button|area|field|apple|snake|target)s?)?", re.I)
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|#(\d+)|(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)|(=+|[^\s"#=]+|\S)')
_ROLES = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider", "spinner",
          "tab", "treeitem", "cell", "document", "text", "image", "header", "seen", "taskbar", "minimize", "maximize", "close", "shape"}
_PLACES = re.compile(r"\b(?:(top|bottom|upper|lower)[\s-]*(left|right)|(top|bottom|left|right|middle|cent(?:er|re)|lowest|highest|upper|lower)|(task[\s-]?bar|dock))\b", re.I)


SHAPES = {"circle": "circle", "loop": "circle", "ellipse": "circle", "oval": "circle", "ring": "circle", "box": "box", "rectangle": "box",
          "rect": "box", "square": "box", "underline": "underline", "highlight": "highlight", "cross": "cross", "x": "cross", "tick": "tick",
          "check": "tick", "checkmark": "tick", "arrow": "arrow", "line": "line", "path": "path", "stroke": "path", "polyline": "path",
          "curve": "path"}
COLOURS = {"orange", "red", "blue", "green", "yellow", "pink", "purple", "white", "black", "cyan"}
SIZES = {"big": 1.7, "bigger": 1.7, "large": 1.7, "thick": 1.7, "thicker": 1.7, "huge": 2.6, "small": 0.7, "thin": 0.6}


class BadLine(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    """What to act on: a listed control (#4), a control by name ("Save"), or a point (x,y)."""
    id: int | None = None
    name: str | None = None
    role: str | None = None
    point: tuple[float, float] | None = None
    near: str = ""                       # which of several with that name: the one next to these words
    said: str = ""                       # what the model called the control with this number: click #4 "Save"

    def __str__(self) -> str:
        if self.id is not None:
            return f"#{self.id}"
        if self.role == "dot":
            return f"{self.name} dot {self.point[0]:g},{self.point[1]:g}"
        if self.point:
            return f"{self.point[0]:g},{self.point[1]:g}"
        return (f"{self.role} " if self.role else "") + f'"{self.name}"' + (f' by "{self.near}"' if self.near else "")


@dataclass(frozen=True)
class Action:
    verb: str
    target: Target | None = None
    target2: Target | None = None
    text: str = ""
    amount: int = 0
    words: tuple[str, ...] = field(default=())
    raw: str = ""
    shape: str = ""                      # for drawings, with their colour, thickness and corner points
    colour: str = ""
    size: float = 1.0
    points: tuple = field(default=())
    more: tuple = field(default=())      # further targets, for one click on each


def place_named(words: str) -> str:
    """"the bottom left corner" is "bottom left". Empty when it names no place on the screen."""
    m = _PLACES.search(words)
    if not m:
        return ""
    same = {"upper": "top", "highest": "top", "lower": "bottom", "lowest": "bottom", "center": "middle", "centre": "middle"}
    name = lambda word: same.get(word.lower(), word.lower())
    return "taskbar" if m[4] else f"{name(m[1])} {name(m[2])}" if m[1] else name(m[3])


def colour_of(word: str) -> str:
    return {"grey": "gray", "violet": "purple", "magenta": "pink"}.get(word.lower(), word.lower())


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


def _tokens(rest: str) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    for m in _TOKEN.finditer(rest):
        quoted, cid, x, y, word = m.groups()
        if quoted is not None:
            out.append(("str", _unescape(quoted)))
        elif cid is not None:
            out.append(("id", int(cid)))
        elif x is not None:
            out.append(("point", (float(x), float(y))))
        else:
            if word == '"':
                raise BadLine("unclosed quotation in command")
            out.append(("word", word))
    return out


def _target(tokens: list, verb: str) -> Target:
    """Take one target off the front of the token list."""
    while tokens and tokens[0][0] == "word" and tokens[0][1].lower() in ("on", "in", "into", "at", "the", "to", "->"):
        tokens.pop(0)
    role = None
    # orange dot 370,605: the nearest small thing of that colour
    if len(tokens) > 2 and tokens[0][0] == "word" and tokens[0][1].lower() in COLOURS and tokens[1][0] == "word" and tokens[1][1].lower() in ("dot", "pin", "marker"):
        near = next((t for t in tokens[2:] if t[0] == "point"), None)
        if near is None:
            raise BadLine("a dot needs a position near it, such as orange dot 370,605")
        colour = tokens[0][1].lower()
        del tokens[:tokens.index(near) + 1]
        return Target(name=colour, role="dot", point=near[1])
    if len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in _ROLES and tokens[1][0] == "str":
        role = tokens.pop(0)[1].lower()
    elif len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in _ROLES and tokens[1][0] == "id":
        tokens.pop(0)                        # click button #4
    if len(tokens) > 1 and tokens[0][0] == tokens[1][0] == "word" and (m := THING.fullmatch(f"{tokens[0][1]} {tokens[1][1]}")) and m[2]:
        del tokens[:2]                       # click red circle, without the quotes
        return Target(name=m[0], role="shape")
    if not tokens or tokens[0][0] == "word":
        raise BadLine(f'{verb} needs a target such as #4, "Save" or 640,360')
    kind, value = tokens.pop(0)
    near = said = ""
    if kind == "id" and verb in ("click", "doubleclick", "rightclick", "hover", "hold", "type", "drag"):
        # Many models copy the whole line of the list: click #4 "Save", click #4 button "Save", click #4 "Add" by "Milk"
        if len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in _ROLES and tokens[1][0] == "str":
            tokens.pop(0)
        if tokens and tokens[0][0] == "str":
            said = str(tokens.pop(0)[1])
        if len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in ("by", "near", "beside", "for") and tokens[1][0] == "str":
            near = str(tokens[1][1])
            del tokens[:2]
    if kind == "str" and len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in ("by", "near", "beside", "for") and tokens[1][0] == "str":
        near = tokens[1][1]                  # click "Add to cart" by "Oat milk"
        del tokens[:2]
    return Target(id=value, near=near, said=said) if kind == "id" else Target(point=value) if kind == "point" else Target(name=value, role=role, near=near)


def _drawing(verb: str, rest: str, raw: str) -> Action:
    """mark #12 "Click here" | draw circle #4 "words" red big | draw arrow 100,200 -> #5 | draw path 1,2 3,4 5,6 | write 500,300 "Hi" blue"""
    tokens = _tokens(re.sub(r"(?<=\d)\s*->\s*", " -> ", rest))
    shape, colour, size, kept = "", "", 1.0, []
    for n, (kind, value) in enumerate(tokens):
        word = str(value).lower().strip(",.") if kind == "word" else ""
        role = word in _ROLES and n + 1 < len(tokens) and tokens[n + 1][0] == "str"
        if word in SHAPES and not shape and verb == "draw":
            shape = SHAPES[word]
        elif word in COLOURS:
            colour = word
        elif word in SIZES:
            size = SIZES[word]
        elif kind != "word" or role:
            kept.append((kind, value))   # words such as "a", "around", "from", "to" say nothing new
    places, points, text = [], [], ""
    needed = 2 if shape in ("arrow", "line") or any(t == ("word", "->") for t in tokens) else 1
    while kept:
        kind, value = kept[0]
        named = kind == "str" and (bool(text) if verb == "write" else len(places) < needed)   # draw circle "Save" "words"
        if kind == "str" and not named:
            text = value
            kept.pop(0)
            continue
        if kind == "point":
            points.append(value)
        places.append(_target(kept, verb))
    if verb == "write":
        if not text:
            raise BadLine('write needs quoted text, such as write 500,300 "Hello"')
        return Action("draw", target=places[0] if places else None, text=str(text)[:300], raw=raw, shape="text", colour=colour, size=size)
    if verb == "mark":
        if not places:
            raise BadLine('mark needs a target such as #4, "Save" or 640,360')
        return Action(verb, target=places[0], text=str(text)[:200], raw=raw, shape="circle", colour=colour, size=size)
    shape = shape or ("path" if len(points) > 2 else "circle")
    if shape == "path" and len(points) < 2 or shape in ("arrow", "line") and len(places) < 2 or not places:
        raise BadLine({"path": "draw path needs at least two points, such as 100,200 150,180 200,220",
                       "arrow": "draw arrow needs a start and an end, such as 100,200 -> #5",
                       "line": "draw line needs a start and an end, such as 100,200 -> 300,200"}.get(shape, "draw needs a target or an area, such as #4 or 100,100 -> 300,200"))
    return Action(verb, target=places[0], target2=places[1] if len(places) > 1 else None, text=str(text)[:200], raw=raw, shape=shape,
                  colour=colour, size=size, points=tuple(points) if shape == "path" else ())


_TALKS = re.compile(r'^\s*(?:show|say|done)\s*:?\s*"', re.I)


_JOINED = re.compile(r"^(\s*(?:double)?click\s.+?)[\s,;]+(?:and\s+|then\s+)+((?:aim|rhythm)\b.*?)(?:\s+(?:as|on|in) the next line)?[\s.]*$", re.I)


def _apart(line: str) -> tuple[str, ...]:
    """"click 800,252, and aim as the next line" are two."""
    m = _JOINED.match(line)
    return (m[1], m[2]) if m and m[1].count('"') % 2 == 0 else (line,)


def whole(found):
    """A text for the user may go over several lines, although one was asked for: put them together again. It ends with a quote mark
    before the next action, because a line in the middle can end with one too."""
    text = ""
    found = (part for line in found for part in _apart(line))
    closed = lambda: re.search(r'(?<!\\)"$', text) and text.count('"') > 1
    for line in found:
        if text:
            head = re.match(r"\s*(\w+)", line)
            if not closed() or line.strip() and not (head and head[1] == head[1].lower() and ALIASES.get(head[1], head[1]) in VERBS):
                text += "\\n" + line.rstrip()
                continue
            yield text
            text = ""
        if _TALKS.match(line):
            text = line.rstrip()
            if closed() and re.match(r"\s*done", line, re.I):      # nothing comes after it
                yield text
                text = ""
        else:
            yield line
    if text:
        yield text if closed() else text + '"'


def parse(line: str) -> Action | None:
    """Returns None for blank lines and chatter such as code fences."""
    raw = line.strip()
    text = re.sub(r"^(?:[-*]|\d+[.)])\s+", "", raw).strip("`").strip()
    if not text or text.startswith(("//", "# ")) or raw.startswith("```"):
        return None
    head, _, rest = text.partition(" ")
    verb = head.lower().rstrip(":")
    verb = ALIASES.get(verb, verb)
    if verb in SHAPES and verb != "x":           # circle #4 | underline "Total"
        verb, rest = "draw", f"{verb} {rest}"
    if verb not in VERBS:
        raise BadLine(f"unknown action {head!r}")
    if verb in ("draw", "write", "mark"):
        return _drawing(verb, rest, raw)
    # Spoken answers can include informal nested quotes. For executable
    # commands an unmatched quote must never turn a fragment into a target.
    if verb in ("show", "say", "done"):
        words = _unescape(rest.strip().removeprefix('"').removesuffix('"'))
        if verb != "done" and not words:
            raise BadLine(f"{verb} needs text")
        return Action(verb, text=words, raw=raw)
    tokens = _tokens(rest)
    if verb in ("open", "focus", "close", "minimize", "maximize") and tokens and tokens[0][0] == "str" and len(tokens) > 1:
        raise BadLine(f"unexpected text after the {verb} target. Use one command per line")

    if verb == "todo":                       # todo "export the users" "export the menus"
        parts = tuple(str(t[1]).strip() for t in tokens if t[0] == "str" and str(t[1]).strip())
        return Action(verb, words=parts, raw=raw)
    if verb == "finished":                   # finished 1 | finished 1 2
        numbers = tuple(re.findall(r"\d+", rest))
        if not numbers:
            raise BadLine("finished needs the number of the subtask")
        return Action(verb, words=numbers, raw=raw)
    if verb in ("goal", "ask", "open", "focus"):
        words = tokens[0][1] if len(tokens) == 1 and tokens[0][0] == "str" else rest.strip().strip('"')
        if verb == "open" and re.match(r'"?[a-z]:\\', rest.strip(), re.I):       # C:\new is a folder, not a line break
            words = rest.strip().strip('"').replace("\\\\", "\\")
        if not words:
            raise BadLine(f"{verb} needs text")
        return Action(verb, text=str(words), raw=raw)
    if verb in ("close", "minimize", "maximize"):  # close "Brave" | close | minimize all
        tab = re.match(r"(?:(?:the|this|current)\s+)?tab\b\s*(.*)$", rest.strip(), re.I)
        if tab and verb == "close":            # close tab | close tab "YouTube"
            return Action(verb, text=tab[1].strip().strip('"'), words=("tab",), raw=raw)
        words = str(tokens[0][1]) if tokens and tokens[0][0] == "str" else rest.strip().strip('"')
        words = re.sub(r"^window\s+", "", words)
        return Action(verb, text="" if words.lower() in ("it", "this", "that", "window", "this window") else words, raw=raw)
    if verb in ("look", "erase", "undo", "ignore"):
        return Action(verb, raw=raw)
    if verb == "hover":                      # hover taskbar | hover bottom left | hover left 200 | hover #4 slowly
        slow = 1 if any(t[0] == "word" and t[1].lower() in ("slow", "slowly") for t in tokens) else 0
        tokens = [t for t in tokens if not (t[0] == "word" and t[1].lower() in ("slow", "slowly"))]
        bare = bool(tokens) and all(t[0] == "word" for t in tokens)
        place = place_named(rest) if bare or len(tokens) == 1 and tokens[0][0] == "str" and _PLACES.fullmatch(tokens[0][1].strip()) else ""
        number = next((int(t[1]) for t in tokens if t[0] == "word" and t[1].isdigit()), 0) if bare else 0
        if number and place in ("left", "right", "top", "bottom", "") and (m := re.search(r"\b(left|right|up|down)\b", rest, re.I)):
            return Action(verb, target=Target(name=m[1].lower(), role="by"), amount=number, raw=raw)
        if place:
            return Action(verb, target=Target(name=place, role="place"), amount=slow, raw=raw)
        return Action(verb, target=_target(tokens, verb), amount=slow, raw=raw)
    if verb in ("click", "doubleclick", "rightclick"):
        first = _target(tokens, verb)
        tokens = [token for token in tokens if token != ("word", ",")]
        many = verb == "click" and (first.id is not None or first.point and first.role != "dot") and all(t[0] in ("id", "point") for t in tokens)
        if tokens and not many:
            raise BadLine("unexpected text after the click target. Use one command per line")
        # click #7 #4 #9 | click 100,200 300,200
        return Action(verb, target=first, more=tuple(Target(id=v) if k == "id" else Target(point=v) for k, v in tokens) if many else (), raw=raw)
    if verb == "catch":                      # catch red circle 12
        m = THING.search(rest)
        if not m:
            raise BadLine("catch needs a colour, such as catch red circle 12")
        number = re.search(r"\b(\d+)\b", rest)
        return Action(verb, text=colour_of(m[1]), amount=min(int(number[1]), 100) if number else 0, raw=raw)
    if verb == "aim":                        # aim | aim cyan 60 | aim track cyan | aim shoot red
        from .aim import colour_from
        colour, number = colour_from(rest), re.search(r"\b(\d+)\b", rest)
        kind = re.search(r"\b(track|shoot)", rest, re.I)
        around = re.search(r"\baround\b", rest, re.I)
        if rest.strip() and not (colour or number or kind or around):
            raise BadLine("aim takes the colour of the targets, or nothing, such as aim cyan or aim")
        return Action(verb, text=colour, amount=int(number[1]) if number else 0, words=(kind[1].lower() if kind else "auto",) + (("around",) if around else ()), raw=raw)
    if verb == "rhythm":                     # rhythm rings z x | rhythm lanes d f j k | rhythm rings
        from .hands import parse_combo
        words = [w.strip('",').lower() for w in rest.split()]
        kind = {"ring": "rings", "circles": "rings", "circle": "rings", "lane": "lanes", "columns": "lanes"}.get(words[0], words[0]) if words else ""
        if kind not in ("rings", "lanes"):
            raise BadLine("rhythm needs rings or lanes, such as rhythm rings z x or rhythm lanes d f j k")
        names = tuple(w for w in words[1:] if w not in ("keys", "with", "and", "mouse", "click"))
        for name in names:
            try:
                parse_combo(name)
            except ValueError as e:
                raise BadLine(str(e)) from None
        if kind == "lanes" and not 2 <= len(names) <= 10 or len(set(names)) < len(names) or kind == "rings" and len(names) > 4:
            raise BadLine("rhythm lanes needs the key of every column from left to right, such as rhythm lanes d f j k")
        return Action(verb, words=(kind, *names), raw=raw)
    if verb == "play":                       # play | play 3
        number = re.search(r"\b(\d+)\b", rest)
        return Action(verb, amount=min(int(number[1]), 30) if number else 0, raw=raw)
    if verb == "steer":                      # steer green -> red 5
        found = [colour_of(m[1]) for m in THING.finditer(rest)]
        if len(found) < 2:
            raise BadLine("steer needs two colours, such as steer green -> red 5")
        number = re.search(r"\b(\d+)\b", rest)
        return Action(verb, words=(found[0], found[1]), amount=min(int(number[1]), 50) if number else 1, raw=raw)
    if verb == "hold":                       # hold "Record" 2.5
        first = _target(tokens, verb)
        number = next((float(t[1]) for t in tokens if t[0] == "word" and re.fullmatch(r"\d+(?:\.\d+)?", t[1])), 1.0)
        return Action(verb, target=first, amount=int(min(number, 30) * 1000), raw=raw)
    if verb == "set":                        # set #5 37 | set "Town" "Oslo" | set #3 on
        first = _target(tokens, verb)
        if first.id is not None and len(tokens) > 1 and tokens[0][0] == "str":       # set #5 "Brightness" 30
            first = Target(id=first.id, said=str(tokens.pop(0)[1]))
        value = next((t[1] for t in tokens if t[0] == "str"), None)
        if value is None:
            value = " ".join(t[1] for t in tokens if t[0] == "word" and t[1].lower() not in ("to", "=", "is", "at"))
        if not value:
            raise BadLine('set needs a value, such as set #5 37 or set "Town" "Oslo"')
        return Action(verb, target=first, text=str(value), raw=raw)
    if verb == "watch":                      # watch 10
        number = re.search(r"\d+(?:\.\d+)?", rest)
        return Action(verb, amount=int(min(float(number.group()), 60) if number else 10), raw=raw)
    if verb == "pairs":                      # pairs #9 #10 #11 #12 | pairs 100,200 220,200 ...
        cards = []
        while any(t[0] in ("id", "point") for t in tokens):
            cards.append(_target(tokens, verb))
        if len(cards) < 4 or len(cards) % 2:
            raise BadLine("pairs needs every card, an even number of them, such as pairs #9 #10 #11 #12")
        return Action(verb, more=tuple(cards), raw=raw)
    if verb == "follow":                     # follow "blue circle" -> "green box"
        return Action(verb, target=_target(tokens, verb), target2=_target(tokens, verb), raw=raw)
    if verb == "arrange":                    # arrange #4 #7 #5
        things = []
        while any(t[0] in ("id", "str") for t in tokens):
            things.append(_target(tokens, verb))
        if len(things) < 2:
            raise BadLine("arrange needs all the things in the wanted order, such as arrange #4 #7 #5")
        return Action(verb, more=tuple(things), raw=raw)
    if verb == "slide":                      # slide 1 2 3 4 5 6 7 8 -
        names = tuple(rest.replace('"', " ").replace(",", " ").split())
        if sum(n == "-" for n in names) != 1 or len(set(names)) != len(names) or len(names) not in (4, 6, 8, 9, 12, 15, 16):
            raise BadLine("slide needs every tile in the wanted order, row by row, with - for the gap, such as slide 1 2 3 4 5 6 7 8 -")
        return Action(verb, words=names, raw=raw)
    if verb == "read":
        return Action(verb, raw=raw)
    if verb == "think":
        return Action(verb, text=rest.strip().strip('"'), raw=raw)
    if verb == "type":
        strings = [i for i, t in enumerate(tokens) if t[0] == "str"]
        if not strings:
            raise BadLine('type needs quoted text, such as type #3 "hello"')
        # type "text" | type #3 "text" | type "Field" "text" | type "text" into #3
        last = strings[-1]
        into = len(tokens) > 1 and tokens[1][0] == "word" and tokens[1][1].lower() in ("in", "into")
        if strings[0] == 0 and (into or last == 0):
            field, payload = tokens[1:], tokens[0][1]
        else:
            if last != len(tokens) - 1:
                raise BadLine("unexpected text after type. Use one command per line")
            field, payload = tokens[:last], tokens[last][1]
        target = _target(field, verb) if field else None
        if field:
            raise BadLine("type needs a single field and one quoted value")
        return Action(verb, target=target, text=payload, raw=raw)
    if verb == "press":
        combo = tokens[0][1] if len(tokens) == 1 and tokens[0][0] == "str" else rest.strip().strip('"')
        times = re.search(r"\s+x?(\d+)(?:\s+times)?$", str(combo))
        count = int(times.group(1)) if times else 1
        combo = str(combo)[: times.start()] if times else str(combo)
        from .hands import parse_combo
        try:
            parse_combo(combo.replace(" ", ""))
        except ValueError as e:
            raise BadLine(str(e)) from None
        return Action(verb, text=combo.replace(" ", ""), amount=max(1, min(count, 50)), raw=raw)
    if verb == "scroll":
        words = [t[1].lower() for t in tokens if t[0] == "word"]
        direction = next((x for x in words if x in ("up", "down", "left", "right")), None)
        # scroll to "Refunds" | scroll down until link "Refunds": as far as these words
        n = next((n for n, t in enumerate(tokens) if t[0] == "str" and any(
            b[0] == "word" and b[1].lower() in ("to", "until") for b in tokens[max(n - 2, 0):n])), None)
        end = next((x for x in words if x in ("top", "bottom", "end", "start", "beginning")), "")
        if n is not None or end:
            far = ("to", str(tokens.pop(n)[1])) if n is not None else ("end",)
            if far[0] == "end":
                direction = {"top": "up", "bottom": "down"}.get(end) or direction or ("down" if end == "end" else "up")
            elif not far[1].strip():
                raise BadLine('scroll to needs the words to look for, such as scroll to "Refunds"')
            rest_tokens = [t for t in tokens if t[0] in ("id", "point", "str")]
            return Action(verb, target=_target(rest_tokens, verb) if rest_tokens else None, text=direction or "", words=far, raw=raw)
        if not direction:
            raise BadLine('scroll needs up, down, left or right, or a place: scroll bottom, scroll to "words"')
        number = next((int(x) for x in words if x.isdigit()), 5)
        rest_tokens = [t for t in tokens if t[0] in ("id", "point", "str")]
        return Action(verb, target=_target(rest_tokens, verb) if rest_tokens else None, text=direction,
                      amount=max(1, min(number, 50)), raw=raw)
    if verb == "turn":                       # turn east 2 | turn the globe west
        words = [t[1].lower() for t in tokens if t[0] == "word"]
        same = {"right": "east", "left": "west", "up": "north", "down": "south"}
        direction = next((same.get(x, x) for x in words if x in same or x in same.values()), None)
        if not direction:
            raise BadLine("turn needs east, west, north or south")
        number = next((int(x) for x in words if x.isdigit()), 1)
        return Action(verb, text=direction, amount=max(1, min(number, 8)), raw=raw)
    if verb == "drag":
        stops = [_target(tokens, verb), _target(tokens, verb)]
        while any(t[0] in ("id", "point", "str") for t in tokens):       # drag 10,20 -> 90,20 -> 90,80: around corners, without letting go
            stops.append(_target(tokens, verb))
        return Action(verb, target=stops[0], target2=stops[-1], more=tuple(stops[1:-1]), raw=raw)
    if verb == "files":                      # files "invoice march" | files
        return Action(verb, text=next((t[1] for t in tokens if t[0] == "str"), rest.strip().strip('"')), raw=raw)
    if verb == "wait" and re.match(r"(?:for )?(?:the )?(?:\w+ )?downloads?\b", rest, re.I):       # wait download 90
        return Action(verb, words=("download",), amount=_seconds(rest), raw=raw)
    if verb == "wait" and re.match(r"(?:for |until )?(?:it |the |is |to )*(?:finish(?:ed)?|done|over|ready|progress|timer|countdown)\b", rest, re.I):
        about = next((t[1] for t in tokens if t[0] == "str"), "")        # wait finish | wait finish "report.zip" 10 min
        return Action(verb, text=about, words=("finish",), amount=_seconds(re.sub(r'"[^"]*"', "", rest)), raw=raw)
    if verb == "wait":
        if tokens and tokens[0][0] == "str":
            longest = next((int(t[1]) for t in tokens[1:] if t[0] == "word" and t[1].isdigit()), 0)   # wait "Finished" 30
            return Action(verb, text=tokens[0][1], amount=min(longest, 120), raw=raw)
        number = re.search(r"\d+(?:\.\d+)?", rest)
        value = float(number.group()) if number else 500
        if number and re.match(r"\s*(?:s|sec|seconds?|m|mins?|minutes?)\b", rest[number.end():], re.I):       # wait 45s
            return Action(verb, amount=int(min(_seconds(rest), 600) * 1000) or int(value * 1000), raw=raw)
        ms = value * 1000 if value <= 20 and "ms" not in rest else value
        return Action(verb, amount=int(min(ms, 20000)), raw=raw)
    # expect window "Save As" | expect gone "Loading" | expect #3 = "text" | expect "Saved"
    words = tuple(t[1].lower() for t in tokens if t[0] == "word")
    if "window" in words[:1] or "gone" in words[:1]:
        value = next((t[1] for t in tokens if t[0] == "str"), None)
        if value is None:
            raise BadLine(f"expect {words[0]} needs quoted text")
        return Action(verb, text=value, words=(words[0],), raw=raw)
    if any("!" in x for x in words):
        raise BadLine('expect has no "not equal"; use expect gone "old text"')
    if any(x in ("=", "==", "is", "contains") for x in words):
        value = tokens[-1][1] if tokens[-1][0] == "str" else None
        if value is None:
            raise BadLine("expect needs quoted text after =")
        return Action(verb, target=_target(tokens, verb), text=value, words=("value",), raw=raw)
    value = next((t[1] for t in tokens if t[0] == "str"), None)
    if value is None:
        raise BadLine('expect needs quoted text, such as expect "Saved"')
    quoted = [t[1] for t in tokens if t[0] == "str"]
    if len(quoted) > 1:                          # expect "Review" by "Thursday"
        return Action(verb, target=Target(name=quoted[1]), text=value, words=("beside",), raw=raw)
    return Action(verb, text=value, words=("text",), raw=raw)
