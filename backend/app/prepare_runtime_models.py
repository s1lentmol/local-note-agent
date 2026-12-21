"""Compose one-shot model provisioning. No application data or model inference."""

import hashlib
import json
import os
import shutil
import urllib.request
from pathlib import Path

ASR_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/"
    "5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin"
)
ASR_SHA = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"


def request(base, path, data=None):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(
        base.rstrip("/") + path, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=3600) as response:
        return json.load(response)


def provision_ollama(base, model, digest=None):
    def present():
        return any(
            item["name"] == model and (digest is None or item["digest"] == digest)
            for item in request(base, "/api/tags")["models"]
        )

    if not present():
        print("Preparing model: " + model, flush=True)
        result = request(base, "/api/pull", {"model": model, "stream": False})
        if result.get("status") != "success":
            raise ValueError("model_pull_failed")
    if not present():
        raise ValueError("model_digest_mismatch")


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def provision_asr(path):
    url = os.environ.get("ASR_MODEL_URL") or ASR_URL
    sha = os.environ.get("ASR_MODEL_SHA256") or ASR_SHA
    if path.is_file():
        if checksum(path) != sha:
            raise ValueError("asr_checksum_mismatch")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".download")
    print("Preparing pinned ASR model", flush=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as source, partial.open("wb") as target:
            shutil.copyfileobj(source, target)
        if checksum(partial) != sha:
            raise ValueError("asr_checksum_mismatch")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


def main():
    try:
        base = os.environ.get("OLLAMA_INTERNAL_URL", "http://ollama:11434")
        provision_ollama(
            base,
            os.environ.get("EMBEDDING_MODEL", "qwen3-embedding:0.6b"),
            os.environ["EMBEDDING_DIGEST"],
        )
        if os.environ.get("LOCAL_GENERATION", "true").lower() == "true":
            provision_ollama(base, os.environ.get("LLM_MODEL", "qwen3:8b"))
        provision_asr(Path(os.environ.get("ASR_MODEL", "/models/ggml-large-v3-turbo-q5_0.bin")))
    except Exception:
        raise SystemExit(
            "model_preparation_failed: check network, disk and model identity"
        ) from None
    print("Models ready; existing verified weights reused", flush=True)


if __name__ == "__main__":
    main()
