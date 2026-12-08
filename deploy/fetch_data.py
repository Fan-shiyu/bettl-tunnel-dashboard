"""S11 downloader for the serving data package (not wired into the app).

Downloads the package from a private GitHub release, verifies every sha256 against the manifest, unpacks it into the
install root (the app folder) and restores the database modification time the disk-cache keys depend on. A second run
with the same package version is skipped. The token is read from an environment variable or st.secrets and is never
printed, logged or put in an error message.

Usage:
    python deploy/fetch_data.py --repo OWNER/REPO --tag TAG --root DIR [--manifest-asset manifest.json]
                                [--token-env BETTL_DATA_TOKEN] [--api https://api.github.com]
    python deploy/fetch_data.py --local-package DIR --root DIR   # unpack a local build (tests, budgets)

Python use (for the merge-notes hook): ensure_data(repo, tag, root) -> dict
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import zipfile

DEFAULT_API = "https://api.github.com"
TOKEN_ENV = "BETTL_DATA_TOKEN"
MARKER = ".serving_manifest.json"
CHUNK = 1 << 20
STREAM_CHUNK = 1 << 16   # small enough that an interrupted transfer leaves a partial file to resume from
# Streamlit runs app.py once per browser session, all as threads of one process. On a first start several sessions
# (deploy preview, the user's tab, a reconnect) call ensure_data together; without this lock they write the same
# download files and break each other. With it, one session downloads and the others then find the package installed.
_ENSURE_LOCK = threading.Lock()


class FetchError(RuntimeError):
    """Raised for download, checksum and unpack failures; messages never contain the token."""


class ChecksumError(FetchError):
    pass


def _token(token=None, env=TOKEN_ENV):
    if token:
        return token
    if os.environ.get(env):
        return os.environ[env]
    try:  # Streamlit Community Cloud secrets
        import streamlit as st
        return st.secrets.get(env)
    except Exception:  # noqa: BLE001 - no Streamlit or no secrets file
        return None


class _Redactor:
    def __init__(self, secret):
        self.secret = secret

    def __call__(self, text):
        text = str(text)
        return text.replace(self.secret, "***") if self.secret else text


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _session(token):
    import requests
    session = requests.Session()
    session.headers.update({"User-Agent": "bettl-serving-fetch", "X-GitHub-Api-Version": "2022-11-28"})
    if token:
        # requests drops this header automatically when a redirect leaves the API host (the asset is served from storage).
        session.headers["Authorization"] = f"Bearer {token}"
    return session


def _release_assets(session, api, repo, tag, redact):
    url = f"{api.rstrip('/')}/repos/{repo}/releases/tags/{tag}"
    response = session.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=60)
    if response.status_code != 200:
        raise FetchError(redact(f"release {repo}@{tag} not found or not accessible (HTTP {response.status_code})"))
    return {a["name"]: a for a in response.json().get("assets", [])}


def _download(session, url, target, expected_size=None, attempts=5, redact=str, log=print):
    """Stream one asset to target with retry and Range resume."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".partial")
    for attempt in range(1, attempts + 1):
        have = partial.stat().st_size if partial.exists() else 0
        headers = {"Accept": "application/octet-stream"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with session.get(url, headers=headers, stream=True, timeout=(30, 120), allow_redirects=True) as response:
                if response.status_code == 416 and expected_size and have >= expected_size:
                    break
                if response.status_code not in (200, 206):
                    raise FetchError(f"HTTP {response.status_code}")
                mode = "ab" if response.status_code == 206 and have else "wb"
                with open(partial, mode) as handle:
                    for block in response.iter_content(STREAM_CHUNK):
                        handle.write(block)
            size = partial.stat().st_size
            if expected_size is None or size == expected_size:
                break
            raise FetchError(f"incomplete download ({size} of {expected_size} bytes)")
        except Exception as exc:  # noqa: BLE001 - network errors of any kind are retried
            if attempt == attempts:
                raise FetchError(redact(f"download of {target.name} failed after {attempts} attempts: {type(exc).__name__}: {exc}")) from None
            log(redact(f"retry {attempt}/{attempts - 1} for {target.name}: {type(exc).__name__}"))
            time.sleep(min(2 ** attempt * 0.25, 5))
    os.replace(partial, target)
    return target


def _installed(root, manifest, deep=False):
    marker = Path(root) / MARKER
    if not marker.exists():
        return False
    try:
        current = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if current.get("total_sha256") != manifest.get("total_sha256"):
        return False
    for item in manifest["files"]:
        path = Path(root) / item["path"]
        if not path.exists() or path.stat().st_size != item["size"]:
            return False
        if "mtime_ns" in item and path.stat().st_mtime_ns != item["mtime_ns"]:
            return False
        if deep and sha256_file(path) != item["sha256"]:
            return False
    return True


def join_parts(parts, target):
    with open(target, "wb") as out:
        for part in parts:
            with open(part, "rb") as handle:
                shutil.copyfileobj(handle, out, CHUNK)
    return target


def install(archive, manifest, root, log=print, tag=None):
    """Verify, unpack and place the package files under root; restore modification times; write the marker last."""
    root = Path(root)
    staging = root / ".serving_unpack"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(archive) as package:
        names = set(package.namelist())
        for item in manifest["files"]:
            if item["path"] not in names:
                raise FetchError(f"package is missing {item['path']}")
        package.extractall(staging)
    for item in manifest["files"]:
        if sha256_file(staging / item["path"]) != item["sha256"]:
            raise ChecksumError(f"checksum mismatch for {item['path']}")
    for item in manifest["files"]:
        source, target = staging / item["path"], root / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        if "mtime_ns" in item:
            os.utime(target, ns=(item["mtime_ns"], item["mtime_ns"]))
    shutil.rmtree(staging, ignore_errors=True)
    db = next((f["sha256"] for f in manifest["files"] if f["path"] == "foundation_output/bettl.duckdb"), None)
    marker = {**{k: manifest[k] for k in ("version", "total_sha256", "source_commit")}, "tag": tag, "db_sha256": db}
    staged_marker = root / (MARKER + ".tmp")
    staged_marker.write_text(json.dumps(marker, indent=1), encoding="utf-8")
    os.replace(staged_marker, root / MARKER)   # atomic: another session never reads a half-written marker
    log(f"installed {len(manifest['files'])} files, package {manifest['version']}")


def verify_manifest_parts(paths, manifest):
    for part, path in zip(manifest["parts"], paths):
        if Path(path).stat().st_size != part["size"] or sha256_file(path) != part["sha256"]:
            raise ChecksumError(f"checksum mismatch for {part['name']}")


def ensure_data(repo, tag, root, token=None, api=DEFAULT_API, manifest_asset="manifest.json", download_dir=None,
                token_env=TOKEN_ENV, log=print, deep_check=False):
    """Make sure the package of release ``tag`` is installed under ``root``. Returns a status dict.

    Serialised by a process-wide lock, so concurrent Streamlit sessions download once (see _ENSURE_LOCK)."""
    with _ENSURE_LOCK:
        return _ensure_data(repo, tag, root, token, api, manifest_asset, download_dir, token_env, log, deep_check)


def _ensure_data(repo, tag, root, token, api, manifest_asset, download_dir, token_env, log, deep_check):
    secret = _token(token, token_env)
    redact = _Redactor(secret)
    root = Path(root)
    download_dir = Path(download_dir) if download_dir else root / ".serving_download"
    started = time.perf_counter()
    # Leftovers from an earlier process (for example a download that sessions broke before the lock existed) are not
    # trusted for resume; retries within this call still resume from their own partial file.
    shutil.rmtree(download_dir, ignore_errors=True)
    try:
        session = _session(secret)
        assets = _release_assets(session, api, repo, tag, redact)
        if manifest_asset not in assets:
            raise FetchError(f"release {tag} has no asset {manifest_asset}")
        manifest_path = _download(session, assets[manifest_asset]["url"], download_dir / manifest_asset, redact=redact, log=log)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if _installed(root, manifest, deep=deep_check):
            log(f"package {manifest['version']} already installed; download skipped")
            return {"status": "cached", "version": manifest["version"], "seconds": time.perf_counter() - started}
        paths = []
        for part in manifest["parts"]:
            if part["name"] not in assets:
                raise FetchError(f"release {tag} has no asset {part['name']}")
            path = download_dir / part["name"]
            if not (path.exists() and path.stat().st_size == part["size"] and sha256_file(path) == part["sha256"]):
                _download(session, assets[part["name"]]["url"], path, expected_size=part["size"], redact=redact, log=log)
            if sha256_file(path) != part["sha256"]:
                path.unlink()
                raise ChecksumError(f"checksum mismatch for {part['name']}")
            paths.append(path)
        archive = paths[0] if len(paths) == 1 else join_parts(paths, download_dir / manifest["archive"]["name"])
        if sha256_file(archive) != manifest["archive"]["sha256"]:
            raise ChecksumError("checksum mismatch for the joined package")
        install(archive, manifest, root, log=log, tag=tag)
        shutil.rmtree(download_dir, ignore_errors=True)
        return {"status": "installed", "version": manifest["version"], "seconds": time.perf_counter() - started}
    except FetchError:
        raise
    except Exception as exc:  # noqa: BLE001 - never let a raw exception (which could echo headers) escape
        raise FetchError(redact(f"{type(exc).__name__}: {exc}")) from None


def install_local(package_dir, root, log=print):
    """Install a package from a local build folder (manifest.json plus parts), with the same checks."""
    package_dir = Path(package_dir)
    manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    if _installed(root, manifest):
        log(f"package {manifest['version']} already installed; skipped")
        return {"status": "cached", "version": manifest["version"]}
    paths = [package_dir / p["name"] for p in manifest["parts"]]
    verify_manifest_parts(paths, manifest)
    Path(root).mkdir(parents=True, exist_ok=True)
    archive = paths[0] if len(paths) == 1 else join_parts(paths, Path(root) / manifest["archive"]["name"])
    if sha256_file(archive) != manifest["archive"]["sha256"]:
        raise ChecksumError("checksum mismatch for the joined package")
    install(archive, manifest, root, log=log, tag="local")
    return {"status": "installed", "version": manifest["version"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo")
    parser.add_argument("--tag")
    parser.add_argument("--root", required=True)
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--manifest-asset", default="manifest.json")
    parser.add_argument("--token-env", default=TOKEN_ENV)
    parser.add_argument("--local-package")
    args = parser.parse_args(argv)
    try:
        if args.local_package:
            status = install_local(args.local_package, args.root)
        else:
            status = ensure_data(args.repo, args.tag, args.root, api=args.api, manifest_asset=args.manifest_asset, token_env=args.token_env)
    except FetchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(status))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
