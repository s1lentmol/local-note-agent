"""Ten synthetic notes via the web proxy, plus up to three audio fixtures."""

import argparse
import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

CORPUS = (
    ("Астер: сроки", "Учебная станция Астер открывается 17 ноября."),
    (
        "Астер: оценивание",
        "Оценивание на станции Астер: теория 60 процентов, практика 40.",
    ),
    ("Астер: копия расписания", "Учебная станция Астер открывается 17 ноября."),
    ("Оранжерея", "Полив учебной оранжереи ведётся по четвергам."),
    ("Лаборатория", "В учебной лаборатории три стола и один осциллограф."),
    ("Лодочная станция", "Инвентаризация учебных лодок назначена на декабрь."),
    ("Спектр", "Репетиция вымышленного ансамбля Спектр назначена на пятницу."),
    ("Библиотека", "Учебная библиотека выдаёт книги с понедельника."),
)
ORIGINAL = b"# Smoke Cedar\r\nThe synthetic Cedar depot opens on Monday.\n"
BATCH_FILE = b"# Smoke Maple\nThe synthetic Maple depot opens on Tuesday.\n"
BOUNDARY = "local-note-agent-t21-synthetic"


def request(
    base, path, *, method=None, body=None, status=200, content_type="application/json"
):
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False).encode()
    req = Request(base + path, body, {"Content-Type": content_type}, method=method)
    try:
        response = urlopen(req, timeout=240)
    except HTTPError as error:
        if error.code != status:
            raise
        response = error
    with response:
        assert response.status == status, (path, response.status)
        data = response.read()
        return (
            json.loads(data)
            if "application/json" in response.headers.get("Content-Type", "")
            else data
        )


def multipart(fields, files):
    parts = []
    for key, value in fields.items():
        parts.append(
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        )
    for key, name, mime, data in files:
        parts.append(
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{key}"; filename="{name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n".encode()
            + data
            + b"\r\n"
        )
    return b"".join(parts) + f"--{BOUNDARY}--\r\n".encode()


def poll(read, stop, description):
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        value = read()
        if stop(value):
            return value
        time.sleep(2)
    raise TimeoutError(description)


def run(base, state, audio_files):
    root = base + "/api/v1"

    def api(path, **kwargs):
        return request(root, path, **kwargs)

    def upload(path, fields, files):
        return api(
            path,
            body=multipart(fields, files),
            status=202,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )

    def ready(note_id):
        note = poll(
            lambda: api("/notes/" + note_id),
            lambda note: (
                note["ingestion_status"] == "failed"
                or note["processing_status"] in {"ready", "failed"}
            ),
            f"processing {note_id}",
        )
        assert note["ingestion_status"] == note["processing_status"] == "ready", (
            note["ingestion_status"],
            note["ingestion_error"],
            note["processing_status"],
            note["processing_error"],
        )
        assert note["summary"]
        return note

    assert api("/health") == {"status": "ok"}
    assert b"<html" in request(base, "/")
    assert b"Swagger UI" in request(base, "/docs")
    assert "/api/v1/search" in request(base, "/openapi.json")["paths"]
    print("PASS: web assets and Nginx proxy", flush=True)
    saved = json.loads(state.read_text()) if state.exists() else {}
    if "conversation_id" in saved:
        assert api("/notes/" + saved["note"]["id"]) == saved["note"]
        assert request(base, saved["attachment"]["download_url"]) == ORIGINAL
        response = api(
            "/chat/messages",
            body={
                "conversation_id": saved["conversation_id"],
                "message": "Что ещё есть про станцию Астер?",
            },
        )
        assert response["conversation_id"] == saved["conversation_id"]
        print(
            "PASS: note, original bytes and continued conversation after restart",
            flush=True,
        )
        return

    if saved:
        notes, single, batch = saved["notes"], saved["single"], saved["batch"]
    else:
        notes = [
            api(
                "/notes",
                body={"source_type": "text", "title": title, "text": text},
                status=201,
            )
            for title, text in CORPUS
        ]
        single = upload(
            "/notes/import",
            {"source_type": "text_file"},
            [("file", "cedar.md", "text/markdown", ORIGINAL)],
        )
        batch = upload(
            "/imports",
            {"collection_title": "Synthetic T21"},
            [
                ("files", "maple.md", "text/markdown", BATCH_FILE),
                (
                    "files",
                    "invalid.exe",
                    "application/octet-stream",
                    b"unsupported fixture",
                ),
            ],
        )
        with state.open("x") as target:
            json.dump({"notes": notes, "single": single, "batch": batch}, target)

    progress = poll(
        lambda: api("/imports/" + batch["batch_id"]),
        lambda value: value["status"] not in {"queued", "processing"},
        "batch progress",
    )
    assert (progress["succeeded"], progress["failed"]) == (1, 1)
    assert progress["collection_id"] == batch["collection_id"]
    imported = next(
        item["note_id"] for item in progress["items"] if item["status"] == "done"
    )
    ready(imported)
    filtered = api(f"/graph?collection_id={batch['collection_id']}&note_id={imported}")
    assert {node["id"] for node in filtered["nodes"]} == {imported}
    print("PASS: mixed batch progress and collection graph filter", flush=True)
    single = ready(single["id"])
    attachment = single["attachments"][0]
    assert request(base, attachment["download_url"]) == ORIGINAL
    first = ready(notes[0]["id"])
    for note in notes[1:]:
        ready(note["id"])
    before = api("/search", body={"query": "станция Астер"})
    assert first["id"] in {item["note_id"] for item in before["items"]}
    print("PASS: one-file import, exact download, index and enrichment", flush=True)
    graph = api("/graph")
    assert first["id"] in {node["id"] for node in graph["nodes"]}
    assert any(
        first["id"] in {edge["source"], edge["target"]} for edge in graph["edges"]
    )
    print("PASS: automatic graph linked the duplicate schedule", flush=True)
    audio_ids = set()
    for path in audio_files:
        audio = path.read_bytes()
        mime = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg"}[
            path.suffix
        ]
        queued = upload(
            "/notes/import",
            {"source_type": "audio"},
            [("file", path.name, mime, audio)],
        )
        transcribed = ready(queued["id"])
        transcript = transcribed["extracted_text"].lower()
        assert "cedar depot" in transcript and (
            "number seven" in transcript or "number 7" in transcript
        ), transcript
        assert transcribed["source"]["metadata"]["language"] == "en"
        assert request(base, transcribed["attachments"][0]["download_url"]) == audio
        audio_ids.add(queued["id"])
    if audio_ids:
        matches = api("/search", body={"query": "green door number seven", "limit": 20})
        assert audio_ids <= {item["note_id"] for item in matches["items"]}
        print(
            "PASS: audio transcription, language, exact original bytes and search",
            flush=True,
        )
    dialogue = api(
        "/chat/messages", body={"message": "Когда открывается учебная станция Астер?"}
    )
    print("CHAT", dialogue["text"], flush=True)
    for question in (
        "А как распределяются проценты?",
        "Какой у станции почтовый индекс?",
    ):
        followup = api(
            "/chat/messages",
            body={
                "conversation_id": dialogue["conversation_id"],
                "message": question,
            },
        )
        print("CHAT", followup["text"], flush=True)
    patched = api(
        "/notes/" + first["id"],
        method="PATCH",
        body={
            "extracted_text": "Учебная станция Астер теперь открывается 19 ноября.",
        },
    )
    assert patched["summary"] is None
    patched = ready(first["id"])
    assert "19 ноября" in patched["extracted_text"]
    api("/notes/" + notes[-1]["id"], method="DELETE", status=204)
    api("/notes/" + notes[-1]["id"], status=404)
    print("PASS: edit, reprocessing and delete hiding", flush=True)
    with state.open("w") as target:
        json.dump(
            {
                "note": patched,
                "attachment": attachment,
                "conversation_id": dialogue["conversation_id"],
            },
            target,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("state", type=Path)
    parser.add_argument("--audio", nargs=3, type=Path, default=())
    arguments = parser.parse_args()
    run(arguments.base_url.rstrip("/"), arguments.state, arguments.audio)
