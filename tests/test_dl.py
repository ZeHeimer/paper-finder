import threading, time
import paper_finder as pf


def _setup(monkeypatch, tmp_path, behaviour):
    monkeypatch.setattr(pf, "PAPERS", tmp_path)
    monkeypatch.setattr(pf, "_pdf_text", lambda p: "")  # unverifiable -> kept

    def save(url, path):
        return behaviour[url](path)

    monkeypatch.setattr(pf, "_save_pdf", save)


def _ok(content=b"%PDF-ok"):
    return lambda p: p.write_bytes(content) or True


def test_first_successful_link_wins_without_waiting_for_slow_ones(monkeypatch, tmp_path):
    release = threading.Event()

    def slow(p):
        release.wait(5)
        p.write_bytes(b"%PDF-slow")
        return True

    _setup(monkeypatch, tmp_path, {"slow": slow, "fast": _ok(b"%PDF-fast"), "dead": lambda p: False})
    final = tmp_path / "paper.pdf"
    t = time.perf_counter()
    assert pf.download(["slow", "dead", "fast"], final, None) == final
    assert time.perf_counter() - t < 2 and final.read_bytes() == b"%PDF-fast"
    release.set()
    time.sleep(0.3)
    assert [f.name for f in tmp_path.iterdir()] == ["paper.pdf"]  # the slow loser cleaned up after itself


def test_all_links_fail_returns_none_and_leaves_nothing(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, {"a": lambda p: False, "b": lambda p: False})
    assert pf.download(["a", "b"], tmp_path / "paper.pdf", None) is None
    assert list(tmp_path.iterdir()) == []


def test_wrong_paper_is_skipped_for_the_next_link(monkeypatch, tmp_path):
    texts = {}
    _setup(monkeypatch, tmp_path, {"bad": lambda p: (p.write_bytes(b"%PDF-bad"), texts.update({p.name: "chocolate cake"}), True)[-1],
                                   "good": lambda p: (time.sleep(0.2), p.write_bytes(b"%PDF-good"), texts.update({p.name: "Genome Dark Fly study"}), True)[-1]})
    monkeypatch.setattr(pf, "_pdf_text", lambda p: texts[p.name])
    final = tmp_path / "paper.pdf"
    assert pf.download(["bad", "good"], final, "Genome Dark Fly") == final
    assert final.read_bytes() == b"%PDF-good" and [f.name for f in tmp_path.iterdir()] == ["paper.pdf"]