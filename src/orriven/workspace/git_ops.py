"""Git repository operations and transient GitHub credential handling."""

from __future__ import annotations

import asyncio
import base64
import difflib
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from orriven.core.config import load_settings
from orriven.core.proc import run_subprocess
from orriven.workspace.models import PathJail

_MAX_TEXT_BYTES = 200_000
_MAX_PATCH_BYTES = 120_000
_LOG_START = "__ORR_LOG_START__"
_LOG_BODY_END = "__ORR_BODY_END__"
_LOG_FORMAT = (
    f"{_LOG_START}%x1f%H%x1f%h%x1f%an%x1f%ae%x1f%aI%x1f%P%x1f%D%x1f%s%x1f%b{_LOG_BODY_END}"
)
_SHA_RE = re.compile(r"^(?:HEAD|[0-9A-Fa-f]{4,64})$")


class GitCommandError(RuntimeError):
    """Raised when a Git operation fails."""


class GitFileChange(BaseModel):
    """Structured status and diff statistics for a changed repository entry."""

    path: str
    old_path: str | None = None
    index_status: str = " "
    worktree_status: str = " "
    status: str
    status_code: str
    staged: bool = False
    unstaged: bool = False
    additions: int | None = None
    deletions: int | None = None
    binary: bool = False
    is_dir: bool = False


class GitCommitInfo(BaseModel):
    """Commit summary metadata and change statistics."""

    sha: str
    short_sha: str
    subject: str
    body: str = ""
    author_name: str
    author_email: str = ""
    authored_at: str
    parents: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)
    files_changed: int = 0
    insertions: int = 0
    deletions: int = 0


class GitStatusInfo(BaseModel):
    """Repository status returned to UI and API."""

    is_git_repo: bool
    repo_root: str
    branch: str = ""
    remote_url: str | None = None
    ahead: int = 0
    behind: int = 0
    changed_files: list[str] = Field(default_factory=list)
    file_changes: list[GitFileChange] = Field(default_factory=list)
    total_additions: int = 0
    total_deletions: int = 0
    staged_count: int = 0
    unstaged_count: int = 0
    untracked_count: int = 0
    recent_commits: list[GitCommitInfo] = Field(default_factory=list)
    branches: list[str] = Field(default_factory=list)
    clean: bool = True


class GitDiffInfo(BaseModel):
    """Unified diff and before/after text snapshot for a changed repository path."""

    path: str
    patch: str = ""
    original: str = ""
    modified: str = ""
    additions: int = 0
    deletions: int = 0
    has_staged: bool = False
    has_unstaged: bool = False
    is_untracked: bool = False
    binary: bool = False
    is_dir: bool = False
    truncated: bool = False


class GitCommitDetail(BaseModel):
    """Detailed view of a single commit including changed files and patch."""

    commit: GitCommitInfo
    files: list[GitFileChange] = Field(default_factory=list)
    patch: str = ""
    truncated: bool = False


def normalize_github_url(raw_url: str) -> str:
    """Normalize 'owner/repo' or GitHub URLs into a clean HTTPS clone URL."""
    cleaned = raw_url.strip().rstrip("/")
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", cleaned):
        cleaned = f"https://github.com/{cleaned}.git"
    elif cleaned.startswith("https://github.com/") and not cleaned.endswith(".git"):
        cleaned = f"{cleaned}.git"
    return cleaned


def default_repo_clone_dir(github_url: str, home_dir: Path | None = None) -> Path:
    """Derive a clean local clone path under ~/.orriven/repos/<owner>__<repo>."""
    base = (home_dir or load_settings().home_dir) / "repos"
    base.mkdir(parents=True, exist_ok=True)
    normalized = normalize_github_url(github_url)
    match = re.search(r"github\.com[:/]([^/]+)/([^/.]+)", normalized)
    if match:
        slug = f"{match.group(1)}__{match.group(2)}"
    else:
        slug = re.sub(r"[^A-Za-z0-9_.-]", "_", normalized)[-48:]
    return base / slug


def save_github_token(token: str, home_dir: Path | None = None) -> None:
    """Persist GITHUB_TOKEN into ~/.orriven/.env without writing it to Git configs."""
    settings = load_settings(home_dir)
    settings.ensure_home()
    env_path = settings.home_dir / ".env"
    entries: dict[str, str] = {}
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                entries[k.strip()] = v.strip()

    cleaned = token.strip()
    if cleaned:
        entries["GITHUB_TOKEN"] = cleaned
        os.environ["GITHUB_TOKEN"] = cleaned
    else:
        entries.pop("GITHUB_TOKEN", None)
        os.environ.pop("GITHUB_TOKEN", None)

    env_path.write_text(
        "\n".join(f"{k}={v}" for k, v in entries.items()) + ("\n" if entries else ""),
        encoding="utf-8",
    )


def github_auth_status() -> dict[str, bool]:
    """Report whether a GitHub PAT or gh CLI is available without exposing tokens."""
    load_settings()
    has_token = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    has_gh = shutil.which("gh") is not None
    return {"token_configured": has_token, "gh_cli_available": has_gh}


def _resolve_token(explicit_token: str | None = None) -> str | None:
    load_settings()
    return explicit_token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def _auth_git_args(token: str | None) -> list[str]:
    """Build transient git -c header arguments for HTTPS GitHub private repo access."""
    if not token:
        return []
    encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {encoded}"]


def _redact_token(text: str, token: str | None) -> str:
    if token and token in text:
        return text.replace(token, "***")
    return text


async def _exec_git_raw(
    cwd: Path | None, *args: str, token: str | None = None
) -> tuple[int, bytes, bytes]:
    """Run git command and return raw stdout/stderr bytes."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    full_args = [*_auth_git_args(token), *args]
    res = await run_subprocess(["git", *full_args], cwd=cwd, env=env)
    return res.returncode, res.stdout, res.stderr


async def _exec_git(
    cwd: Path | None, *args: str, token: str | None = None, strip: bool = True
) -> tuple[int, str, str]:
    """Run git command cleanly with non-interactive prompts and transient auth."""
    rc, raw_out, raw_err = await _exec_git_raw(cwd, *args, token=token)
    out_text = raw_out.decode("utf-8", errors="replace")
    err_text = raw_err.decode("utf-8", errors="replace")
    out = _redact_token(out_text.strip() if strip else out_text, token)
    err = _redact_token(err_text.strip() if strip else err_text, token)
    return rc, out, err


def _validate_sha(sha: str) -> str:
    cleaned = sha.strip()
    if not _SHA_RE.fullmatch(cleaned):
        raise GitCommandError(f"Invalid commit SHA: {sha}")
    return cleaned


def _validate_rel_path(repo_dir: Path, raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if (
        not cleaned
        or "\x00" in cleaned
        or cleaned.startswith("/")
        or ":" in cleaned.split("/")[0]
    ):
        raise GitCommandError("Invalid repository path.")
    rel_parts = Path(cleaned).parts
    if any(part in ("", "..") for part in rel_parts):
        raise GitCommandError("Repository path escapes project root.")
    root_resolved = repo_dir.resolve()
    candidate = (root_resolved / cleaned).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise GitCommandError("Repository path escapes project root.")
    return cleaned


def _decode_bounded_text(raw: bytes, max_bytes: int = _MAX_TEXT_BYTES) -> tuple[str, bool, bool]:
    """Return (text, is_binary, is_truncated) for a byte buffer."""
    if b"\x00" in raw[:4096]:
        return "", True, False
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    return text, False, truncated


def _parse_numstat_z(raw: str) -> dict[str, tuple[int | None, int | None, bool]]:
    """Parse git diff --numstat -z output into path -> (additions, deletions, binary)."""
    stats: dict[str, tuple[int | None, int | None, bool]] = {}
    tokens = raw.split("\x00")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry:
            continue
        parts = entry.split("\t", 2)
        if len(parts) < 3:
            continue
        add_s, del_s, path_part = parts
        if path_part == "":
            # Rename/copy in numstat -z puts old_path then new_path in next two tokens.
            old_p = tokens[i] if i < len(tokens) else ""
            new_p = tokens[i + 1] if i + 1 < len(tokens) else old_p
            i += 2
            path_part = new_p
        if add_s == "-" or del_s == "-":
            stats[path_part] = (None, None, True)
        else:
            add_v = int(add_s)
            del_v = int(del_s)
            prev = stats.get(path_part)
            if prev is not None and not prev[2]:
                stats[path_part] = (
                    (prev[0] or 0) + add_v,
                    (prev[1] or 0) + del_v,
                    False,
                )
            else:
                stats[path_part] = (add_v, del_v, False)
    return stats


def _merge_numstats(
    first: dict[str, tuple[int | None, int | None, bool]],
    second: dict[str, tuple[int | None, int | None, bool]],
) -> dict[str, tuple[int | None, int | None, bool]]:
    merged = dict(first)
    for path, (add_v, del_v, is_bin) in second.items():
        if path not in merged:
            merged[path] = (add_v, del_v, is_bin)
            continue
        p_add, p_del, p_bin = merged[path]
        if p_bin or is_bin:
            merged[path] = (None, None, True)
        else:
            merged[path] = ((p_add or 0) + (add_v or 0), (p_del or 0) + (del_v or 0), False)
    return merged


def _classify_xy(xy: str) -> tuple[str, str, bool, bool]:
    """Return (normalized_status, badge_code, staged, unstaged) for a 2-char XY code."""
    if xy == "??":
        return "untracked", "??", False, True
    if "U" in xy or xy in ("DD", "AA"):
        return "conflicted", "U", True, True
    x, y = xy[0], xy[1]
    staged = x != " "
    unstaged = y != " "
    primary = x if x != " " else y
    status_map = {
        "M": "modified",
        "A": "added",
        "D": "deleted",
        "R": "renamed",
        "C": "copied",
        "T": "modified",
    }
    return status_map.get(primary, "modified"), primary, staged, unstaged


def _inspect_untracked(path: Path) -> tuple[int | None, bool, bool]:
    """Return (line_count, binary, is_dir) for an untracked file or directory."""
    if path.is_dir():
        return None, False, True
    if not path.is_file():
        return None, False, False
    try:
        if path.stat().st_size > _MAX_TEXT_BYTES:
            return None, False, False
        raw = path.read_bytes()
    except OSError:
        return None, False, False
    text, binary, _ = _decode_bounded_text(raw)
    if binary:
        return None, True, False
    lines = len(text.splitlines()) if text else 0
    return lines, False, False


def _parse_porcelain_z(
    raw: str,
    repo_dir: Path,
    numstats: dict[str, tuple[int | None, int | None, bool]],
) -> list[GitFileChange]:
    """Parse git status --porcelain -z without corrupting leading status spaces."""
    entries: list[GitFileChange] = []
    tokens = raw.split("\x00")
    i = 0
    while i < len(tokens):
        rec = tokens[i]
        i += 1
        if len(rec) < 4:
            continue
        xy = rec[:2]
        path = rec[3:]
        old_path: str | None = None
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            if i < len(tokens) and tokens[i]:
                old_path = tokens[i]
            i += 1

        status, code, staged, unstaged = _classify_xy(xy)
        if status == "untracked":
            adds, binary, is_dir = _inspect_untracked(repo_dir / path.rstrip("/"))
            dels = None if is_dir or binary else 0
        else:
            adds, dels, binary = numstats.get(path, (None, None, False))
            is_dir = False

        entries.append(
            GitFileChange(
                path=path,
                old_path=old_path,
                index_status=xy[0],
                worktree_status=xy[1],
                status=status,
                status_code=code,
                staged=staged,
                unstaged=unstaged,
                additions=adds,
                deletions=dels,
                binary=binary,
                is_dir=is_dir,
            )
        )
    return entries


def _parse_shortstat(tail: str) -> tuple[int, int, int]:
    files_changed = 0
    insertions = 0
    deletions = 0
    if m := re.search(r"(\d+)\s+files?\s+changed", tail):
        files_changed = int(m.group(1))
    if m := re.search(r"(\d+)\s+insertions?\(\+\)", tail):
        insertions = int(m.group(1))
    if m := re.search(r"(\d+)\s+deletions?\(-\)", tail):
        deletions = int(m.group(1))
    return files_changed, insertions, deletions


def _parse_log_entries(raw: str) -> list[GitCommitInfo]:
    commits: list[GitCommitInfo] = []
    for chunk in raw.split(_LOG_START):
        if _LOG_BODY_END not in chunk:
            continue
        meta_part, stat_tail = chunk.split(_LOG_BODY_END, 1)
        fields = meta_part.lstrip("\x1f").split("\x1f", 8)
        if len(fields) < 9:
            continue
        sha, short_sha, author_name, author_email, authored_at, parents_s, refs_s, subject, body = (
            fields
        )
        refs = [r.strip() for r in refs_s.split(",") if r.strip()]
        parents = [p.strip() for p in parents_s.split() if p.strip()]
        files_changed, insertions, deletions = _parse_shortstat(stat_tail)
        commits.append(
            GitCommitInfo(
                sha=sha,
                short_sha=short_sha,
                subject=subject.strip(),
                body=body.strip(),
                author_name=author_name,
                author_email=author_email,
                authored_at=authored_at,
                parents=parents,
                refs=refs,
                files_changed=files_changed,
                insertions=insertions,
                deletions=deletions,
            )
        )
    return commits


def _parse_commit_files_z(
    name_status_raw: str, numstats: dict[str, tuple[int | None, int | None, bool]]
) -> list[GitFileChange]:
    """Combine git show --name-status -z with --numstat -z."""
    status_names = {
        "M": "modified",
        "A": "added",
        "D": "deleted",
        "R": "renamed",
        "C": "copied",
        "T": "modified",
    }
    files: list[GitFileChange] = []
    tokens = name_status_raw.split("\x00")
    i = 0
    while i < len(tokens):
        code_raw = tokens[i]
        i += 1
        if not code_raw:
            continue
        code = code_raw[0]
        if code in ("R", "C"):
            old_p = tokens[i] if i < len(tokens) else ""
            new_p = tokens[i + 1] if i + 1 < len(tokens) else old_p
            i += 2
            path, old_path = new_p, old_p
        else:
            path = tokens[i] if i < len(tokens) else ""
            i += 1
            old_path = None
        if not path:
            continue
        adds, dels, binary = numstats.get(path, (None, None, False))
        files.append(
            GitFileChange(
                path=path,
                old_path=old_path,
                index_status=code,
                worktree_status=" ",
                status=status_names.get(code, "modified"),
                status_code=code,
                staged=True,
                unstaged=False,
                additions=adds,
                deletions=dels,
                binary=binary,
            )
        )
    return files


async def _ensure_git_repo(repo_dir: Path) -> Path | None:
    resolved = repo_dir.resolve()
    if (resolved / ".git").exists():
        return resolved
    rc, _, _ = await _exec_git(resolved, "rev-parse", "--is-inside-work-tree")
    return resolved if rc == 0 else None


async def get_git_log(
    repo_dir: Path, *, limit: int = 30, skip: int = 0
) -> tuple[list[GitCommitInfo], bool]:
    """Return paginated commit history and whether older commits remain."""
    resolved = await _ensure_git_repo(repo_dir)
    if resolved is None:
        return [], False
    clamped_limit = max(1, min(100, limit))
    clamped_skip = max(0, skip)
    rc, out, _ = await _exec_git(
        resolved,
        "log",
        f"--skip={clamped_skip}",
        "-n",
        str(clamped_limit + 1),
        "--shortstat",
        f"--format={_LOG_FORMAT}",
        strip=False,
    )
    if rc != 0 or not out:
        return [], False
    parsed = _parse_log_entries(out)
    has_more = len(parsed) > clamped_limit
    return parsed[:clamped_limit], has_more


async def get_git_status(repo_dir: Path) -> GitStatusInfo:
    """Inspect branch, detailed changed files, remote URL, commits, and ahead/behind counts."""
    resolved = await _ensure_git_repo(repo_dir)
    if resolved is None:
        return GitStatusInfo(is_git_repo=False, repo_root=str(repo_dir.resolve()))

    _, branch, _ = await _exec_git(resolved, "rev-parse", "--abbrev-ref", "HEAD")
    _, remote_url, _ = await _exec_git(resolved, "remote", "get-url", "origin")
    _, porcelain, _ = await _exec_git(
        resolved, "status", "--porcelain", "-z", "--", ".", ":!.orriven", strip=False
    )

    _, unstaged_raw, _ = await _exec_git(
        resolved, "diff", "--numstat", "-z", "--", ".", ":!.orriven", strip=False
    )
    _, staged_raw, _ = await _exec_git(
        resolved, "diff", "--cached", "--numstat", "-z", "--", ".", ":!.orriven", strip=False
    )
    numstats = _merge_numstats(_parse_numstat_z(staged_raw), _parse_numstat_z(unstaged_raw))
    file_changes = _parse_porcelain_z(porcelain, resolved, numstats)
    changed = [fc.path for fc in file_changes]

    _, branches_out, _ = await _exec_git(
        resolved, "for-each-ref", "--format=%(refname:short)", "refs/heads"
    )
    branches = [b.strip() for b in branches_out.splitlines() if b.strip()]

    ahead, behind = 0, 0
    rc_ab, ab_out, _ = await _exec_git(
        resolved, "rev-list", "--left-right", "--count", "HEAD...@{upstream}"
    )
    if rc_ab == 0 and "\t" in ab_out:
        parts = ab_out.split("\t")
        ahead = int(parts[0])
        behind = int(parts[1])

    recent_commits, _ = await get_git_log(resolved, limit=15)

    return GitStatusInfo(
        is_git_repo=True,
        repo_root=str(resolved),
        branch=branch or "HEAD",
        remote_url=remote_url or None,
        ahead=ahead,
        behind=behind,
        changed_files=changed,
        file_changes=file_changes,
        total_additions=sum(fc.additions or 0 for fc in file_changes),
        total_deletions=sum(fc.deletions or 0 for fc in file_changes),
        staged_count=sum(1 for fc in file_changes if fc.staged),
        unstaged_count=sum(1 for fc in file_changes if fc.unstaged and fc.status != "untracked"),
        untracked_count=sum(1 for fc in file_changes if fc.status == "untracked"),
        recent_commits=recent_commits,
        branches=branches,
        clean=len(file_changes) == 0,
    )


async def get_git_commit_detail(repo_dir: Path, sha: str) -> GitCommitDetail:
    """Inspect a specific commit's metadata, changed files, and unified patch."""
    resolved = await _ensure_git_repo(repo_dir)
    if resolved is None:
        raise GitCommandError("Directory is not a Git repository.")
    clean_sha = _validate_sha(sha)
    rc, meta_out, err = await _exec_git(
        resolved, "log", "-1", "--shortstat", f"--format={_LOG_FORMAT}", clean_sha, strip=False
    )
    commits = _parse_log_entries(meta_out) if rc == 0 else []
    if not commits:
        raise GitCommandError(err or f"Commit not found: {clean_sha}")

    _, ns_raw, _ = await _exec_git(
        resolved,
        "show",
        "--first-parent",
        "--name-status",
        "-z",
        "--format=",
        clean_sha,
        strip=False,
    )
    _, stat_raw, _ = await _exec_git(
        resolved, "show", "--first-parent", "--numstat", "-z", "--format=", clean_sha, strip=False
    )
    files = _parse_commit_files_z(ns_raw, _parse_numstat_z(stat_raw))

    _, patch_bytes, _ = await _exec_git_raw(
        resolved, "show", "--first-parent", "--no-color", "--format=", "--patch", clean_sha
    )
    patch_text, _, truncated = _decode_bounded_text(patch_bytes, max_bytes=_MAX_PATCH_BYTES)
    return GitCommitDetail(
        commit=commits[0],
        files=files,
        patch=patch_text,
        truncated=truncated,
    )


def _count_patch_lines(patch: str) -> tuple[int, int]:
    adds = 0
    dels = 0
    for line in patch.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            adds += 1
        elif line.startswith("-"):
            dels += 1
    return adds, dels


async def get_git_file_diff(
    repo_dir: Path, rel_path: str, *, commit_sha: str | None = None
) -> GitDiffInfo:
    """Return unified diff and original/modified text for a working-tree or commit file."""
    resolved = await _ensure_git_repo(repo_dir)
    if resolved is None:
        raise GitCommandError("Directory is not a Git repository.")
    norm_path = _validate_rel_path(resolved, rel_path)

    if commit_sha is not None:
        clean_sha = _validate_sha(commit_sha)
        _, patch_bytes, _ = await _exec_git_raw(
            resolved,
            "show",
            "--first-parent",
            "--no-color",
            "--format=",
            "--patch",
            clean_sha,
            "--",
            norm_path,
        )
        patch_text, patch_bin, patch_trunc = _decode_bounded_text(
            patch_bytes, max_bytes=_MAX_PATCH_BYTES
        )
        rc_p, prev_bytes, _ = await _exec_git_raw(resolved, "show", f"{clean_sha}^:{norm_path}")
        rc_c, curr_bytes, _ = await _exec_git_raw(resolved, "show", f"{clean_sha}:{norm_path}")
        orig, orig_bin, orig_trunc = (
            _decode_bounded_text(prev_bytes) if rc_p == 0 else ("", False, False)
        )
        mod, mod_bin, mod_trunc = (
            _decode_bounded_text(curr_bytes) if rc_c == 0 else ("", False, False)
        )
        adds, dels = _count_patch_lines(patch_text)
        return GitDiffInfo(
            path=norm_path,
            patch=patch_text,
            original=orig,
            modified=mod,
            additions=adds,
            deletions=dels,
            binary=patch_bin or orig_bin or mod_bin,
            truncated=patch_trunc or orig_trunc or mod_trunc,
        )

    target_fs = resolved / norm_path.rstrip("/")
    if target_fs.is_dir():
        listing = sorted(
            p.relative_to(resolved).as_posix()
            for p in target_fs.rglob("*")
            if p.is_file()
        )[:100]
        summary_lines = [f"+{item}" for item in listing]
        return GitDiffInfo(
            path=norm_path,
            patch="\n".join(summary_lines),
            modified="\n".join(listing),
            additions=len(listing),
            is_untracked=True,
            is_dir=True,
        )

    rc_tracked, _, _ = await _exec_git_raw(resolved, "ls-files", "--error-unmatch", "--", norm_path)
    _, staged_bytes, _ = await _exec_git_raw(
        resolved, "diff", "--cached", "--no-color", "--unified=3", "--", norm_path
    )
    _, unstaged_bytes, _ = await _exec_git_raw(
        resolved, "diff", "--no-color", "--unified=3", "--", norm_path
    )
    has_staged = len(staged_bytes.strip()) > 0
    has_unstaged = len(unstaged_bytes.strip()) > 0

    if rc_tracked != 0 and not has_staged:
        if not target_fs.is_file():
            return GitDiffInfo(path=norm_path, is_untracked=True)
        mod, is_bin, trunc = _decode_bounded_text(target_fs.read_bytes())
        if is_bin:
            return GitDiffInfo(path=norm_path, is_untracked=True, binary=True)
        diff_lines = list(
            difflib.unified_diff(
                [],
                mod.splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"b/{norm_path}",
            )
        )
        patch_text = "".join(diff_lines)
        adds = len(mod.splitlines()) if mod else 0
        return GitDiffInfo(
            path=norm_path,
            patch=patch_text,
            original="",
            modified=mod,
            additions=adds,
            is_untracked=True,
            truncated=trunc,
        )

    rc_head, _, _ = await _exec_git_raw(resolved, "rev-parse", "--verify", "HEAD")
    if rc_head == 0:
        _, combined_bytes, _ = await _exec_git_raw(
            resolved, "diff", "HEAD", "--no-color", "--unified=3", "--", norm_path
        )
        rc_hshow, head_bytes, _ = await _exec_git_raw(resolved, "show", f"HEAD:{norm_path}")
        orig, orig_bin, orig_trunc = (
            _decode_bounded_text(head_bytes) if rc_hshow == 0 else ("", False, False)
        )
    else:
        combined_bytes = staged_bytes
        orig, orig_bin, orig_trunc = "", False, False

    patch_text, patch_bin, patch_trunc = _decode_bounded_text(
        combined_bytes, max_bytes=_MAX_PATCH_BYTES
    )

    if target_fs.is_file():
        mod, mod_bin, mod_trunc = _decode_bounded_text(target_fs.read_bytes())
    else:
        rc_idx, idx_bytes, _ = await _exec_git_raw(resolved, "show", f":{norm_path}")
        mod, mod_bin, mod_trunc = (
            _decode_bounded_text(idx_bytes) if rc_idx == 0 else ("", False, False)
        )

    adds, dels = _count_patch_lines(patch_text)
    return GitDiffInfo(
        path=norm_path,
        patch=patch_text,
        original=orig,
        modified=mod,
        additions=adds,
        deletions=dels,
        has_staged=has_staged,
        has_unstaged=has_unstaged,
        binary=patch_bin or orig_bin or mod_bin,
        truncated=patch_trunc or orig_trunc or mod_trunc,
    )


async def git_clone_repo(
    github_url: str,
    target_dir: Path,
    *,
    branch: str | None = None,
    token: str | None = None,
) -> GitStatusInfo:
    """Clone a public or private GitHub repository into target_dir."""
    resolved_token = _resolve_token(token)
    clone_url = normalize_github_url(github_url)
    target = target_dir.resolve()
    if (target / ".git").exists():
        return await get_git_status(target)

    target.parent.mkdir(parents=True, exist_ok=True)
    args = ["clone"]
    if branch:
        args.extend(["--branch", branch])
    args.extend([clone_url, str(target)])

    rc, _, err = await _exec_git(None, *args, token=resolved_token)
    if rc != 0:
        raise GitCommandError(err or f"Failed to clone {clone_url}")
    return await get_git_status(target)


async def git_checkout(repo_dir: Path, branch: str, *, create: bool = False) -> GitStatusInfo:
    """Switch to or create a local branch."""
    args = ["checkout", "-b", branch] if create else ["checkout", branch]
    rc, _, err = await _exec_git(repo_dir, *args)
    if rc != 0:
        raise GitCommandError(err or f"Failed checking out branch {branch}")
    return await get_git_status(repo_dir)


async def git_pull(repo_dir: Path, *, token: str | None = None) -> tuple[str, GitStatusInfo]:
    """Pull latest changes from origin using ff-only/rebase cleanly."""
    resolved_token = _resolve_token(token)
    rc, out, err = await _exec_git(repo_dir, "pull", "--ff-only", token=resolved_token)
    if rc != 0:
        raise GitCommandError(err or "Git pull failed")
    return out or "Already up to date.", await get_git_status(repo_dir)


async def git_commit(repo_dir: Path, message: str) -> tuple[str, GitStatusInfo]:
    """Stage working edits (excluding .orriven) and create a commit."""
    if not message.strip():
        raise GitCommandError("Commit message cannot be empty.")
    await _exec_git(repo_dir, "add", "-A", "--", ".", ":!.orriven")
    rc, out, err = await _exec_git(repo_dir, "commit", "-m", message.strip())
    if rc != 0:
        raise GitCommandError(err or out or "Nothing to commit.")
    return out or "Committed changes.", await get_git_status(repo_dir)


async def git_push(
    repo_dir: Path, *, branch: str | None = None, token: str | None = None
) -> tuple[str, GitStatusInfo]:
    """Push current branch to origin using transient GitHub authentication."""
    resolved_token = _resolve_token(token)
    status = await get_git_status(repo_dir)
    target_branch = branch or status.branch
    rc, out, err = await _exec_git(
        repo_dir, "push", "-u", "origin", target_branch, token=resolved_token
    )
    if rc != 0:
        raise GitCommandError(err or f"Failed to push branch {target_branch}")
    return out or err or f"Pushed {target_branch}", await get_git_status(repo_dir)


def _strip_diff_prefix(raw_path: str) -> str:
    cleaned = raw_path.strip().split("\t", 1)[0]
    if cleaned.startswith(("a/", "b/")):
        return cleaned[2:]
    return cleaned


def _parse_unified_sections(patch_text: str) -> list[dict[str, Any]]:
    lines = patch_text.splitlines()
    sections: list[dict[str, Any]] = []
    idx = 0
    while idx < len(lines):
        has_header = (
            lines[idx].startswith("--- ")
            and idx + 1 < len(lines)
            and lines[idx + 1].startswith("+++ ")
        )
        if has_header:
            old_path = _strip_diff_prefix(lines[idx][4:])
            new_path = _strip_diff_prefix(lines[idx + 1][4:])
            idx += 2
            hunks: list[tuple[int, int, list[str]]] = []
            while idx < len(lines) and not (
                lines[idx].startswith("--- ")
                and idx + 1 < len(lines)
                and lines[idx + 1].startswith("+++ ")
            ):
                if lines[idx].startswith("diff --git "):
                    break
                if lines[idx].startswith("@@ "):
                    m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", lines[idx])
                    old_start = int(m.group(1)) if m else 1
                    new_start = int(m.group(2)) if m else 1
                    idx += 1
                    body: list[str] = []
                    while idx < len(lines):
                        ln = lines[idx]
                        if (
                            ln.startswith(("@@ ", "diff --git "))
                            or (
                                ln.startswith("--- ")
                                and idx + 1 < len(lines)
                                and lines[idx + 1].startswith("+++ ")
                            )
                        ):
                            break
                        if ln == r"\ No newline at end of file":
                            idx += 1
                            continue
                        body.append(ln)
                        idx += 1
                    hunks.append((old_start, new_start, body))
                else:
                    idx += 1
            sections.append({"old_path": old_path, "new_path": new_path, "hunks": hunks})
        else:
            idx += 1
    return sections


def _revert_unified_sections_fs(project_root: Path, patch_text: str) -> list[str]:
    """Reverse unified diff hunks in a non-git snapshot workspace atomically."""
    jail = PathJail(project_root)
    sections = _parse_unified_sections(patch_text)
    if not sections:
        raise GitCommandError("Patch text contains no revertible file hunks.")

    planned_ops: list[tuple[str, Path, list[str] | None]] = []
    for sec in sections:
        old_p = str(sec["old_path"])
        new_p = str(sec["new_path"])
        rel = old_p if new_p == "/dev/null" else new_p
        target = jail.resolve_path(rel)
        hunks: list[tuple[int, int, list[str]]] = sec["hunks"]

        if old_p == "/dev/null":
            planned_ops.append((rel, target, None))
            continue

        if new_p == "/dev/null":
            restored: list[str] = []
            for _, _, body in hunks:
                restored.extend(ln[1:] for ln in body if ln.startswith("-"))
            planned_ops.append((rel, target, restored))
            continue

        if not target.is_file():
            raise GitCommandError(f"Cannot revert missing file: {rel}")

        cur_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        out_lines = list(cur_lines)
        offset = 0
        for _, new_start, body in hunks:
            expected_post = [
                ln[1:] for ln in body if ln.startswith((" ", "+"))
            ]
            reverted_pre = [
                ln[1:] for ln in body if ln.startswith((" ", "-"))
            ]
            pos = max(0, (new_start - 1) + offset)
            if out_lines[pos : pos + len(expected_post)] != expected_post:
                found_at: int | None = None
                if expected_post:
                    span = len(expected_post)
                    for scan in range(len(out_lines) - span + 1):
                        if out_lines[scan : scan + span] == expected_post:
                            found_at = scan
                            break
                if found_at is None:
                    raise GitCommandError(
                        f"Reverse patch context mismatch on {rel} near line {new_start}."
                    )
                pos = found_at
            out_lines[pos : pos + len(expected_post)] = reverted_pre
            offset += len(reverted_pre) - len(expected_post)
        planned_ops.append((rel, target, out_lines))

    reverted_paths: list[str] = []
    for rel, target, lines_opt in planned_ops:
        if lines_opt is None:
            if target.is_file():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            content = "\n".join(lines_opt) + ("\n" if lines_opt else "")
            target.write_text(content, encoding="utf-8")
        reverted_paths.append(rel)
    return reverted_paths


async def git_revert_patch(project_root: Path, patch_text: str) -> list[str]:
    """Reverse-apply a unified diff patch against `project_root` (Git or snapshot)."""
    if not patch_text or not patch_text.strip():
        raise GitCommandError("Proposal has no patch text to revert.")

    resolved = project_root.resolve()
    sections = _parse_unified_sections(patch_text)
    touched = [
        str(s["old_path"]) if str(s["new_path"]) == "/dev/null" else str(s["new_path"])
        for s in sections
    ]

    if (resolved / ".git").exists():
        normalized = patch_text if patch_text.endswith("\n") else f"{patch_text}\n"
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".patch", delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(normalized)
        try:
            rc_chk, _, err_chk = await _exec_git(
                resolved, "apply", "--reverse", "--check", str(tmp_path)
            )
            if rc_chk != 0:
                raise GitCommandError(
                    err_chk or "Reverse patch check failed; working tree diverged."
                )
            rc_app, _, err_app = await _exec_git(
                resolved, "apply", "--reverse", str(tmp_path)
            )
            if rc_app != 0:
                raise GitCommandError(err_app or "Failed to reverse-apply patch.")
        finally:
            tmp_path.unlink(missing_ok=True)
        return touched

    return await asyncio.to_thread(_revert_unified_sections_fs, resolved, patch_text)
