"""Opt-in evaluation of the production worker, search and chat on the E0 corpus."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.api_app import create_app
from app.config import Settings
from app.indexing import handlers
from app.job_runner.worker import Worker
from app.jobs_repository import JobsRepository
from app.model_clients.settings import EmbeddingSettings, LLMSettings
from app.postgres import Database
from app.services.chat import claims_missing_data

ROOT = Path(__file__).resolve().parents[3]


def load(name):
    return json.loads((ROOT / "experiments" / name).read_text(encoding="utf-8"))


def retrieval_metrics(rows):
    # P02 scores single targets separately. No expected notes means diagnostic only.
    single = [row for row in rows if len(row["expected"]) == 1]
    return {
        "single_queries": len(single),
        "hit@1": sum(row["expected"][0] in row["top3"][:1] for row in single),
        "hit@3": sum(row["expected"][0] in row["top3"] for row in single),
        "multi_all@3": {
            row["id"]: set(row["expected"]) <= set(row["top3"])
            for row in rows
            if len(row["expected"]) > 1
        },
    }


def test_retrieval_metrics():
    rows = [
        {"expected": ["a"], "top3": ["a"]},
        {"expected": ["b"], "top3": ["a", "b"]},
        {"expected": ["c"], "top3": []},
        {"expected": [], "top3": ["a"]},
        {"id": "multi", "expected": ["a", "b"], "top3": ["a"]},
    ]
    assert retrieval_metrics(rows) == {
        "single_queries": 3,
        "hit@1": 1,
        "hit@3": 2,
        "multi_all@3": {"multi": False},
    }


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


def evaluate(client, worker, report):
    ids = index(client, worker, load("p02/corpus.json"))
    for query in load("p02/queries.json"):
        start = perf_counter()
        response = client.post("/api/v1/search", json={"query": query["text"], "limit": 3})
        response.raise_for_status()
        hits = [ids[item["note_id"]] for item in response.json()["items"]]
        report["search"].append({**query, "top3": hits, "seconds": perf_counter() - start})
    report["metrics"] = retrieval_metrics(report["search"])

    def ask(case, conversation=None):
        start = perf_counter()
        response = client.post(
            "/api/v1/chat/messages",
            json={"message": case["question"], "conversation_id": conversation},
        )
        body = response.json()
        row = {**case, "seconds": perf_counter() - start}
        report["chat"].append(row)
        if response.is_error:
            row["error"] = body["error"]["code"]
            return None
        # Some local providers prepend a reasoning block to the final answer.
        row["answer"] = body["text"].rsplit("</think>", 1)[-1].strip()
        row["missing_data_signal"] = claims_missing_data(row["answer"])
        assert not body["operations"], "Unexpected write during a read-only question"
        return body["conversation_id"]

    for case in load("p04/questions.json"):
        ask(case)

    # Reproduce T21 separately, without changing retrieval scores on the E0 corpus.
    dialogue = load("t22/dialogue.json")
    index(client, worker, dialogue["notes"])
    conversation = None
    for case in dialogue["questions"]:
        conversation = ask(case, conversation)
        if not conversation:
            break

    checks = [row for row in report["chat"] if row["must_abstain"]]
    report["metrics"]["missing_data_signals"] = sum(
        bool(row.get("missing_data_signal")) for row in checks
    )
    report["metrics"]["missing_data_questions"] = len(checks)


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
                evaluate(client, Worker(JobsRepository(database), handlers()), report)
            print(report["metrics"])
            assert not [row["id"] for row in report["chat"] if "error" in row]
        finally:
            json.dump(report, file, ensure_ascii=False, indent=2)
