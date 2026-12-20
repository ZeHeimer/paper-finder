import paper_finder as pf


def test_peer_status_guesses():
    assert pf.peer_status("article", "journal") == "reviewed"
    assert pf.peer_status("journal-article") == "reviewed"
    assert pf.peer_status("preprint", "repository") == "preprint"
    assert pf.peer_status("posted-content") == "preprint"
    assert pf.peer_status("article", "repository") == "preprint"
    assert pf.peer_status("article", "journal", "Beall") == "doubtful"
    assert pf.peer_status("editorial", "journal") == "unclear"
    assert pf.peer_status("") == "unclear"


def test_sort_puts_reviewed_first_and_keeps_relevance_order():
    rows = [{"peer": p, "n": i} for i, p in enumerate(["preprint", "reviewed", "unclear", "reviewed"])]
    out = pf.sort_rows(rows, "p")
    assert [r["peer"] for r in out] == ["reviewed", "reviewed", "unclear", "preprint"]
    assert [r["n"] for r in out][:2] == [1, 3]


def test_lookup_prints_peer_review(monkeypatch, capsys):
    base = {"DOI": "10.1234/x", "title": ["T"], "issued": {"date-parts": [[2012]]}}
    lists = {"journals": [], "publishers": []}
    monkeypatch.setattr(pf, "crossref", lambda q: {**base, "type": "posted-content", "subtype": "preprint"})
    pf._lookup("10.1234/x", lists)
    assert "NO - preprint" in capsys.readouterr().out
    monkeypatch.setattr(pf, "crossref", lambda q: {**base, "type": "journal-article"})
    pf._lookup("10.1234/x", lists)
    assert "likely yes" in capsys.readouterr().out
