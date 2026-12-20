"""Find a paper's DOI/ISSN, check predatory lists and retractions, fetch a free legal PDF.
Type a journal ISSN (0028-0836) to check the journal alone: predatory lists + DOAJ, with a verdict.
Type "related <DOI or title>" to browse papers OpenAlex links to it, then pick any to fetch.

Usage: python paper_finder.py                (interactive window)
       python paper_finder.py [--email YOU@MAIL] [--file LIST.txt] "DOI or title" ...
Legal open-access sources: Unpaywall (needs an email), OpenAlex, CORE, Semantic Scholar.
Metadata from Crossref. Your email goes to Unpaywall, Crossref and OpenAlex only (their
faster "polite" pools). PDFs and a .bib citation go to ./papers. API answers are cached 1 day.
"""
import csv, hashlib, io, json, logging, os, re, shutil, subprocess, sys, textwrap, threading, time
from datetime import date
from difflib import get_close_matches
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from pathlib import Path

import requests

HERE = Path(__file__).parent
CACHE = HERE / ".cache"
PAPERS = Path(os.environ.get("PAPER_FINDER_DIR") or HERE / "papers")  # phone: point this at the Downloads folder
EMAIL_FILE = HERE / "email.txt"  # typed once by the user; sent only to Unpaywall
UA = {"User-Agent": "paper-finder/1.0"}
SESSION = requests.Session()  # reuses connections (keep-alive) across all requests
_ADAPTER = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32)  # many threads share it
SESSION.mount("https://", _ADAPTER)
SESSION.mount("http://", _ADAPTER)
LIST_URL = ("https://raw.githubusercontent.com/stop-predatory-journals/"
            "stop-predatory-journals.github.io/master/_data/{}.csv")
MAX_LINKS = 5
OA_GRACE = 1.2  # seconds the slower open-access sources get once one source already gave a free link
RETRIES, RETRY_CODES = 3, (429, 500, 502, 503, 504)
USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
STYLES = {"bold": 1, "dim": 2, "red": 31, "green": 32, "yellow": 33, "blue": 34, "magenta": 35, "cyan": 36,
          "black": 30, "white": 37, "on_blue": 44, "on_magenta": 45, "on_green": 42, "on_yellow": 43, "on_gray": 100}
THIS_YEAR = date.today().year
_BG = ThreadPoolExecutor(8)  # background work (open-access prefetch)
KEY_FILE = HERE / "openalex_key.txt"  # optional free key from openalex.org: lifts the shared daily limit
LIMITED = set()  # hosts whose free daily quota ran out during this run
MAILTO = None  # set once from the user's email; see use_email()
DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.I)
ESTABLISHED_H = 30  # OpenAlex h-index from which a journal not in DOAJ still counts as established
ISSN_RE = re.compile(r"^(?:issn[:\s]*)?(\d{4})-?(\d{3}[\dX])$", re.I)
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def paint(text, *styles):
    """Wrap text in ANSI colour codes (no-op when output isn't a terminal or NO_COLOR is set)."""
    if not USE_COLOR:
        return text
    return f"\033[{';'.join(str(STYLES[s]) for s in styles)}m{text}\033[0m"


def say(text, *styles):
    print(paint(text, *styles))


def field(label, value, *styles):
    return f"  {paint(label.ljust(16), 'dim')}{paint(value, *styles)}"


def extract_doi(text):
    m = DOI_RE.search(text)
    return m.group(0).rstrip(".,;)").lower() if m else None


def issn_of(text):
    """'0028-0836', '00280836', 'ISSN 0028-0836' -> '0028-0836'; None if the text is not shaped like an ISSN."""
    m = ISSN_RE.match(text.strip())
    return f"{m[1]}-{m[2].upper()}" if m else None


def issn_valid(issn):
    """ISSN check digit (weights 8..2, mod 11) - catches typos before any request."""
    d = issn.replace("-", "")
    check = (11 - sum(int(c) * (8 - i) for i, c in enumerate(d[:7])) % 11) % 11
    return d[7] == ("X" if check == 10 else str(check))


def norm(s):
    return NON_ALNUM_RE.sub(" ", (s or "").lower()).strip()


def load_beall():
    """Community-maintained continuation of Beall's list (name-based; has no ISSNs)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    out = {}
    for kind in ("journals", "publishers"):
        f = CACHE / f"{kind}.csv"
        if not f.exists() or time.time() - f.stat().st_mtime > 30 * 86400:
            try:
                r = SESSION.get(LIST_URL.format(kind), headers=UA, timeout=30)
                r.raise_for_status()
                f.write_bytes(r.content)
            except (requests.RequestException, OSError):
                if not f.exists():  # offline with no copy yet: run without this list rather than crash
                    out[kind] = []
                    continue
        with f.open(encoding="utf-8") as fh:
            out[kind] = [r["name"] for r in csv.DictReader(fh) if r.get("name")]
    return out


_NORM_CACHE = {}  # id(lists) -> (lists, normalized name sets); lists kept so the id stays unique


def check_predatory(journal, publisher, lists):
    cached = _NORM_CACHE.get(id(lists))
    if cached is None or cached[0] is not lists:
        cached = _NORM_CACHE[id(lists)] = (lists, {k: {norm(n) for n in v} for k, v in lists.items()})
    names = cached[1]
    if _listed(journal, names["journals"]):
        return "journal"
    if _listed(publisher, names["publishers"]):
        return "publisher"
    return None


def _listed(name, names):
    """Exact or near-exact (typo/punctuation) match against normalized list names."""
    n = norm(name)
    return bool(n) and (n in names or bool(get_close_matches(n, names, 1, 0.92)))


def crossref(query):
    doi = extract_doi(query) or title_doi(query)
    if not doi:
        return None
    j = get_json(f"https://api.crossref.org/works/{doi}")
    return j["message"] if j else datacite(doi)  # arXiv/Zenodo/etc. DOIs live at DataCite


def title_doi(query):
    """Best DOI for a title. OpenAlex ranks the real paper first far more often than Crossref."""
    query, year = split_year(query)
    params = {"search": query, "per-page": 5, "select": "doi,title"}
    if year:
        params["filter"] = f"publication_year:{year}"
    j = get_json("https://api.openalex.org/works", **params)
    if j is None:  # OpenAlex down or over its daily limit: Crossref's own title search
        j = get_json("https://api.crossref.org/works", **{"query.bibliographic": query, "rows": 5, "select": "DOI,title"})
        items = [{"doi": x["DOI"], "title": (x.get("title") or [""])[0]} for x in (j or {}).get("message", {}).get("items", [])]
        doi = pick_match(query, items)
    else:
        doi = pick_match(query, j.get("results", []))
    return doi


def datacite(doi):
    j = get_json(f"https://api.datacite.org/dois/{doi}")
    return datacite_meta(j["data"]["attributes"], doi) if j else None


def datacite_meta(a, doi):
    """DataCite record in the Crossref shape the rest of the tool reads."""
    return {"DOI": doi, "title": [t["title"] for t in a.get("titles") or []], "publisher": a.get("publisher") or "",
            "author": [{"family": c.get("familyName", ""), "given": c.get("givenName", "")} for c in a.get("creators") or []],
            "issued": {"date-parts": [[a.get("publicationYear")]]}}


def pick_match(query, results):
    """DOI of the first result whose title fits the query; else the first DOI (caller reports it as closest)."""
    with_doi = [x for x in results if x.get("doi")]
    for x in with_doi:
        if title_match(query, x.get("title")):
            return extract_doi(x["doi"])
    return extract_doi(with_doi[0]["doi"]) if with_doi else None


def split_year(query):
    """'covid vaccine 2020' -> ('covid vaccine', '2020'). Only a trailing year counts."""
    if extract_doi(query):
        return query, None
    m = re.search(r"\s+((?:19|20)\d{2})\s*$", query)
    return (query[:m.start()], m.group(1)) if m else (query, None)


def saved_email():
    return EMAIL_FILE.read_text(encoding="utf-8-sig").strip() or None if EMAIL_FILE.exists() else None


def save_email(email):
    EMAIL_FILE.write_text(email.strip())


def pick_links(up):
    pdfs, pages = [], []
    for loc in up.get("oa_locations") or []:
        if loc.get("url_for_pdf") and loc["url_for_pdf"] not in pdfs:
            pdfs.append(loc["url_for_pdf"])
        elif loc.get("url") and loc["url"] not in pages:
            pages.append(loc["url"])
    return pdfs, pages


def prune_cache():
    """Delete API cache files older than their 1-day life (they're never read again); returns how many."""
    old = [f for f in (CACHE / "api").glob("*.json") if time.time() - f.stat().st_mtime >= 86400]
    for f in old:
        f.unlink(missing_ok=True)
    return len(old)


def openalex_key():
    return os.environ.get("OPENALEX_API_KEY") or (KEY_FILE.read_text().strip() if KEY_FILE.exists() else None)


def _retry_after(r):
    try:
        return int((getattr(r, "headers", None) or {}).get("Retry-After") or 0)
    except ValueError:
        return 0


_MEM = {}  # cache key -> parsed answer, this run only (skips disk reads and JSON parsing)
_INFLIGHT = {}  # cache key -> Event: a second caller waits for the first instead of a duplicate request
_INFLIGHT_LOCK = threading.Lock()


class _Miss:
    """A failed answer in _MEM: repeat lookups in the same minute or two skip the network."""
    def __init__(self, at):
        self.at = at


def get_json(url, retries=RETRIES, **params):
    """GET -> parsed JSON, or None on error (one bad source never stops the search).

    Transient failures retry; good answers are cached for a day. Identical concurrent calls share one request.
    """
    key = json.dumps([url, {k: v for k, v in params.items() if k not in ("mailto", "api_key")}], sort_keys=True)
    hit = _MEM.get(key)
    if isinstance(hit, _Miss) and time.time() - hit.at > 120:
        hit = _MEM.pop(key, None) and None  # a failure is remembered 2 minutes, then retried
    if hit is not None or key in _MEM:
        return None if isinstance(hit, _Miss) else hit
    with _INFLIGHT_LOCK:
        ev = _INFLIGHT.get(key)
        mine = ev is None
        if mine:
            ev = _INFLIGHT[key] = threading.Event()
    if not mine:
        ev.wait(60)
        hit = _MEM.get(key)
        if hit is not None:
            return None if isinstance(hit, _Miss) else hit
    try:
        data = _get_json(url, key, retries, params)
        _MEM[key] = data if data is not None else _Miss(time.time())
        return data
    finally:
        if mine:
            with _INFLIGHT_LOCK:
                _INFLIGHT.pop(key, None)
            ev.set()


def _get_json(url, key, retries, params):
    host = url.split("/")[2]
    if MAILTO and re.search(r"crossref\.org|openalex\.org", url):
        params.setdefault("mailto", MAILTO)
    if "openalex.org" in host and openalex_key():
        params.setdefault("api_key", openalex_key())
    f = CACHE / "api" / (hashlib.sha1(key.encode()).hexdigest() + ".json")
    if f.exists() and time.time() - f.stat().st_mtime < 86400:
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            f.unlink(missing_ok=True)  # corrupt/half-written cache entry: refetch
    if host in LIMITED:
        return None
    for attempt in range(retries):
        try:
            r = SESSION.get(url, params=params, headers=UA, timeout=30)
            if r.ok:
                data = r.json()
                try:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(json.dumps(data), encoding="utf-8")
                except OSError:
                    pass  # cache is optional (e.g. two threads writing the same key)
                return data
            if r.status_code == 429 and _retry_after(r) > 30:  # daily quota gone: retrying only wastes time
                LIMITED.add(host)
                return None
            if r.status_code not in RETRY_CODES:
                return None
        except (requests.RequestException, ValueError):
            pass
        if attempt < retries - 1:
            time.sleep(attempt + 1)
    return None


def find_oa(doi, email):
    """Ask every legal open-access source; returns (pdf links, landing pages), deduped."""
    pdfs, pages = [], []

    def add(new_pdfs, new_pages=()):
        pdfs.extend(u for u in new_pdfs if u not in pdfs)
        pages.extend(u for u in new_pages if u not in pages and u not in pdfs)

    # (url, params, picker) per source; queried in parallel, merged in this fixed order
    sources = []
    if email:  # Unpaywall requires an email; skip it when none given
        sources.append((f"https://api.unpaywall.org/v2/{doi}", {"email": email}, pick_links))
    sources += [
        (f"https://api.openalex.org/works/doi:{doi}", {}, pick_openalex),
        ("https://api.core.ac.uk/v3/search/works/", {"q": f'doi:"{doi}"', "limit": 5},
         lambda j: (pick_core(j, doi),)),
        (f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}", {"fields": "openAccessPdf"},
         lambda j: (pick_s2(j),)),
    ]
    ex = ThreadPoolExecutor(len(sources))
    futs = {ex.submit(get_json, s[0], retries=1, **s[1]): i for i, s in enumerate(sources)}  # no retry: others cover
    results, deadline, seen = [None] * len(sources), None, set()
    try:
        for f in as_completed(futs, timeout=40):
            seen.add(f)
            results[futs[f]] = j = f.result()
            if j and any(sources[futs[f]][2](j)):  # first free link found
                deadline = time.time() + OA_GRACE
                break
        if deadline:  # give the slower sources a short grace period, not their full timeout
            for f in as_completed([f for f in futs if f not in seen], timeout=max(0, deadline - time.time())):
                results[futs[f]] = f.result()
    except TimeoutError:
        pass  # stragglers keep running and land in the cache for next time
    ex.shutdown(wait=False)
    for (_, _, pick), j in zip(sources, results):
        if j:
            add(*pick(j))
    return pdfs, pages


def pick_core(res, doi):
    """CORE's search is fuzzy: keep only records whose DOI matches exactly."""
    return [r["downloadUrl"] for r in res.get("results") or []
            if (r.get("doi") or "").lower() == doi and r.get("downloadUrl")]


def pick_s2(paper):
    url = (paper.get("openAccessPdf") or {}).get("url")
    return [url] if url else []


def pick_openalex(work):
    pdfs, pages = [], []
    for loc in work.get("locations") or []:
        if not loc.get("is_oa"):
            continue
        if loc.get("pdf_url") and loc["pdf_url"] not in pdfs:
            pdfs.append(loc["pdf_url"])
        elif loc.get("landing_page_url") and loc["landing_page_url"] not in pages:
            pages.append(loc["landing_page_url"])
    return pdfs, pages


def title_match(query, title):
    """True if most of the query's real words appear in the found title."""
    words = [w for w in norm(query).split() if len(w) > 2]
    found = set(norm(title).split())
    return bool(words) and sum(w in found for w in words) / len(words) >= 0.6


def is_pdf(b):
    return b[:5] == b"%PDF-"


_PDF_META_RE = re.compile(
    r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)'
    r'|<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']citation_pdf_url'
    r'|<(?:embed|iframe)[^>]+src=["\']([^"\']+?\.pdf[^"\']*)'
    r'|<a[^>]+href=["\']([^"\']+?\.pdf(?:[?#][^"\']*)?)["\']', re.I)


def pdf_link_in_html(html, base):
    """PDF URL a landing page points to (citation_pdf_url meta, an embed/iframe, a .pdf link), or None."""
    from urllib.parse import urljoin
    m = _PDF_META_RE.search(html)
    if not m:
        return None
    href = next(g for g in m.groups() if g).replace("&amp;", "&").split("#")[0]
    return urljoin(base, "https:" + href if href.startswith("//") else href)


def _save_pdf(url, path, follow=True):
    """Stream the URL straight to disk. An HTML landing page is searched once for its PDF link (publishers,
    repositories); anything else that isn't a PDF (bot-check pages) is dropped. True if saved."""
    tmp = path.with_name(path.name + ".part")
    try:
        with SESSION.get(url, headers=UA, timeout=(5, 8), stream=True) as r:
            if not r.ok:
                return False
            chunks = r.iter_content(64 * 1024)
            first = next(chunks, b"")
            if not is_pdf(first):
                if not follow or "html" not in r.headers.get("Content-Type", ""):
                    return False
                body = first + b"".join(c for _, c in zip(range(30), chunks))  # first ~2 MB is plenty
                link = pdf_link_in_html(body.decode(r.encoding or "utf-8", "replace"), r.url)
                return bool(link) and link != url and _save_pdf(link, path, follow=False)
            with tmp.open("wb") as fh:
                fh.write(first)
                for c in chunks:
                    fh.write(c)
        os.replace(tmp, path)
        return True
    except (requests.RequestException, OSError):
        tmp.unlink(missing_ok=True)
        return False


def pdf_name(m):
    """Author_Year_Title from Crossref metadata; the DOI when those are missing."""
    author = ((m.get("author") or [{}])[0]).get("family", "")
    year = ((m.get("issued") or {}).get("date-parts") or [[None]])[0][0]
    title = (m.get("title") or [""])[0][:60]
    base = "_".join(str(p) for p in (author, year, title) if p) or m["DOI"]
    return re.sub(r"[^\w.-]+", "_", base).strip("_")[:100]


def pdf_matches(path, title):
    """False only when the PDF's first pages clearly lack the title; True when it can't be checked."""
    text = _pdf_text(path)
    return not text.strip() or not title or title_match(title, text)


def _pdf_text(path):
    logging.getLogger("pypdf").setLevel(logging.ERROR)  # hide font warnings; they don't affect the title check
    try:
        from pypdf import PdfReader
        return " ".join(p.extract_text() or "" for p in PdfReader(path).pages[:2])
    except Exception:  # pypdf missing or PDF unreadable (scanned/odd): treat as unverifiable
        return ""


def download(urls, path, title=None):
    """Try every link at once (4 at a time); the first real PDF of the right paper wins. Returns path or None."""
    PAPERS.mkdir(parents=True, exist_ok=True)
    cands = [path.with_name(f"{path.stem}.try{i}.pdf") for i in range(len(urls))]
    done = threading.Event()

    def attempt(url, cand):
        ok = _save_pdf(url, cand)
        if done.is_set():  # lost the race: don't leave a stray file behind
            cand.unlink(missing_ok=True)
        return ok

    say(f"  Trying {len(urls)} download link(s)...", "dim")
    ex = ThreadPoolExecutor(max(1, min(8, len(urls))))
    try:
        futs = {ex.submit(attempt, u, c): c for u, c in zip(urls, cands)}
        for f in as_completed(futs):
            cand = futs[f]
            if f.result() and cand.exists():
                if pdf_matches(cand, title):
                    done.set()
                    for c in cands:
                        if c != cand:
                            c.unlink(missing_ok=True)
                    os.replace(cand, path)
                    return path
                say("  That PDF is a different paper - discarded.", "yellow")
                cand.unlink(missing_ok=True)
        return None
    finally:
        done.set()
        ex.shutdown(wait=False, cancel_futures=True)


def pub_date(m):
    """Publication date as DD-MM-YYYY (MM-YYYY or YYYY when Crossref has less)."""
    parts = [p for p in ((m.get("issued") or {}).get("date-parts") or [[]])[0] if p]
    return "-".join(str(p).zfill(2) for p in reversed(parts)) or "n/a"


def retraction(m):
    """Crossref update notices that are retractions, withdrawals or expressions of concern (plus OpenAlex's flag,
    which also draws on Retraction Watch, when Crossref has no notice)."""
    found = [u["type"] for u in m.get("updated-by") or [] if re.search("retract|withdraw|concern", u.get("type", ""), re.I)]
    return found or (["retraction (OpenAlex)"] if m.get("_oa_retracted") else [])


def openalex_work(doi):
    """OpenAlex record for a DOI ({} on failure). Same URL as find_oa(), so the two share one cached answer."""
    return get_json(f"https://api.openalex.org/works/doi:{doi}", retries=1) or {}


def apa(m):
    """APA 7 style reference from Crossref metadata (good enough to paste; check odd cases by hand)."""
    names = [f'{a.get("family", "")}, {" ".join(p[0] + "." for p in re.split(r"[\s-]+", a.get("given", "")) if p)}'
             .strip(", ") if a.get("family") else a.get("name", "") for a in m.get("author") or []]
    names = [n for n in names if n]
    if len(names) > 20:
        names = names[:19] + ["...", names[-1]]
    who = ", ".join(names[:-1]) + (", & " if len(names) > 1 and names[-2] != "..." else " " if len(names) > 1 else "") + (names[-1] if names else "")
    year = ((m.get("issued") or {}).get("date-parts") or [[None]])[0][0] or "n.d."
    title = (m.get("title") or [""])[0].rstrip(".")
    src = (m.get("container-title") or [""])[0]
    vol = (m.get("volume") or "") + (f'({m["issue"]})' if m.get("issue") else "")
    tail = ", ".join(x for x in (src, vol, m.get("page") or "") if x)
    return " ".join(x for x in (f"{who} ({year})." if who else f"({year}).", f"{title}.", f"{tail}." if tail else "",
                                 f"https://doi.org/{m['DOI'].lower()}") if x)


def bibtex(m):
    year = ((m.get("issued") or {}).get("date-parts") or [[None]])[0][0]
    authors = " and ".join(f'{a.get("family", "")}, {a.get("given", "")}'.strip(", ") for a in m.get("author") or [])
    fields = [("author", authors), ("title", (m.get("title") or [""])[0]),
              ("journal", (m.get("container-title") or [""])[0]), ("year", year),
              ("volume", m.get("volume")), ("number", m.get("issue")), ("pages", m.get("page")), ("doi", m["DOI"])]
    body = "".join(f"  {k} = {{{re.sub('[{}]', '', str(v))}}},\n" for k, v in fields if v)
    return f"@article{{{pdf_name(m)},\n{body}}}\n"  # shortcut: always @article, edit by hand for books


def _lookup(query, lists, oa_start=None):
    """Shared front half of process(): print metadata + safety checks; (DOI, metadata) or None."""
    say(f"\n=== {query}", "bold", "cyan")
    early = extract_doi(query) or title_doi(query)
    if early:  # DOI known: OpenAlex record and the open-access hunt run while Crossref answers
        w_job = _BG.submit(openalex_work, early)
        if oa_start:
            oa_start(early)
    m = crossref(early) if early else None
    if not m:
        return say("  No DOI found.", "red")
    doi = m["DOI"].lower()
    if early != doi:
        w_job = _BG.submit(openalex_work, doi)
    if oa_start:
        oa_start(doi)
    title = (m.get("title") or ["?"])[0]
    if not extract_doi(query) and not title_match(split_year(query)[0], title):
        return say(f"  No confident match (closest: '{title}'). Try the DOI instead.", "yellow")
    journal = (m.get("container-title") or [""])[0]
    publisher = m.get("publisher", "")
    print(field("Match:", title, "bold"), field("DOI:", doi, "blue"), field("Journal:", journal, "yellow"),
          field("Published:", pub_date(m), "magenta"),
          field("ISSN:", ", ".join(m.get("ISSN", [])) or "n/a"), field("Publisher:", publisher), sep="\n")
    w = w_job.result()
    m["_oa_retracted"] = w.get("is_retracted")
    if w:
        oa = (w.get("open_access") or {}).get("oa_status") or "?"
        print(field("Citations:", f"{w.get('cited_by_count', 0):,}", "cyan"),
              field("Open access:", oa, "green" if oa not in ("closed", "?") else "dim"), sep="\n")
    hit = check_predatory(journal, publisher, lists)
    print(field("Predatory list:", f"WARNING - {hit} is on the list", "bold", "red") if hit
          else field("Predatory list:", "not listed", "green"))
    ret = retraction(m)
    print(field("Retraction:", f"WARNING - {', '.join(ret)} notice on record", "bold", "red") if ret
          else field("Retraction:", "none on record", "green"))
    ps = peer_status("preprint" if m.get("subtype") == "preprint" else m.get("type"), "", hit)
    print(field("Peer review:", PEER_TEXT[ps], PEER_COLOR[ps]))
    print(field("Cite (APA):", apa(m)))
    return doi, m


_LIB_LOCK = threading.Lock()


def _saved(path, m):
    entry = bibtex(m)
    path.with_suffix(".bib").write_text(entry, encoding="utf-8")
    lib = PAPERS / "library.bib"  # every saved paper in one file, ready to import into Zotero/JabRef/LaTeX
    with _LIB_LOCK:
        have = lib.read_text(encoding="utf-8") if lib.exists() else ""
        if f"doi = {{{m['DOI']}}}" not in have:
            lib.write_text(have + entry + "\n", encoding="utf-8")
    return path


KIND_RULES = [  # shortcut: title keywords only, can't see real study design; first match wins
    ("meta-analysis", r"meta-?analy"), ("systematic review", r"systematic review"),
    ("RCT", r"randomi[sz]ed|\bRCT\b|placebo"), ("trial", r"\btrial\b"), ("review", r"\breview\b"),
    ("observational", r"cohort|cross-sectional|case-control|observational"), ("case report", r"case (study|report)")]
SHOW = 15  # studies listed at a time
LOW_TYPES = {"editorial", "letter", "erratum", "paratext", "peer-review", "retraction", "other"}
SEARCH_FIELDS = ("doi,title,publication_year,publication_date,cited_by_count,type,is_retracted,"
                 "open_access,primary_location,abstract_inverted_index")
SORTS = {"r": ("relevance", None), "d": ("newest", lambda r: r["date"]), "c": ("citations/year", lambda r: r["cpy"]),
         "n": ("sample size", lambda r: r["n"] or 0),
         "p": ("peer-reviewed first", lambda r: PEER_RANK[r.get("peer", "unclear")])}
SYNONYMS = {  # starter list, edit freely: a term also matches these. Keys match by prefix ("squat" covers squats/squatting)
    "squat": ["resistance exercise", "resistance training"], "weightlift": ["resistance exercise", "resistance training"],
    "deadlift": ["resistance exercise"], "hypertrophy": ["muscle growth", "muscle size"],
    "workout": ["exercise", "training"], "cardio": ["aerobic exercise"]}
STOPWORDS = set("a an the of in on at to for with when while during after before and or is are was were does do how "
                "what which about between into from by as vs versus not".split())
ABSTRACT_RULES = [  # shortcut: abstract keywords only; "review"/"trial" left out, abstracts mention them in passing
    ("meta-analysis", r"meta-?analy"), ("systematic review", r"systematic review"), ("crossover", r"cross-?over"),
    ("RCT", r"randomi[sz]ed|randomly (?:assigned|allocated)|placebo-controlled"),
    ("observational", r"cohort|cross-sectional|case-control|prospective|retrospective"),
    ("case report", r"case (?:study|report)")]
_ONES = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMS = {**{w: i for i, w in enumerate(_ONES, 1)}, **{w: 10 * i for i, w in enumerate(_TENS, 2)}}
_NUM = (r"\d[\d,]*|(?:(?:" + "|".join(_TENS) + r")[- ](?:" + "|".join(_ONES[:9]) + ")|" + "|".join(_TENS)
        + "|" + "|".join(_ONES) + ")")
_PEOPLE = (r"(?:participants|subjects|men|women|males|females|athletes|patients|adults|individuals|volunteers|"
           r"players|lifters|trainees|students|children|boys|girls|persons|people)")
SAMPLE_RES = [re.compile(r"\bn\s*=\s*(\d[\d,]*)", re.I),
              re.compile(rf"\b({_NUM})\s+(?:(?!years?\b|yrs?\b|old\b|aged\b)[\w-]+\s+){{0,3}}?{_PEOPLE}\b", re.I)]


PEER_RANK = {"reviewed": 2, "unclear": 1, "preprint": 0, "doubtful": 0}
PEER_LABEL = {"reviewed": "reviewed", "unclear": "?", "preprint": "PREPRINT", "doubtful": "doubtful"}
PEER_COLOR = {"reviewed": "green", "unclear": "dim", "preprint": "red", "doubtful": "red"}
PEER_TEXT = {"reviewed": "likely yes (published in a journal; one paper can't be checked on its own)",
             "preprint": "NO - preprint, not peer-reviewed yet",
             "doubtful": "doubtful - predatory journal",
             "unclear": "unclear (not a regular journal article)"}


def peer_status(kind, journal_type="", predatory=""):
    """Best guess from metadata (no source says "peer-reviewed" outright):
    preprint -> "preprint", predatory journal -> "doubtful", journal article -> "reviewed", else "unclear"."""
    kind, journal_type = (kind or "").lower(), (journal_type or "").lower()
    if kind in ("preprint", "posted-content") or journal_type in ("repository", "preprint server"):
        return "preprint"
    if predatory:
        return "doubtful"
    if kind in ("journal-article", "article", "review") and journal_type in ("", "journal"):
        return "reviewed"
    return "unclear"


def abstract_text(inv):
    """OpenAlex stores abstracts as {word: [positions]}; rebuild the plain text."""
    return " ".join(w for _, w in sorted((p, w) for w, ps in (inv or {}).items() for p in ps))


def sample_size(text):
    """First "n = 24" / "twelve resistance-trained men" in the text, else None. Rough: first match, not a total."""
    for rx in SAMPLE_RES:
        m = rx.search(text or "")
        if m:
            tok = m.group(1).lower().replace(",", "")
            return int(tok) if tok.isdigit() else sum(_NUMS[p] for p in re.split(r"[- ]", tok))
    return None


def topic_terms(query):
    words = re.findall(r"[a-z0-9]+", query.lower())
    return [w for w in words if w not in STOPWORDS and len(w) > 2] or words


def term_groups(terms):
    """Each term with its synonyms: [["testosterone"], ["squatting", "resistance exercise", ...]]."""
    return [[t] + next((alts for k, alts in SYNONYMS.items() if t.startswith(k)), []) for t in terms]


def search_expr(groups):
    q = lambda x: f'"{x}"' if " " in x else x
    return " AND ".join(g[0] if len(g) == 1 else "(" + " OR ".join(q(x) for x in g) + ")" for g in groups)


def coverage(groups, text):
    """Share of the term groups found in the text (crude stem: first 5 letters of long words)."""
    text = text.lower()
    hit = lambda x: (x if len(x) < 6 else x[:5]) in text
    return sum(any(hit(x) for x in g) for g in groups) / len(groups) if groups else 0.0


def study_kind(title, work_type="", rules=None):
    for name, pat in rules or KIND_RULES:
        if re.search(pat, title or "", re.I):
            return name
    return "review" if work_type == "review" else ""


def _clean_abstract(html):
    """Europe PMC abstracts are HTML: headings become "Label:" (so sections are found), tags go."""
    text = re.sub(r"<h\d>\s*(.*?):?\s*</h\d>", r" \1: ", html or "", flags=re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def pubmed_types(dois):
    """DOI -> PubMed publication types ("Randomized Controlled Trial; ...") via one fast Europe PMC call."""
    if not dois:
        return {}
    j = get_json(EPMC, query=" OR ".join(f'DOI:"{d}"' for d in dois), format="json", resultType="lite", pageSize=len(dois))
    hits = ((j or {}).get("resultList") or {}).get("result") or []
    return {h["doi"].lower(): h["pubType"] for h in hits if h.get("doi") and h.get("pubType")}


def epmc_abstract(doi):
    """Abstract from Europe PMC for one DOI ("" if none). One DOI per call: their bulk "core" answers take 5-20 s."""
    j = get_json(EPMC, retries=1, query=f'DOI:"{doi}"', format="json", resultType="core", pageSize=1)
    hits = ((j or {}).get("resultList") or {}).get("result") or []
    return _clean_abstract(hits[0].get("abstractText")) if hits and (hits[0].get("doi") or "").lower() == doi else ""


def _fetch(expr, year, page=1):
    """OpenAlex works with a DOI, or None when OpenAlex failed (network error or daily quota used up)."""
    params = {"search": expr, "per-page": 50, "select": SEARCH_FIELDS}
    if year:
        params["filter"] = f"publication_year:{year}"
    if page > 1:
        params["page"] = page
    j = get_json("https://api.openalex.org/works", **params)
    return None if j is None else [w for w in j.get("results", []) if extract_doi(w.get("doi") or "")]


def _openalex_rows(works, groups, lists):
    rows = []
    for w in works:
        src = (w.get("primary_location") or {}).get("source") or {}
        journal, yr = src.get("display_name") or "", w.get("publication_year") or 0
        title, cites = w.get("title") or "?", w.get("cited_by_count") or 0
        abstract = abstract_text(w.get("abstract_inverted_index"))
        found = coverage(groups, f"{title} {abstract}")
        if groups and not found:
            continue  # shares no term with the query: noise
        rows.append({"doi": extract_doi(w["doi"]), "title": title, "journal": journal, "year": yr, "cites": cites,
                     "date": w.get("publication_date") or str(yr), "abstract": abstract,
                     "cpy": cites / max(1, THIS_YEAR - yr) if yr else 0.0, "n": sample_size(abstract),
                     "kind": study_kind(title, w.get("type")) or study_kind(abstract, rules=ABSTRACT_RULES),
                     "format": w.get("type") or "", "oa": bool((w.get("open_access") or {}).get("is_oa")),
                     "retracted": bool(w.get("is_retracted")), "srctype": src.get("type") or "",
                     "score": found + coverage(groups, title) - (w.get("type") in LOW_TYPES or "commentary" in title.lower()),
                     "predatory": check_predatory(journal, src.get("host_organization_name") or "", lists)})
    return rows


def _epmc_rows(expr, year, groups, lists):
    """Fallback topic search on Europe PMC (no key, no daily limit); abstracts are filled in later by enrich()."""
    if year:
        expr = f"({expr}) AND PUB_YEAR:{year}"
    j = get_json(EPMC, query=expr, format="json", resultType="lite", pageSize=50)
    rows = []
    for h in ((j or {}).get("resultList") or {}).get("result") or []:
        doi = extract_doi(h.get("doi") or "")
        if not doi:
            continue
        yr, title, journal = int(h.get("pubYear") or 0), h.get("title") or "?", h.get("journalTitle") or ""
        cites = int(h.get("citedByCount") or 0)
        rows.append({"doi": doi, "title": title, "journal": journal, "year": yr, "cites": cites,
                     "date": h.get("firstPublicationDate") or str(yr), "abstract": "", "n": None,
                     "cpy": cites / max(1, THIS_YEAR - yr) if yr else 0.0,
                     "kind": study_kind(h.get("pubType") or "") or study_kind(title, rules=KIND_RULES),
                     "format": "preprint" if h.get("source") == "PPR" or "preprint" in (h.get("pubType") or "").lower() else "article",
                     "srctype": "", "oa": h.get("isOpenAccess") == "Y", "retracted": False,
                     "score": coverage(groups, title), "predatory": check_predatory(journal, "", lists)})
    return rows


def search_studies(query, year, lists, n=None, page=1, fill=True):
    """Studies for a topic from OpenAlex (Europe PMC if OpenAlex is down or over its daily limit). Every term (or a
    synonym) must match; a query using AND/OR/quotes is sent as typed. Falls back to a loose search when < 5."""
    boolean = bool(re.search(r'\b(?:AND|OR|NOT)\b|"', query))
    groups = [] if boolean else term_groups(topic_terms(query))
    expr = query if boolean else search_expr(groups)
    works = _fetch(expr, year, page)
    if works is not None and len(works) < 5 and len(groups) > 1:
        works = _fetch(query, year, page) or []
    if works is None:
        say("  OpenAlex is unavailable" + (" (its free daily limit is used up)" if "api.openalex.org" in LIMITED else "")
            + ": searching Europe PMC instead.", "yellow")
        rows = _epmc_rows(expr, year, groups, lists) if page == 1 else []
    else:
        rows = _openalex_rows(works, groups, lists)
    for r in rows:
        r["peer"] = peer_status(r["format"], r.get("srctype", ""), r["predatory"])
    rows = sorted(rows, key=lambda r: -r["score"])[:n]  # stable: ties keep the source's order
    if fill:
        enrich(rows)
    return rows


def enrich(rows):
    """Europe PMC extras (slow, 1-9 s): PubMed publication types in one call, and the abstracts OpenAlex lacks
    (e.g. many reviews), one call each, 8 at a time. Updates the rows in place."""
    missing = [r for r in rows if not r["abstract"]]
    with ThreadPoolExecutor(8) as ex:
        types = ex.submit(pubmed_types, [r["doi"] for r in rows])
        abstracts = list(ex.map(lambda r: epmc_abstract(r["doi"]), missing))
        types = types.result()
    for r, abstract in zip(missing, abstracts):
        if abstract:
            r["abstract"], r["n"] = abstract, sample_size(abstract)
            r["kind"] = r["kind"] or study_kind(abstract, rules=ABSTRACT_RULES)
    for r in rows:
        r["kind"] = study_kind(types.get(r["doi"], "")) or r["kind"]


def sort_rows(rows, key):
    fn = SORTS[key][1]
    return rows if fn is None else sorted(rows, key=fn, reverse=True)


def _cell(text, width, *styles):
    return paint(str(text).ljust(width)[:width], *styles)


def show_rows(rows, key):
    say(f"\n  {'#':>2}  {'Year':<4}  {'Cit/yr':<6}  {'Type':<17} {'Review':<9} {'N':<6} {'Free':<4} Title  (journal)", "dim")
    for i, r in enumerate(rows, 1):
        flags = "".join("  " + paint(t, "bold", "red") for t, on in
                        (("RETRACTED", r["retracted"]), (f"PREDATORY {r['predatory']}", r["predatory"])) if on)
        print(f"  {paint(str(i).rjust(2), 'bold')}  {_cell(r['year'], 4, 'magenta')}  {_cell(f'{r['cpy']:.1f}', 6, 'cyan')}  "
              f"{_cell(r['kind'] or r['format'] or '-', 17, 'yellow' if r['kind'] else 'dim')} "
              f"{_cell(PEER_LABEL[r.get('peer', 'unclear')], 9, PEER_COLOR[r.get('peer', 'unclear')])} "
              f"{_cell('n=' + str(r['n']) if r['n'] else '-', 6, 'blue' if r['n'] else 'dim')} {_cell('PDF' if r['oa'] else '-', 4, 'green' if r['oa'] else 'dim')} "
              f"{r['title'][:70]}  {paint('(' + r['journal'][:28] + ')', 'dim')}{flags}")
    say(f"  sorted by {SORTS[key][0]}", "dim")


def parse_picks(text, n):
    """"1,3-5" -> [1, 3, 4, 5]; [] if anything is out of range or not a number."""
    picks = []
    for part in re.split(r"[,\s]+", text.strip()):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            return []
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if not 1 <= lo <= hi <= n:
            return []
        picks += [i for i in range(lo, hi + 1) if i not in picks]
    return picks


HIGHLIGHTS = [("n", "sample size", ("bold", "blue")), ("d", "design", ("bold", "cyan")),
              ("t", "terms", ("bold", "yellow")), ("s", "results", ("green",)), ("f", "figures", ("bold", "magenta"))]
SECTIONS = [("BACKGROUND", ("white", "on_gray")), ("AIM", ("bold", "white", "on_blue")),
            ("METHODS", ("bold", "white", "on_magenta")), ("RESULTS", ("bold", "black", "on_green")),
            ("CONCLUSION", ("bold", "black", "on_yellow"))]
SECTION_LABELS = {"background": 0, "introduction": 0, "objective": 1, "objectives": 1, "purpose": 1, "aim": 1, "aims": 1,
                  "method": 2, "methods": 2, "materials and methods": 2, "result": 3, "results": 3, "findings": 3,
                  "conclusion": 4, "conclusions": 4}
LABEL_RE = (r"(background|introduction|objectives?|purpose|aims?|materials and methods|methods?|results?|findings|"
            r"conclusions?)\s*:\s*")
SECTION_CUES = [  # shortcut: cue words only, so the split is a guess; first match wins, sections never go backwards
    (4, r"\bin conclusion|\bwe conclude|\bconclusions?\b|\b(?:these|our) (?:findings|results|data)\b|\bsuggest(?:s|ed)?\b|\bindicates?\b|\bimplications?\b|\btherefore\b|\bin summary\b"),
    (1, r"\baim(?:ed|s)?\b|\bpurpose\b|\bobjective|\bsought\b|\bhypothesi[sz]|\bthis study (?:examined|investigated|assessed|compared|evaluated|tested)|\bto (?:examine|investigate|determine|assess|compare|evaluate|test)\b"),
    (3, r"\bsignificant(?:ly)?\b|\bp\s*[<=]|\bno (?:significant )?differences?\b|\b(?:observed|revealed)\b|\d\s?%"),
    (2, r"\bparticipants\b|\bwere (?:randomly )?(?:assigned|recruited|divided|tested|measured|asked|required|included)\b|\bcompleted\b|\bperformed\b|\bprotocol\b|\bsessions?\b|\bweeks?\b|\bmeasured\b|\bassessed\b|\bdetermined by\b|\bcharacteri[sz]ed by\b|\banaly[sz]e[sd]\b|\bANOVA\b|\bn\s*=")]


def highlight(text, groups):
    """Colour what matters in an abstract: sample size (blue), design (cyan), your terms (yellow), results (green)."""
    if not USE_COLOR:
        return text
    stem = lambda w: r"\b" + re.escape(w if len(w) < 6 else w[:5]) + r"\w*"
    terms = "|".join(r"\s+".join(stem(w) for w in x.split()) for g in groups for x in g)
    parts = {"n": "|".join(r.pattern for r in SAMPLE_RES),
             "d": r"\b(?:" + "|".join(p for _, p in ABSTRACT_RULES) + r"|double-?blind|counterbalanced)\b",
             "t": terms,
             "s": r"\bsignificant(?:ly)?\b|\bp\s*[<=]\s*0?\.\d+|\b(?:increas|decreas|improv|reduc)\w*|\bno (?:significant )?differences?\b",
             "f": r"\b\d+(?:[.,]\d+)?(?:\s?%|\s?(?:kg|ng/m?dL|nmol/L|pg/mL|weeks?|sessions?|reps?|sets?|RM|min(?:utes)?|years?)\b)"}
    rx = re.compile("|".join(f"(?P<{k}>{parts[k]})" for k, _, _ in HIGHLIGHTS if parts[k]), re.I)
    styles = {k: st for k, _, st in HIGHLIGHTS}
    return rx.sub(lambda m: paint(m.group(), *styles[m.lastgroup]), text)


def split_sections(text):
    """Abstract -> [(section index, text)]: by explicit "METHODS:" labels when present, else by cue words (a guess)."""
    labeled = bool(re.search(r"(?:^|[.!?]\s+)" + LABEL_RE, text, re.I))
    cur, out = 0, {}
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z(\[])", text.strip()):
        m = re.match(LABEL_RE, sent, re.I)
        if m:
            cur, sent = SECTION_LABELS[m.group(1).lower()], sent[m.end():]
        elif not labeled:
            cur = max([cur] + [i for i, rx in SECTION_CUES if re.search(rx, sent, re.I)][:1])
        out.setdefault(cur, []).append(sent)
    if not labeled and 4 not in out and len(out.get(3, [])) > 1:
        out[4] = [out[3].pop()]  # abstracts nearly always end on their conclusion, even without cue words
    return sorted((i, " ".join(v)) for i, v in out.items())


def show_abstract(r, groups=()):
    say(f"\n  {r['title']}", "bold")
    meta = [paint(r.get("year"), "magenta"), paint(r.get("journal"), "dim"),
            paint(r.get("kind") or r.get("format"), "yellow"),
            paint(f"n={r['n']}", "bold", "blue") if r.get("n") else None,
            paint(f"{r.get('cites', 0)} citations", "cyan"), paint(r.get("doi"), "blue")]
    print("  " + "  ".join(str(x) for x in meta if x))
    if not r["abstract"]:
        return say("  No abstract available.", "yellow")
    for i, body in split_sections(r["abstract"]):
        print(f"\n  {paint(' ' + SECTIONS[i][0] + ' ', *SECTIONS[i][1])}")
        print(highlight(textwrap.fill(body, 96, initial_indent="    ", subsequent_indent="    "), groups))
    if USE_COLOR:
        print("\n  highlighted: " + "  ".join(paint(label, *st) for _, label, st in HIGHLIGHTS))


def related_rows(doi, lists):
    """Papers OpenAlex links to this one (shared concepts and citations), most cited per year first."""
    ids = [u.rsplit("/", 1)[-1] for u in openalex_work(doi).get("related_works") or []][:50]
    if not ids:
        return []
    j = get_json("https://api.openalex.org/works", filter="openalex_id:" + "|".join(ids),
                 **{"per-page": 50, "select": SEARCH_FIELDS})
    works = [w for w in (j or {}).get("results", []) if extract_doi(w.get("doi") or "")]
    rows = _openalex_rows(works, [], lists)
    for r in rows:
        r["peer"] = peer_status(r["format"], r.get("srctype", ""), r["predatory"])
    return sorted(rows, key=lambda r: -r["cpy"])


RELATED_RE = re.compile(r"^(?:related|similar)\s+(.+)$", re.I)


def choose_study(query, lists, ask=input, pool=None):
    """List studies for a topic/title (or a given pool, e.g. related papers); returns the DOIs picked ([] = cancel)."""
    related = pool is not None
    topic, year = (query, None) if related else split_year(query)
    if not related:
        pool = search_studies(topic, year, lists, fill=False)  # a whole ranked page (~50); shown SHOW at a time
    if not pool:
        say("  No studies found.", "red")
        return []
    rows, pool = pool[:SHOW], pool[SHOW:]
    key, page, redraw = "r", 1, True
    groups = [] if related else term_groups(topic_terms(topic))  # for highlighting in abstract previews
    bg = ThreadPoolExecutor(2)  # while you read: fetch missing abstracts + study types, so "a#" is instant
    fills = [bg.submit(enrich, rows + pool)]
    try:
        fills[0].result(timeout=2)  # usually done by then, so the first list already shows PubMed study types
    except TimeoutError:
        pass
    try:
        while True:
            shown = sort_rows(rows, key)
            if redraw:
                show_rows(shown, key)
            redraw = True
            a = ask("  Pick # (1,3-5) | a# abstract | m=more | d=newest c=cites/yr n=sample size p=peer-reviewed first r=relevance | Enter=cancel > ").strip().lower()
            if not a:
                return []
            if a in SORTS:
                key = a
            elif a == "m":
                if len(pool) < SHOW and not related:  # top up from the next page (fetched only now: each search call counts against quotas)
                    page += 1
                    have = {r["doi"] for r in rows + pool}
                    fresh = [r for r in search_studies(topic, year, lists, page=page, fill=False) if r["doi"] not in have]
                    fills.append(bg.submit(enrich, fresh))
                    pool += fresh
                new, pool = pool[:SHOW], pool[SHOW:]
                rows += new
                if not new:
                    say("  No more studies.", "yellow")
                    redraw = False
            elif (m := re.fullmatch(r"a\s*(\d+)", a)) and 1 <= int(m.group(1)) <= len(shown):
                for f in fills:
                    f.result()
                show_abstract(shown[int(m.group(1)) - 1], groups)
                redraw = False
            elif picks := parse_picks(a, len(shown)):
                return [shown[i - 1]["doi"] for i in picks]
            else:
                say(f"  Type a number 1-{len(shown)} (or 1,3-5), a#, m, d, c, n, p, r or press Enter.", "yellow")
    finally:
        bg.shutdown(wait=False, cancel_futures=True)


def journal_check(issn, lists):
    """Is this journal OK? Name from Crossref, predatory lists, DOAJ membership; prints a verdict."""
    say(f"\n=== ISSN {issn}", "bold", "cyan")
    if not issn_valid(issn):
        return say("  Invalid ISSN (check digit does not match). Look for a typo.", "red")
    doaj_job = _BG.submit(get_json, f"https://doaj.org/api/search/journals/issn%3A{issn}")
    oa_job = _BG.submit(get_json, f"https://api.openalex.org/sources/issn:{issn}",
                        select="display_name,works_count,cited_by_count,summary_stats")
    m = ((get_json(f"https://api.crossref.org/journals/{issn}") or {}).get("message")) or {}
    d = next(iter((doaj_job.result() or {}).get("results") or []), {}).get("bibjson") or {}
    o = oa_job.result() or {}
    h = (o.get("summary_stats") or {}).get("h_index") or 0
    title = m.get("title") or d.get("title") or o.get("display_name") or ""
    publisher = m.get("publisher") or (d.get("publisher") or {}).get("name") or ""
    if not title:
        return say("  No journal found for this ISSN.", "red")
    hit = check_predatory(title, publisher, lists)
    subjects = ", ".join(s["name"] for s in (m.get("subjects") or [])[:3])
    print(field("Journal:", title, "bold", "yellow"), field("Publisher:", publisher or "n/a"),
          field("ISSN:", ", ".join(m.get("ISSN") or [issn])), *([field("Subjects:", subjects)] if subjects else []),
          field("DOIs:", f"{m['counts']['total-dois']:,} registered at Crossref", "blue") if m.get("counts") else "",
          field("Predatory list:", f"WARNING - {hit} is on the list", "bold", "red") if hit
          else field("Predatory list:", "not listed", "green"),
          field("DOAJ:", "listed (vetted open-access journal)", "green") if d
          else field("DOAJ:", "not listed", "dim"),
          field("Record:", f"{o.get('works_count', 0):,} works, {o.get('cited_by_count', 0):,} citations, h-index {h}", "magenta") if o else "",
          sep="\n")
    if hit:
        say(f"  Verdict: AVOID - the {hit} is on a predatory list.", "bold", "red")
    elif d:
        say("  Verdict: looks legitimate - not on the predatory list and vetted by DOAJ.", "bold", "green")
    elif h >= ESTABLISHED_H:
        say(f"  Verdict: looks established - not on the predatory list, and a strong citation record (h-index {h}).", "bold", "green")
    else:
        say("  Verdict: unclear - not on the predatory list, but not in DOAJ either. Many good subscription "
            "journals are not in DOAJ: check Scopus / Web of Science / PubMed indexing before trusting it.", "yellow")


def flags(m, lists):
    """Reasons to be careful with a paper: predatory journal/publisher, retraction-type notices."""
    hit = check_predatory((m.get("container-title") or [""])[0], m.get("publisher", ""), lists)
    ret = retraction(m)
    return ([f"predatory {hit}"] if hit else []) + ([f"{', '.join(ret)} on record"] if ret else [])


def ask_ok(warn, ask=input):
    a = ask(paint(f"  WARNING: {' and '.join(warn)}. Download and open anyway? [y/N] ", "bold", "red"))
    return a.strip().lower() in ("y", "yes")


def research(query, email, lists, confirm=None):
    """A DOI is processed directly; a topic/title lists studies and processes every pick (several at once).
    confirm(warnings) is asked before a flagged paper is fetched; only for a single study (parallel runs can't
    prompt, so flagged picks are skipped there). Returns the saved PDF paths."""
    if issn := issn_of(query):
        return journal_check(issn, lists) or []
    if (rel := RELATED_RE.match(query)) and not extract_doi(rel.group(1)):
        m = crossref(rel.group(1))  # "related <title>": resolve the title to a DOI first
        rel = m and RELATED_RE.match(f"related {m['DOI']}")
        if not rel:
            say("  No DOI found for that title.", "red")
            return []
    if rel:
        doi = extract_doi(rel.group(1))
        say(f"\n=== Papers related to {doi}", "bold", "cyan")
        rows = related_rows(doi, lists)
        if not rows:
            say("  OpenAlex lists no related papers for this DOI.", "yellow")
            return []
        dois = choose_study(query, lists, pool=rows)
    else:
        dois = [query] if extract_doi(query) else choose_study(query, lists)
    if len(dois) <= 1:
        return [p for p in (_safe(process, d, email, lists, confirm) for d in dois) if p]
    results = _parallel(dois, lambda d: _safe(process, d, email, lists, None))
    print(summarize(results))
    return [p for _, p in results if p]


def process(query, email, lists, confirm=None):
    """Metadata + safety checks, then open-access PDFs."""
    if issn := issn_of(query):
        return journal_check(issn, lists)
    jobs = {}

    def oa_start(d):  # the slowest step starts as soon as the DOI is known (results shared via get_json)
        if d not in jobs:
            jobs[d] = threading.Thread(target=find_oa, args=(d, email), daemon=True)
            jobs[d].start()

    if early := extract_doi(query):
        oa_start(early)
    found = _lookup(query, lists, oa_start)
    if not found:
        return
    doi, m = found
    warn = flags(m, lists)
    if warn and not (confirm and confirm(warn)):  # predatory/retracted: nothing is fetched or opened without an OK
        return say(f"  Not downloaded or opened: {' and '.join(warn)}."
                   + ("" if confirm else " Look it up on its own to get it anyway."), "yellow")
    title = (m.get("title") or [""])[0]
    path = PAPERS / (pdf_name(m) + ".pdf")
    if path.exists():
        say(f"  Already saved: {path}", "green")
        return _saved(path, m)

    pdfs, pages = find_oa(doi, email)  # instant if the early hunt finished; else joins its in-flight requests
    links = pdfs + pages
    for p in links[:MAX_LINKS]:
        print(field("Free link:", p, "cyan"))
    if len(links) > MAX_LINKS:
        say(f"  (+{len(links) - MAX_LINKS} more free links)", "dim")
    if links and download(links, path, title):
        say(f"  PDF saved: {path}", "bold", "green")
        return _saved(path, m)
    return say("  Auto-download blocked (bot check). Open a Free link above in your browser."
               if links else "  No free legal copy found. Skipped.", "yellow" if links else "red")


def open_file(path):
    """Open a file or URL in the default app on Windows, Android (Termux), macOS or Linux; never raises."""
    try:
        if sys.platform == "win32":
            os.startfile(path)
        else:
            cmd = "termux-open" if shutil.which("termux-open") else "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.run([cmd, str(path)], check=False)
    except OSError:
        pass


def read_queries(file):
    try:
        lines = Path(file).read_text(encoding="utf-8-sig").splitlines()
    except OSError as e:
        sys.exit(f"Cannot read {file}: {e.strerror}")
    return [q.strip() for q in lines if q.strip() and not q.lstrip().startswith("#")]


def parse_args(argv):
    email, queries = os.environ.get("PF_EMAIL"), []
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            sys.exit(__doc__)
        if a in ("--email", "--file"):
            val = next(it, None)
            if val is None:
                sys.exit(f"{a} needs a value.")
            if a == "--email":
                email = val
            else:
                queries += read_queries(val)
        else:
            queries.append(a)
    return email, queries


def prewarm():
    """Open TLS connections to the busiest hosts in the background, so the first real lookup skips ~0.1-0.3 s of handshakes."""
    for host in ("api.crossref.org", "api.openalex.org", "api.unpaywall.org", "api.semanticscholar.org", "api.core.ac.uk"):
        _BG.submit(lambda h=host: SESSION.head(f"https://{h}/", headers=UA, timeout=5))


def use_email(email):
    global MAILTO
    MAILTO = email
    return email


def summarize(results):
    results = [r for r in results if not issn_of(r[0])]  # journal checks print a verdict; they save nothing
    if not results:
        return ""
    bad = [q for q, p in results if not p]
    head = f"\nDone: {paint(f'{len(results) - len(bad)} saved', 'green')}, {paint(f'{len(bad)} not saved', 'red' if bad else 'green')}"
    return "\n".join([head] + [paint(f"  - {q}", "red") for q in bad])


class _Out:
    """stdout proxy: each worker thread writes to its own buffer, so parallel runs never interleave."""

    def __init__(self, real):
        self.real, self.tls = real, threading.local()

    def write(self, s):
        buf = getattr(self.tls, "buf", None)
        return (self.real if buf is None else buf).write(s)

    def __getattr__(self, name):
        return getattr(self.real, name)


def _safe(fn, q, *args):
    try:
        return fn(q, *args)
    except requests.RequestException as e:
        say(f"  Network error: {e}. Check your internet and try again.", "red")


def _parallel(queries, fn):
    """fn on each query, 4 at a time; each query's output prints as one block, in input order. [(query, result)]"""
    def work(q):
        buf = out.tls.buf = io.StringIO()
        return buf, fn(q)

    real = sys.stdout
    out = sys.stdout = _Out(real)
    try:
        results = []
        with ThreadPoolExecutor(min(4, len(queries))) as ex:
            for q, (buf, r) in zip(queries, ex.map(work, queries)):  # printed as each finishes, in order
                print(buf.getvalue(), end="")
                results.append((q, r))
    finally:
        sys.stdout = real
    return results


def run_batch(queries, email, lists):
    if len(queries) == 1:  # one query: show live progress instead of buffering; in a terminal, offer picker + OK prompt
        tty = sys.stdin.isatty()
        return _safe(research if tty else process, queries[0], email, lists, ask_ok if tty else None)
    fn = process
    print(summarize(_parallel(queries, lambda q: _safe(fn, q, email, lists))))


def interactive(email, lists):
    print("PAPER FINDER - type a DOI, an ISSN (check a journal), a title/topic (+ optional year),\n"
          "or 'related <DOI or title>' for similar papers. Empty line quits.")
    if not email:
        typed = input("Your email for Unpaywall (finds more free PDFs; Enter to skip): ").strip()
        if typed:
            save_email(typed)
            email = use_email(typed)
    while True:
        try:
            q = input("\nStudy> ").strip()
        except (EOFError, KeyboardInterrupt):  # closed window / Ctrl+C / Ctrl+Z: leave quietly
            break
        if not q:
            break
        try:
            paths = research(q, email, lists, ask_ok)
            if len(paths) == 1:
                open_file(paths[0])  # open the PDF (with several, just list them in ./papers)
        except (EOFError, KeyboardInterrupt):  # Ctrl+C or end of input inside a search/prompt: back to Study>
            say("\n  Cancelled.", "yellow")
        except requests.RequestException as e:
            say(f"  Network error: {e}. Check your internet and try again.", "red")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # curly quotes show; nothing crashes the window
    if USE_COLOR:
        os.system("")  # switches on ANSI colours in the Windows console
    email, queries = parse_args(sys.argv[1:])
    email = use_email(email or saved_email())
    prewarm()
    _BG.submit(lambda: __import__("pypdf"))  # warm the PDF checker's import while the user types
    _BG.submit(prune_cache)  # housekeeping off the startup path
    lists = load_beall()
    try:
        if queries:
            run_batch(queries, email, lists)
        else:
            interactive(email, lists)
    except (EOFError, KeyboardInterrupt):
        say("\n  Cancelled.", "yellow")