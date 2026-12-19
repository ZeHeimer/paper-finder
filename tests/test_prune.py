import os, time
import paper_finder as pf


def test_prune_cache_removes_only_expired_api_files(monkeypatch, tmp_path):
    monkeypatch.setattr(pf, "CACHE", tmp_path)
    api = tmp_path / "api"
    api.mkdir()
    old, fresh = api / "old.json", api / "fresh.json"
    old.write_text("{}")
    fresh.write_text("{}")
    (tmp_path / "journals.csv").write_text("name\nx")  # predatory lists have their own 30-day refresh
    past = time.time() - 2 * 86400
    os.utime(old, (past, past))
    os.utime(tmp_path / "journals.csv", (past, past))
    assert pf.prune_cache() == 1
    assert not old.exists() and fresh.exists() and (tmp_path / "journals.csv").exists()


def test_prune_cache_without_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(pf, "CACHE", tmp_path / "nope")
    assert pf.prune_cache() == 0
