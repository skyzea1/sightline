"""Generate clean GitHub Release notes from CHANGELOG.md (or git commits) with inline SHA-256 checksums."""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

_CATEGORY_ORDER = (
    ("New Features", re.compile(r"\b(add|new|support|implement|virtual|ghost|auto|cache|installer|deepgram|assemblyai|speechmatics|tray|history)\b", re.I)),
    ("Performance & Caching", re.compile(r"\b(cache|caching|compact|context|ram|memory|optim|fast|lazy|latency|speed|snap)\b", re.I)),
    ("Security", re.compile(r"\b(secur|dpapi|encrypt|vault|redact|key|audit|sandbox|perm|guard)\b", re.I)),
    ("UI/UX Improvements", re.compile(r"\b(ui|ux|popover|pill|footer|settings|tooltip|theme|clip|align|resize|minimize|tray|cursor|edit)\b", re.I)),
    ("Bug Fixes", re.compile(r"\b(fix|bug|crash|error|hang|stall|deadlock|guard|fallback|decode|wav|retry)\b", re.I)),
    ("Documentation & Tooling", re.compile(r"\b(doc|readme|changelog|design|workflow|release|version|test|ci)\b", re.I)),
)


def extract_changelog_section(changelog_text: str, tag: str) -> str:
    """Extract the body of `## [vX.Y.Z]` or `## vX.Y.Z` from CHANGELOG.md."""
    clean_tag = tag.strip()
    bare = clean_tag.lstrip("v")
    pat = re.compile(
        rf"^##\s+\[?v?{re.escape(bare)}\]?(?:\s+.*)?$",
        re.M,
    )
    m = pat.search(changelog_text)
    if not m:
        return ""
    rest = changelog_text[m.end():]
    nxt = re.search(r"^##\s+", rest, re.M)
    body = rest[:nxt.start()] if nxt else rest
    return body.strip()


def group_commits(commits: list[tuple[str, str]]) -> str:
    """Fallback: group (subject, short_sha) commits into clean categorized bullet sections."""
    buckets: dict[str, list[str]] = {name: [] for name, _ in _CATEGORY_ORDER}
    for subject, sha in commits:
        clean = re.sub(r"^v\d+\.\d+\.\d+\s*:\s*", "", subject.strip(), flags=re.I)
        if not clean:
            continue
        placed = False
        for name, rx in _CATEGORY_ORDER:
            if rx.search(clean):
                buckets[name].append(f"- {clean} (`{sha}`)" if sha else f"- {clean}")
                placed = True
                break
        if not placed:
            buckets["New Features"].append(f"- {clean} (`{sha}`)" if sha else f"- {clean}")

    sections: list[str] = []
    for name, _ in _CATEGORY_ORDER:
        items = buckets[name]
        if items:
            sections.append(f"### {name}\n" + "\n".join(items))
    return "\n\n".join(sections) or "- Maintenance release"


def build_release_notes(
    tag: str,
    prev_tag: str = "",
    repo: str = "",
    changelog_text: str = "",
    checksums_text: str = "",
    commits: list[tuple[str, str]] = (),
) -> str:
    """Assemble clean release notes with grouped changes, compare link, and inline SHA-256 checksums."""
    summary = extract_changelog_section(changelog_text, tag) if changelog_text else ""
    if not summary:
        summary = group_commits(list(commits))

    parts = [f"## What's Changed in {tag}", summary]
    if prev_tag and repo:
        parts.append(f"**Full Changelog:** https://github.com/{repo}/compare/{prev_tag}...{tag}")
    cs = (checksums_text or "").strip()
    if cs:
        parts.append(f"### Checksums (SHA-256)\n\n```text\n{cs}\n```")
    return "\n\n".join(parts) + "\n"


def _git_commits(prev_tag: str) -> list[tuple[str, str]]:
    rev = f"{prev_tag}..HEAD" if prev_tag else "-n 10"
    args = ["git", "log", "--pretty=format:%s%x1f%h"]
    if prev_tag:
        args.append(rev)
    else:
        args += ["-n", "10"]
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    out: list[tuple[str, str]] = []
    for line in (r.stdout or "").splitlines():
        subj, _, sha = line.partition("\x1f")
        if subj.strip():
            out.append((subj.strip(), sha.strip()))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Build clean GitHub Release notes.")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--prev", default="")
    ap.add_argument("--repo", default="")
    ap.add_argument("--changelog", default="CHANGELOG.md")
    ap.add_argument("--checksums", default="dist/SHA256SUMS.txt")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    cl_path = Path(args.changelog)
    cs_path = Path(args.checksums)
    cl_text = cl_path.read_text(encoding="utf-8") if cl_path.exists() else ""
    cs_text = cs_path.read_text(encoding="utf-8") if cs_path.exists() else ""
    commits = [] if extract_changelog_section(cl_text, args.tag) else _git_commits(args.prev)
    notes = build_release_notes(
        tag=args.tag,
        prev_tag=args.prev,
        repo=args.repo,
        changelog_text=cl_text,
        checksums_text=cs_text,
        commits=commits,
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(notes, encoding="utf-8")
    else:
        print(notes, end="")


if __name__ == "__main__":
    main()
