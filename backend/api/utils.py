import io
import os
import re
import zipfile
from collections import Counter
from dataclasses import dataclass

import requests

# Step 8 of docs/pipeline-sequence.md: unzip in memory, keep what the language adapters read.
KEEP_EXTENSIONS = (".cs", ".csproj", ".props")  # C# sources, plus project files for the NuGet step
SKIP_DIRS = {"bin", "obj", ".git", ".vs", "node_modules", "testresults"}  # build output and tooling
GENERATED = re.compile(
    r"\.(g|g\.i|designer)\.cs$"                  # source generators, WinForms/resx designers
    r"|modelsnapshot\.cs$|(^|/)migrations/\d{14}_[^/]*\.cs$",  # EF Core migrations
    re.IGNORECASE,
)
MAX_FILE_BYTES = 1_000_000     # a bigger source file is almost always generated
MAX_TOTAL_BYTES = 50_000_000   # extraction runs at ~0.7 MB/s: keeps a request far below Vercel's 300 s


@dataclass
class RepoFiles:
    files: dict[str, bytes]    # repo-relative path -> contents: "src/Services/UserInfoService.cs"
    commit: str | None         # the commit GitHub zipped, for cache keys and the UI
    skipped: dict[str, int]    # reason -> number of files


def github_headers() -> dict[str, str]:
    """Unauthenticated GitHub API calls are limited to 60 an hour per IP; a token in GITHUB_TOKEN raises it to 5,000."""
    headers = {"Accept": "application/vnd.github.v3+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_github_zipball(owner,repo,branch):
    """Downloads the repository as a zip at `branch` (a branch, tag or commit SHA); {} when GitHub has no such repo."""
    url = f"https://api.github.com/repos/{owner}/{repo}/zipball/{branch}" #f"{repo_url}/git/trees/{branch}?recursive=1"
    response = requests.get(url, headers=github_headers(), timeout=60)
    if response.status_code == 404:
        return {}
    content = response.content
    return content
def get_zipball_content(zipball: bytes, max_total_bytes: int | None = None) -> RepoFiles:
    """Unzip a GitHub zipball in memory and keep the files the analysis reads.

    GitHub puts everything under one top folder, "owner-repo-1a2b3c4/"; it is stripped from the paths.
    Raises zipfile.BadZipFile when the bytes are not a zip (GitHub sent an error page instead).
    """
    limit = MAX_TOTAL_BYTES if max_total_bytes is None else max_total_bytes
    files: dict[str, bytes] = {}
    skipped: Counter[str] = Counter()
    total = 0
    with zipfile.ZipFile(io.BytesIO(zipball)) as archive:
        commit = _commit(archive)
        for info in archive.infolist():
            if info.is_dir():
                continue
            path = info.filename.partition("/")[2]
            reason = _skip_reason(path, info)
            if reason is None and total + info.file_size > limit:
                reason = "over the total size limit"
            if reason is not None:
                skipped[reason] += 1
                continue
            files[path] = archive.read(info)
            total += info.file_size
    return RepoFiles(files=files, commit=commit, skipped=dict(skipped))


def _skip_reason(path: str, info: zipfile.ZipInfo) -> str | None:
    lower = path.lower()
    if not lower.endswith(KEEP_EXTENSIONS):
        return "not a C# or project file"
    if any(part in SKIP_DIRS for part in lower.split("/")[:-1]):
        return "build output or tooling"
    if GENERATED.search(lower):
        return "generated code"
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        return "symlink"
    if info.file_size > MAX_FILE_BYTES:
        return "too large"
    return None


def _commit(archive: zipfile.ZipFile) -> str | None:
    """GitHub writes the full commit SHA as the zip comment; the top folder ends in the short SHA."""
    comment = archive.comment.decode("ascii", errors="ignore").strip()
    if re.fullmatch(r"[0-9a-f]{40}", comment):
        return comment
    names = archive.namelist()
    match = re.search(r"-([0-9a-f]{7,40})/", names[0]) if names else None
    return match.group(1) if match else None
