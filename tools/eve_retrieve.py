"""Search the document collections of EVE (Earth Virtual Expert, ESA Phi-lab) for sources, and keep a record of
how the search was made.

For writing references: finding a paper or an ESA page behind a method or a term. Not for evaluation runs and not
as an analysis step: EVE's operators update the index, so the same query can return other documents later. The
record says when and how a source was found (time, query, the rewritten query, collections, settings), which is
what can be reproduced; the documents themselves may not come back.

A document found here is a lead, not a citation. Read the document itself before citing it, and do not cite one
marked no_source (no DOI and no URL). Nothing above the threshold is an answer too: a made-up satellite returned
no documents (2026-11-23), where EVE's chat model made up a resolution and a sensor.

    python3 tools/eve_retrieve.py "QUERY" [--collections ID ...] [--k 5] [--threshold 0.7]
        [--embeddings-model M] [--out searches.jsonl]
    python3 tools/eve_retrieve.py --list-collections

Prints one JSON record; --out also appends it as one line. Without --collections, all public collections are
searched, and their ids are recorded. One request, no retry: an HTTP error exits 1 with the status.

Environment: EVE_API_KEY (required; sent only as the Bearer token, never printed),
EVE_API_BASE_URL (default https://eve-chat.chat/api). The free plan counts tokens per period; one search used
about 30 (the query rewrite) on 2026-11-23.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_BASE = "https://eve-chat.chat/api"
EXCERPT = 300
TIMEOUT = 120


class ApiError(Exception):
    pass


def _request(base, key, method, path, body=None):
    req = urllib.request.Request(base + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise ApiError(f"{method} {path} returned {e.code}: {e.read().decode(errors='replace')[:300]}") from None
    except urllib.error.URLError as e:
        raise ApiError(f"{method} {path} failed: {e.reason}") from None


def public_collections(base, key):
    return _request(base, key, "GET", "/collections/public").get("data", [])


def _document(d):
    # Two shapes: most collections put the bibliography and the text in payload; the Wiley AI Gateway puts the text
    # at the top and the bibliography in metadata.additionalMetadata, with no DOI field and no vector score.
    p = d.get("payload") or {}
    m = d.get("metadata") or {}
    w = m.get("additionalMetadata") or {}
    doi = p.get("doi") or None
    url = p.get("url") or w.get("link") or None
    date = w.get("publicationDate")
    year = p.get("year")
    if year is None and date:
        found = re.findall(r"\b(1[89]\d\d|20\d\d)\b", str(date))
        year = int(found[-1]) if found else None
    return {"title": p.get("title") or w.get("title"), "doi": doi, "url": url, "year": year, "date": date,
            "journal": p.get("journal") or w.get("journalTitle"), "publisher": p.get("publisher") or w.get("publisher"),
            "section": m.get("section_title"), "collection_name": d.get("collection_name"), "score": d.get("score"),
            "reranking_score": d.get("reranking_score"), "no_source": doi is None and url is None,
            "excerpt": " ".join((p.get("content") or d.get("text") or "").split())[:EXCERPT]}


def search(base, key, query, collections=None, k=5, threshold=0.7, embeddings_model=None):
    available = public_collections(base, key)
    chosen = collections or [c["id"] for c in available]
    if not embeddings_model:
        models = {c.get("embeddings_model") for c in available if c["id"] in chosen}
        if len(models) != 1:
            raise SystemExit(f"the collections {chosen} use embeddings {sorted(map(str, models))}; "
                             "give one with --embeddings-model")
        embeddings_model = models.pop()
    searched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = _request(base, key, "POST", "/retrieve", {
        "query": query, "embeddings_model": embeddings_model, "k": k, "temperature": 0.0,
        "score_threshold": threshold, "max_new_tokens": 200, "public_collections": chosen})
    return {"searched_at": searched_at, "api_base": base, "query": query, "requery": r.get("requery"),
            "collections": chosen, "embeddings_model": embeddings_model, "k": k, "score_threshold": threshold,
            "documents": [_document(d) for d in r.get("retrieved_docs") or []]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?")
    ap.add_argument("--list-collections", action="store_true")
    ap.add_argument("--collections", nargs="+")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--threshold", type=float, default=0.7)
    ap.add_argument("--embeddings-model")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    key = os.environ.get("EVE_API_KEY", "").strip()
    if not key:
        print("EVE_API_KEY is not set", file=sys.stderr)
        return 2
    base = os.environ.get("EVE_API_BASE_URL", DEFAULT_BASE).rstrip("/")
    try:
        if a.list_collections:
            out = [{"id": c["id"], "embeddings_model": c.get("embeddings_model"), "description": c.get("description")}
                   for c in public_collections(base, key)]
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if not a.query:
            ap.error("give a query, or --list-collections")
        try:
            rec = search(base, key, a.query, a.collections, a.k, a.threshold, a.embeddings_model)
        except SystemExit as e:
            print(e, file=sys.stderr)
            return 2
    except ApiError as e:
        print(e, file=sys.stderr)
        return 1
    line = json.dumps(rec, ensure_ascii=False)
    if a.out:
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
