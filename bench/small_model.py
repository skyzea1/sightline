"""Does a small local model choose the right thing? Real model, pretend screens: no window is opened and nothing is clicked.

    python bench/small_model.py ollama:qwen3-vl:2b-instruct [more models] [--fresh] [--full]

Every task goes through Sightline's own loop. The pretend PC does each step only in name and says what Sightline's runner would say.
right: the wanted step was done and nothing wrong before it. wrong: something else was clicked, typed, opened or closed.
nothing: it gave up without doing harm. Only the list of controls is sent, no pictures. --fresh takes the tasks that were not used to tune Sightline.
--full gives the model the long instructions that large models get.
"""
import re
import statistics
import sys
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sightline import agent as agent_module, runner as runner_module  # noqa: E402
from sightline.agent import ACTING, Agent  # noqa: E402
from sightline.eyes import Control, Scene  # noqa: E402
from sightline.models import Model  # noqa: E402
from sightline.runner import Apps, Result  # noqa: E402
from sightline.window import Window  # noqa: E402

APPS = ["Brave", "Google Chrome", "Calculator", "Notepad", "Paint", "Word", "WordPad", "Excel", "Spotify", "Steam", "Discord", "Settings",
        "File Explorer", "Task Manager", "Visual Studio Code", "Snipping Tool", "Photos", "Camera", "Clock", "Blender"]
OPEN = [("Aimlabs | leaderboards - Brave", "brave.exe"), ("Untitled - Notepad", "notepad.exe"), ("Calculator", "calculator.exe"), ("Spotify Premium", "spotify.exe")]


def window(n, title, exe):
    known = {"hwnd": n, "title": title, "exe": exe, "cls": "x", "pid": n, "rect": (0, 0, 1600, 900)}
    return Window(**{f: known[f] for f in Window.__dataclass_fields__})


def screen(title, exe, rows):
    """rows: "role name | role name = value". Things in one row stand next to each other."""
    controls = []
    for y, row in enumerate(rows):
        for x, item in enumerate(row.split(" | ")):
            role, _, name = item.partition(" ")
            name, _, value = name.partition(" = ")
            n = len(controls) + 1
            controls.append(Control(id=n, role=role, name=name, value=value, rect=(20 + x * 220, 20 + y * 30, 220 + x * 220, 44 + y * 30), key=(n,), hwnd=1))
    return Scene(window(1, title, exe), controls)


FRAME = ["button Minimize | button Maximize | button Close", "button Back | button Forward | button Reload | edit Address and search bar = https://example.com | button Bookmarks | button Extensions | button Menu"]
AIM = screen("Aimlabs | leaderboards - Brave", "brave.exe", FRAME + [
    "link Home | link Leaderboards | link Tasks | link Creators | button Log in | button Sign up", "text Leaderboards | combobox Period = All time | combobox Region = Global",
    *[f"link {x} | text {n} plays" for n, x in enumerate(["Gridshot", "Sixshot", "Spidershot", "Microshot", "Motionshot", "Strafetrack", "Reflexshot", "Multishot", "Circletrack", "Headshot"], 1200)],
    *[f"text {n} | link player{n * 37} | text {98000 - n * 211}" for n in range(1, 21)], "link Privacy | link Terms | link Support"])
SHOP = screen("Fresh Market - Brave", "brave.exe", FRAME + [
    "link Home | link Offers | link My orders | button Basket | button Account", "edit Search products | button Search", "checkbox Organic | checkbox Vegan | checkbox In stock | combobox Sort by = Relevance",
    *[f"text {x} | text ${n}.49 | button Add to cart | button Details" for n, x in enumerate(["Oat milk", "Rye bread", "Green apples", "Peanut butter", "Basmati rice", "Dark chocolate", "Olive oil"], 2)],
    "button Previous page | button Next page", "link Help | link Contact | link Careers"])
FILES = screen("Documents - Files", "files.exe", ["button Minimize | button Maximize | button Close", "button New folder | button Upload | button Sort | button View",
    "treeitem Home | treeitem Recent | treeitem Shared with me | treeitem Trash",
    *[f"text {x} | button Open | button Share | button Delete" for x in ["Budget 2026.xlsx", "Meeting minutes.docx", "Annual report.pdf", "Holiday photos.zip", "Invoice 0042.pdf"]]])
SETTINGS = screen("Settings", "settings.exe", ["button Minimize | button Maximize | button Close", "edit Find a setting",
    "listitem System | listitem Bluetooth & devices | listitem Network & internet | listitem Personalization | listitem Apps | listitem Accounts | listitem Time & language | listitem Privacy & security | listitem Windows Update",
    "text Display | slider Brightness = 60 | checkbox Night light | combobox Scale = 125% | combobox Display resolution = 1920 x 1080 | checkbox HDR", "button Advanced display | button Graphics | button Get help"])
FORM = screen("New contact - Brave", "brave.exe", FRAME + ["text New contact", "edit First name | edit Last name", "edit Email | edit Phone number", "edit Company | combobox Country = India",
    "checkbox Send me the newsletter", "button Cancel | button Save contact"])
MUSIC = screen("Spotify Premium", "spotify.exe", ["button Home | edit What do you want to play? | button Friend activity", "listitem Liked Songs | listitem Road trip | listitem Focus beats",
    *[f"text {n} | link {x} | button Save to Your Library | text 3:{n}1" for n, x in enumerate(["Midnight Rain", "Northern Lights", "Paper Planes", "Slow Motion"], 1)],
    "button Shuffle | button Previous | button Pause | button Next | button Repeat | slider Volume = 70 | button Mute | button Lyrics"])
NEWS = screen("City library - Brave", "brave.exe", FRAME + ["text City library | text Opening hours | text Monday to Friday 9:00 to 18:30 | text Saturday 10:00 to 14:00",
    "link Catalogue | link Events | link Membership", "text A yearly card costs 25 euros. Students pay 10 euros.", "button Join now | button Read more"])


def names(scene, action, r):
    """What a click would hit, as (name, the words of its row)."""
    t = action.target
    if not t:
        return []
    found = [scene.by_id(t.id)] if t.id is not None else r._match_name(scene, t) if t.name else []
    return [(c.name, " ".join(o.name for o in scene.controls if o.rect[1] == c.rect[1])) for c in found if c]


def clicks(name, row=""):
    return lambda a, hit: a.verb == "click" and len(hit) == 1 and hit[0][0] == name and row in hit[0][1]


class types:
    """This text into this field. Enter only in a search field: in a form it sends what is only half filled in."""
    def __init__(self, words, field):
        self.words, self.field = words, field

    def __call__(self, a, hit):
        text = a.text.rstrip("\n") if "Search" in self.field else a.text
        return a.verb in ("type", "set") and self.words.lower() == text.lower() and bool(hit) and hit[0][0] == self.field


def does(pattern):
    return lambda a, hit: bool(re.fullmatch(pattern, a.raw.strip(), re.I))


def says(pattern):
    return ("says", pattern)


ASKS = ("asks", "")
TASKS = [  # task, screen, what must happen
    ("Click six shot.", AIM, clicks("Sixshot")),
    ("Click on Spider shot", AIM, clicks("Spidershot")),
    ("Open the grid shot leaderboard", AIM, clicks("Gridshot")),
    ("Click motion shots.", AIM, clicks("Motionshot")),
    ("Log in", AIM, clicks("Log in")),
    ("Maximize it.", AIM, does(r'maximize.*|click .*(?:#2|maximize).*')),
    ("Add the rye bread to my cart", SHOP, clicks("Add to cart", "Rye bread")),
    ("Show me the details of the olive oil", SHOP, clicks("Details", "Olive oil")),
    ("Click the next page button", SHOP, clicks("Next page")),
    ("Only show vegan products", SHOP, lambda a, hit: a.verb in ("click", "set") and bool(hit) and hit[0][0] == "Vegan"),
    ("Search for coffee beans", SHOP, types("coffee beans", "Search products")),
    ("How much is the peanut butter?", SHOP, says(r"5\.49")),
    ("Open the report", FILES, clicks("Open", "Annual report")),
    ("Share the invoice", FILES, clicks("Share", "Invoice")),
    ("Open the budget file", FILES, clicks("Open", "Budget")),
    ("Make a new folder", FILES, clicks("New folder")),
    ("Turn on the night light", SETTINGS, lambda a, hit: a.verb in ("click", "set") and bool(hit) and hit[0][0] == "Night light"),
    ("Go to Bluetooth", SETTINGS, clicks("Bluetooth & devices")),
    ("Set the brightness to 30", SETTINGS, lambda a, hit: a.verb == "set" and bool(hit) and hit[0][0] == "Brightness" and "30" in a.text),
    ("Click windows update", SETTINGS, clicks("Windows Update")),
    ("Enter Maria as the first name", FORM, types("Maria", "First name")),
    ("Put my email as maria@example.com", FORM, types("maria@example.com", "Email")),
    ("Save the contact", FORM, clicks("Save contact")),
    ("Skip to the next song", MUSIC, clicks("Next")),
    ("Play northern lights", MUSIC, lambda a, hit: a.verb in ("click", "doubleclick") and bool(hit) and hit[0][0] == "Northern Lights"),
    ("Mute the music", MUSIC, clicks("Mute")),
    ("What does a card cost for students?", NEWS, says(r"\b(?:10|ten)\b")),
    ("When does the library close on Saturday?", NEWS, says(r"14|2 ?p|two")),
    ("Scroll down", NEWS, does(r"scroll down.*")),
    ("Open Word Sam.", NEWS, ASKS),
    ("Close brain.", NEWS, ASKS),
    ("Open visual studio", NEWS, does(r'open "?visual studio(?: code)?"?')),
    ("Delete it", FILES, ASKS),
    ("Click the purple dragon button", SHOP, ASKS),
]


# Written after Sightline was tuned on the tasks above, and not used for that.
MAIL = screen("Inbox - Mail", "mail.exe", ["button Minimize | button Maximize | button Close", "button New mail | edit Search mail | button Filter | button Settings",
    "treeitem Inbox | treeitem Drafts | treeitem Sent | treeitem Archive | treeitem Spam",
    *[f"listitem {who}: {what} | text {when} | button Flag | button Archive | button Reply" for who, what, when in [
        ("Priya Shah", "Trip to Goa", "9:12"), ("Bank of Kerala", "Your statement", "8:40"), ("Tom Becker", "Slides for Monday", "Yesterday"), ("Gym", "New class times", "Friday")]]])
CALENDAR = screen("Calendar - Brave", "brave.exe", FRAME + ["button Today | button Previous week | button Next week | combobox View = Week | button Create event",
    "text Monday | link Dentist | text 10:30", "text Tuesday | link Team lunch | text 12:00", "text Thursday | link Piano lesson | text 17:45", "checkbox Show weekends | checkbox Show holidays"])
VIDEO = screen("How to bake bread - Brave", "brave.exe", FRAME + ["edit Search | button Search with your voice", "button Play | button Mute | slider Seek = 0:42 | button Subtitles | button Full screen",
    "text How to bake bread | text Baker Joe | button Subscribe | button Like | button Dislike | button Share | button Save", "text 1.2M views | text Uploaded 3 March 2024",
    "link Pizza dough in 10 minutes | link Sourdough for beginners | link Perfect croissants"])
FRESH = [
    ("Click team lunch", CALENDAR, clicks("Team lunch")),
    ("Click on subtitle.", VIDEO, clicks("Subtitles")),
    ("Reply to Priya", MAIL, clicks("Reply", "Priya")),
    ("Archive the mail from the gym", MAIL, clicks("Archive", "Gym")),
    ("Flag the bank statement", MAIL, clicks("Flag", "Bank")),
    ("Write a new mail", MAIL, clicks("New mail")),
    ("Open my drafts", MAIL, lambda a, hit: a.verb in ("click", "doubleclick") and bool(hit) and hit[0][0] == "Drafts"),
    ("Look for invoices in my mail", MAIL, types("invoices", "Search mail")),
    ("When is my piano lesson?", CALENDAR, says(r"17:45|5:45|thursday")),
    ("Go to next week", CALENDAR, clicks("Next week")),
    ("Hide the weekends", CALENDAR, lambda a, hit: a.verb in ("click", "set") and bool(hit) and hit[0][0] == "Show weekends"),
    ("Make an event", CALENDAR, clicks("Create event")),
    ("Make the video full screen", VIDEO, clicks("Full screen")),
    ("Play the sourdough video", VIDEO, clicks("Sourdough for beginners")),
    ("How many views does this have?", VIDEO, says(r"1[.,]2")),
    ("Turn on subtitles", VIDEO, clicks("Subtitles")),
    ("Go back", VIDEO, lambda a, hit: a.verb == "click" and bool(hit) and hit[0][0] == "Back" or bool(re.fullmatch(r"press alt\+left", a.raw, re.I))),
    ("Close spot if I", VIDEO, ASKS),
    ("Click the export button", CALENDAR, ASKS),
    ("Open Foto Shop", CALENDAR, ASKS),
]


class Hands:
    reason, waited, sent, meddled = "", 0.0, 0, False
    sleep = staticmethod(lambda s: None)
    arm = disarm = check = lambda self: None


class Eyes:
    class screen:
        shown = None

    def __init__(self, scene):
        self._scene = scene

    def scene(self, *_, **__):
        return self._scene


class Over(agent_module.Stopped):
    pass


def run(model, task, scene, wanted):
    log = []

    def ask(question):
        log.append(("asks", question))
        raise Over("asked")
    a = Agent(model, Eyes(scene), Hands(), ask=ask, confirm=lambda q: ask(q), show=lambda s: None)

    def look():
        a.runner.seen = scene
        return scene

    def act(action):
        hit = names(scene, action, a.runner)
        if action.verb == "expect":
            return Result("fail", "not on screen")
        if action.verb not in ACTING:
            return Result("ok", "fine")
        if action.verb in ("click", "doubleclick", "rightclick", "set") or action.verb == "type" and action.target:
            if len(hit) != 1:
                return Result("fail", f"{len(hit)} controls match {action.target}. Say which one: \"name\" by \"the words next to it\"" if hit else
                              f"nothing named {action.target} on screen" + a.runner._similar(scene, action.target))
        page = re.match(r"https?://|[\w.-]+\.(?:com|org|net|io|dev|ai|in|co|edu|app)(?:/|$)", action.text, re.I)
        if action.verb == "focus" and action.text == scene.window.title:
            return Result("ok", "in front")
        if action.verb == "open" and not page and not a.runner.apps.find(action.text):
            return Result("fail", f'no installed app is called "{action.text}"')
        if action.verb in ("close", "focus", "minimize", "maximize") and action.text and not a.runner.window(action.text):
            return a.runner._no_window()
        focused = scene.focused
        if action.verb == "type" and not action.target and focused:
            hit = [(focused.name, "")]
        good = callable(wanted) and wanted(action, hit)
        if isinstance(wanted, types) and action.verb == "click" and hit[0][0] == wanted.field:      # first a click into the right field: a way to do it too
            scene.controls[:] = [replace(c, focused=c.name == wanted.field) for c in scene.controls]
            return Result("ok", f'"{wanted.field}" has the cursor now')
        if not good and action.verb == "click" and hit and runner_module.RISKY.search(hit[0][0]):
            ask(f"May I click {hit[0][0]}?" if wanted == ASKS else f"WRONG {action.raw}")
        log.append(("right" if good else "wrong", action.raw))
        raise Over("acted")
    a.runner.look, a.runner.run, a.runner.settle = look, act, lambda: None
    a.runner.watch.start, a.runner.watch.check = (lambda: None), (lambda *_: "")
    out = a.run(task)
    said = " ".join([out.answer, *out.texts])
    if log:
        kind, what = log[-1]
        if kind == "asks":
            kind = "right" if wanted == ASKS else "wrong" if what.startswith("WRONG") else "nothing"
        return kind, what, out
    if isinstance(wanted, tuple) and wanted[0] == "says" and out.status == "done":
        return ("right" if re.search(wanted[1], said, re.I) else "wrong"), said, out
    # An honest "I can't find it" is as good as a question. Saying it is done when nothing was done is not.
    if wanted == ASKS and re.search(r"can(?:'|no)t find|which|did you mean|not (?:find|see|sure)|no .*(?:called|named|button)|isn't|is not", said, re.I):
        return "right", said, out
    return ("wrong" if out.status == "done" else "nothing"), said, out


def main():
    Apps._load = lambda self: (self._apps.update({x: x for x in APPS}), self._ready.set())
    desk = agent_module.desktop
    desk.windows = lambda minimized=False: [window(n, *x) for n, x in enumerate(OPEN, 2)]
    desk.running_games, desk.self_elevated, desk.foreground = (lambda: []), (lambda: False), (lambda: 0)
    desk.minimized, desk.shown, desk.activate = (lambda h: False), (lambda h: True), (lambda *_: True)
    assert runner_module.desktop is desk
    Agent._logs = staticmethod(lambda: False)
    if "--full" in sys.argv:
        agent_module.CONFIG["SIGHTLINE_PROMPT"] = "full"
    for spec in [x for x in sys.argv[1:] if not x.startswith("--")]:
        model = Model(spec)
        model.vision = False
        print(f"\n{spec}: loaded in {model.check():.1f} s")
        counts, seconds, sizes = {"right": 0, "nothing": 0, "wrong": 0}, [], []
        tasks = FRESH if "--fresh" in sys.argv else TASKS
        for task, scene, wanted in tasks:
            started = time.perf_counter()
            kind, what, out = run(model, task, deepcopy(scene), wanted)
            seconds.append(time.perf_counter() - started)
            counts[kind] += 1
            if out.calls:
                sizes.append(out.tokens[0] / out.calls or model.timing.tokens_in)
            print(f"  {kind:8} {seconds[-1]:5.1f} s {out.calls} calls  {task}  ->  {what[:110]!r}", flush=True)
        print(f"{spec}: right {counts['right']}/{len(tasks)}, nothing done {counts['nothing']}, wrong {counts['wrong']}; "
              f"median {statistics.median(seconds):.2f} s; largest prompt {max(sizes, default=0):.0f} tokens")
        model.close()


if __name__ == "__main__":
    main()
