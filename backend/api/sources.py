"""The network side of framework expansion: nuget.org and GitHub, behind analysis.csharp.packages.Sources."""
import zipfile
from urllib.parse import quote

import requests

from api.utils import RepoFiles, fetch_github_zipball, get_zipball_content, github_headers

NUGET = "https://api.nuget.org"
TIMEOUT = 30


class HttpSources:
    def nuspec(self, package: str, version: str) -> str | None:
        p, v = package.lower(), version.lower()
        response = requests.get(f"{NUGET}/v3-flatcontainer/{p}/{v}/{p}.nuspec", timeout=TIMEOUT)
        return response.text if response.status_code == 200 else None

    def published(self, package: str, version: str) -> str | None:
        p, v = package.lower(), version.lower()
        response = requests.get(f"{NUGET}/v3/registration5-gz-semver2/{p}/{v}.json", timeout=TIMEOUT)
        return response.json().get("published") if response.status_code == 200 else None

    def tags(self, owner: str, repo: str) -> list[str]:
        response = requests.get(f"https://api.github.com/repos/{owner}/{repo}/tags", params={"per_page": 100},
                                headers=github_headers(), timeout=TIMEOUT)
        return [t["name"] for t in response.json()] if response.status_code == 200 else []

    def commit_before(self, owner: str, repo: str, when: str) -> str | None:
        response = requests.get(f"https://api.github.com/repos/{owner}/{repo}/commits",
                                params={"until": when, "per_page": 1}, headers=github_headers(), timeout=TIMEOUT)
        commits = response.json() if response.status_code == 200 else []
        return commits[0]["sha"] if commits else None

    def repo_files(self, owner: str, repo: str, ref: str, max_total_bytes: int) -> RepoFiles | None:
        content = fetch_github_zipball(owner, repo, ref)
        if content == {}:
            return None
        try:
            # A NuGet library: only its C# counts, so its JS or docs can't fill the size budget.
            return get_zipball_content(content, max_total_bytes, languages={"csharp"})
        except zipfile.BadZipFile:  # an error page: rate limit, or a ref that doesn't exist
            return None


def file_text(owner: str, repo: str, ref: str, path: str) -> str | None:
    """One file at one commit, from raw.githubusercontent.com: not counted against the GitHub API limit."""
    response = requests.get(f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{quote(path)}", timeout=TIMEOUT)
    if response.status_code != 200:
        return None
    return response.content.decode("utf-8-sig", errors="replace")
