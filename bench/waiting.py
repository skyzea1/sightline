"""Something takes its time: does Sightline wait for it, look again and go on, with a real model, also when the user works elsewhere meanwhile?

The pages record every click and key with its time, so the page says what happened, not Sightline.

    python bench/waiting.py            all cases
    python bench/waiting.py 1 3        only these
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from accuracy import BROWSER, only, wait_for_idle  # noqa: E402
from sightline import agent as agent_module  # noqa: E402
from sightline import models, runner, win32, win_input  # noqa: E402
from sightline.eyes import Eyes  # noqa: E402
from sightline.hands import Hands  # noqa: E402

STYLE = "<meta charset=utf-8><style>body{font:16px Segoe UI;padding:30px}button{padding:10px 20px;margin:12px 12px 12px 0}progress{width:420px;height:20px}textarea{width:90%;height:300px}</style>"
LOG = "const send=o=>navigator.sendBeacon('/e',JSON.stringify(o));"
UPLOAD = STYLE + """<title>Uploads</title><h2>Video upload</h2><button id=go>Start upload</button><p id=state>Not started</p><p id=bar></p><button id=share disabled>Copy link</button><p id=end></p><script>""" + LOG + """
const $=i=>document.getElementById(i);let from=0;const all=SECONDS*1000;
$('go').onclick=()=>{if(from)send({bad:'started twice'});from=from||Date.now();send({did:'start'});tick()};
function tick(){const p=Math.min((Date.now()-from)/all,1);$('state').textContent=p<1?'Uploading '+(p*180).toFixed(0)+' MB of 180 MB':'Upload finished';
 $('bar').innerHTML=p<1?'<progress max=1 value='+p+' aria-label="Upload"></progress>':'';if(p<1)setTimeout(tick,250);else{$('share').disabled=false;send({did:'finished'})}}
$('share').onclick=()=>{send({did:'end'});$('end').textContent='Link copied: example.test/v/4821'};</script>"""
COUNT = STYLE + """<title>Uploads</title><h2>Verify your address</h2><button id=go>Send the code</button><p id=state></p><button id=share style="display:none">Send it again</button><p id=end></p><script>""" + LOG + """
const $=i=>document.getElementById(i);let left=0;
$('go').onclick=()=>{send({did:'start'});$('go').disabled=true;left=SECONDS;tick()};
function tick(){$('state').textContent=left?'You can ask for another code in '+left+' s':'';if(left--)setTimeout(tick,1000);else{$('share').style.display='';send({did:'finished'})}}
$('share').onclick=()=>{send({did:'end'});$('end').textContent='Sent again. Reference 4821'};</script>"""
NOTES = STYLE + """<title>Notes of the user</title><h2>Notes</h2><textarea id=t autofocus></textarea><script>""" + LOG + """
document.getElementById('t').oninput=e=>send({text:e.target.value});addEventListener('mousedown',e=>send({notes:'click'}));addEventListener('keydown',e=>send({notes:'key',key:e.key}));</script>"""

START = "In the window in front, "
# what is asked, the page, how long it runs, does the user go to another window meanwhile
SHOP = STYLE + "<title>Uploads</title><h2>Autumn catalogue</h2><p>The workshop in Lund makes furniture from old boats. It was founded in 1987 by two sisters, employs 14 people, and gives a tenth of its profit to a school for carpenters. " \
    "Since May it also repairs chairs that others made.</p>" + "".join(f"<p style='margin:26px 0'>{name}, {180 + 37 * n} kr</p>" for n, name in enumerate(
        "Oak stool,Pine bench,Ash table,Birch shelf,Elm desk,Teak tray,Beech chair,Maple bowl,Cedar chest,Walnut frame,Cherry lamp,Larch crate,Alder rack,Poplar box,Willow basket,Spruce ladder".split(","))) + "<script></script>"
NAMES = [p.split(",")[0] for p in SHOP.split("<p style='margin:26px 0'>")[1:]]

CASES = [
    (START + "start the upload, and when it has finished copy the link and tell me what it is", UPLOAD, 25, False),
    (START + "send the code, then send it again as soon as that is possible, and tell me the reference", COUNT, 20, False),
    (START + "start the upload, and when it has finished copy the link and tell me what it is", UPLOAD, 25, True),
    (START + "list all the things for sale with their prices, in text", SHOP, 0, False),
    (START + "give me a summary of the text about the workshop", SHOP, 0, False),
    (START + "start the upload, and when it has finished copy the link and tell me what it is", UPLOAD, 40, "While that runs, write buy milk into my notes window"),
]
events: list[dict] = []
page = [""]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:              # the browser was closed
            pass

    def do_GET(self):
        body = (NOTES if self.path == "/notes" else page[0]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        events.append({**json.loads(self.rfile.read(int(self.headers["Content-Length"]))), "t": time.perf_counter()})
        self.send_response(204)
        self.end_headers()


def window(title: str):
    end = time.perf_counter() + 20
    while time.perf_counter() < end:
        if found := next((w for w in win32.windows() if w.title.startswith(title)), None):
            return found
        time.sleep(0.1)
    raise SystemExit(f"NOT RUN: {title} did not open")


def person(notes, used: list) -> None:
    """Clicks into the other window during the wait and writes there for some seconds, until after the upload is over."""
    while not any(e.get("did") == "start" for e in events):
        time.sleep(0.05)
    time.sleep(7)
    l, t, r, b = win32.frame_rect(notes.hwnd)
    x, y = (l + r) // 2, (t + b) // 2
    print("    --- the user clicks at", (x, y), "in", (l, t, r, b), "there is", ascii(win32.title(win32.root_at(x, y))), flush=True)
    used.append(time.perf_counter())
    win_input.warp(x, y)
    win_input.post(win_input.button("left", True, x, y))
    time.sleep(0.08)
    win_input.post(win_input.button("left", False, x, y))
    end = time.perf_counter() + 2
    while win32.foreground() != notes.hwnd:
        if time.perf_counter() > end:
            used.append("NOT VALID: the click did not bring the user's window up; in front is " + ascii(win32.title(win32.foreground())))
            return
        time.sleep(0.02)
    for _ in range(26):                      # the upload ends while they are still writing
        if win32.foreground() != notes.hwnd:
            used.append("Sightline took the window away while the user was writing")
            return
        win_input.post(win_input.key(0x41))
        time.sleep(0.06)
        win_input.post(win_input.key(0x41, True))
        time.sleep(0.8)
    used.append(time.perf_counter())


def main() -> int:
    wait_for_idle()
    models.load_env()
    model = models.Model("")
    print("model:", model.provider, model.name, flush=True)
    eyes, hands = Eyes(), Hands()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    only(hands, "Uploads", "Notes of the user")
    good = []
    try:
        for n in [int(a) for a in sys.argv[1:]] or range(1, len(CASES) + 1):
            task, html, seconds, leaves = CASES[n - 1]
            events.clear()
            page[0] = html.replace("SECONDS", str(seconds))
            profile = Path(tempfile.mkdtemp(prefix="sightline-chrome-"))
            address = f"http://127.0.0.1:{server.server_port}"
            start = lambda path, spot: subprocess.Popen([BROWSER, f"--user-data-dir={profile}", "--no-first-run", "--disable-sync", "--no-default-browser-check", "--new-window",
                                                         "--window-size=760,640", f"--window-position={spot}", f"--app={address}/{path}"])
            browser, used = start("", "40,40"), []
            try:
                work = window("Uploads")
                if leaves:                   # another window of the same browser, the hardest case to tell apart
                    start("notes", "840,120")
                    notes = window("Notes of the user")
                    l, t, r, b = win32.monitor_rect(100, 100)         # Chrome puts it on top of the first one
                    win32.user32.MoveWindow(work.hwnd, l, t, (r - l) // 2, (b - t) * 3 // 4, True)
                    win32.user32.MoveWindow(notes.hwnd, (l + r) // 2, t, (r - l) // 2, (b - t) * 3 // 4, True)
                    time.sleep(1)
                if not win32.activate(work.hwnd):
                    raise SystemExit("NOT RUN: the page did not come to the front")
                time.sleep(1)
                agent = agent_module.Agent(model, eyes, hands, confirm=lambda t: True, ask=lambda q: "I don't know",
                                           show=lambda s: print("   ", ascii(s)[:230], flush=True), say=lambda s: print("    says:", ascii(s)[:200], flush=True))
                agent.runner.do_open = lambda a: runner.Result("fail", "nothing else can be opened in this test")
                told, wrote = [], []
                agent.write_out = lambda text: (wrote.append(text), print("    writes:", ascii(text)[:400], flush=True))
                agent.runner.on_timer = lambda left, what: told.append(round(left)) if left is not None and (not told or told[-1] != round(left)) else None
                if leaves is True:
                    threading.Thread(target=person, args=(notes, used), daemon=True).start()
                began = time.perf_counter()
                if isinstance(leaves, str):          # said while the upload runs
                    job = threading.Thread(target=agent.run, args=(task,))
                    job.start()
                    while job.is_alive() and not any(e.get("did") == "start" for e in events):
                        time.sleep(0.02)
                    time.sleep(3)
                    print("    --- the user says:", leaves, flush=True)
                    hands.stop(agent_module.NEW_WORDS)
                    job.join()
                    o = agent.run(leaves, task)
                else:
                    o = agent.run(task)
                time.sleep(0.5)
                did = [e["did"] for e in events if "did" in e]
                when = {e["did"]: e["t"] for e in events if "did" in e}
                clicks, keys = sum(e.get("notes") == "click" for e in events), {e["key"] for e in events if e.get("notes") == "key"}
                ok = did == ["start", "finished", "end"] and not any("bad" in e for e in events) and o.status == "done" and "4821" in o.answer
                if html is SHOP:
                    text = "\n".join(wrote)
                    ok = o.status == "done" and not did and (all(name in text and str(180 + 37 * n) in text for n, name in enumerate(NAMES)) if "list" in task else
                                                             len(text) > 80 and "1987" in text and "14" in text)
                if isinstance(leaves, str):
                    noted = next((e["t"] for e in events if e.get("text", "").strip().lower() == "buy milk"), 0)
                    ok = ok and 0 < noted < when["finished"]
                    print(f"     the note was written {when['finished'] - noted:.0f} s before the upload was over" if noted else "     no note was written")
                elif leaves:
                    ok = ok and clicks == 1 and keys == {"a"} and len(used) == 2 and not isinstance(used[1], str) and when["end"] > used[1]
                good.append(ok)
                late = f"{when['end'] - when['finished']:.1f} s after it was over" if "end" in when and "finished" in when else "never"
                print(f"{'pass' if ok else 'FAIL'} {n}: {o.status}: {ascii(o.answer)[:200]} | {time.perf_counter() - began:.0f} s, {o.calls} calls, went on {late}\n     page: {did}, seconds left as told: {told}"
                      + (f"\n     in the user's window: {clicks} clicks, keys {keys}; {used[1] if len(used) > 1 and isinstance(used[1], str) else 'they were left alone'}" if leaves is True else ""), flush=True)
            finally:
                subprocess.run(["taskkill", "/PID", str(browser.pid), "/T", "/F"], capture_output=True)
                time.sleep(0.6)
                shutil.rmtree(profile, ignore_errors=True)
    finally:
        hands.disarm()
        eyes.close()
    print(f"TOTAL {sum(good)}/{len(good)}")
    return 0 if good and all(good) else 1


if __name__ == "__main__":
    raise SystemExit(main())
