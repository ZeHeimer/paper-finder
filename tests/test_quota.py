import pytest
from requests.structures import CaseInsensitiveDict

import paper_finder as pf

LISTS = {"journals": ["Evil Journal of Stuff"], "publishers": []}


class Resp:
    def __init__(self, code=200, data=None, headers=None):
        self.status_code, self.ok, self._d, self.headers = code, code < 400, data or {}, CaseInsensitiveDict(headers or {})

    def json(self):
        return self._d


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(pf, "CACHE", tmp_path)
    monkeypatch.setattr(pf.time, "sleep", lambda s: None)
    monkeypatch.setattr(pf, "MAILTO", None)
    monkeypatch.setattr(pf, "LIMITED", set())
    monkeypatch.setattr(pf, "epmc_abstract", lambda doi: "")
    monkeypatch.setattr(pf, "pubmed_types", lambda dois: {})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr(pf, "KEY_FILE", tmp_path / "nokey.txt")


def _session(monkeypatch, *responses):
    calls = []

    def get(url, params=None, **k):
        calls.append((url, dict(params or {})))
        return responses[min(len(calls), len(responses)) - 1]

    monkeypatch.setattr(pf.SESSION, "get", get)
    return calls


def test_daily_quota_429_is_not_retried_and_blocks_the_host(monkeypatch):
    calls = _session(monkeypatch, Resp(429, headers={"retry-after": "66283"}))
    assert pf.get_json("https://api.openalex.org/works", search="x") is None
    assert len(calls) == 1 and "api.openalex.org" in pf.LIMITED
    assert pf.get_json("https://api.openalex.org/works", search="y") is None
    assert len(calls) == 1  # no more requests to a host whose quota is gone


def test_short_429_still_retries(monkeypatch):
    calls = _session(monkeypatch, Resp(429, headers={"retry-after": "1"}), Resp(200, {"ok": 1}))
    assert pf.get_json("https://x.test/a") == {"ok": 1} and len(calls) == 2 and not pf.LIMITED


def test_openalex_api_key_from_env_or_file(monkeypatch, tmp_path):
    calls = _session(monkeypatch, Resp(200, {"a": 1}))
    monkeypatch.setenv("OPENALEX_API_KEY", "KEY1")
    pf.get_json("https://api.openalex.org/works", search="x")
    pf.get_json("https://api.core.ac.uk/v3/x")
    assert calls[0][1]["api_key"] == "KEY1" and "api_key" not in calls[1][1]
    monkeypatch.delenv("OPENALEX_API_KEY")
    (tmp_path / "k.txt").write_text(" KEY2\n")
    monkeypatch.setattr(pf, "KEY_FILE", tmp_path / "k.txt")
    assert pf.openalex_key() == "KEY2"


def _epmc_hit(doi, title, year=2020, **kw):
    h = {"doi": doi, "title": title, "journalTitle": "J Sport", "pubYear": str(year), "pubType": "Journal Article",
         "citedByCount": 30, "isOpenAccess": "Y", "firstPublicationDate": f"{year}-04-05"}
    h.update(kw)
    return h


def _fallback(monkeypatch, hits, openalex=None):
    seen = []

    def get_json(url, retries=3, **p):
        seen.append((url, p))
        if "openalex" in url:
            return openalex
        return {"resultList": {"result": hits}}

    monkeypatch.setattr(pf, "get_json", get_json)
    return seen


def test_search_falls_back_to_europe_pmc_when_openalex_fails(monkeypatch, capsys):
    monkeypatch.setattr(pf, "THIS_YEAR", 2026)
    hits = [_epmc_hit("10.1234/A", "Testosterone and squats", pubType="Randomized Controlled Trial; Journal Article"),
            _epmc_hit("10.1234/b", "Testosterone only", 2016, journalTitle="Evil Journal of Stuff", isOpenAccess="N"),
            {"title": "No doi"}]
    seen = _fallback(monkeypatch, hits)
    rows = pf.search_studies("testosterone when squatting", "2020", LISTS)
    assert [r["doi"] for r in rows] == ["10.1234/a", "10.1234/b"]  # full title match ranks first
    a, b = rows
    assert (a["year"], a["cites"], a["oa"], a["kind"], a["date"]) == (2020, 30, True, "RCT", "2020-04-05")
    assert b["predatory"] == "journal" and not b["oa"] and a["cpy"] == 5.0
    q = [p for u, p in seen if "europepmc" in u][0]["query"]
    assert q.startswith("(testosterone AND (squatting OR") and q.endswith(") AND PUB_YEAR:2020")
    assert "Europe PMC" in capsys.readouterr().out


def test_empty_openalex_answer_is_not_a_failure(monkeypatch):
    seen = _fallback(monkeypatch, [_epmc_hit("10.1234/a", "x")], openalex={"results": []})
    assert pf.search_studies("squat", None, LISTS) == []
    assert not any("europepmc" in u for u, _ in seen)


def test_title_lookup_falls_back_to_crossref_search(monkeypatch):
    def get_json(url, retries=3, **p):
        if "openalex" in url:
            return None
        if url.endswith("/works"):
            return {"message": {"items": [{"DOI": "10.1234/z", "title": ["Other thing"]},
                                          {"DOI": "10.1234/a", "title": ["Squat testosterone link"]}]}}
        return {"message": {"DOI": "10.1234/a", "title": ["Squat testosterone link"]}}

    monkeypatch.setattr(pf, "get_json", get_json)
    assert pf.crossref("squat testosterone link")["DOI"] == "10.1234/a"


def test_next_page_is_only_fetched_on_demand(monkeypatch):
    calls = []
    row = lambda d: {"doi": d, "date": "2020", "cpy": 1.0, "n": None, "year": 2020, "title": "T", "journal": "J",
                     "kind": "", "format": "article", "oa": False, "retracted": False, "predatory": None, "abstract": "x"}
    monkeypatch.setattr(pf, "search_studies", lambda q, y, l, n=None, page=1, fill=True: calls.append(page) or [row(f"10.1234/{page}")])
    monkeypatch.setattr(pf, "enrich", lambda rows: None)
    assert pf.choose_study("squat", LISTS, ask=lambda p, it=iter([""]): next(it)) == []
    assert calls == [1]
    calls.clear()
    assert pf.choose_study("squat", LISTS, ask=lambda p, it=iter(["m", "2"]): next(it)) == ["10.1234/2"]
    assert calls == [1, 2]