from __future__ import annotations

from typing import Any, Optional
from urllib.parse import quote
import httpx
from loguru import logger


GITHUB_API = "https://api.github.com"
SPACK_REPO_OWNER = "wtsi-hgi"
SPACK_REPO_NAME = "spack-repo"
SPACK_BUILTIN_REPO_OWNER = "spack"
SPACK_BUILTIN_REPO_NAME = "spack-packages"
# Specific commit to check against per requirements
SPACK_BUILTIN_COMMIT = "78f95ff38d591cbe956a726f4a93f57d21840f86"


def _github_headers() -> dict[str, str]:
    # Unauthenticated; consider setting a token via env if rate limits hit
    return {"Accept": "application/vnd.github.raw+json"}


async def _get_json(url: str, headers: Optional[dict[str, str]] = None) -> tuple[int, Any]:
    logger.debug("GET {url}", url=url)
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(url, headers=headers or {})
        try:
            data = resp.json()
        except Exception:
            data = None
        logger.debug("GET {url} -> {status}", url=url, status=resp.status_code)
        return resp.status_code, data


async def exists_in_local_spack_repo(canonical_pkg_name: str) -> tuple[bool, str]:
    url = (
        f"{GITHUB_API}/repos/{SPACK_REPO_OWNER}/{SPACK_REPO_NAME}/contents/"
        f"packages/{canonical_pkg_name}/package.py"
    )
    status, _ = await _get_json(url, headers=_github_headers())
    return status == 200, url


async def exists_in_builtin_spack_repo(canonical_pkg_name: str) -> tuple[bool, str]:
    url = (
        f"{GITHUB_API}/repos/{SPACK_BUILTIN_REPO_OWNER}/{SPACK_BUILTIN_REPO_NAME}/contents/"
        f"repos/spack_repo/builtin/packages/{canonical_pkg_name.replace('-', '_')}/package.py?ref={SPACK_BUILTIN_COMMIT}"
    )
    status, _ = await _get_json(url, headers=_github_headers())
    return status == 200, url


async def fetch_pypi_metadata(original_pkg_name: str) -> tuple[bool, Optional[dict[str, Any]], str]:
    encoded = quote(original_pkg_name)
    url = f"https://pypi.org/pypi/{encoded}/json"
    status, data = await _get_json(url)
    exists = status == 200 and isinstance(data, dict)
    return exists, (data if exists else None), url


async def gather_context(original_pkg_name: str, canonical_pkg_name: str, do_pypi: bool = True) -> dict[str, Any]:
    local_exists, local_url = await exists_in_local_spack_repo(canonical_pkg_name)
    builtin_exists, builtin_url = await exists_in_builtin_spack_repo(canonical_pkg_name)

    pypi_section: dict[str, Any]
    if do_pypi:
        pypi_exists, pypi_data, pypi_url = await fetch_pypi_metadata(original_pkg_name)
        latest_version: Optional[str] = None
        project_urls: dict[str, str] | None = None
        if pypi_exists and pypi_data:
            info = pypi_data.get("info", {})
            latest_version = info.get("version")
            project_urls = info.get("project_urls") or None
        pypi_section = {
            "checked": True,
            "exists": pypi_exists,
            "url": pypi_url,
            "latest": latest_version,
            "project_urls": project_urls,
        }
    else:
        pypi_section = {"checked": False}

    return {
        "local": {"exists": local_exists, "url": local_url},
        "builtin": {"exists": builtin_exists, "url": builtin_url, "ref": SPACK_BUILTIN_COMMIT},
        "pypi": pypi_section,
    }


