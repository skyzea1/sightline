"""Does Sightline recognise and play a game that opens in a small window on a page with many games? In a real browser, with the games of a local
copy of QuickGameBench (see quick_games.py), so nothing reaches the site. No AI model. It uses the keyboard and mouse, and waits until nobody does.

python bench/popup_game.py balloon-guard --pictures folder
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from accuracy import BROWSER, wait_for_idle  # noqa: E402
from sightline import win32  # noqa: E402
from sightline.eyes import Eyes  # noqa: E402
from sightline.hands import Hands  # noqa: E402
from sightline.runner import Runner  # noqa: E402
from sightline.script import parse  # noqa: E402
from sightline.stage import frame_of, game_of  # noqa: E402

TITLE = "Sightline game list"
PAGE = """<!DOCTYPE html><title>{title}</title><style>body{{margin:0;background:#12141c;color:#eee;font:16px sans-serif}}a{{color:#8af;margin:12px;display:inline-block}}
dialog{{margin:auto;padding:0;background:#10151c;color:#eee;border:1px solid #333;border-radius:12px;overflow:hidden}}dialog[open]{{display:flex}}
iframe{{border:0;width:min(92vh,70vw);height:min(92vh,70vw)}}aside{{width:260px;padding:16px}}dialog::backdrop{{background:#000a}}</style>
<h1>Games</h1><a href="#">Balloon Guard</a><a href="#">Star Corridor</a><a href="#">Juggle Desk</a>
<dialog><iframe title="{name}" src="http://{server}/games/{game}/"></iframe><aside><h3>{name}</h3><button>Close</button></aside></dialog>
<script>document.querySelector('iframe').onload=e=>e.target.focus();document.querySelector('dialog').showModal()</script>"""


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("games", nargs="+")
    p.add_argument("--server", default="127.0.0.1:8123")
    p.add_argument("--look", action="store_true", help="only recognise it, do not play")
    p.add_argument("--pictures", type=Path, help="keep a picture of the end of each round here")
    a = p.parse_args()
    good = 0
    for game in a.games:
        wait_for_idle()
        folder = Path(tempfile.mkdtemp(prefix="sightline-popup-"))
        name = game.replace("-", " ").title()
        (folder / "list.html").write_text(PAGE.format(title=TITLE, name=name, server=a.server, game=game), "utf-8")
        browser = subprocess.Popen([BROWSER, f"--user-data-dir={folder / 'profile'}", "--no-first-run", "--disable-sync", "--no-default-browser-check",
                                    "--window-size=1100,760", "--window-position=40,20", f"--app={(folder / 'list.html').as_uri()}"])
        window = None
        try:
            end = time.time() + 15
            while not window and time.time() < end:
                time.sleep(0.2)
                window = next((x for x in win32.windows() if x.title.startswith(TITLE)), None)
            if not window:
                print("FAIL", game, "the window did not open")
                continue
            win32.activate(window.hwnd)
            eyes, hands = Eyes(), Hands()
            runner = Runner(eyes, hands)
            hands.arm()
            for _ in range(20):                          # the browser builds its list of controls when it is first asked
                time.sleep(0.5)
                scene = eyes.scene()
                if frame_of(scene):
                    break
            if win32.foreground() != window.hwnd:
                print("FAIL", game, "another window is in front")
                continue
            frame = frame_of(scene)
            print(game, "->", repr(game_of(scene)), "frame", frame and (frame.name, frame.rect), "known", runner.knows_game(scene), flush=True)
            if a.look:
                good += runner.knows_game(scene)
                continue
            result = runner.run(parse("play"))
            print("   ", result.status, result.note.split(". ")[0], flush=True)
            time.sleep(0.6)
            words = [c.name for c in eyes.scene().controls if c.role in ("text", "header") and c.name]
            print("    on the screen:", " | ".join(words)[:300], flush=True)
            if a.pictures:
                from PIL import Image
                a.pictures.mkdir(parents=True, exist_ok=True)
                Image.fromarray(eyes.screen.crop(window.rect, fresh=True)[0]).save(a.pictures / f"{game}.png")
            good += result.status != "fail"
            hands.disarm()
        finally:
            if window:
                win32.user32.PostMessageW(window.hwnd, 0x0010, 0, 0)
            try:
                browser.wait(6)
            except subprocess.TimeoutExpired:
                browser.kill()
    print(f"TOTAL {good}/{len(a.games)}")
    return 0 if good == len(a.games) else 1


if __name__ == "__main__":
    raise SystemExit(main())
