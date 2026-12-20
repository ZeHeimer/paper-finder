# Paper Finder

Type a DOI, title or topic. Paper Finder finds the paper, warns you about **predatory journals** and **retractions**, and downloads a **free, legal PDF** plus a `.bib` citation.

## Features

- **DOI lookup**: paste a DOI or a doi.org URL. Clean papers download and open. Predatory or retracted ones ask for your OK first.
- **Journal check by ISSN**: type an ISSN (`0028-0836`) to check a journal on its own. It shows the name, publisher and citation record, checks the predatory lists and DOAJ, and ends with a verdict: avoid, legitimate, established or unclear.
- **Topic search**: a ranked list with year, citations per year, study type (RCT, review, ...), a peer-review guess (reviewed / preprint / doubtful), sample size (`n=`) and a free-PDF flag. Synonyms are added for you.
- **Related papers**: type `related <DOI or title>` to browse the papers OpenAlex links to it, then pick any to fetch.
- **Abstract preview** with colour-coded keywords and separate Background / Methods / Results / Conclusion sections.
- **Legal open-access sources only**: Unpaywall, OpenAlex, CORE, Semantic Scholar, Europe PMC. It tries them in parallel and keeps the first PDF that really matches the paper.
- **Safety checks**: predatory journal and publisher lists, plus Crossref retraction notices and OpenAlex's retraction flag.
- **Paper facts and citations**: citation count, open-access status, a peer-review guess, a paste-ready APA reference, and a `library.bib` that collects every saved paper for Zotero, JabRef or LaTeX.
- **Fast**: identical requests are shared, the open-access search starts as soon as the DOI is known, and a slow source never holds up a download.
- **Batch mode** for a list of DOIs or titles.

## Install (step by step)

1. Install Python 3 (developed and tested on 3.14) from https://www.python.org/downloads/ (tick "Add Python to PATH").
2. Download this repo (green **Code** button, then **Download ZIP**) and unzip it.
3. Open a terminal in that folder and run:
   ```
   pip install requests pypdf
   ```
   `pypdf` is optional. It catches PDFs that are the wrong paper.
4. Copy `email.example.txt` to `email.txt` and put your real email in it. It is sent only to Unpaywall, Crossref and OpenAlex (they give faster service to polite clients). Unpaywall needs it.
5. Optional: get a free OpenAlex key at https://openalex.org/settings/api-key and save it as one line in `openalex_key.txt` (or set env `OPENALEX_API_KEY`). Without a key the daily quota is small, and topic search falls back to Europe PMC.
6. Run it, either way:
   - **Windows, double-click:** open `Paper Finder.bat`.
   - **Terminal (any system):**
     ```
     python paper_finder.py
     ```
7. Optional, Windows: right-click `Create Shortcut.ps1` and choose **Run with PowerShell**. It puts a "Paper Finder" shortcut with an icon on your Desktop.

## Use

```
python paper_finder.py                          # interactive (or double-click "Paper Finder.bat")
python paper_finder.py "10.1371/journal.pone.0033288"
python paper_finder.py --email me@x.org "10.1371/journal.pone.0033288"
python paper_finder.py 0028-0836                 # check a journal by ISSN
python paper_finder.py "related 10.1371/journal.pone.0033288"   # similar papers
python paper_finder.py --help
python paper_finder.py --file list.txt          # one DOI or title per line, # = comment
```

In topic search, type what you are looking for, then use these keys:

| Key | Does |
|---|---|
| `3` or `1,3-5` | download those studies |
| `a3` | show the abstract of study 3 |
| `m` | next page of results |
| `d` `c` `n` `p` `r` | sort by newest, citations/yr, sample size, peer-reviewed first, relevance |
| Enter | cancel |

PDFs and citations are saved in `./papers` (set `PAPER_FINDER_DIR` to use another folder), and every citation is also added to `papers/library.bib`. API answers are cached for 1 day in `./.cache`. Set `NO_COLOR=1` to turn colours off.

## Sources

Crossref, DataCite, OpenAlex, Europe PMC, Unpaywall, CORE, Semantic Scholar. Predatory lists: [stop-predatory-journals](https://github.com/stop-predatory-journals/stop-predatory-journals.github.io) (MIT), downloaded at run time.

## Limits

- Developed and tested on Windows. Opening PDFs also has Mac/Linux/Termux support (`open` / `xdg-open` / `termux-open`), which is untested.
- The ISSN verdict is a guide, not proof: "established" means an OpenAlex h-index of 30 or more (`ESTABLISHED_H` in the code), and a journal missing from the predatory lists is not proven good.
- The predatory lists are name-based and community-maintained: a miss does not prove a journal is good.
- Only free, legal copies are downloaded. If none exists, it tells you.

## Tests

```
pip install pytest
python -m pytest tests
```

## Credits

Made with the help of [Claude](https://claude.com/claude-code) (Anthropic).

## License

MIT, see `LICENSE`.