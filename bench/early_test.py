"""Does an app open while the user is still speaking? A generated voice speaks into the ear, everything is written down on this PC, and
Calculator really opens. No microphone, no AI model.

python bench/early_test.py
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sightline import app as app_module, natural  # noqa: E402
from sightline.agent import Outcome  # noqa: E402
from sightline.system import desktop  # noqa: E402
from sightline.voice import RATE, Ear, OnPC  # noqa: E402

SAY = "Open Calculator, and then please work out how much eighteen percent of two thousand four hundred and fifty is."


def main() -> int:
    if any("calculator" in x.title.lower() for x in desktop.windows(minimized=True)):
        raise SystemExit("NOT RUN: close Calculator first")
    app_module.SETTINGS = Path(tempfile.mkdtemp(prefix="sightline-early-")) / "window.json"
    app_module.SETTINGS.write_text('{"place": [420, 420], "speaker": false}')
    voice, quick, checks = natural.Kokoro(), OnPC(), []
    problem = voice.prepare() or quick.check()
    if problem:
        raise SystemExit(f"NOT RUN: {problem}")
    app = app_module.App(None, voice=False)

    def check(name, good, extra=""):
        checks.append(bool(good))
        print("pass" if good else "FAIL", name, extra, flush=True)

    def drive():
        mine = None
        try:
            app.ready.wait(15)
            app.agent.runner.apps.find("Calculator")          # the list of apps is there
            asked = []
            app.agent.run = lambda task, *_: asked.append((task, time.perf_counter())) or Outcome("done", "ok")
            app.ear = ear = Ear(app.heard, careful=quick)
            ear.quick, ear.peeked = quick, app._peeked
            sound = voice._make(SAY, natural.DEFAULT)
            sound = np.interp(np.arange(0, len(sound), natural.RATE / RATE), np.arange(len(sound)), sound).astype("float32")
            opened, spoke = [], time.perf_counter()

            def watch():
                while not opened and time.perf_counter() - spoke < 20:
                    opened.extend((x, time.perf_counter()) for x in desktop.windows() if x.title == "Calculator")
                    time.sleep(0.02)
            watcher = threading.Thread(target=watch)
            watcher.start()
            ear.feed(sound)
            over = time.perf_counter()
            ear.feed(np.zeros(int(1.2 * RATE), "float32"))
            watcher.join()
            end = time.perf_counter() + 10
            while not asked and time.perf_counter() < end:
                time.sleep(0.02)
            mine = opened[0][0] if opened else None
            check("it opens while the user still speaks", opened and opened[0][1] < over,
                  f"after {opened[0][1] - spoke:.1f} s of {over - spoke:.1f} s" if opened else "")
            check("and the whole request follows once, after the last word", len(asked) == 1 and asked[0][1] > over and "calculator" in asked[0][0].lower(),
                  f"{asked[0][1] - over:.1f} s later: {asked[0][0]}" if asked else "")
            check("the agent knows that it is open", app.agent._opened and app.agent._opened.title == "Calculator")
        finally:
            if mine:
                desktop.ask_close(mine.hwnd)
            app.ui.put(app.quit)

    driver = threading.Thread(target=drive, daemon=True)
    driver.start()
    app.root.mainloop()
    driver.join(5)
    print(f"TOTAL {sum(checks)}/{len(checks)}")
    return 0 if len(checks) == 3 and all(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
