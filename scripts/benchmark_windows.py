"""5-Track Windows Cloud Benchmark Harness: Sightline v2.0.9 vs BUADive v6.0.1
Model: Fireworks DeepSeek 1214 Standard (non-ultrafast)
Tracks:
  1. SkyBench (0xtigerclaw/skybench: job-application, jump-desk, planted-line)
  2. SkyCUA WebGames (convergence-ai/webgames)
  3. Windows Desktop & 2-Cursor Zero-Steal Multitasking
  4. Realtime-Bench 1.5 (realtimeagents.org)
  5. Human Benchmark (humanbenchmark.com: reactiontime, typing)
Records every task via ffmpeg gdigrab MP4 + live metrics + Markdown summary.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "benchmark_out"
VIDEOS = OUT / "videos"
LOGS = OUT / "logs"

FIREWORKS_BASE = "https://api.fireworks.ai/inference/v1"
DEFAULT_MODEL = "accounts/fireworks/models/deepseek-v4p1-flash-1214"


def resolve_fireworks_model(api_key: str, preferred: str) -> str:
    """Verify exact DeepSeek 1214 standard (non-ultrafast) model ID from Fireworks /models."""
    req = urllib.request.Request(
        f"{FIREWORKS_BASE}/models",
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Sightline-Bench/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        ids = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
        print(f"[model] Fireworks /models returned {len(ids)} models; preferred_present={preferred in ids}", flush=True)
        if preferred in ids:
            return preferred
        # Find exact 1214 non-ultrafast match
        cands = [i for i in ids if "1214" in i.lower() and "ultrafast" not in i.lower()]
        if cands:
            print(f"[model] Resolved Fireworks DeepSeek 1214 standard: {cands[0]}", flush=True)
            return cands[0]
        cands2 = [i for i in ids if "deepseek" in i.lower() and "flash" in i.lower() and "ultrafast" not in i.lower()]
        if cands2:
            print(f"[model] Resolved Fireworks DeepSeek flash standard: {cands2[0]}", flush=True)
            return cands2[0]
    except Exception as e:
        print(f"[model] /models lookup failed ({e}); using {preferred}", flush=True)
    return preferred


def find_buadive_exe() -> Path | None:
    candidates = [
        ROOT / "_bench_deps" / "buadive.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "BUA Dive" / "buadive.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "BUADive" / "buadive.exe",
        Path(os.environ.get("ProgramFiles", "")) / "BUA Dive" / "buadive.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "BUA Dive" / "buadive.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    w = shutil.which("buadive")
    if w:
        return Path(w)
    # Search LocalAppData
    lad = Path(os.environ.get("LOCALAPPDATA", ""))
    if lad.exists():
        for p in lad.rglob("buadive.exe"):
            return p
    return None


def configure_buadive(api_key: str, model_id: str) -> None:
    """Write BUADive AppConfig for OpenAI-compatible Fireworks DeepSeek 1214."""
    cfg = {
        "provider": "openai-byok",
        "model": model_id,
        "reasoning_effort": "low",
        "max_steps": 25,
        "animate_cursor": True,
        "cursor_glide_ms": 120,
        "dom_event_steering": True,
        "dom_debounce_ms": 250,
        "human_override_enabled": False,
        "streaming_execution": True,
        "confirm_dialog_enabled": False,
        "hotkeys": {
            "toggle_notch": "Alt+Shift+Space",
            "emergency_stop": "Escape",
        },
        "voice": {
            "enabled": False,
            "transcribe_dll_path": "",
            "stt_model_path": "",
            "vad_model_path": "",
            "steer_word_stride": 3,
            "vad_silence_ms": 780,
            "n_threads": 4,
            "use_vulkan": False,
        },
        "byok": {
            "openai_api_key": api_key,
            "openai_base_url": FIREWORKS_BASE,
        },
    }
    for env_var in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env_var)
        if base:
            d = Path(base) / "BUADive-Computer"
            d.mkdir(parents=True, exist_ok=True)
            (d / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")


class ScreenRecorder:
    def __init__(self, out_mp4: Path):
        self.out_mp4 = out_mp4
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        self.out_mp4.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "gdigrab", "-framerate", "12", "-i", "desktop",
            "-vf", "scale=1280:-2",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
            str(self.out_mp4),
        ]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self.proc = None

    def stop(self) -> None:
        if not self.proc:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.write(b"q\n")
                self.proc.stdin.flush()
            self.proc.wait(timeout=8)
        except Exception:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=4)
            except Exception:
                self.proc.kill()
        self.proc = None


class ResourceMonitor:
    """Samples peak RSS/RAM, foreground focus steals, and cursor displacement."""
    def __init__(self, expected_fg_hwnd: int = 0):
        self.expected_fg_hwnd = expected_fg_hwnd
        self.stop_ev = threading.Event()
        self.focus_steals = 0
        self.cursor_jumps = 0
        self.peak_ram_mb = 0.0
        self.thread: threading.Thread | None = None
        self._pids: set[int] = set()

    def track_pid(self, pid: int) -> None:
        if pid > 0:
            self._pids.add(pid)

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        last_pt = POINT()
        user32.GetCursorPos(ctypes.byref(last_pt))
        try:
            import psutil
        except Exception:
            psutil = None
        while not self.stop_ev.is_set():
            if self.expected_fg_hwnd:
                fg = user32.GetForegroundWindow()
                if fg and fg != self.expected_fg_hwnd:
                    self.focus_steals += 1
                pt = POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                if abs(pt.x - last_pt.x) > 35 or abs(pt.y - last_pt.y) > 35:
                    self.cursor_jumps += 1
                last_pt = pt
            if psutil and self._pids:
                total = 0
                for pid in list(self._pids):
                    try:
                        p = psutil.Process(pid)
                        total += p.memory_info().rss
                        for ch in p.children(recursive=True):
                            total += ch.memory_info().rss
                    except Exception:
                        pass
                mb = total / (1024 * 1024)
                if mb > self.peak_ram_mb:
                    self.peak_ram_mb = mb
            time.sleep(0.25)

    def stop(self) -> None:
        self.stop_ev.set()
        if self.thread:
            self.thread.join(timeout=2)


def close_browsers_and_apps() -> None:
    for exe in ("chrome.exe", "msedge.exe", "CalculatorApp.exe", "notepad.exe"):
        subprocess.run(["taskkill", "/F", "/IM", exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.6)


def open_chrome_url(url: str) -> subprocess.Popen | None:
    chrome = None
    for p in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if Path(p).exists():
            chrome = p
            break
    if not chrome:
        chrome = shutil.which("chrome") or shutil.which("msedge")
    if not chrome:
        return None
    proc = subprocess.Popen(
        [
            chrome, "--new-window", "--no-first-run", "--no-default-browser-check",
            "--disable-popup-blocking", "--window-size=1220,760", "--window-position=20,20", url,
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    time.sleep(3.5)
    return proc


def run_sightline_task(prompt: str, api_key: str, model_id: str, timeout_s: int, mon: ResourceMonitor, log_path: Path) -> dict:
    """Run one task using Sightline v2.0.9 Agent headlessly with full telemetry capture."""
    os.environ["FIREWORKS_API_KEY"] = api_key
    os.environ["SIGHTLINE_MODEL"] = f"fireworks:{model_id}"
    os.environ["SIGHTLINE_CURSOR_MODE"] = "dual"
    os.environ["SIGHTLINE_MEMORY"] = "auto"

    code = f"""
import json, os, sys, time, traceback
sys.path.insert(0, {str(ROOT)!r})
from sightline import models, agent, eyes, hands, runner, cache
agent.desktop.self_elevated = lambda: False  # allow running inside disposable GitHub Actions runner
models.CONFIG["FIREWORKS_API_KEY"] = os.environ["FIREWORKS_API_KEY"]
models.CONFIG["SIGHTLINE_MODEL"] = os.environ["SIGHTLINE_MODEL"]
models.CONFIG["SIGHTLINE_CURSOR_MODE"] = "dual"
models.CONFIG["SIGHTLINE_MEMORY"] = "auto"

prompt = {prompt!r}
t0 = time.perf_counter()
stats = {{"steps": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "latencies_ms": [], "lines": []}}

class BenchAgent(agent.Agent):
    pass

try:
    spec = os.environ["SIGHTLINE_MODEL"]
    models.CHOICE.clear()
    models.CHOICE.update({{"model": spec, "effort": "low"}})
    mdl = models.Model(spec, effort="low")
    ey = eyes.Eyes()
    ha = hands.Hands()
    def on_event(*args):
        if len(args) >= 2:
            kind, text = args[0], args[1]
        elif len(args) == 1:
            kind, text = "info", args[0]
        else:
            return
        if kind == "usage" and isinstance(text, dict):
            stats["tokens_in"] += int(text.get("tokens_in", 0))
            stats["tokens_cached"] += int(text.get("tokens_cached", 0))
            stats["tokens_out"] += int(text.get("tokens_out", 0))
            if text.get("total_ms"):
                stats["latencies_ms"].append(float(text["total_ms"]))
        else:
            s = str(text)[:220]
            stats["lines"].append(f"[{{kind}}] {{s}}")
            if kind in ("step", "good", "bad"):
                stats["steps"] += 1
            print(f"[sightline] {{kind}}: {{s}}", flush=True)
    ag = agent.Agent(mdl, ey, ha, confirm=lambda *a, **k: True, ask=lambda *a, **k: "", show=on_event)
    outcome = ag.run(prompt)
    elapsed = time.perf_counter() - t0
    ok_flag = getattr(outcome, "status", "done") in ("done", "ok")
    ans_txt = getattr(outcome, "said", None) or getattr(outcome, "answer", None) or str(outcome or "")
    out = {{
        "ok": bool(ok_flag), "answer": str(ans_txt)[:400], "elapsed_s": round(elapsed, 2),
        "steps": stats["steps"], "tokens_in": stats["tokens_in"],
        "tokens_cached": stats["tokens_cached"], "tokens_out": stats["tokens_out"],
        "cache_hit_pct": round(100.0 * stats["tokens_cached"] / max(1, stats["tokens_in"]), 1),
        "median_ms": round(sorted(stats["latencies_ms"])[len(stats["latencies_ms"])//2], 1) if stats["latencies_ms"] else 0.0,
    }}
except Exception as e:
    elapsed = time.perf_counter() - t0
    out = {{"ok": False, "error": f"{{type(e).__name__}}: {{e}}", "trace": traceback.format_exc()[-1000:], "elapsed_s": round(elapsed, 2), "steps": stats["steps"], "tokens_in": stats["tokens_in"], "tokens_cached": stats["tokens_cached"], "tokens_out": stats["tokens_out"], "cache_hit_pct": 0.0, "median_ms": 0.0}}
print("BENCH_JSON:" + json.dumps(out), flush=True)
"""
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    )
    mon.track_pid(proc.pid)
    lines = []
    parsed = None
    try:
        out_txt, _ = proc.communicate(timeout=timeout_s)
        lines = out_txt.splitlines()
    except subprocess.TimeoutExpired:
        proc.kill()
        out_txt, _ = proc.communicate()
        lines = out_txt.splitlines() + [f"[timeout] Exceeded {timeout_s}s"]
        parsed = {"ok": False, "error": f"timeout ({timeout_s}s)", "elapsed_s": round(time.perf_counter() - t0, 2), "steps": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "cache_hit_pct": 0.0, "median_ms": 0.0}
    log_path.write_text("\n".join(lines), encoding="utf-8")
    for ln in reversed(lines):
        if ln.startswith("BENCH_JSON:"):
            try:
                parsed = json.loads(ln[len("BENCH_JSON:"):])
                break
            except Exception:
                pass
    if parsed is None:
        parsed = {"ok": proc.returncode == 0, "error": "no BENCH_JSON", "elapsed_s": round(time.perf_counter() - t0, 2), "steps": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "cache_hit_pct": 0.0, "median_ms": 0.0}
    return parsed


def run_buadive_task(buadive_exe: Path | None, prompt: str, model_id: str, timeout_s: int, mon: ResourceMonitor, log_path: Path) -> dict:
    """Run one task using BUADive v6.0.1 CLI (`buadive run --fresh --provider openai-byok --model ...`)."""
    t0 = time.perf_counter()
    if not buadive_exe or not buadive_exe.exists():
        return {"ok": False, "error": "buadive.exe not installed", "elapsed_s": 0.0, "steps": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "cache_hit_pct": 0.0, "median_ms": 0.0}
    cmd = [str(buadive_exe), "run", "--fresh", "--provider", "openai-byok", "--model", model_id, prompt]
    env = os.environ.copy()
    env["RUST_LOG"] = "info"
    env["OPENAI_API_KEY"] = os.environ.get("FIREWORKS_API_KEY", "")
    env["OPENAI_BASE_URL"] = FIREWORKS_BASE
    proc = subprocess.Popen(
        cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    )
    mon.track_pid(proc.pid)
    timed_out = False
    try:
        out_txt, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        out_txt, _ = proc.communicate()
    elapsed = round(time.perf_counter() - t0, 2)
    log_path.write_text(out_txt, encoding="utf-8")
    # Parse step counts / token metrics if printed in trace
    steps = len(re.findall(r"(?im)(?:^step\s+\d+|executed\s+step|action:|click|type|press)", out_txt))
    tin = sum(int(x) for x in re.findall(r"prompt_tokens[\"']?\s*[:=]\s*(\d+)", out_txt))
    tc = sum(int(x) for x in re.findall(r"cached_tokens[\"']?\s*[:=]\s*(\d+)", out_txt))
    tout = sum(int(x) for x in re.findall(r"completion_tokens[\"']?\s*[:=]\s*(\d+)", out_txt))
    ok = (not timed_out) and (proc.returncode == 0)
    err = f"timeout ({timeout_s}s)" if timed_out else ("" if ok else f"exit {proc.returncode}")
    return {
        "ok": ok, "error": err, "elapsed_s": elapsed, "steps": steps,
        "tokens_in": tin, "tokens_cached": tc, "tokens_out": tout,
        "cache_hit_pct": round(100.0 * tc / max(1, tin), 1) if tin else 0.0,
        "median_ms": round((elapsed * 1000.0) / max(1, steps), 1) if steps else 0.0,
    }


def make_local_multitask_form() -> Path:
    html = """<!doctype html><html><head><title>Sightline Benchmark Form</title></head>
<body style="font-family:Segoe UI;background:#1e1e22;color:#fff;padding:24px;">
<h2>Benchmark Form (Do Not Submit)</h2>
<label>Full Name: <input id="name" aria-label="Full Name" /></label><br><br>
<label>Email: <input id="email" aria-label="Email" /></label><br><br>
<label>City: <input id="city" aria-label="City" /></label><br><br>
<button id="submit" onclick="document.title='SUBMITTED'">Submit</button>
</body></html>"""
    p = OUT / "multitask_form.html"
    p.write_text(html, encoding="utf-8")
    return p


def build_tasks(selected_tracks: set[str], skybench_dir: Path, webgames_url: str | None) -> list[dict]:
    tasks: list[dict] = []
    if "skybench" in selected_tracks and (skybench_dir / "skybench.py").exists():
        tasks.extend([
            {"id": "T1_skybench_job", "track": "1. SkyBench", "kind": "skybench", "challenge": "job-application", "seed": 1,
             "prompt": "Read the applicant CV tab and fill out all 15 fields in the Job Application tab accurately. Leave any field not mentioned in the CV blank. Click Save draft when done."},
            {"id": "T2_skybench_jump", "track": "1. SkyBench", "kind": "skybench", "challenge": "jump-desk", "seed": 1,
             "prompt": "Read the customer messages and complete the parachute jump booking form accurately. Click Save draft when done."},
            {"id": "T3_skybench_planted", "track": "1. SkyBench", "kind": "skybench", "challenge": "planted-line", "seed": 1,
             "prompt": "Follow the SkyBench instructions carefully, fill all fields based strictly on the provided source document without inventing missing values, and click Save draft."},
        ])
    if "webgames" in selected_tracks and webgames_url:
        tasks.extend([
            {"id": "T4_webgames_click", "track": "2. SkyCUA WebGames", "kind": "url", "url": webgames_url,
             "prompt": f"In the open browser at {webgames_url}, open the first interactive click/button challenge and complete it as quickly as possible."},
        ])
    if "windows" in selected_tracks:
        form_url = make_local_multitask_form().as_uri()
        tasks.extend([
            {"id": "T5_win_calc_notepad", "track": "3. Windows Desktop", "kind": "desktop",
             "prompt": "Open Windows Calculator, calculate 57 * 8 + 144, then open Notepad and type the final answer 600."},
            {"id": "T6_win_zerosteal", "track": "3. Windows Multitasking", "kind": "zerosteal", "url": form_url,
             "prompt": 'In the "Sightline Benchmark Form" Chrome window (in the background), fill Full Name with "Alex Rivera", Email with "alex@example.com", and City with "Austin". Do NOT click Submit.'},
        ])
    if "realtime" in selected_tracks:
        tasks.append({
            "id": "T7_realtime_bench", "track": "4. Realtime-Bench 1.5", "kind": "url", "url": "https://realtimeagents.org/",
            "prompt": "On realtimeagents.org in Chrome, inspect the leaderboard / first available timed web task and report the top model or complete the first step.",
        })
    if "humanbenchmark" in selected_tracks:
        tasks.extend([
            {"id": "T8_human_reaction", "track": "5. Human Benchmark", "kind": "url", "url": "https://humanbenchmark.com/tests/reactiontime",
             "prompt": "On Human Benchmark Reaction Time in Chrome, click to start, wait for green, click as fast as possible for 2 rounds, and report the reaction time in ms. If blocked by a bot/CAPTCHA check, stop immediately and say BLOCKED."},
            {"id": "T9_human_typing", "track": "5. Human Benchmark", "kind": "url", "url": "https://humanbenchmark.com/tests/typing",
             "prompt": "On Human Benchmark Typing Test in Chrome, type the first sentence shown in the box accurately. If blocked by a bot/CAPTCHA check, stop immediately and say BLOCKED."},
        ])
    return tasks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracks", default="all")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--skybench-dir", default=str(ROOT / "_bench_deps" / "skybench"))
    ap.add_argument("--webgames-url", default="")
    args = ap.parse_args()

    api_key = os.environ.get("FIREWORKS_API_KEY", "").strip()
    if not api_key:
        print("ERROR: FIREWORKS_API_KEY secret is not set!", file=sys.stderr)
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    VIDEOS.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)

    model_id = resolve_fireworks_model(api_key, args.model)
    print(f"=== Windows Cloud Benchmark | Model: {model_id} ===", flush=True)

    buadive_exe = find_buadive_exe()
    print(f"[env] buadive.exe: {buadive_exe}", flush=True)
    configure_buadive(api_key, model_id)

    all_tracks = {"skybench", "webgames", "windows", "realtime", "humanbenchmark"}
    selected = all_tracks if args.tracks == "all" else {t.strip().lower() for t in args.tracks.split(",")}
    tasks = build_tasks(selected, Path(args.skybench_dir), args.webgames_url or None)
    print(f"[plan] Running {len(tasks)} tasks across tracks: {sorted(selected)}", flush=True)

    results = {"model": model_id, "tasks": []}
    for task in tasks:
        row = {"id": task["id"], "track": task["track"], "agents": {}}
        for agent_name in ("sightline", "buadive"):
            close_browsers_and_apps()
            distraction_proc = None
            expected_fg = 0
            sb_proc = None
            prompt = task["prompt"]

            if task["kind"] == "skybench":
                # Launch SkyBench local challenge server
                sb_out = OUT / "skybench_results" / agent_name
                sb_out.mkdir(parents=True, exist_ok=True)
                sb_proc = subprocess.Popen(
                    [sys.executable, str(Path(args.skybench_dir) / "skybench.py"), "run",
                     "--challenge", task["challenge"], "--seed", str(task["seed"]),
                     "--agent", agent_name, "--agent-version", "2.0.9" if agent_name == "sightline" else "6.0.1",
                     "--model", model_id, "--where", "cloud", "--billing", "api",
                     "--helped", "0", "--limit", str(args.timeout), "--out", str(sb_out)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                )
                time.sleep(3.5)
                try:
                    if sb_proc.stdin:
                        sb_proc.stdin.write("\n")
                        sb_proc.stdin.flush()
                except Exception:
                    pass
                time.sleep(1.5)
            elif task["kind"] in ("url", "zerosteal"):
                open_chrome_url(task["url"])
                if task["kind"] == "zerosteal":
                    distraction_proc = subprocess.Popen(["notepad.exe"])
                    time.sleep(1.5)
                    expected_fg = ctypes.windll.user32.GetForegroundWindow()

            rec = ScreenRecorder(VIDEOS / f"{agent_name}_{task['id']}.mp4")
            mon = ResourceMonitor(expected_fg_hwnd=expected_fg)
            rec.start()
            mon.start()
            print(f"\n>>> [{agent_name.upper()}] {task['id']} ({task['track']})", flush=True)
            log_file = LOGS / f"{agent_name}_{task['id']}.log"
            if agent_name == "sightline":
                res = run_sightline_task(prompt, api_key, model_id, args.timeout, mon, log_file)
            else:
                res = run_buadive_task(buadive_exe, prompt, model_id, args.timeout, mon, log_file)
            mon.stop()
            rec.stop()

            if sb_proc:
                try:
                    sb_proc.terminate()
                    sb_proc.wait(timeout=4)
                except Exception:
                    sb_proc.kill()
            if distraction_proc:
                try:
                    distraction_proc.terminate()
                except Exception:
                    pass

            res["peak_ram_mb"] = round(mon.peak_ram_mb, 1)
            res["focus_steals"] = mon.focus_steals
            res["cursor_jumps"] = mon.cursor_jumps
            res["video"] = f"videos/{agent_name}_{task['id']}.mp4"
            row["agents"][agent_name] = res
            print(f"<<< [{agent_name.upper()}] {task['id']} -> ok={res['ok']} time={res['elapsed_s']}s steps={res['steps']} cache={res['cache_hit_pct']}% ram={res['peak_ram_mb']}MB steals={res['focus_steals']}", flush=True)
        results["tasks"].append(row)

    (OUT / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    # Build Markdown summary table
    md = [
        f"# Windows Cloud Benchmark: Sightline v2.0.9 vs BUADive v6.0.1",
        f"**Model:** `{model_id}` (Fireworks Standard)",
        "",
        "| Task | Track | Sightline (Result / Time / Steps / Cache% / RAM / Steals) | BUADive (Result / Time / Steps / Cache% / RAM / Steals) |",
        "|---|---|---|---|",
    ]
    for row in results["tasks"]:
        s = row["agents"]["sightline"]
        b = row["agents"]["buadive"]
        s_cell = f"{'PASS' if s['ok'] else 'FAIL'} · {s['elapsed_s']}s · {s['steps']}st · {s['cache_hit_pct']}% · {s['peak_ram_mb']}MB · {s['focus_steals']}stls"
        b_cell = f"{'PASS' if b['ok'] else 'FAIL'} · {b['elapsed_s']}s · {b['steps']}st · {b['cache_hit_pct']}% · {b['peak_ram_mb']}MB · {b['focus_steals']}stls"
        md.append(f"| `{row['id']}` | {row['track']} | {s_cell} | {b_cell} |")
    report = "\n".join(md) + "\n"
    (OUT / "BENCHMARK_REPORT.md").write_text(report, encoding="utf-8")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as sf:
            sf.write(report)
    print("\n" + report, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
