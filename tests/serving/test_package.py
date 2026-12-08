"""EV-S10 and EV-S11 unit tests: manifest, checksums, split and join, and the downloader against a fake GitHub server."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from deploy import bundle, fetch_data
from fake_github import FakeGitHub

TOKEN = "ghp_secret_token_for_tests_0123456789"


def _root(tmp_path, big=200_000):
    root = tmp_path / "src"
    db = root / "foundation_output" / "bettl.duckdb"
    db.parent.mkdir(parents=True)
    db.write_bytes(os.urandom(big))
    os.utime(db, ns=(1_780_000_000_000_000_000, 1_780_000_000_000_000_000))
    cache = root / "eda_output" / "serving" / "cache"
    cache.mkdir(parents=True)
    (cache / "f-abc.pkl").write_bytes(b"x" * 5000)
    (root / "eda_output" / "serving" / "derived").mkdir(parents=True)
    (root / "eda_output" / "serving" / "derived" / "h_base-1.pkl").write_bytes(os.urandom(3000))
    (root / "eda_output" / "serving" / "registry.json").write_text("[]", encoding="utf-8")
    cat = root / "prod_output" / "round9" / "agent_catalog.json"
    cat.parent.mkdir(parents=True)
    cat.write_text('{"entries": {}}', encoding="utf-8")
    (root / "data" / "Setpoints").mkdir(parents=True)
    (root / "data" / "Setpoints" / "a.parquet").write_bytes(b"PAR1" + os.urandom(100))
    (root / "not_in_package.txt").write_text("no", encoding="utf-8")
    return root


def _packed(tmp_path, max_part=bundle.MAX_PART, big=200_000):
    root = _root(tmp_path, big)
    out = tmp_path / "package"
    manifest = bundle.pack(root, out, max_part=max_part, source_commit="abcdef1234567")
    return root, out, manifest


def _assets(out, manifest):
    files = {"manifest.json": out / "manifest.json"}
    files.update({p["name"]: out / p["name"] for p in manifest["parts"]})
    return files


def test_manifest_lists_files_with_checksums(tmp_path):
    root, out, manifest = _packed(tmp_path)
    paths = {f["path"] for f in manifest["files"]}
    assert "foundation_output/bettl.duckdb" in paths and "not_in_package.txt" not in paths
    assert "prod_output/round9/agent_catalog.json" in paths and "data/Setpoints/a.parquet" in paths
    db = next(f for f in manifest["files"] if f["path"] == "foundation_output/bettl.duckdb")
    assert db["mtime_ns"] == 1_780_000_000_000_000_000
    assert bundle.verify(out)["ok"]
    assert manifest["total_sha256"] == bundle.total_checksum(manifest["files"])


def test_verify_detects_a_changed_part(tmp_path):
    root, out, manifest = _packed(tmp_path)
    part = out / manifest["parts"][0]["name"]
    data = bytearray(part.read_bytes())
    data[-30] ^= 0xFF
    part.write_bytes(bytes(data))
    assert not bundle.verify(out)["ok"]


def test_split_and_join(tmp_path):
    root, out, manifest = _packed(tmp_path, max_part=50_000)
    assert manifest["split"] and len(manifest["parts"]) >= 4
    assert all(p["size"] <= 50_000 for p in manifest["parts"])
    assert bundle.verify(out)["ok"]
    target = tmp_path / "installed"
    fetch_data.install_local(out, target, log=lambda *_: None)
    assert (target / "foundation_output" / "bettl.duckdb").read_bytes() == (root / "foundation_output" / "bettl.duckdb").read_bytes()


def test_download_success_then_cached(tmp_path, capsys):
    root, out, manifest = _packed(tmp_path)
    target = tmp_path / "app"
    with FakeGitHub(_assets(out, manifest), token=TOKEN) as gh:
        status = fetch_data.ensure_data("owner/repo", "v1", target, token=TOKEN, api=gh.api)
        assert status["status"] == "installed"
        db = target / "foundation_output" / "bettl.duckdb"
        assert db.stat().st_mtime_ns == 1_780_000_000_000_000_000
        assert fetch_data.sha256_file(db) == next(f["sha256"] for f in manifest["files"] if f["path"].endswith("bettl.duckdb"))
        downloads_before = sum(1 for r in gh.requests if r["path"].startswith("/download/"))
        status2 = fetch_data.ensure_data("owner/repo", "v1", target, token=TOKEN, api=gh.api)
        downloads_after = sum(1 for r in gh.requests if r["path"].startswith("/download/"))
        assert status2["status"] == "cached"
        assert downloads_after - downloads_before == 1     # only the small manifest
        assert gh.auth_leaks == 0
        assert all(not r["auth"] for r in gh.requests if r["path"].startswith("/download/"))
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


def test_download_wrong_checksum(tmp_path, capsys):
    root, out, manifest = _packed(tmp_path)
    with FakeGitHub(_assets(out, manifest), token=TOKEN, mode="corrupt") as gh:
        with pytest.raises(fetch_data.ChecksumError) as error:
            fetch_data.ensure_data("owner/repo", "v1", tmp_path / "app", token=TOKEN, api=gh.api)
    assert TOKEN not in str(error.value)
    assert not (tmp_path / "app" / "foundation_output" / "bettl.duckdb").exists()
    assert TOKEN not in capsys.readouterr().out


def test_download_interrupted_resumes(tmp_path, capsys):
    root, out, manifest = _packed(tmp_path, big=1_500_000)
    with FakeGitHub(_assets(out, manifest), token=TOKEN, mode="interrupt") as gh:
        status = fetch_data.ensure_data("owner/repo", "v1", tmp_path / "app", token=TOKEN, api=gh.api)
        assert status["status"] == "installed"
        assert gh.interrupted
        assert any(r["range"] for r in gh.requests if r["path"].startswith("/download/"))
    assert TOKEN not in capsys.readouterr().out


def test_wrong_token_fails_without_echoing_it(tmp_path, capsys):
    root, out, manifest = _packed(tmp_path)
    with FakeGitHub(_assets(out, manifest), token="the-right-token") as gh:
        with pytest.raises(fetch_data.FetchError) as error:
            fetch_data.ensure_data("owner/repo", "v1", tmp_path / "app", token=TOKEN, api=gh.api)
    assert TOKEN not in str(error.value)
    assert TOKEN not in capsys.readouterr().out


def test_token_from_environment(tmp_path, monkeypatch):
    root, out, manifest = _packed(tmp_path)
    monkeypatch.setenv("BETTL_DATA_TOKEN", TOKEN)
    with FakeGitHub(_assets(out, manifest), token=TOKEN) as gh:
        status = fetch_data.ensure_data("owner/repo", "v1", tmp_path / "app", api=gh.api)
    assert status["status"] == "installed"


def test_tampered_install_is_reinstalled(tmp_path):
    root, out, manifest = _packed(tmp_path)
    target = tmp_path / "app"
    fetch_data.install_local(out, target, log=lambda *_: None)
    (target / "eda_output" / "serving" / "cache" / "f-abc.pkl").write_bytes(b"short")
    assert fetch_data.install_local(out, target, log=lambda *_: None)["status"] == "installed"


def test_concurrent_sessions_download_once(tmp_path, capsys):
    """Streamlit runs app.py once per browser session; sessions that start together must not clobber one download
    (Streamlit Cloud first start: the deploy preview, the user's tab and a reconnect all call ensure_data at once)."""
    import threading
    root, out, manifest = _packed(tmp_path, big=1_500_000)
    target = tmp_path / "app"
    results, errors = [], []
    with FakeGitHub(_assets(out, manifest), token=TOKEN, throttle=0.01) as gh:
        start = threading.Barrier(3)

        def session():
            start.wait()
            try:
                results.append(fetch_data.ensure_data("owner/repo", "v1", target, token=TOKEN, api=gh.api, log=lambda *_: None))
            except Exception as error:  # noqa: BLE001
                errors.append(f"{type(error).__name__}: {error}")

        threads = [threading.Thread(target=session) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        big_downloads = sum(1 for r in gh.requests if r["path"].startswith("/download/") and not r["path"].endswith(".json"))
    assert errors == []
    assert sorted(r["status"] for r in results) == ["cached", "cached", "installed"]
    assert big_downloads == len(manifest["parts"])
    db = target / "foundation_output" / "bettl.duckdb"
    assert fetch_data.sha256_file(db) == next(f["sha256"] for f in manifest["files"] if f["path"].endswith("bettl.duckdb"))
    assert TOKEN not in capsys.readouterr().out
