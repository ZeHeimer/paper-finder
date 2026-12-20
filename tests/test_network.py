import unittest

import paper_finder as pf


class Network(unittest.TestCase):
    """Offline checks of the request layer, with the HTTP call replaced by a fake."""

    def setUp(self):
        import tempfile, pathlib
        self._old = (pf.CACHE, pf.SESSION.get)
        pf.CACHE = pathlib.Path(tempfile.mkdtemp())
        pf._MEM.clear()

    def tearDown(self):
        pf.CACHE, pf.SESSION.get = self._old

    def test_identical_concurrent_calls_share_one_request(self):
        import threading, time
        calls = []

        class R:
            ok, status_code, headers = True, 200, {}
            def json(self): return {"a": 1}

        def fake(url, **k):
            calls.append(url)
            time.sleep(0.2)
            return R()

        pf.SESSION.get = fake
        out = []
        ts = [threading.Thread(target=lambda: out.append(pf.get_json("https://x.test/a"))) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(calls), 1)
        self.assertEqual(out, [{"a": 1}] * 5)

    def test_failure_is_remembered_briefly(self):
        calls = []

        class R:
            ok, status_code, headers = False, 404, {}

        pf.SESSION.get = lambda url, **k: calls.append(url) or R()
        self.assertIsNone(pf.get_json("https://x.test/b"))
        self.assertIsNone(pf.get_json("https://x.test/b"))
        self.assertEqual(len(calls), 1)

    def test_find_oa_does_not_wait_for_slow_source(self):
        import time

        class R:
            ok, status_code, headers = True, 200, {}
            def __init__(self, j): self.j = j
            def json(self): return self.j

        def fake(url, **k):
            if "unpaywall" in url:
                return R({"oa_locations": [{"url_for_pdf": "https://a.test/p.pdf"}]})
            time.sleep(5)
            return R({})

        pf.SESSION.get = fake
        t = time.time()
        pdfs, _ = pf.find_oa("10.1/x", "me@x.org")
        self.assertEqual(pdfs, ["https://a.test/p.pdf"])
        self.assertLess(time.time() - t, 3)
