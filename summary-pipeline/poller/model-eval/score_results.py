"""Score the results compare_models.py saved, against a fixed article set.

    uv run python model-eval/score_results.py --articles /tmp/eval/articles --results /tmp/eval/v2 \
        --gold /tmp/eval/gold.json

--gold is a JSON list of {"n": <article file number>, "category": <code>}.
Without it, category accuracy is skipped. Works for v1 results too: the
category and evidence columns are then empty, and the rest is comparable.

Columns:
- ok: finish_reason "stop" and the result passed check_summarized.
- out tokens: completion tokens of the passing results.
- category: share of passing results whose category equals the gold label.
- evidence exact: evidence strings found verbatim in the article text, after
  collapsing whitespace, unifying quote characters and ignoring case.
- evidence 90%: evidence strings at least 90% similar (difflib ratio) to the
  article passage they line up with. Catches small copy errors that exact
  misses, but not stitched or paraphrased evidence.
- evidence translated: evidence of a non-Korean article that contains Hangul.
- unseen terms: the original v2 baseline (substring search in the body).
- rule suspects: key points the poller's quantity and identifier rules flag.
- sentence endings: key points that end like a sentence (다, 요, with or
  without a period) instead of a noun phrase.
- foreign script: Korean fields with characters from scripts other than
  Hangul, Latin, digits and punctuation (CJK ideographs, kana, Cyrillic, ...).
"""

import argparse
import difflib
import json
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from poller.rules import ArticleRules  # noqa: E402

QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', " ": " "})
HANGUL = re.compile(r"[가-힣]")
# Han, kana, Cyrillic, Thai, Arabic, Devanagari.
FOREIGN = re.compile(r"[一-鿿぀-ヿЀ-ӿ฀-๿؀-ۿऀ-ॿ]")
SENTENCE_END = re.compile(r"[다요]\.?$")
TERM = re.compile(r"\d[\d,.]*|[A-Za-z][A-Za-z0-9.+#-]*")


def normalize(s):
    """Collapse whitespace, unify quote characters and ignore case."""
    return re.sub(r"\s+", " ", s.translate(QUOTES)).strip().casefold()


def evidence_coverage(evidence, matcher, text):
    """Similarity (0 to 1) between the evidence and the article passage it lines up with.

    The passage starts where the longest common run of characters puts it and
    is as long as the evidence. Comparing with the whole article instead would
    count characters scattered anywhere in it, and score a corrupted copy 1.0.
    """
    matcher.set_seq1(evidence)
    block = max(matcher.get_matching_blocks(), key=lambda b: b.size)
    start = max(0, block.b - block.a)
    passage = text[start:start + len(evidence)]
    return difflib.SequenceMatcher(None, evidence, passage, autojunk=False).ratio()


def unseen_terms(point, text_lower):
    """Numbers and Latin words in a point that the article does not contain."""
    missing = []
    for term in TERM.findall(point):
        term = term.rstrip(".,")
        if not term or (term.isalpha() and len(term) < 2):
            continue
        variants = {term.lower(), term.replace(",", "").lower()}
        if not any(v in text_lower or v in text_lower.replace(",", "") for v in variants):
            missing.append(term)
    return missing


def points_of(summary):
    """The key point texts of a v1 (strings) or v2 (objects) summary."""
    return [p if isinstance(p, str) else p["text"] for p in summary["key_points"]]


def score(articles, records, gold):
    rows = []
    for rec in records:
        article = articles[rec["article"]]
        text = article["content"]["text"]
        row = {"n": rec["article"], "outcome": rec["outcome"], "latency_s": rec.get("latency_s"),
               "completion_tokens": (rec.get("usage") or {}).get("completion_tokens")}
        rows.append(row)
        if rec["outcome"] != "ok":
            continue
        summary = rec["summary"]
        text_norm = normalize(text)
        text_lower = text_norm
        korean_article = len(HANGUL.findall(text)) > len(text) * 0.2
        points = points_of(summary)
        row["unseen"] = [unseen_terms(p, text_lower) for p in points]
        rules = ArticleRules(article["title"], text)
        checks = [rules.check(p) for p in points]
        row["rule_unseen"] = [check.unseen for check in checks]
        row["rule_context_terms"] = [check.context_terms for check in checks]
        row["rule_suspect_points"] = sum(check.suspect for check in checks)
        row["sentence_endings"] = sum(bool(SENTENCE_END.search(p.strip())) for p in points)
        korean_fields = [summary["title_ko"], summary["summary"], *points]
        row["foreign"] = [f for f in korean_fields if FOREIGN.search(f)]
        if "category" in summary:
            row["category"] = summary["category"]
            row["gold"] = gold.get(rec["article"])
        evidence = [e for p in summary["key_points"] if isinstance(p, dict) for e in p["evidence"]]
        if evidence:
            matcher = difflib.SequenceMatcher(None, autojunk=False)
            matcher.set_seq2(text_norm)
            row["evidence"] = [{
                "exact": normalize(e) in text_norm,
                "coverage": round(evidence_coverage(normalize(e), matcher, text_norm), 3),
                "translated": not korean_article and bool(HANGUL.search(e)),
                "text": e,
            } for e in evidence]
    return rows


def summarize_rows(rows):
    ok = [r for r in rows if r["outcome"] == "ok"]
    out = {"articles": len(rows), "ok": len(ok),
           "failures": {r["n"]: r["outcome"] for r in rows if r["outcome"] != "ok"}}
    latency = [r["latency_s"] for r in ok if r["latency_s"] is not None]
    tokens = [r["completion_tokens"] for r in ok if r["completion_tokens"] is not None]
    if latency:
        out["latency_s"] = {"mean": round(statistics.mean(latency), 1), "median": statistics.median(latency),
                            "max": max(latency)}
    if tokens:
        out["completion_tokens"] = {"mean": round(statistics.mean(tokens)), "median": statistics.median(tokens),
                                    "max": max(tokens)}
    points = [u for r in ok for u in r["unseen"]]
    out["points"] = len(points)
    out["points_with_unseen_terms"] = sum(1 for u in points if u)
    out["rule_suspect_points"] = sum(r["rule_suspect_points"] for r in ok)
    out["points_ending_as_sentences"] = sum(r["sentence_endings"] for r in ok)
    out["fields_with_foreign_script"] = sum(len(r["foreign"]) for r in ok)
    labeled = [r for r in ok if r.get("gold")]
    if labeled:
        right = [r for r in labeled if r["category"] == r["gold"]]
        out["category_accuracy"] = f"{len(right)}/{len(labeled)}"
        out["category_misses"] = {r["n"]: f"{r['gold']} -> {r['category']}" for r in labeled if r not in right}
    evidence = [e for r in ok for e in r.get("evidence", [])]
    if evidence:
        out["evidence"] = {
            "count": len(evidence),
            "exact": sum(e["exact"] for e in evidence),
            "coverage_90": sum(e["coverage"] >= 0.9 for e in evidence),
            "translated": sum(e["translated"] for e in evidence),
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--articles", type=Path, required=True, help="the directory compare_models.py read")
    parser.add_argument("--results", type=Path, required=True, help="the directory compare_models.py wrote")
    parser.add_argument("--gold", type=Path, help='JSON list of {"n": ..., "category": ...}')
    parser.add_argument("--details", type=Path, help="also write the per-article rows here as JSON")
    args = parser.parse_args()

    articles = {int(p.stem): json.loads(p.read_text(encoding="utf-8")) for p in args.articles.glob("*.json")}
    gold = {}
    if args.gold:
        gold = {g["n"]: g["category"] for g in json.loads(args.gold.read_text(encoding="utf-8"))}
    by_model = {}
    for path in sorted(args.results.glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        by_model.setdefault(rec["model"], []).append(rec)
    if not by_model:
        sys.exit(f"no results in {args.results}")

    report, details = {}, {}
    for model, records in by_model.items():
        rows = score(articles, sorted(records, key=lambda r: r["article"]), gold)
        report[model] = summarize_rows(rows)
        details[model] = rows
    json.dump(report, sys.stdout, ensure_ascii=False, indent=1)
    print()
    if args.details:
        args.details.write_text(json.dumps(details, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
