import paper_finder as pf


def test_date_is_magenta(monkeypatch, capsys):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    monkeypatch.setattr(pf, "crossref", lambda q: {"DOI": "10.1234/x", "title": ["T"], "issued": {"date-parts": [[2012, 3, 7]]}})
    pf._lookup("10.1234/x", {"journals": [], "publishers": []})
    assert "\x1b[35m07-03-2012" in capsys.readouterr().out
