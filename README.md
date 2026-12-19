# Paper Finder

Type a DOI, title or topic. Paper Finder finds the paper, warns you about **predatory journals** and **retractions**, and downloads a **free, legal PDF** plus a `.bib` citation.

## Features

- **DOI lookup**: paste a DOI or a doi.org URL. Clean papers download and open. Predatory or retracted ones ask for your OK first.
- **Topic search** (`testosterone when squatting`): a ranked list with year, citations per year, study type (RCT, review, ...), sample size (`n=`) and a free-PDF flag. Synonyms are added for you.
- **Abstract preview** with colour-coded keywords and separate Background / Methods / Results / Conclusion sections.
- **Legal open-access sources only**: Unpaywall, OpenAlex, CORE, Semantic Scholar, Europe PMC. It tries them in parallel and keeps the first PDF that really matches the paper.
- **Safety checks**: predatory journal and publisher lists, plus Crossref retraction notices.
- **Batch mode** for a list of DOIs or titles.

## Install (step by step)

1. Install Python 3.10 or newer from https://www.python.org/downloads/ (tick "Add Python to PATH").
2. Download this repo (green **Code** button, then **Download ZIP**) and unzip it.
3. Open a terminal in that folder and run:
   ```
   pip install requests pypdf
   ```
   `pypdf` is optional. It catches PDFs that are the wrong paper.
4. Copy `email.example.txt` to `email.txt` and put your real email in it. It is sent only to Unpaywall, Crossref and OpenAlex (they give faster service to polite clients). Unpaywall needs it.
5. Optional: get a free OpenAlex key at https://openalex.org/settings/api-key and save it as one line in `openalex_key.txt` (or set env `OPENALEX_API_KEY`). Without a key the daily quota is small, and topic search falls back to Europe PMC.
6. Run:
   ```
   python paper_finder.py
   ```

## Use

```
python paper_finder.py                          # interactive
python paper_finder.py "10.1371/journal.pone.0033288"
python paper_finder.py --email me@x.org "10.1371/journal.pone.0033288"
python paper_finder.py --file list.txt          # one DOI or title per line, # = comment
```

Example topic session:

```
Study> testosterone when squatting
   #  Year  Cit/yr  Type     N      Free Title  (journal)
   1  2001  3.5     article  n=47   -    Testosterone Responses after Resistance Exercise in Women ...
   3  2010  39.5    review   -      -    Testosterone Physiology in Resistance Exercise and Training ...
   9  2025  2.0     article  n=20   PDF  Comparing the Effects of Linear and Undulating Periodized ...
  Pick # (1,3-5) | a# abstract | m=more | d=newest c=cites/yr n=sample size r=relevance | Enter=cancel >
```

| Key | Does |
|---|---|
| `3` or `1,3-5` | download those studies |
| `a3` | show the abstract of study 3 |
| `m` | next page of results |
| `d` `c` `n` `r` | sort by newest, citations/yr, sample size, relevance |
| Enter | cancel |

PDFs and citations are saved in `./papers`. API answers are cached for 1 day in `./.cache`. Set `NO_COLOR=1` to turn colours off.

## Sources

Crossref, DataCite, OpenAlex, Europe PMC, Unpaywall, CORE, Semantic Scholar. Predatory lists: [stop-predatory-journals](https://github.com/stop-predatory-journals/stop-predatory-journals.github.io) (MIT), downloaded at run time.

## Limits

- The predatory lists are name-based and community-maintained: a miss does not prove a journal is good.
- Only free, legal copies are downloaded. If none exists, it tells you.

## Tests

```
pip install pytest
python -m pytest tests
```

## Credits

Made with the help of [Claude](https://claude.com/claude-code) (Anthropic). Reviewed and tested by the author.

## License

MIT, see `LICENSE`.