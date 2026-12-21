"""Opt-in evaluation of the production worker, search and chat on the E0 corpus."""

import json
import os
from datetime import UTC, datetime
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.api_app import create_app
from app.config import Settings
from app.indexing import handlers
from app.job_runner.worker import Worker
from app.jobs_repository import JobsRepository
from app.model_clients.settings import EmbeddingSettings, LLMSettings
from app.model_clients.testing import FakeTextGenerator
from app.postgres import Database
from tests.chat_fixtures import answer, tools
from tests.eval_metrics import ROOT, load, metrics, score_answer
from tests.postgres.test_search import seed


def index(client, worker, notes):
    ids = {}
    for note in notes:
        response = client.post(
            "/api/v1/notes",
            json={"source_type": "text", "title": note["title"], "text": note["body"]},
        )
        response.raise_for_status()
        note_id = response.json()["id"]
        assert worker.run_once()
        detail = client.get(f"/api/v1/notes/{note_id}").json()
        assert detail["processing_status"] == "ready", detail["processing_error"]
        ids[note_id] = note["id"]
    return ids


def tool_notes(db, conversation, ids):
    # Include results from previous turns of the same short dialogue.
    rows = db.execute(
        "SELECT text FROM messages WHERE conversation_id=%s AND role='tool'", (conversation,)
    )
    seen = set()
    for (text,) in rows:
        result = json.loads(text)
        for note in result.get("notes", [result]):
            if note.get("note_id") in ids:
                seen.add(ids[note["note_id"]])
    return sorted(seen)


def test_tool_notes_are_scoped_to_the_conversation(db, database_url, monkeypatch):
    monkeypatch.setenv("NOTE_AGENT_SEARCH_DENSE_ENABLED", "false")
    ids = {str(seed(db, name, name)): name for name in ("Lotus", "Orion")}
    with TestClient(create_app(Settings(database_url=database_url))) as client:
        for name in ids.values():
            client.app.state.chat.generator = FakeTextGenerator(
                [tools(("search_notes", {"query": name})), answer(name)]
            )
            response = client.post("/api/v1/chat/messages", json={"message": name})
            response.raise_for_status()
            assert tool_notes(db, response.json()["conversation_id"], ids) == [name]


def evaluate(client, worker, db, report):
    ids = index(client, worker, load("p02/corpus.json"))
    checks = load("t22/checks.json")

    searched = set()

    def search(suite, key, kind, text, expected):
        # q18 and r02 ask the same question on the same corpus.
        query = (len(ids), text)
        if query in searched:
            return
        searched.add(query)
        start = perf_counter()
        response = client.post("/api/v1/search", json={"query": text, "limit": 3})
        response.raise_for_status()
        hits = [ids[item["note_id"]] for item in response.json()["items"]]
        report["search"].append(
            {
                "suite": suite,
                "id": key,
                "kind": kind,
                "text": text,
                "expected": expected,
                "top3": hits,
                "seconds": perf_counter() - start,
            }
        )

    def ask(case, conversation=None):
        start = perf_counter()
        response = client.post(
            "/api/v1/chat/messages",
            json={"message": case["question"], "conversation_id": conversation},
        )
        body = response.json()
        row = {**case, "seconds": perf_counter() - start, "tool_notes": []}
        report["chat"].append(row)
        if response.is_error:
            row["error"] = body["error"]["code"]
            row.update(score_answer(case, ""))
            return None
        # Some local providers prepend a reasoning block to the final answer.
        row["answer"] = body["text"].rsplit("</think>", 1)[-1].strip()
        row.update(score_answer(case, row["answer"]))
        assert not body["operations"], "Unexpected write during a read-only question"
        row["tool_notes"] = tool_notes(db, body["conversation_id"], ids)
        return body["conversation_id"]

    def questions(suite, cases):
        for case in cases:
            search(suite, case["id"], case["kind"], case["question"], case["expected_notes"])
            ask(case)

    for q in load("p02/queries.json"):
        search("p02", q["id"], q["kind"], q["text"], q["expected"])
    questions("p04", [q | checks[q["id"]] for q in load("p04/questions.json")])

    # Add notes in stages so the original P02, P04 and T21 corpora stay unchanged.
    dialogue = load("t22/dialogue.json")
    ids.update(index(client, worker, dialogue["notes"]))
    conversation = None
    for case in dialogue["questions"]:
        conversation = ask(case | checks[case["id"]], conversation)
        if not conversation:
            break

    golden = load("t22/golden.json")
    ids.update(index(client, worker, golden["notes"]))
    questions("golden", golden["questions"])
    report["metrics"] = metrics(report["search"], report["chat"])
    report["failures"] = {
        "search": [q["id"] for q in report["search"] if not set(q["expected"]) <= set(q["top3"])],
        "chat": [r["id"] for r in report["chat"] if not r["passed"]],
        "tools": [
            r["id"] for r in report["chat"] if not set(r["expected_notes"]) <= set(r["tool_notes"])
        ],
    }


@pytest.mark.skipif(os.getenv("NOTE_AGENT_EVAL") != "1", reason="make eval uses real models")
def test_quality_eval(db, database_url, tmp_path, monkeypatch):
    monkeypatch.setenv("NOTE_AGENT_DATABASE_URL", database_url)
    monkeypatch.setenv("NOTE_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("NOTE_AGENT_PROCESSING_ENABLED", "true")
    monkeypatch.setenv("NOTE_AGENT_ENRICHMENT_ENABLED", "false")
    monkeypatch.setenv("NOTE_AGENT_SEARCH_DENSE_ENABLED", "true")
    if "LLM_OPTIONS" not in os.environ:
        monkeypatch.setenv("LLM_OPTIONS", '{"temperature":0,"reasoning_effort":"none"}')
    settings = Settings.from_env()
    llm = LLMSettings.from_env()
    embedding = EmbeddingSettings.from_env()
    now = datetime.now(UTC)
    output = ROOT / "local" / "eval" / f"{now:%Y%m%dT%H%M%SZ}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "utc": now.isoformat(),
        "llm": llm.model,
        "options": {
            k: llm.options[k]
            for k in ("temperature", "seed", "reasoning_effort")
            if k in llm.options
        },
        "embedding": embedding.model,
        "digest": embedding.digest,
        "search": [],
        "chat": [],
    }
    print(f"Eval: {output}", flush=True)
    with output.open("x", encoding="utf-8") as file:
        try:
            with Database(database_url) as database, TestClient(create_app(settings)) as client:
                report["chat_settings"] = client.app.state.chat.settings.model_dump()
                evaluate(client, Worker(JobsRepository(database), handlers()), db, report)
            summary = report["metrics"]
            print("Search:", summary["ranking"])
            print(
                "P02 hit@1, hit@3:",
                summary["hit@1"],
                summary["hit@3"],
                "of",
                summary["single_queries"],
            )
            print("Chat checks:", summary["passed"], "of", summary["answers"])
            for name in ("fact_coverage", "abstention_f1", "all_notes_in_tools"):
                print(f"{name}: {summary[name]}")
            print("Failed checks:", report["failures"])
            assert not [row["id"] for row in report["chat"] if "error" in row]
            if os.getenv("NOTE_AGENT_EVAL_STRICT") == "1":
                assert not any(report["failures"].values()), report["failures"]
        finally:
            json.dump(report, file, ensure_ascii=False, indent=2)
