"""Scrolling in a real Chrome window: a long page, and a window where only a list at the side scrolls. No model, no key.

python bench/scroll_test.py        Takes over the mouse for about half a minute, in its own test window.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from accuracy import BROWSER, only, wait_for_idle  # noqa: E402
from sightline import win32  # noqa: E402
from sightline.eyes import Eyes  # noqa: E402
from sightline.hands import Hands  # noqa: E402
from sightline.runner import Runner  # noqa: E402
from sightline.script import parse  # noqa: E402

PAGE = """<!doctype html><meta charset=utf-8><title>Sightline scroll test</title>
<style>body{font:15px Segoe UI;margin:12px}p{height:60px;margin:0}
.side{display:flex;height:94vh;overflow:hidden}.side #list{width:260px;overflow-y:auto}.side #still{flex:1;padding:40px}</style>
<div id=box><div id=list></div><div id=still></div></div><script>
const side=location.hash=='#side',list=document.getElementById('list');
if(side){document.getElementById('box').className='side';document.getElementById('still').textContent='Nothing scrolls here'}
for(let i=1;i<=200;i++){const p=document.createElement('p');p.textContent=i==120?'Refunds and returns':'Paragraph number '+i;list.append(p)}
const at=()=>side?list:document.scrollingElement;
setInterval(()=>{const e=at(),r=list.children[119].getBoundingClientRect();
fetch('/at',{method:'POST',body:JSON.stringify({top:e.scrollTop,most:e.scrollHeight-e.clientHeight,seen:r.top>=0&&r.bottom<=innerHeight})})},60)
</script>"""
now: dict = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE.encode())

    def do_POST(self):
        now.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


def main() -> int:
    wait_for_idle()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    eyes, hands = Eyes(), Hands()
    only(hands, "Sightline scroll test")
    results = []
    lines = [('scroll to "Refunds and returns"', lambda: now["seen"]), ("scroll bottom", lambda: now["top"] >= now["most"] - 2),
             ('scroll to "Refunds and returns"', lambda: now["seen"]), ("scroll top", lambda: now["top"] < 2),
             ("scroll down 3", lambda: now["top"] > 100)]
    for mode in ("page", "side"):
        now.clear()
        browser = subprocess.Popen([BROWSER, f"--user-data-dir={tempfile.mkdtemp(prefix='sightline-chrome-')}", "--no-first-run", "--disable-sync",
                                    "--no-default-browser-check", "--window-size=1100,700", "--window-position=60,60",
                                    f"--app=http://127.0.0.1:{server.server_port}/#{mode}"])
        try:
            end, win = time.perf_counter() + 20, None
            while not (win and now and win32.activate(win.hwnd)) and time.perf_counter() < end:
                time.sleep(0.1)
                win = next((w for w in win32.windows() if w.title.startswith("Sightline scroll test")), None)
            hands.arm()
            runner = Runner(eyes, hands, confirm=lambda t: False)
            for _ in range(20):              # Chrome tells about its page only a moment after it was first asked
                if eyes.scene().panes:
                    break
                time.sleep(0.2)
            print(mode, "panes", eyes.scene().panes)
            for line, good in lines:
                result = runner.run(parse(line))
                time.sleep(0.5)
                fine = result.go_on and good()
                results.append(fine)
                print("pass" if fine else "FAIL", mode, f"{line}: {result.status}, {result.note} ({result.ms:.0f} ms)", "" if fine else now)
        finally:
            if win:
                win32.user32.PostMessageW(win.hwnd, 0x0010, 0, 0)
            try:
                browser.wait(5)
            except subprocess.TimeoutExpired:
                browser.kill()
    eyes.close()
    print(f"{sum(results)}/{len(results)}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
