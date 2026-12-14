import re


def rerank(query, candidates, limit=8):
    query_terms = set(re.findall(r"\w+", query.lower()))
    for candidate in candidates:
        terms = set(re.findall(r"\w+", candidate["content"].lower()))
        candidate["rerank_score"] = candidate.get("hybrid_score", 0) + len(query_terms & terms) / max(len(query_terms), 1)
    return sorted(candidates, key=lambda item: item["rerank_score"], reverse=True)[:limit]