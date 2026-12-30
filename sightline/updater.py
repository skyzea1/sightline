"""In-app self-updater for Sightline Windows Installer & Portable releases from skyzea1/sightline."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from ._version import VERSION

REPO = "skyzea1/sightline"


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    exe_url: str
    sums_url: str
    size: int
    page_url: str
    notes: str = ""
    exe_name: str = "Sightline.exe"
    setup_url: str = ""
    setup_name: str = ""
    setup_size: int = 0


VERSION_RE = re.compile(r"^v?(0|[1-9]\d*)\.([0-9])\.([0-9])$")


def parse_version(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", tag or "")
    return tuple(int(n) for n in nums)


def is_valid_version(tag: str) -> bool:
    """Enforce MAJOR.[0-9].[0-9] where MAJOR is unlimited and MINOR/PATCH are 0-9."""
    return bool(VERSION_RE.fullmatch((tag or "").strip()))


def next_version(tag: str) -> str:
    """Increment tag with base-10 rollover on minor & patch (e.g. v1.0.9 -> v1.1.0, v1.9.9 -> v2.0.0, v9.9.9 -> v10.0.0)."""
    m = VERSION_RE.fullmatch((tag or "").strip())
    if not m:
        raise ValueError(f"Invalid version tag {tag!r}: expected vMAJOR.[0-9].[0-9]")
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    patch += 1
    if patch > 9:
        patch = 0
        minor += 1
    if minor > 9:
        minor = 0
        major += 1
    prefix = "v" if (tag or "").strip().startswith("v") else ""
    return f"{prefix}{major}.{minor}.{patch}"


def is_newer(remote_tag: str, current_tag: str = VERSION) -> bool:
    r, c = parse_version(remote_tag), parse_version(current_tag)
    if not r or not c:
        return bool(remote_tag) and remote_tag != current_tag
    n = max(len(r), len(c))
    return r + (0,) * (n - len(r)) > c + (0,) * (n - len(c))


def is_installed_build(target_exe: Path | None = None) -> bool:
    """Return True when running from an Inno Setup installation (unins000.exe or --onedir _internal folder)."""
    exe = Path(target_exe or sys.executable).resolve()
    parent = exe.parent
    return (parent / "unins000.exe").exists() or (parent / "_internal").is_dir()


def _valid_release_url(url: str, repo: str = REPO) -> bool:
    return url.startswith(f"https://github.com/{repo}/releases/download/")


def parse_sha256sums(text: str, filename: str = "Sightline.exe") -> str:
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            name = parts[-1].lstrip("*")
            if name.lower() == filename.lower():
                return parts[0].lower()
    return ""


def check(repo: str = REPO) -> ReleaseInfo:
    """Query the latest GitHub Release for this repository."""
    r = httpx.get(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Sightline-Updater"},
        timeout=15,
        follow_redirects=True,
    )
    if r.status_code == 404:
        raise RuntimeError("No releases published yet.")
    r.raise_for_status()
    data = r.json()
    tag = str(data.get("tag_name") or "").strip()
    page_url = str(data.get("html_url") or f"https://github.com/{repo}/releases")
    notes = str(data.get("body") or "").strip()
    exe_url = exe_name = sums_url = ""
    setup_url = setup_name = ""
    size = setup_size = 0
    fallback_exe = ("", "", 0)
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        low = name.lower()
        url = str(asset.get("browser_download_url") or "")
        if not _valid_release_url(url, repo):
            continue
        if low == "sha256sums.txt":
            sums_url = url
        elif low.startswith("sightline") and low.endswith("-setup.exe"):
            setup_url, setup_name, setup_size = url, name, int(asset.get("size") or 0)
        elif low.startswith("sightline") and low.endswith("-portable.exe"):
            exe_url, exe_name, size = url, name, int(asset.get("size") or 0)
        elif low == "sightline.exe":
            fallback_exe = (url, name, int(asset.get("size") or 0))
    if not exe_url and fallback_exe[0]:
        exe_url, exe_name, size = fallback_exe
    if not tag or (not exe_url and not setup_url):
        raise RuntimeError("Latest release does not contain a Sightline executable.")
    return ReleaseInfo(tag, exe_url, sums_url, size, page_url, notes, exe_name, setup_url, setup_name, setup_size)


def download_and_verify(
    info: ReleaseInfo,
    target_exe: Path,
    progress=None,
    repo: str = REPO,
    prefer_installer: bool | None = None,
    on_pct=None,
) -> Path:
    """Download the matching Installer or Portable EXE and verify SHA-256 against SHA256SUMS.txt."""
    use_setup = bool(info.setup_url) and (
        prefer_installer if prefer_installer is not None else is_installed_build(target_exe)
    )
    dl_url = info.setup_url if use_setup else info.exe_url
    dl_name = info.setup_name if use_setup else info.exe_name
    dl_size = info.setup_size if use_setup else info.size

    if not _valid_release_url(dl_url, repo):
        raise ValueError("Refused unexpected download URL.")
    if not info.sums_url or not _valid_release_url(info.sums_url, repo):
        raise ValueError("Release is missing SHA256SUMS.txt; refusing unverified update.")

    if progress:
        progress("Fetching checksums\u2026")
    if on_pct:
        on_pct(0.03)
    sums_resp = httpx.get(info.sums_url, headers={"User-Agent": "Sightline-Updater"}, timeout=20, follow_redirects=True)
    sums_resp.raise_for_status()
    expected = parse_sha256sums(sums_resp.text, dl_name) or (
        "" if use_setup else parse_sha256sums(sums_resp.text, "Sightline.exe")
    )
    if not expected:
        raise ValueError(f"Could not find {dl_name} hash in SHA256SUMS.txt.")

    if use_setup:
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", dl_name or f"Sightline-{info.tag}-Setup.exe")
        staged = Path(tempfile.gettempdir()) / safe_name
    else:
        staged = target_exe.with_name(target_exe.name + ".new")

    try:
        staged.write_bytes(b"")
    except OSError as e:
        raise PermissionError(f"Cannot write to {staged.parent}: move Sightline.exe to a writable folder.") from e

    seen = hashlib.sha256()
    got, last_pct = 0, -1
    try:
        with httpx.stream("GET", dl_url, headers={"User-Agent": "Sightline-Updater"}, timeout=90, follow_redirects=True) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or dl_size or 0)
            with staged.open("wb") as f:
                for chunk in r.iter_bytes(chunk_size=1 << 18):
                    seen.update(chunk)
                    f.write(chunk)
                    got += len(chunk)
                    if total:
                        pct = min(99, got * 100 // total)
                        if pct != last_pct:
                            last_pct = pct
                            if on_pct:
                                on_pct(0.05 + 0.90 * (pct / 100.0))
                            if progress:
                                progress(f"Downloading {info.tag}\u2026 {pct}% ({got // 1_000_000}/{max(1, total // 1_000_000)} MB)")
        if progress:
            progress("Verifying SHA-256\u2026")
        if on_pct:
            on_pct(0.97)
        if seen.hexdigest().lower() != expected:
            staged.unlink(missing_ok=True)
            raise ValueError("SHA-256 mismatch! Update rejected for safety.")
        if on_pct:
            on_pct(1.0)
        return staged
    except Exception:
        staged.unlink(missing_ok=True)
        raise


_PYI_ENV_KEYS = (
    "_MEIPASS", "_MEIPASS2", "_PYI_ARCHIVE_FILE", "_PYI_APPLICATION_HOME_DIR",
    "_PYI_PARENT_PROCESS_LEVEL", "_PYI_SPLASH_IPC", "TCL_LIBRARY", "TK_LIBRARY",
)


def _clean_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment stripped of PyInstaller temp variables so the restarted .exe runs clean."""
    env = dict(os.environ if base is None else base)
    mei = str(getattr(sys, "_MEIPASS", "") or "").lower()
    for k in list(env):
        if k.upper() in _PYI_ENV_KEYS or k.upper().startswith("_PYI_"):
            env.pop(k, None)
    for path_key in ("PATH", "Path"):
        if path_key in env:
            parts = env[path_key].split(os.pathsep)
            kept = [p for p in parts if not (mei and p.lower().startswith(mei)) and "_mei" not in Path(p).name.lower()]
            env[path_key] = os.pathsep.join(kept)
    return env


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def apply_and_restart(staged: Path, target_exe: Path) -> None:
    """Apply the downloaded update cleanly with zero black console popups and auto-launch Sightline."""
    if sys.platform != "win32":
        raise RuntimeError("Self-update restart is supported on Windows standalone builds only.")

    resolved_staged = staged.resolve()
    # Installed build: launch Inno Setup with /SILENT (clean native progress bar, zero console, auto-relaunch).
    if resolved_staged.name.lower().endswith("-setup.exe"):
        subprocess.Popen(
            [str(resolved_staged), "/SILENT", "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS"],
            env=_clean_env(),
            close_fds=True,
        )
        return

    # Portable build: run a completely hidden PowerShell helper (CREATE_NO_WINDOW only — never cmd.exe / timeout.exe).
    src = _ps_quote(str(resolved_staged))
    dst = _ps_quote(str(target_exe.resolve()))
    pid = os.getpid()
    clears = "; ".join(f"Remove-Item Env:{k} -ErrorAction SilentlyContinue" for k in _PYI_ENV_KEYS)
    ps_script = (
        f"{clears}; "
        f"try {{ Wait-Process -Id {pid} -Timeout 30 -ErrorAction SilentlyContinue }} catch {{}}; "
        f"$src = {src}; $dst = {dst}; "
        "for ($i = 0; $i -lt 40; $i++) { "
        "  try { Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop; break } "
        "  catch { Start-Sleep -Milliseconds 250 } "
        "}; "
        "Start-Sleep -Milliseconds 200; "
        "Start-Process -FilePath $dst"
    )
    encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    CREATE_NO_WINDOW = 0x08000000
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
        env=_clean_env(),
        creationflags=CREATE_NO_WINDOW,
        startupinfo=si,
        close_fds=True,
    )
