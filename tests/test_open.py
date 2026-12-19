import paper_finder as pf


def test_open_file_uses_startfile_on_windows(monkeypatch):
    seen = []
    monkeypatch.setattr(pf.sys, "platform", "win32")
    monkeypatch.setattr(pf.os, "startfile", lambda p: seen.append(p), raising=False)
    pf.open_file("a.pdf")
    assert seen == ["a.pdf"]


def test_open_file_uses_open_on_mac(monkeypatch):
    seen = []
    monkeypatch.setattr(pf.sys, "platform", "darwin")
    monkeypatch.setattr(pf.subprocess, "run", lambda cmd, **k: seen.append(cmd))
    pf.open_file("a.pdf")
    assert seen == [["open", "a.pdf"]]


def test_open_file_uses_xdg_open_on_linux(monkeypatch):
    seen = []
    monkeypatch.setattr(pf.sys, "platform", "linux")
    monkeypatch.setattr(pf.subprocess, "run", lambda cmd, **k: seen.append(cmd))
    pf.open_file("a.pdf")
    assert seen == [["xdg-open", "a.pdf"]]


def test_open_file_never_raises(monkeypatch):
    monkeypatch.setattr(pf.sys, "platform", "linux")
    def boom(cmd, **k):
        raise FileNotFoundError
    monkeypatch.setattr(pf.subprocess, "run", boom)
    pf.open_file("a.pdf")  # no xdg-open installed: must not crash
