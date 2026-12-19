import pytest
import paper_finder as pf


def _inputs(monkeypatch, items):
    it = iter(items)

    def fake(prompt=""):
        v = next(it)
        if isinstance(v, BaseException):
            raise v
        return v

    monkeypatch.setattr("builtins.input", fake)


@pytest.mark.parametrize("exc", [EOFError(), KeyboardInterrupt()])
def test_interactive_quits_quietly_at_study_prompt(monkeypatch, exc):
    _inputs(monkeypatch, [exc])
    pf.interactive("me@x.org", {})  # must return, not raise


@pytest.mark.parametrize("exc", [EOFError(), KeyboardInterrupt()])
def test_interactive_cancels_search_and_continues(monkeypatch, capsys, exc):
    calls = []

    def research(q, *a, **k):
        calls.append(q)
        if len(calls) == 1:
            raise exc
        return []

    monkeypatch.setattr(pf, "research", research)
    _inputs(monkeypatch, ["squat", "creatine", ""])
    pf.interactive("me@x.org", {})
    assert calls == ["squat", "creatine"] and "Cancelled" in capsys.readouterr().out