"""Elasticsearch candidate retrieval: identifiers, exact names and fuzzy names."""
import hashlib
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE_URL = os.getenv("ER_ES_URL", "http://127.0.0.1:19200")


def request(method, path, payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(BASE_URL + path, data=body, method=method, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def fingerprint(value):
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(body).hexdigest()[:20]


def build_index(catalog):
    index = f"entity-lab-v1-{fingerprint(catalog)}"
    fields = {name: {"type": "keyword"} for name in (
        "entity_id", "names", "compact_names", "domain", "country", "city", "address", "registration_key"
    )}
    fields["name_text"] = {"type": "text"}
    try:
        request("GET", f"/{index}")
    except HTTPError as error:
        if error.code != 404:
            raise
        try:
            request("PUT", f"/{index}", {
                "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                "mappings": {"dynamic": "strict", "properties": fields},
            })
        except HTTPError as create_error:
            details = json.load(create_error)
            if details.get("error", {}).get("type") != "resource_already_exists_exception":
                raise
    # Index name is derived from the catalog content. Retrying creates missing
    # documents only, so unchanged documents do not perturb Lucene statistics.
    for entity_id, row in catalog.items():
        expected = {**row, "entity_id": entity_id, "name_text": row["names"]}
        try:
            request("PUT", f"/{index}/_create/{entity_id}", expected)
        except HTTPError as error:
            if error.code != 409:
                raise
            existing = request("GET", f"/{index}/_doc/{entity_id}")["_source"]
            if existing != expected:
                raise ValueError(f"catalog content mismatch: {entity_id}") from error
    request("POST", f"/{index}/_refresh")
    if request("GET", f"/{index}/_count")["count"] != len(catalog):
        raise ValueError("index has unexpected document count")
    return index


def candidate_query(row, top_k):
    should = []
    for field, boost in (("registration_key", 20), ("domain", 4), ("address", 2)):
        if row[field]:
            should.append({"term": {field: {"value": row[field], "boost": boost}}})
    for name in row["names"]:
        should.extend([
            {"term": {"names": {"value": name, "boost": 5}}},
            {"match": {"name_text": {"query": name, "fuzziness": "AUTO", "boost": 2}}},
        ])
    for compact in row["compact_names"]:
        should.append({"fuzzy": {"compact_names": {"value": compact, "fuzziness": "AUTO"}}})
    query = {"bool": {"should": should, "minimum_should_match": 1}} if should else {"match_none": {}}
    return {"size": top_k, "query": query, "_source": ["entity_id"], "sort": ["_score", {"entity_id": "asc"}]}


def candidates(index, row, top_k):
    hits = request("POST", f"/{index}/_search", candidate_query(row, top_k))["hits"]["hits"]
    return [{"entity_id": hit["_source"]["entity_id"], "search_score": hit["_score"]} for hit in hits]
