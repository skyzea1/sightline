"""Run a bounded Visual Memory check in a temporary Chrome profile. Esc stops."""
import subprocess
import tempfile
import time
from types import SimpleNamespace

from bench.accuracy import BROWSER
from sightline import benchmark, models, visual_memory, win32
from sightline.agent import Agent
from sightline.eyes import Eyes
from sightline.hands import Hands


def main():
    eyes, hands = Eyes(), Hands()
    models.CONFIG["SIGHTLINE_ADAPTIVE_FPS"] = "1"
    benchmark.LIMITS["memory"] = 10
    agent = Agent(SimpleNamespace(vision=True, scale="1000", swap=False), eyes, hands, confirm=lambda _: False)
    agent._logs = lambda: False
    window = None
    with tempfile.TemporaryDirectory(prefix="sightline-visual-", ignore_cleanup_errors=True) as profile:
        browser = subprocess.Popen([BROWSER, f"--user-data-dir={profile}", "--no-first-run",
                                    "--disable-sync", "--no-default-browser-check", "--window-size=1280,900",
                                    "--app=https://humanbenchmark.com/tests/memory"])
        try:
            end = time.monotonic() + 25
            while time.monotonic() < end:
                time.sleep(0.25)
                window = next((w for w in win32.windows() if w.pid == browser.pid and "Visual Memory" in w.title), None)
                if window and win32.activate(window.hwnd):
                    hands.arm()
                    scene = agent.runner.look()
                    if any(c.name == "Start" for c in scene.controls):
                        break
            else:
                raise RuntimeError("Visual Memory did not load")
            print(window.title, flush=True)
            hands.disarm()
            result = agent.run("unclear early transcript", exact=lambda: "Yo, I wanna test it out. So play this game, please, as fast as possible.")
            print(result.status, result.answer, result.calls, flush=True)
            assert result.status == "done" and result.calls == 0
            assert visual_memory.level(eyes.scene()) == benchmark.LIMITS["memory"] + 1
        finally:
            hands.disarm()
            eyes.close()
            if window:
                win32.user32.PostMessageW(window.hwnd, 0x0010, 0, 0)
            try:
                browser.wait(4)
            except subprocess.TimeoutExpired:
                browser.terminate()


if __name__ == "__main__":
    main()

