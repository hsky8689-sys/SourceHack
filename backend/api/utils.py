import io
import zipfile

import requests


def fetch_github_zipball(owner,repo,branch):
    """
    Fetches the recursive git tree from GitHub, keyed by path, including each
    blob's size so callers can detect when a cached tree has gone stale.
    """
    headers = {"Accept": "application/vnd.github.v3+json"}
    url = f"https://api.github.com/repos/{owner}/{repo}/zipball/{branch}" #f"{repo_url}/git/trees/{branch}?recursive=1"
    response = requests.get(url, headers=headers)
    if response.status_code == 404:
        return {}
    content = response.content
    return content
def get_zipball_content(zipball):
    with zipfile.ZipFile(io.BytesIO(zipball)) as archive:
        names =  [archive.read(name) for name in archive.namelist()]
