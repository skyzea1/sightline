"""ChatGPT subscription access through the local Codex app server over stdio."""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import weakref
from contextlib import closing, suppress
from pathlib import Path

from . import cache
from .models import LEVELS, IncompleteReply, Model, ModelError, Offer, Timing


def _executable() -> str:
    path = shutil.which("codex")
    if not path and os.name == "nt":
        # A shortcut can inherit a PATH older than the Codex desktop installation.
        path = shutil.which(str(Path.home() / "AppData/Local/Programs/OpenAI/Codex/bin/codex.exe"))
    if not path:
        raise ModelError("Install the Codex CLI, then run codex login and choose Sign in with ChatGPT.")
    return path


def _read(stdout, inbox):
    try:
        with stdout:
            for line in stdout:
                inbox.put(line)
    finally:
        inbox.put(None)


def _stop(process):
    with suppress(OSError):
        process.stdin.close()
    try:
        process.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class _Server:
    """One request at a time. A reader thread lets Esc interrupt even a silent turn."""
    def __init__(self):
        args = [_executable(), "app-server", "--stdio", "-c", 'model_provider="openai"',
                "-c", 'web_search="disabled"', "-c", "mcp_servers={}", "-c", "project_doc_max_bytes=0",
                "--disable", "apps", "--disable", "plugins", "--disable", "hooks", "--disable", "shell_tool"]
        env = os.environ.copy()
        for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
            env.pop(name, None)
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         cwd=Path.home(), env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            raise ModelError("Could not start Codex. Check the Codex CLI installation.") from e
        self.close = weakref.finalize(self, _stop, self.proc)
        self.inbox = queue.Queue()
        self.number = 0
        threading.Thread(target=_read, args=(self.proc.stdout, self.inbox), daemon=True).start()

    def send(self, **message):
        try:
            self.proc.stdin.write((json.dumps(message) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise ModelError("Codex disconnected. Check that codex app-server can start.") from e

    def receive(self, tick, deadline):
        while True:
            tick()
            if time.monotonic() >= deadline:
                raise ModelError("Codex took too long to respond.")
            try:
                line = self.inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                raise ModelError("Codex disconnected. Check that codex app-server can start.")
            try:
                msg = json.loads(line)
            except ValueError as e:
                raise ModelError("Codex sent an unreadable reply.") from e
            if "method" in msg and "id" in msg:
                # Sightline alone handles desktop actions and permissions.
                self.send(id=msg["id"], error={"code": -32601, "message": "Tools are unavailable"})
                raise ModelError("Codex requested a tool instead of answering Sightline.")
            return msg

    def call(self, method, params, tick):
        self.number += 1
        self.send(id=self.number, method=method, params=params)
        deadline = time.monotonic() + 30
        while True:
            msg = self.receive(tick, deadline)
            if msg.get("id") == self.number:
                if error := msg.get("error"):
                    raise ModelError(f"Codex: {error['message'][:300]}")
                return msg["result"]

    def connect(self, tick):
        if not self.number:
            self.call("initialize", {"clientInfo": {"name": "sightline", "version": "1.0"},
                                     "capabilities": {"experimentalApi": True}}, tick)
            self.send(method="initialized")
        account = self.call("account/read", {"refreshToken": False}, tick).get("account")
        if not account or account.get("type") != "chatgpt":
            raise ModelError("Run codex login in a terminal and sign in with ChatGPT to use your subscription.", 401)


def offers() -> list[Offer]:
    found = []
    with closing(_Server()) as server:
        tick = lambda: None
        server.connect(tick)
        cursor = None
        while True:
            page = server.call("model/list", {"cursor": cursor, "includeHidden": False}, tick)
            for row in page["data"]:
                name = row.get("model") or row["id"]
                levels = [item["reasoningEffort"] for item in row.get("supportedReasoningEfforts", [])]
                offer = Offer(name, row.get("displayName") or name, vision="image" in row.get("inputModalities", []),
                              levels=[x for x in LEVELS if x in levels], context=cache.extract_model_context(row))
                found.insert(0 if row.get("isDefault") else len(found), offer)
            cursor = page.get("nextCursor")
            if not cursor:
                break
    if not found:
        raise ModelError("Codex listed no models for this ChatGPT account.")
    return found


def _input(text, image, earlier):
    items = [{"type": "text", "text": text}]
    if image:
        for label, picture in [*earlier, ("The screen now:" if earlier else "", image)]:
            if label:
                items.append({"type": "text", "text": label})
            items.append({"type": "image", "url": "data:image/jpeg;base64," + picture})
    return items


class Client:
    """Keep one server warm. Concurrent calibration and background requests use separate servers."""
    def __init__(self):
        self.idle = None
        self.closed = False
        self.lock = threading.Lock()

    def close(self):
        with self.lock:
            self.closed = True
            if self.idle:
                self.idle.close()
                self.idle = None

    def stream(self, model: Model, system, text, image, earlier, effort, max_tokens,
               history: list[dict] | None = None, session_id: str = ""):
        model.tick()
        model.timing = timing = Timing()
        started = time.monotonic()
        with self.lock:
            if self.closed:
                raise ModelError("The Codex connection is closed.")
            server, self.idle = self.idle, None
        if not server or server.proc.poll() is not None:
            server = _Server()
        try:
            server.connect(model.tick)
            # Each prompt already contains Sightline's context. Never carry over a previous task.
            options = {"ephemeral": True, "modelProvider": "openai", "sandbox": "read-only",
                       "approvalPolicy": "never", "environments": [],
                       "baseInstructions": f"Return only the requested text. Do not use tools. Limit your reply to {max_tokens} tokens.\n{system}"}
            if model.name != "default":
                options["model"] = model.name
            thread = server.call("thread/start", options, model.tick)["thread"]["id"]
            full_text = text
            if history:
                prior = []
                for m in history:
                    role = "User" if m.get("role") == "user" else "Assistant"
                    prior.append(f"{role}: {cache._extract_text_only(m.get('content', ''))}")
                full_text = "\n\n".join(prior) + "\n\n" + text
            params = {"threadId": thread, "input": _input(full_text, image, earlier)}
            if effort:
                params["effort"] = effort
            turn = server.call("turn/start", params, model.tick)["turn"]["id"]
            yield from _reply(server, model, thread, turn, timing, started)
            server.call("thread/unsubscribe", {"threadId": thread}, model.tick)
            with self.lock:
                if not self.closed and not self.idle:
                    self.idle, server = server, None
        finally:
            timing.total = (time.monotonic() - started) * 1000
            model.thinking = False
            if server:
                server.close()


def _reply(server, model, thread, turn, timing, started):
    message = None
    while True:
        event = server.receive(model.tick, started + 180)
        method, data = event.get("method"), event.get("params", {})
        if data.get("threadId") != thread or data.get("turnId", turn) != turn:
            continue
        if method == "item/started":
            item = data["item"]
            if item["type"] == "reasoning":
                model.thinking = True
            if item["type"] == "agentMessage" and item.get("phase") != "commentary":
                message = item["id"]
        elif method == "item/agentMessage/delta" and message and data["itemId"] == message:
            model.thinking = False
            if not timing.first:
                timing.first = (time.monotonic() - started) * 1000
            yield data["delta"]
        elif method == "thread/tokenUsage/updated":
            usage = data["tokenUsage"]["last"]
            timing.tokens_in, timing.tokens_out = usage["inputTokens"], usage["outputTokens"]
            timing.tokens_cached = cache.normalize_cached_tokens(usage)
        elif method == "turn/completed" and data["turn"]["id"] == turn:
            result = data["turn"]
            if result["status"] != "completed":
                error = result.get("error") or {}
                problem = IncompleteReply if timing.first else ModelError
                raise problem("Codex: " + (error.get("message") or result["status"])[:300])
            return
