import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


import pytest


@pytest.fixture(autouse=True)
def fresh_memory_cache():
    """get_json remembers answers for the run; every test starts with an empty memory."""
    import paper_finder as pf
    pf._MEM.clear()
    yield
