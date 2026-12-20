import pytest
import paper_finder as pf

LISTS = {"journals": ["Evil Journal of Stuff"], "publishers": []}
BAD = {"DOI": "10.1234/x", "title": ["T"], "container-title": ["Evil Journal of Stuff"], "publisher": "P",
       "updated-by": [{"type": "retraction"}]}
GOOD = {"DOI": "10.1234/x", "title": ["T"], "container-title": ["Nature"], "publisher": "P"}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(pf, "PAPERS", tmp_path)
    monkeypatch.setattr(pf, "find_oa", lambda doi, email: (["https://x/p.pdf"], []))


def _setup(monkeypatch, m):
    got = []
    monkeypatch.setattr(pf, "_lookup", lambda q, l, oa=None: ("10.1234/x", m))
    monkeypatch.setattr(pf, "download", lambda urls, path, title=None: got.append(path) or path)
    return got


def test_flags():
    assert pf.flags(BAD, LISTS) == ["predatory journal", "retraction on record"]
    assert pf.flags(GOOD, LISTS) == []


def test_flagged_paper_waits_for_ok(monkeypatch, capsys):
    got = _setup(monkeypatch, BAD)
    asked = []
    assert pf.process("10.1234/x", None, LISTS, lambda w: asked.append(w) or False) is None
    assert asked == [["predatory journal", "retraction on record"]] and got == []
    assert "Not downloaded" in capsys.readouterr().out


def test_flagged_paper_downloads_after_ok(monkeypatch):
    got = _setup(monkeypatch, BAD)
    assert pf.process("10.1234/x", None, LISTS, lambda w: True) == got[0]


def test_flagged_paper_skipped_when_nobody_can_answer(monkeypatch, capsys):
    got = _setup(monkeypatch, BAD)
    assert pf.process("10.1234/x", None, LISTS) is None and got == []
    assert "on its own" in capsys.readouterr().out


def test_flagged_already_saved_not_opened_without_ok(monkeypatch, tmp_path):
    _setup(monkeypatch, BAD)
    (tmp_path / (pf.pdf_name(BAD) + ".pdf")).write_bytes(b"%PDF-1")
    assert pf.process("10.1234/x", None, LISTS, lambda w: False) is None


def test_clean_paper_never_asks(monkeypatch):
    got = _setup(monkeypatch, GOOD)
    assert pf.process("10.1234/x", None, LISTS, lambda w: 1 / 0) == got[0]


def test_ask_ok_answers():
    for answer, ok in (("y", True), ("YES ", True), ("", False), ("n", False), ("whatever", False)):
        assert pf.ask_ok(["retraction on record"], ask=lambda p: answer) is ok


def test_research_passes_confirm_only_for_a_single_study(monkeypatch):
    seen = []
    monkeypatch.setattr(pf, "process", lambda q, e, l, confirm=None: seen.append(confirm))
    pf.research("10.1234/x", None, LISTS, pf.ask_ok)
    monkeypatch.setattr(pf, "choose_study", lambda q, l: ["10.1234/a", "10.1234/b"])
    pf.research("squat", None, LISTS, pf.ask_ok)
    assert seen == [pf.ask_ok, None, None]  # parallel picks can't prompt: flagged ones are skipped