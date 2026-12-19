import paper_finder as pf

G = pf.term_groups(["testosterone", "squatting"])
Y, C, B, GR, R = "\x1b[1;33m", "\x1b[1;36m", "\x1b[1;34m", "\x1b[32m", "\x1b[0m"


def test_highlight_off_returns_text(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", False)
    assert pf.highlight("Twelve men squat", G) == "Twelve men squat"


def test_highlight_categories(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    out = pf.highlight("Twelve men performed a randomized crossover squat protocol; testosterone increased "
                       "significantly (p < .05).", G)
    assert f"{B}Twelve men{R}" in out
    assert f"{C}randomized{R}" in out and f"{C}crossover{R}" in out
    assert f"{Y}squat{R}" in out and f"{Y}testosterone{R}" in out
    assert f"{GR}increased{R}" in out and f"{GR}significantly{R}" in out and f"{GR}p < .05{R}" in out


def test_highlight_stems_synonyms_and_line_breaks(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    assert f"{Y}Squats{R}" in pf.highlight("Squats were done", G)
    assert f"{Y}resistance\n  exercise{R}" in pf.highlight("during resistance\n  exercise bouts", G)


def test_highlight_sample_beats_terms(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    out = pf.highlight("Participants (n = 24) squatted", G)
    assert f"{B}n = 24{R}" in out and f"{Y}squatted{R}" in out


def test_highlight_no_groups_still_marks_design_and_sample(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    out = pf.highlight("n = 8 randomized", [])
    assert f"{B}n = 8{R}" in out and f"{C}randomized{R}" in out


def test_show_abstract_prints_legend_only_in_colour(monkeypatch, capsys):
    row = {"title": "T", "abstract": "Twelve men squatted."}
    monkeypatch.setattr(pf, "USE_COLOR", False)
    pf.show_abstract(row, G)
    assert "terms" not in capsys.readouterr().out
    monkeypatch.setattr(pf, "USE_COLOR", True)
    pf.show_abstract(row, G)
    out = capsys.readouterr().out
    assert "terms" in out and "sample size" in out and "design" in out and "results" in out

def test_split_sections_structured_abstract():
    text = "BACKGROUND: A is bad. METHODS: We did B. RESULTS: C increased. CONCLUSIONS: D matters."
    assert pf.split_sections(text) == [(0, "A is bad."), (2, "We did B."), (3, "C increased."), (4, "D matters.")]


def test_split_sections_structured_does_not_jump_on_cues():
    assert pf.split_sections("METHODS: Men performed squats. Testosterone increased.") == [(2, "Men performed squats. Testosterone increased.")]


def test_split_sections_unstructured_by_cues():
    text = ("Fat matters for health. We aimed to test squats. Twelve men were recruited and completed squats. "
            "Testosterone increased significantly. In conclusion, squats raise it.")
    assert [i for i, _ in pf.split_sections(text)] == [0, 1, 2, 3, 4]


def test_split_sections_never_goes_backwards():
    text = "Testosterone increased significantly. Twelve men were recruited. In conclusion it works."
    assert pf.split_sections(text) == [(3, "Testosterone increased significantly. Twelve men were recruited."),
                                       (4, "In conclusion it works.")]


def test_highlight_marks_figures_in_magenta(monkeypatch):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    out = pf.highlight("Levels rose 25% after 6 sets of 10 RM squats", G)
    assert "\x1b[1;35m25%\x1b[0m" in out and "\x1b[1;35m10 RM\x1b[0m" in out


ROW = {"title": "Squat study", "abstract": "We aimed to test squats. Twelve men were recruited. Testosterone increased 25%.",
       "year": 2001, "journal": "J Sport", "kind": "RCT", "format": "article", "n": 12, "cites": 40, "doi": "10.1234/a"}


def test_show_abstract_sections_and_meta_plain(monkeypatch, capsys):
    monkeypatch.setattr(pf, "USE_COLOR", False)
    pf.show_abstract(ROW, G)
    out = capsys.readouterr().out
    assert "AIM" in out and "METHODS" in out and "RESULTS" in out
    assert "2001" in out and "J Sport" in out and "RCT" in out and "n=12" in out and "40 citations" in out


def test_show_abstract_section_chips_in_colour(monkeypatch, capsys):
    monkeypatch.setattr(pf, "USE_COLOR", True)
    pf.show_abstract(ROW, G)
    out = capsys.readouterr().out
    assert "\x1b[1;37;44m AIM \x1b[0m" in out and "\x1b[1;37;45m METHODS \x1b[0m" in out and "\x1b[1;30;42m RESULTS \x1b[0m" in out

def test_split_sections_background_words_do_not_trigger_results():
    text = ("Regional fat is linked to obesity. For example, upper body fat is associated with higher levels of free "
            "testosterone. We sought to determine whether RFD influenced responses. RFD was characterized by 3 indices. "
            "Significant increases were observed (25%).")
    assert pf.split_sections(text) == [
        (0, "Regional fat is linked to obesity. For example, upper body fat is associated with higher levels of free testosterone."),
        (1, "We sought to determine whether RFD influenced responses."), (2, "RFD was characterized by 3 indices."),
        (3, "Significant increases were observed (25%).")]

def test_last_sentence_becomes_conclusion_when_none_found():
    text = ("We aimed to test squats. Twelve men were recruited. Testosterone rose significantly (p < .05). "
            "Cortisol did not change. In young men, squats can raise testosterone.")
    secs = dict(pf.split_sections(text))
    assert secs[3] == "Testosterone rose significantly (p < .05). Cortisol did not change."
    assert secs[4] == "In young men, squats can raise testosterone."


def test_single_results_sentence_stays_results():
    assert dict(pf.split_sections("We aimed to test squats. Testosterone rose significantly.")) == {
        1: "We aimed to test squats.", 3: "Testosterone rose significantly."}
