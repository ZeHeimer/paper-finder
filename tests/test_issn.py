import pytest
import paper_finder as pf

LISTS = {"journals": ["Bad Journal"], "publishers": ["Evil Press"]}


def fake(crossref=None, doaj=None, openalex=None):
    def get_json(url, retries=None, **params):
        if "crossref.org/journals" in url:
            return crossref
        if "doaj.org" in url:
            return doaj
        if "openalex.org/sources" in url:
            return openalex
        raise AssertionError(url)
    return get_json


def cr(title, publisher="Fine Press"):
    return {"message": {"title": title, "publisher": publisher, "ISSN": ["0028-0836"],
                        "subjects": [{"name": "Multidisciplinary"}], "counts": {"total-dois": 1234}}}


DOAJ_HIT = {"results": [{"bibjson": {"title": "Open Journal", "publisher": {"name": "Open Press"}}}]}


@pytest.mark.parametrize("text", ["0028-0836", "00280836", "issn 0028-0836", "ISSN:0028-0836", " 0028-0836 ", "1050-124x"])
def test_issn_recognised(text):
    assert pf.issn_of(text)


@pytest.mark.parametrize("text", ["10.1000/1234-5678", "testosterone squat", "1234", "Nature 2020", ""])
def test_not_an_issn(text):
    assert pf.issn_of(text) is None


def test_issn_normalised():
    assert pf.issn_of("issn 00280836") == "0028-0836"
    assert pf.issn_of("1050-124x") == "1050-124X"


def test_checksum():
    assert pf.issn_valid("0028-0836") and pf.issn_valid("0140-6736") and pf.issn_valid("1050-124X")
    assert not pf.issn_valid("0028-0837")


def test_invalid_checksum_makes_no_request(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", lambda *a, **k: pytest.fail("no request for a bad ISSN"))
    pf.journal_check("0028-0837", LISTS)
    assert "Invalid ISSN" in capsys.readouterr().out


def test_predatory_journal_flagged(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Bad Journal"), DOAJ_HIT))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "AVOID" in out and "Bad Journal" in out


def test_predatory_publisher_flagged(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Nice Title", "Evil Press"), None))
    pf.journal_check("0028-0836", LISTS)
    assert "AVOID" in capsys.readouterr().out


def test_doaj_member_looks_legitimate(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Open Journal"), DOAJ_HIT))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "legitimate" in out and "AVOID" not in out


def test_unknown_quality_is_not_called_good(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Plain Journal"), {"results": []}))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "unclear" in out and "legitimate" not in out and "AVOID" not in out


def test_unknown_issn(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(None, {"results": []}))
    pf.journal_check("0028-0836", LISTS)
    assert "No journal found" in capsys.readouterr().out


def test_doaj_only_journal_still_checked(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(None, DOAJ_HIT))
    pf.journal_check("0028-0836", LISTS)
    assert "legitimate" in capsys.readouterr().out


def test_research_routes_issn_without_searching(monkeypatch):
    seen = []
    monkeypatch.setattr(pf, "journal_check", lambda i, l: seen.append(i))
    monkeypatch.setattr(pf, "choose_study", lambda *a: pytest.fail("not a topic search"))
    assert pf.research("ISSN 0028-0836", None, LISTS) == [] and seen == ["0028-0836"]


def test_process_routes_issn(monkeypatch):
    seen = []
    monkeypatch.setattr(pf, "journal_check", lambda i, l: seen.append(i))
    monkeypatch.setattr(pf, "crossref", lambda q: pytest.fail("not a paper lookup"))
    assert pf.process("0028-0836", None, LISTS) is None and seen == ["0028-0836"]

BIG = {"display_name": "Big Journal", "works_count": 450000, "cited_by_count": 20000000, "summary_stats": {"h_index": 1200}}
SMALL = {"display_name": "Tiny", "works_count": 40, "cited_by_count": 20, "summary_stats": {"h_index": 2}}


def test_established_journal_without_doaj(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Plain Journal"), {"results": []}, BIG))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "established" in out and "1200" in out and "unclear" not in out


def test_small_record_stays_unclear(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Plain Journal"), {"results": []}, SMALL))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "unclear" in out and "established" not in out


def test_predatory_beats_strong_stats(monkeypatch, capsys):
    monkeypatch.setattr(pf, "get_json", fake(cr("Bad Journal"), None, BIG))
    pf.journal_check("0028-0836", LISTS)
    out = capsys.readouterr().out
    assert "AVOID" in out and "established" not in out


def test_issn_batch_summary_does_not_count_issns_as_failed_downloads():
    out = pf.summarize([("0028-0836", None), ("10.1/x", "p.pdf")])
    assert "0028-0836" not in out and "1 saved" in out
    assert pf.summarize([("0028-0836", None)]) == ""
