import paper_finder as pf


def test_pub_date_full_partial_missing():
    assert pf.pub_date({"issued": {"date-parts": [[2020, 5, 3]]}}) == "03-05-2020"
    assert pf.pub_date({"issued": {"date-parts": [[2020, 5]]}}) == "05-2020"
    assert pf.pub_date({"issued": {"date-parts": [[2020]]}}) == "2020"
    assert pf.pub_date({"issued": {"date-parts": [[None]]}}) == "n/a"
    assert pf.pub_date({}) == "n/a"


def test_lookup_prints_published(monkeypatch, capsys):
    monkeypatch.setattr(pf, "crossref", lambda q: {"DOI": "10.1234/x", "title": ["T"], "issued": {"date-parts": [[2012, 3, 7]]}})
    pf._lookup("10.1234/x", {"journals": [], "publishers": []})
    out = capsys.readouterr().out
    assert "Published:" in out and "07-03-2012" in out
