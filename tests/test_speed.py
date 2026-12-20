import threading, time
import paper_finder as pf
import pytest


@pytest.fixture(autouse=True)
def _no_network_abstracts(monkeypatch):
    monkeypatch.setattr(pf, "epmc_abstract", lambda doi: "")
    monkeypatch.setattr(pf, "pubmed_types", lambda dois: {})

LISTS = {"journals": [], "publishers": []}


class Resp:
    def __init__(self, code=200, data=None):
        self.status_code, self.ok, self._d = code, code < 400, data or {}

    def json(self):
        return self._d


def test_get_json_honours_retries(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(pf, "CACHE", tmp_path)
    monkeypatch.setattr(pf.time, "sleep", lambda s: None)
    monkeypatch.setattr(pf.SESSION, "get", lambda url, params=None, **k: calls.append(params) or Resp(429))
    assert pf.get_json("https://x.test/a", retries=1, q=1) is None
    assert len(calls) == 1 and calls[0] == {"q": 1}  # "retries" is not sent as a query parameter


def test_find_oa_does_not_retry(monkeypatch):
    seen = []
    monkeypatch.setattr(pf, "get_json", lambda url, retries=pf.RETRIES, **p: seen.append(retries))
    pf.find_oa("10.1234/x", "me@x.org")
    assert seen and set(seen) == {1}


def test_process_fetches_open_access_while_looking_up(monkeypatch, tmp_path):
    started = threading.Event()
    monkeypatch.setattr(pf, "PAPERS", tmp_path)

    def find_oa(doi, email):
        started.set()
        return [], []

    def lookup(q, l, oa=None):
        assert started.wait(2), "find_oa did not start until the lookup finished"
        return "10.1234/x", {"DOI": "10.1234/x", "title": ["T"]}

    monkeypatch.setattr(pf, "find_oa", find_oa)
    monkeypatch.setattr(pf, "_lookup", lookup)
    assert pf.process("10.1234/x", None, LISTS) is None


def test_research_runs_picks_in_parallel(monkeypatch, capsys):
    gate = threading.Barrier(3, timeout=2)

    def process(q, e, l, s=True, confirm=None):
        gate.wait()  # only passes when all three run at once
        print("== " + q)
        return "p" + q

    monkeypatch.setattr(pf, "choose_study", lambda q, l: ["10.1234/a", "10.1234/b", "10.1234/c"])
    monkeypatch.setattr(pf, "process", process)
    assert pf.research("squat", None, LISTS) == ["p10.1234/a", "p10.1234/b", "p10.1234/c"]
    out = capsys.readouterr().out
    assert out.index("== 10.1234/a") < out.index("== 10.1234/b") < out.index("== 10.1234/c") and "3 saved" in out


def test_next_page_fetched_once_in_background(monkeypatch):
    calls = []
    row = lambda d: {"doi": d, "date": "2020", "cpy": 1.0, "n": None, "year": 2020, "title": "T", "journal": "J",
                     "kind": "", "format": "article", "oa": False, "retracted": False, "predatory": None, "abstract": ""}

    def search(q, y, l, n=15, page=1, fill=True):
        calls.append(page)
        return [row(f"10.1234/{page}")]

    monkeypatch.setattr(pf, "search_studies", search)
    answers = iter(["m", "2"])

    def ask(prompt=""):
        time.sleep(0.2)  # user reading the list
        return next(answers)

    assert pf.choose_study("squat", LISTS, ask=ask) == ["10.1234/2"]
    assert calls.count(2) == 1


def test_editorials_rank_below_research(monkeypatch):
    def work(doi, title, typ):
        return {"doi": f"https://doi.org/{doi}", "title": title, "publication_year": 2020, "cited_by_count": 1,
                "type": typ, "open_access": {}, "primary_location": {}}
    res = [work("10.1234/a", "Creatine and cognition", "editorial"), work("10.1234/b", "Creatine and cognition", "article")]
    monkeypatch.setattr(pf, "get_json", lambda url, **p: {} if "europepmc" in url else {"results": res})
    assert [r["doi"] for r in pf.search_studies("creatine cognition", None, LISTS)] == ["10.1234/b", "10.1234/a"]