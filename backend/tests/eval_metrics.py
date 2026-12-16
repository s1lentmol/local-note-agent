"""Deterministic checks for T22. Matching a phrase is not a semantic judgement."""

import json
import re
from pathlib import Path
from statistics import mean

from app.services.chat import claims_missing_data

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    return json.loads((ROOT / "experiments" / name).read_text(encoding="utf-8"))


def retrieval_metrics(rows):
    # Macro averages: one question has one vote, even if it needs several notes.
    ranked = [row for row in rows if row["expected"]]
    if not ranked:
        return {"queries": 0}
    reciprocal_ranks = []
    recalls = []
    for row in ranked:
        expected = set(row["expected"])
        hits = row["top3"][:3]
        reciprocal_ranks.append(next((1 / i for i, n in enumerate(hits, 1) if n in expected), 0))
        recalls.append(len(expected.intersection(hits)) / len(expected))
    return {
        "queries": len(ranked),
        "mrr@3": round(mean(reciprocal_ranks), 4),
        "recall@3": round(mean(recalls), 4),
        "all@3": recalls.count(1),
    }


def score_answer(case, answer):
    text = re.sub(r"[*_\x60]", "", answer.lower().replace("ё", "е"))
    text = " ".join(text.split())
    missing = [key for key, pattern in case["facts"].items() if not re.search(pattern, text)]
    forbidden = [
        key for key, pattern in case.get("forbidden", {}).items() if re.search(pattern, text)
    ]
    abstained = claims_missing_data(text) or bool(
        re.search(
            r"неизвест(?:ен|н)|не (?:приведен|сообщен|упомянут|задан)|"
            r"(?:данных|информации|сведений)[^.?!]{0,40}\bнет\b|"
            r"\bno (?:specific|exact|precise) (?:clock )?(?:time|date|amount|number)\b|"
            r"\b(?:unknown|unspecified)\b|(?:not |n’t |n't )(?:explicitly |directly )?"
            r"(?:provided|given|mention|listed|stated|specif|include|provide (?:the|any) )",
            text,
        )
    )
    return {
        "missing_facts": missing,
        "forbidden_hits": forbidden,
        "missing_data_signal": abstained,
        "passed": bool(text)
        and not missing
        and not forbidden
        and abstained == case["must_abstain"],
    }


def ratio(a, b):
    return round(a / b, 4) if b else None


def metrics(search, chat):
    # Preserve the original P02 single-target counts for comparison.
    single = [q for q in search if q["suite"] == "p02" and len(q["expected"]) == 1]
    expected = [r for r in chat if r["must_abstain"]]
    signaled = [r for r in chat if r["missing_data_signal"]]
    tp = sum(r["must_abstain"] for r in signaled)
    facts = sum(len(r["facts"]) for r in chat)
    evidence = [r for r in chat if r["expected_notes"]]
    return {
        "single_queries": len(single),
        "hit@1": sum(q["expected"][0] in q["top3"][:1] for q in single),
        "hit@3": sum(q["expected"][0] in q["top3"] for q in single),
        "multi_all@3": {
            q["id"]: set(q["expected"]) <= set(q["top3"]) for q in search if len(q["expected"]) > 1
        },
        "ranking": retrieval_metrics(search),
        "by_kind": {
            kind: retrieval_metrics([q for q in search if q["kind"] == kind])
            for kind in sorted({q["kind"] for q in search if q["expected"]})
        },
        "answers": len(chat),
        "passed": sum(r["passed"] for r in chat),
        "fact_coverage": ratio(facts - sum(len(r["missing_facts"]) for r in chat), facts),
        "forbidden_answers": sum(bool(r["forbidden_hits"]) for r in chat),
        "missing_data_signals": tp,
        "missing_data_questions": len(expected),
        "abstention_precision": ratio(tp, len(signaled)),
        "abstention_recall": ratio(tp, len(expected)),
        "abstention_f1": ratio(2 * tp, len(expected) + len(signaled)),
        "all_notes_in_tools": ratio(
            sum(set(r["expected_notes"]) <= set(r["tool_notes"]) for r in evidence), len(evidence)
        ),
    }
