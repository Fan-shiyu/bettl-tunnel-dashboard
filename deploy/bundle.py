"""S4 and S10: stage the serving database, pre-build the disk caches for it, and pack the deployment package.

Usage:
    python deploy/bundle.py stage   # fresh code export (dev) into stage/app plus the built database and raw data copies
    python deploy/bundle.py warm    # re-key: the full side's cache files, copied under the serving database's keys
                                    # (--cloud-keys: keys from BETTL_CACHE_FINGERPRINT, after merge note 1)
    python deploy/bundle.py pack    # zip the package files with a manifest (sha256 per file, total checksum, parts)
    python deploy/bundle.py all     # stage, warm and pack

Why the warm step: the heavy derived tables (daily signal statistics, flatline runs, backup and copy matches, counter
increases, detection checks, fan runs) are computed from all minute rows. The serving database keeps only some minute
rows, so the full foundation's own cache files ship in the package, renamed to the keys bettl_analytics computes for the
serving database (path, size and modification time). The database modification time is fixed
to a whole second (the source commit time) and restored by fetch_data after unpacking.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

BUILD_DIR = common.OUT / "build"
PACKAGE_DIR = common.OUT / "package"
ARCHIVE_NAME = "bettl_serving.zip"
MAX_PART = 2 * 1024 ** 3 - 64 * 1024 ** 2      # under the 2 GiB release-asset limit, with a margin
SERVING_DB_REL = "foundation_output/bettl.duckdb"
PACKAGE_GLOBS = [SERVING_DB_REL, "data/**/*", f"eda_output/{common.SERVING_ROUND}/cache/*.pkl",
                 f"eda_output/{common.SERVING_ROUND}/derived/*.pkl", f"eda_output/{common.SERVING_ROUND}/registry.json",
                 "prod_output/round9/agent_catalog.json"]


def commit_epoch(ref=common.CODE_REF):
    out = subprocess.run(["git", "log", "-1", "--format=%ct", ref], cwd=common.WORKTREE, check=True, capture_output=True, text=True)
    return int(out.stdout.strip())


def stage(app=common.STAGE_APP):
    """Fresh stage/app: code export plus the built database (with a fixed modification time) and raw data copies."""
    common.rmtree(app)
    commit = common.export_code(app)
    common.ensure_catalog(app)
    db = app / SERVING_DB_REL
    db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(BUILD_DIR / "bettl.duckdb", db)
    epoch_ns = commit_epoch() * 1_000_000_000
    os.utime(db, ns=(epoch_ns, epoch_ns))
    data_src = BUILD_DIR / "data"
    if data_src.exists():
        shutil.copytree(data_src, app / "data")
    common.write_json(common.OUT / "stage_app.json", {"commit": commit, "db_mtime_ns": epoch_ns, "db_size": db.stat().st_size})
    return app


def warm(app=common.STAGE_APP, grid=common.OUT / "grid.json", cloud_keys=False):
    """Ship the full side's own cache files under the serving database's keys (re-key mode).

    The grid runs once on the full side (stage/full, reading the caches the full foundation produced); the runner records
    for every cache key the key the serving database gives the same call. Each used cache file is then copied to
    stage/app under its serving key. The deployed caches are therefore byte for byte the full foundation's caches.
    (Recomputing them instead is not exact: some caches keep tied rows in DuckDB's arbitrary order, issue I-03.)
    """
    target = app / "eda_output" / common.SERVING_ROUND
    common.rmtree(target)
    full = common.make_full_stage()
    env = common.stage_env(full, "full")
    db = Path(str(app)) / "foundation_output" / "bettl.duckdb"
    out = common.OUT / "warm" / "rekey_run.jsonl"
    pairs_file = common.OUT / "warm" / "rekey_pairs.json"
    started = time.time()
    command = [sys.executable, str(Path(__file__).with_name("runner.py")), "--stage", str(full), "--grid", str(grid), "--out", str(out),
               "--rekey-db", str(db), "--rekey-out", str(pairs_file)]
    if cloud_keys:   # only after merge note 1 (BETTL_CACHE_FINGERPRINT) is applied; the app sets the same value
        command += ["--serving-fingerprint", f"bettl-serving|{common.sha256_file(db)}"]
    result = subprocess.run(command, env=env)
    if result.returncode != 0:
        raise SystemExit(f"re-key run failed ({result.returncode})")
    pairs = common.read_json(pairs_file)
    index = {}
    for full_hex, serving_hex in pairs["pairs"]:
        index.setdefault(full_hex[:20], set()).add((full_hex, serving_hex))
    source_root = full / "eda_output" / common.FULL_ROUND
    copied, unused, ambiguous = [], [], []
    for sub in ("cache", "derived"):
        for path in sorted((source_root / sub).glob("*.pkl")):
            prefix, key = path.stem.rsplit("-", 1)
            serving = {s for f, s in index.get(key[:20], set()) if f.startswith(key)}
            if not serving:
                unused.append(path.name)
                continue
            if len(serving) != 1:
                ambiguous.append(path.name)
                continue
            new_name = f"{prefix}-{serving.pop()[:len(key)]}.pkl"
            dest = target / sub / new_name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            copied.append({"from": f"{sub}/{path.name}", "to": f"{sub}/{new_name}", "bytes": path.stat().st_size})
    export = ("import os, sys; sys.path.insert(0, os.getcwd()); import bettl_analytics; "
              "from bettl_analytics.registry import export_registry; print(export_registry())")
    subprocess.run([sys.executable, "-c", export], cwd=app, env=common.stage_env(app, "serving"), check=True)
    meta = {"seconds": time.time() - started, "db": str(db), "db_size": db.stat().st_size, "db_mtime_ns": db.stat().st_mtime_ns,
            "full_fingerprint": pairs["full_fingerprint"], "serving_fingerprint": pairs["serving_fingerprint"],
            "keys_recorded": len(pairs["pairs"]), "files_copied": len(copied), "bytes_copied": sum(c["bytes"] for c in copied),
            "full_cache_files_not_used_by_grid": len(unused), "ambiguous": ambiguous, "copied": copied}
    common.write_json(common.OUT / "warm" / "warm_meta.json", meta)
    if ambiguous:
        raise SystemExit(f"ambiguous cache keys: {ambiguous[:5]}")
    return {k: v for k, v in meta.items() if k != "copied"}


def package_files(root):
    root = Path(root)
    found = []
    for pattern in PACKAGE_GLOBS:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and not path.name.endswith((".tmp", ".partial")):
                found.append(path)
    seen, out = set(), []
    for path in found:
        rel = path.relative_to(root).as_posix()
        if rel not in seen:
            seen.add(rel)
            out.append(path)
    return out


def total_checksum(files):
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda f: f["path"]):
        digest.update(f"{item['path']}:{item['size']}:{item['sha256']}\n".encode())
    return digest.hexdigest()


def split(archive, max_part=MAX_PART):
    """Parts of at most max_part bytes (archive.part001, ...); the downloader joins them in order."""
    archive = Path(archive)
    if archive.stat().st_size <= max_part:
        return [archive]
    parts = []
    with open(archive, "rb") as handle:
        index = 1
        while True:
            block = handle.read(max_part)
            if not block:
                break
            part = archive.with_name(f"{archive.name}.part{index:03d}")
            part.write_bytes(block)
            parts.append(part)
            index += 1
    archive.unlink()
    return parts


def pack(root=common.STAGE_APP, out_dir=PACKAGE_DIR, max_part=MAX_PART, source_commit=None, keep_mtime=(SERVING_DB_REL,), extra_meta=None):
    """Write out_dir/ARCHIVE_NAME (or parts) and out_dir/manifest.json for the files under root."""
    root, out_dir = Path(root), Path(out_dir)
    common.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    files = []
    for path in package_files(root):
        rel = path.relative_to(root).as_posix()
        item = {"path": rel, "size": path.stat().st_size, "sha256": common.sha256_file(path)}
        if rel in keep_mtime:
            item["mtime_ns"] = path.stat().st_mtime_ns
        files.append(item)
    archive = out_dir / ARCHIVE_NAME
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as package:
        for item in sorted(files, key=lambda f: f["path"]):
            info = zipfile.ZipInfo(item["path"], date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(root / item["path"], "rb") as source, package.open(info, "w", force_zip64=True) as target:
                shutil.copyfileobj(source, target, 1 << 20)
    archive_info = {"name": ARCHIVE_NAME, "size": archive.stat().st_size, "sha256": common.sha256_file(archive)}
    parts = split(archive, max_part)
    commit = source_commit or (Path(root) / ".stage_commit").read_text().strip() if (Path(root) / ".stage_commit").exists() else source_commit
    built = datetime.now(timezone.utc).replace(microsecond=0)
    total = total_checksum(files)
    manifest = {"package": "bettl-serving", "version": f"{built:%Y%m%dT%H%M%SZ}-{(commit or 'nocommit')[:7]}",
                "build_time_utc": built.isoformat(), "source_commit": commit, "code_ref": common.CODE_REF,
                "files": files, "file_count": len(files), "unpacked_bytes": sum(f["size"] for f in files),
                "archive": archive_info, "split": len(parts) > 1,
                "parts": [{"name": p.name, "size": p.stat().st_size, "sha256": common.sha256_file(p)} for p in parts],
                "total_sha256": total, "max_part_bytes": max_part,
                "install": {"root": "the app folder (repository root)", "env": {"BETTL_DATA_ROOT": "<app folder>", "EDA_ROUND": common.SERVING_ROUND}},
                **(extra_meta or {})}
    common.write_json(out_dir / "manifest.json", manifest)
    return manifest


def verify(out_dir=PACKAGE_DIR):
    """Recompute every checksum of a packed build: parts, archive (joined), files inside the archive, total."""
    out_dir = Path(out_dir)
    manifest = common.read_json(out_dir / "manifest.json")
    problems = []
    for part in manifest["parts"]:
        path = out_dir / part["name"]
        if not path.exists() or path.stat().st_size != part["size"] or common.sha256_file(path) != part["sha256"]:
            problems.append(f"part {part['name']}")
    if manifest["split"]:
        joined = out_dir / "_joined.zip"
        with open(joined, "wb") as out:
            for part in manifest["parts"]:
                out.write((out_dir / part["name"]).read_bytes())
        archive = joined
    else:
        archive = out_dir / manifest["archive"]["name"]
    if common.sha256_file(archive) != manifest["archive"]["sha256"]:
        problems.append("archive")
    else:
        try:
            with zipfile.ZipFile(archive) as package:
                for item in manifest["files"]:
                    digest = hashlib.sha256()
                    with package.open(item["path"]) as handle:
                        for block in iter(lambda: handle.read(1 << 20), b""):
                            digest.update(block)
                    if digest.hexdigest() != item["sha256"]:
                        problems.append(f"file {item['path']}")
        except (zipfile.BadZipFile, KeyError, OSError) as exc:
            problems.append(f"archive unreadable: {type(exc).__name__}")
    if total_checksum(manifest["files"]) != manifest["total_sha256"]:
        problems.append("total")
    if manifest["split"]:
        archive.unlink()
    return {"ok": not problems, "problems": problems, "files": len(manifest["files"]), "parts": len(manifest["parts"]),
            "largest_part": max(p["size"] for p in manifest["parts"])}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "warm", "pack", "verify", "all"])
    parser.add_argument("--cloud-keys", action="store_true", help="cache keys from BETTL_CACHE_FINGERPRINT (needs merge note 1)")
    args = parser.parse_args(argv)
    if args.command in ("stage", "all"):
        stage()
        print("staged", common.STAGE_APP)
    if args.command in ("warm", "all"):
        print(json.dumps(warm(cloud_keys=args.cloud_keys), indent=1))
    if args.command in ("pack", "all"):
        manifest = pack(extra_meta={"stage": common.read_json(common.OUT / "stage_app.json")})
        print(json.dumps({k: manifest[k] for k in ("version", "file_count", "unpacked_bytes", "archive", "split")}, indent=1))
    if args.command in ("verify", "all"):
        print(json.dumps(verify(), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
