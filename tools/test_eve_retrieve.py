"""uvx --python 3.12 --with pytest pytest -q test_eve_retrieve.py"""

# Tests for eve_retrieve.py against a stand-in EVE API on localhost (no network, no key).

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "eve_retrieve.py"
KEY = "eve_test_key_not_real"

COLLECTIONS = {"data": [
    {"id": "esa-docs", "name": "esa-docs", "embeddings_model": "alias-qwen3-4b-embeddings", "description": "ESA"},
    {"id": "papers", "name": "papers", "embeddings_model": "alias-qwen3-4b-embeddings", "description": "papers"},
]}


def doc(score, **payload):
    base = {"title": "A paper", "content": "Body text " * 80}
    return {"id": "1", "score": score, "reranking_score": 0.9, "collection_name": "EVE open access",
            "payload": {**base, **payload}, "metadata": {}}


class Fake:
    def __init__(self):
        self.requests = []
        self.retrieve = (200, {"original_query": "", "requery": "rewritten query", "latencies": {},
                               "retrieved_docs": [doc(0.74, doi="10.1/abc", url="https://doi.org/10.1/abc", year=2023,
                                                      journal="J", publisher="P"),
                                                  doc(0.71, title="No source")]})
        self.collections = (200, COLLECTIONS)


@pytest.fixture
def api():
    fake = Fake()

    class H(BaseHTTPRequestHandler):
        def _reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            fake.requests.append(("GET", self.path, self.headers.get("Authorization"), None))
            self._reply(*fake.collections) if self.path == "/collections/public" else self._reply(404, {})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.requests.append(("POST", self.path, self.headers.get("Authorization"), body))
            self._reply(*fake.retrieve) if self.path == "/retrieve" else self._reply(404, {})

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake.base = f"http://127.0.0.1:{srv.server_port}"
    yield fake
    srv.shutdown()


def run(api, *args, key=KEY):
    env = {"PATH": "/usr/bin:/bin", "EVE_API_BASE_URL": api.base}
    if key is not None:
        env["EVE_API_KEY"] = key
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)


def test_the_record_keeps_when_how_and_where_it_searched(api):
    r = run(api, "flood mapping with Sentinel-1")
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout)
    assert rec["query"] == "flood mapping with Sentinel-1"
    assert rec["requery"] == "rewritten query"
    assert rec["collections"] == ["esa-docs", "papers"]
    assert rec["searched_at"].endswith("Z") and "T" in rec["searched_at"]
    assert rec["api_base"] == api.base
    assert rec["k"] == 5 and rec["score_threshold"] == 0.7
    assert rec["embeddings_model"] == "alias-qwen3-4b-embeddings"


def test_each_document_carries_its_source_and_a_short_excerpt(api):
    rec = json.loads(run(api, "q").stdout)
    first, second = rec["documents"]
    assert first["doi"] == "10.1/abc" and first["url"] == "https://doi.org/10.1/abc" and first["year"] == 2023
    assert first["title"] == "A paper" and first["journal"] == "J" and first["score"] == 0.74
    assert len(first["excerpt"]) <= 300
    # a document without DOI or URL is kept but marked, so it is not cited as if it had a source
    assert second["doi"] is None and second["url"] is None and second["no_source"] is True
    assert first["no_source"] is False


def test_the_request_sends_the_key_as_bearer_and_the_chosen_collections(api):
    run(api, "q", "--collections", "papers", "--k", "3", "--threshold", "0.8")
    post = [r for r in api.requests if r[0] == "POST"][0]
    assert post[2] == f"Bearer {KEY}"
    assert post[3]["public_collections"] == ["papers"] and post[3]["k"] == 3 and post[3]["score_threshold"] == 0.8
    assert post[3]["query"] == "q"


def test_the_key_never_appears_in_the_output(api):
    r = run(api, "q")
    assert KEY not in r.stdout and KEY not in r.stderr


def test_no_documents_is_a_result_not_an_error(api):
    # a made-up subject returned nothing above the threshold (2026-11-23); that is the answer to record
    api.retrieve = (200, {"requery": "x", "retrieved_docs": [], "latencies": {}})
    r = run(api, "the EVE-2 satellite")
    assert r.returncode == 0
    assert json.loads(r.stdout)["documents"] == []


def test_an_http_error_fails_once_without_retrying(api):
    api.retrieve = (503, {"detail": "down"})
    r = run(api, "q")
    assert r.returncode == 1 and "503" in r.stderr
    assert sum(1 for x in api.requests if x[0] == "POST") == 1


def test_a_missing_key_stops_before_any_request(api):
    r = run(api, "q", key=None)
    assert r.returncode == 2 and "EVE_API_KEY" in r.stderr
    assert api.requests == []


def test_out_appends_one_record_per_line(api, tmp_path):
    out = tmp_path / "searches.jsonl"
    run(api, "first", "--out", str(out))
    run(api, "second", "--out", str(out))
    lines = out.read_text().splitlines()
    assert [json.loads(x)["query"] for x in lines] == ["first", "second"]


def test_list_collections_prints_their_ids(api):
    r = run(api, "--list-collections")
    assert r.returncode == 0
    assert [c["id"] for c in json.loads(r.stdout)] == ["esa-docs", "papers"]


def test_collections_with_different_embeddings_need_an_explicit_model(api):
    api.collections = (200, {"data": [COLLECTIONS["data"][0], {**COLLECTIONS["data"][1], "embeddings_model": "other"}]})
    r = run(api, "q")
    assert r.returncode == 2 and "--embeddings-model" in r.stderr


def test_wiley_gateway_documents_keep_their_source_from_the_other_shape(api):
    # the Wiley AI Gateway collection returns the text at the top and the bibliography under
    # metadata.additionalMetadata, with no DOI field and no vector score (2026-11-23)
    wiley = {"id": "10.1002/ldr.5466_0003", "score": None, "reranking_score": 0.99, "collection_name": "Wiley AI Gateway",
             "text": "## Introduction\n\nDecision thresholds " * 30,
             "metadata": {"section_title": "Introduction", "additionalMetadata": {
                 "title": "Adjusted NBR thresholds", "journalTitle": "Land Degradation & Development",
                 "publisher": "Wiley", "link": "https://onlinelibrary.wiley.com/ai/10.1002/ldr.5466",
                 "publicationDate": "05 February 2025"}}}
    api.retrieve = (200, {"requery": "x", "retrieved_docs": [wiley], "latencies": {}})
    d = json.loads(run(api, "q").stdout)["documents"][0]
    assert d["title"] == "Adjusted NBR thresholds" and d["journal"] == "Land Degradation & Development"
    assert d["url"] == "https://onlinelibrary.wiley.com/ai/10.1002/ldr.5466" and d["no_source"] is False
    assert d["doi"] is None          # not filled in from the id or the link
    assert d["year"] == 2025 and d["date"] == "05 February 2025" and d["section"] == "Introduction"
    assert d["score"] is None and d["reranking_score"] == 0.99
    assert d["excerpt"].startswith("## Introduction Decision thresholds") and len(d["excerpt"]) <= 300
