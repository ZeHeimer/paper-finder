import pytest
import paper_finder as pf

REAL_EPMC, REAL_TYPES = pf.epmc_abstract, pf.pubmed_types


@pytest.fixture(autouse=True)
def _no_network_abstracts(monkeypatch):
    monkeypatch.setattr(pf, "epmc_abstract", lambda doi: "")
    monkeypatch.setattr(pf, "pubmed_types", lambda dois: {})

LISTS = {"journals": ["Evil Journal of Stuff"], "publishers": []}


def work(doi, title, year, cites, **kw):
    w = {"doi": f"https://doi.org/{doi}" if doi else None, "title": title, "publication_year": year,
         "publication_date": f"{year}-06-15", "cited_by_count": cites, "type": "article",
         "is_retracted": False, "open_access": {"is_oa": True},
         "primary_location": {"source": {"display_name": "J Sport", "host_organization_name": "Pub"}}}
    w.update(kw)
    return w


def _routed(oa_results, epmc_results):
    def get_json(url, **p):
        if "europepmc" in url:
            return {"resultList": {"result": epmc_results}}
        return {"results": oa_results}
    return get_json


def _calls(monkeypatch, strict, loose):
    seen = []

    def get_json(url, **p):
        if "europepmc" in url:
            return {}
        seen.append(p)
        return {"results": strict if (" AND " in p["search"] or p["search"].startswith("(")) else loose}

    monkeypatch.setattr(pf, "get_json", get_json)
    return seen


# ---- classification ----
def test_study_kind_guesses():
    assert pf.study_kind("A systematic review and meta-analysis of squats") == "meta-analysis"
    assert pf.study_kind("A randomized controlled trial of squat load") == "RCT"
    assert pf.study_kind("Effects of a trial run") == "trial"
    assert pf.study_kind("Squat cohort study") == "observational"
    assert pf.study_kind("Squat things", "review") == "review"
    assert pf.study_kind("Squat things") == ""


def test_abstract_text_rebuilds_inverted_index():
    assert pf.abstract_text({"world": [1], "hello": [0, 2]}) == "hello world hello"
    assert pf.abstract_text(None) == ""


def test_sample_size_variants():
    ss = pf.sample_size
    assert ss("Participants (n = 24) completed squats") == 24
    assert ss("Twelve resistance-trained men completed three sessions") == 12
    assert ss("Twenty-four healthy young men were tested") == 24
    assert ss("A cohort of 1,200 participants was followed") == 1200
    assert ss("30 years old men were excluded") is None
    assert ss("We reviewed 52 studies on squats") is None
    assert ss("") is None


def test_abstract_design_keywords():
    k = lambda s: pf.study_kind(s, rules=pf.ABSTRACT_RULES)
    assert k("Participants were randomly assigned to two groups") == "RCT"
    assert k("Using a randomized crossover design, men squatted") == "crossover"
    assert k("A retrospective analysis of lifters") == "observational"
    assert k("In this review we discuss squats") == ""


def test_pubmed_types_reads_lite_results(monkeypatch):
    monkeypatch.setattr(pf, "pubmed_types", REAL_TYPES)
    monkeypatch.setattr(pf, "get_json", _routed([], [{"doi": "10.1234/A", "pubType": "Randomized Controlled Trial; Journal Article"},
                                                      {"pubType": "x"}]))
    assert pf.pubmed_types(["10.1234/a"]) == {"10.1234/a": "Randomized Controlled Trial; Journal Article"}
    assert pf.pubmed_types([]) == {}


def test_epmc_abstract_cleans_html(monkeypatch):
    seen = []

    def get_json(url, retries=3, **p):
        seen.append((p.get("resultType"), retries))
        return {"resultList": {"result": [{"doi": "10.1234/B", "abstractText": "<h4>Purpose</h4>To test squats.<h4>Results:</h4>It <i>worked</i>."}]}}

    monkeypatch.setattr(pf, "get_json", get_json)
    monkeypatch.setattr(pf, "epmc_abstract", REAL_EPMC)
    assert pf.epmc_abstract("10.1234/b") == "Purpose: To test squats. Results: It worked ."
    assert pf.epmc_abstract("10.1234/other") == ""  # a hit for another DOI is ignored
    assert seen[0] == ("core", 1)


def test_search_fills_missing_abstract_from_europe_pmc(monkeypatch):
    monkeypatch.setattr(pf, "pubmed_types", REAL_TYPES)
    oa = [work("10.1234/a", "Squat paper", 2016, 10)]
    monkeypatch.setattr(pf, "get_json", _routed(oa, [{"doi": "10.1234/a", "pubType": "Journal Article",
                                                       "abstractText": "Twelve men were randomly assigned to squat."}]))
    monkeypatch.setattr(pf, "epmc_abstract", REAL_EPMC)
    row = pf.search_studies("squat", None, LISTS)[0]
    assert row["abstract"].startswith("Twelve men") and row["n"] == 12 and row["kind"] == "RCT"


# ---- query building ----
def test_topic_terms_drop_filler_words():
    assert pf.topic_terms("testosterone when squatting") == ["testosterone", "squatting"]
    assert pf.topic_terms("to be") == ["to", "be"]  # all filler: keep the words rather than search nothing


def test_term_groups_and_expr_use_synonyms():
    groups = pf.term_groups(["testosterone", "squatting"])
    assert groups == [["testosterone"], ["squatting", "resistance exercise", "resistance training"]]
    assert pf.search_expr(groups) == 'testosterone AND (squatting OR "resistance exercise" OR "resistance training")'


def test_coverage_counts_synonyms_and_stems():
    g = pf.term_groups(["testosterone", "squatting"])
    assert pf.coverage(g, "Squats raise testosterone") == 1.0
    assert pf.coverage(g, "Resistance exercise raises testosterone") == 1.0
    assert pf.coverage(g, "Sparrow testosterone song") == 0.5
    assert pf.coverage([], "anything") == 0.0


# ---- search ----
def test_search_studies_parses_flags_and_drops_no_doi(monkeypatch):
    monkeypatch.setattr(pf, "THIS_YEAR", 2026)
    res = [work("10.1234/a", "Testosterone and squats", 2016, 100),
           work(None, "No doi paper", 2020, 5),
           work("10.1234/b", "Testosterone squat bad one", 2024, 4, is_retracted=True, open_access={"is_oa": False},
                primary_location={"source": {"display_name": "Evil Journal of Stuff"}})]
    monkeypatch.setattr(pf, "get_json", _routed(res, []))
    rows = pf.search_studies("testosterone squat", None, LISTS)
    assert [r["doi"] for r in rows] == ["10.1234/a", "10.1234/b"]
    assert rows[0]["cpy"] == 10.0 and rows[0]["oa"] and rows[0]["year"] == 2016
    assert rows[1]["retracted"] and rows[1]["predatory"] == "journal" and not rows[1]["oa"]


def test_search_year_filter_limit_and_page(monkeypatch):
    seen = _calls(monkeypatch, [work(f"10.1234/{i}", "squat study", 2020, 1) for i in range(30)], [])
    rows = pf.search_studies("squat", "2020", LISTS, n=5, page=2)
    assert seen[0]["filter"] == "publication_year:2020" and seen[0]["page"] == 2 and len(rows) == 5
    pf.search_studies("squat", None, LISTS)
    assert "page" not in seen[1]


def test_search_reads_abstract_for_kind_and_n(monkeypatch):
    inv = {}
    for i, w in enumerate("Twelve men performed a randomized crossover squat protocol".split()):
        inv.setdefault(w, []).append(i)
    oa = [work("10.1234/a", "Squats and testosterone", 2016, 10, abstract_inverted_index=inv)]
    monkeypatch.setattr(pf, "get_json", _routed(oa, []))
    row = pf.search_studies("squat", None, LISTS)[0]
    assert row["n"] == 12 and row["kind"] == "crossover" and "crossover" in row["abstract"]


def test_search_uses_pubmed_type_over_title(monkeypatch):
    monkeypatch.setattr(pf, "pubmed_types", REAL_TYPES)
    oa = [work("10.1234/a", "Squats and testosterone", 2016, 10), work("10.1234/b", "Squat gym history", 2016, 10)]
    monkeypatch.setattr(pf, "get_json", _routed(oa, [{"doi": "10.1234/a", "pubType": "Meta-Analysis; Journal Article"}]))
    rows = pf.search_studies("squat", None, LISTS)
    assert rows[0]["kind"] == "meta-analysis" and rows[1]["kind"] == "" and rows[1]["format"] == "article"


def test_search_requires_all_terms_first(monkeypatch):
    strict = [work(f"10.1234/{i}", f"Testosterone squat {i}", 2020, 1) for i in range(6)]
    seen = _calls(monkeypatch, strict, [])
    assert len(pf.search_studies("testosterone when squatting", None, LISTS)) == 6
    assert [p["search"] for p in seen] == ['testosterone AND (squatting OR "resistance exercise" OR "resistance training")']


def test_search_falls_back_to_loose_when_strict_is_thin(monkeypatch):
    loose = [work("10.1234/a", "Testosterone only paper", 2020, 1), work("10.1234/b", "Squat testosterone link", 2020, 1)]
    seen = _calls(monkeypatch, [], loose)
    rows = pf.search_studies("testosterone when squatting", None, LISTS)
    assert seen[1]["search"] == "testosterone when squatting"
    assert [r["doi"] for r in rows] == ["10.1234/b", "10.1234/a"]  # full match ranks above partial


def test_search_drops_zero_overlap(monkeypatch):
    loose = [work("10.1234/a", "Sparrow song", 2020, 1), work("10.1234/b", "Squat testosterone link", 2020, 1)]
    _calls(monkeypatch, [], loose)
    assert [r["doi"] for r in pf.search_studies("testosterone squat", None, LISTS)] == ["10.1234/b"]


def test_boolean_query_passes_through_untouched(monkeypatch):
    res = [work("10.1234/a", "Deadlift paper", 2020, 1)]
    seen = _calls(monkeypatch, res, res)
    rows = pf.search_studies("testosterone AND (squat OR deadlift)", None, LISTS)
    assert [p["search"] for p in seen] == ["testosterone AND (squat OR deadlift)"] and len(rows) == 1


# ---- picking ----
ROWS = [{"doi": "10.1234/a", "date": "2016-06-15", "cpy": 10.0, "n": 12},
        {"doi": "10.1234/b", "date": "2024-01-01", "cpy": 2.0, "n": None},
        {"doi": "10.1234/c", "date": "2020-03-03", "cpy": 30.0, "n": 200}]


def _full(rows):
    return [dict(r, year=int(r["date"][:4]), title="T" + r["doi"][-1], journal="J", kind="", oa=True, retracted=False,
                 predatory=None, cites=1, format="article", abstract=f"Abstract of {r['doi'][-1]}") for r in rows]


def _ask(answers):
    it = iter(answers)
    return lambda prompt="": next(it)


def _pages(monkeypatch, *pages):
    monkeypatch.setattr(pf, "search_studies", lambda q, y, l, **k: _full(pages[k.get("page", 1) - 1]))


def test_sort_rows():
    assert [r["doi"][-1] for r in pf.sort_rows(ROWS, "r")] == ["a", "b", "c"]
    assert [r["doi"][-1] for r in pf.sort_rows(ROWS, "d")] == ["b", "c", "a"]
    assert [r["doi"][-1] for r in pf.sort_rows(ROWS, "c")] == ["c", "a", "b"]
    assert [r["doi"][-1] for r in pf.sort_rows(ROWS, "n")] == ["c", "a", "b"]


def test_parse_picks():
    p = pf.parse_picks
    assert p("1,3", 5) == [1, 3] and p("2-4", 5) == [2, 3, 4] and p("1 3-4 3", 5) == [1, 3, 4]
    for bad in ("0", "6", "3-2", "x", "1,x", ""):
        assert p(bad, 5) == []


def test_choose_study_multi_pick_and_resort(monkeypatch):
    _pages(monkeypatch, ROWS)
    assert pf.choose_study("squat", LISTS, ask=_ask(["1,3"])) == ["10.1234/a", "10.1234/c"]
    assert pf.choose_study("squat", LISTS, ask=_ask(["d", "2-3"])) == ["10.1234/c", "10.1234/a"]  # newest first: b, c, a


def test_choose_study_cancel_bad_input_and_empty(monkeypatch):
    _pages(monkeypatch, ROWS)
    assert pf.choose_study("squat", LISTS, ask=_ask([""])) == []
    assert pf.choose_study("squat", LISTS, ask=_ask(["9", "zzz", "1"])) == ["10.1234/a"]
    monkeypatch.setattr(pf, "search_studies", lambda *a, **k: [])
    assert pf.choose_study("squat", LISTS, ask=_ask([])) == []


def test_choose_study_abstract_preview(monkeypatch, capsys):
    _pages(monkeypatch, ROWS)
    assert pf.choose_study("squat", LISTS, ask=_ask(["a2", "1"])) == ["10.1234/a"]
    assert "Abstract of b" in capsys.readouterr().out


def test_choose_study_abstract_missing(monkeypatch, capsys):
    monkeypatch.setattr(pf, "search_studies", lambda *a, **k: [dict(_full(ROWS)[0], abstract="")])
    pf.choose_study("squat", LISTS, ask=_ask(["a1", ""]))
    assert "No abstract" in capsys.readouterr().out


def test_choose_study_more_loads_next_page(monkeypatch, capsys):
    page2 = [{"doi": "10.1234/d", "date": "2019-01-01", "cpy": 1.0, "n": None}]
    _pages(monkeypatch, ROWS, page2, [])
    assert pf.choose_study("squat", LISTS, ask=_ask(["m", "4"])) == ["10.1234/d"]
    _pages(monkeypatch, ROWS, [], [])
    assert pf.choose_study("squat", LISTS, ask=_ask(["m", ""])) == []
    assert "No more studies" in capsys.readouterr().out


# ---- research flow ----
def test_research_processes_every_pick_and_summarizes(monkeypatch, capsys):
    monkeypatch.setattr(pf, "choose_study", lambda q, l: ["10.1234/a", "10.1234/b"])
    monkeypatch.setattr(pf, "process", lambda q, e, l, s=True, confirm=None: None if q.endswith("b") else "p" + q)
    assert pf.research("squat", None, LISTS) == ["p10.1234/a"]
    assert "1 saved, 1 not saved" in capsys.readouterr().out


def test_research_doi_skips_picker(monkeypatch, capsys):
    monkeypatch.setattr(pf, "choose_study", lambda q, l: 1 / 0)
    monkeypatch.setattr(pf, "process", lambda q, e, l, s=True, confirm=None: "p" + q)
    assert pf.research("10.1234/z", None, LISTS) == ["p10.1234/z"]
    assert "Done:" not in capsys.readouterr().out  # no summary for a single study


def test_research_cancelled_does_nothing(monkeypatch):
    monkeypatch.setattr(pf, "choose_study", lambda q, l: [])
    monkeypatch.setattr(pf, "process", lambda *a, **k: 1 / 0)
    assert pf.research("squat", None, LISTS) == []


def test_show_rows_falls_back_to_format_and_shows_n(capsys):
    row = {"doi": "10.1234/a", "title": "T", "journal": "J", "year": 2020, "cpy": 1.0, "kind": "", "format": "preprint",
           "oa": False, "retracted": False, "predatory": None, "n": 24}
    pf.show_rows([row], "r")
    out = capsys.readouterr().out
    assert "preprint" in out and "n=24" in out

def test_search_returns_whole_ranked_page_by_default(monkeypatch):
    seen = _calls(monkeypatch, [work(f"10.1234/{i}", "squat study", 2020, 1) for i in range(40)], [])
    assert len(pf.search_studies("squat", None, LISTS)) == 40 and seen[0]["per-page"] == 50


def test_more_shows_rest_of_first_page_before_next(monkeypatch):
    many = [{"doi": f"10.1234/{i}", "date": "2020", "cpy": 1.0, "n": None} for i in range(20)]
    _pages(monkeypatch, many, [], [])
    assert pf.choose_study("squat", LISTS, ask=_ask(["16", ""])) == []  # only 15 shown at first
    assert pf.choose_study("squat", LISTS, ask=_ask(["m", "16"])) == ["10.1234/15"]

def test_list_shows_before_abstracts_are_filled_then_preview_waits(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(pf, "search_studies", lambda q, y, l, **k: seen.append(k.get("fill", True)) or
                        [dict(_full(ROWS)[0], abstract="")])
    monkeypatch.setattr(pf, "epmc_abstract", lambda doi: "Twelve men were randomly assigned to squat.")
    pf.choose_study("squat", LISTS, ask=_ask(["a1", ""]))
    assert seen[0] is False and "Twelve men" in capsys.readouterr().out

def test_search_without_fill_skips_europe_pmc(monkeypatch):
    urls = []
    monkeypatch.setattr(pf, "get_json", lambda url, **p: urls.append(url) or {"results": [work("10.1234/a", "Squat paper", 2016, 10)]})
    assert len(pf.search_studies("squat", None, LISTS, fill=False)) == 1
    assert not any("europepmc" in u for u in urls)