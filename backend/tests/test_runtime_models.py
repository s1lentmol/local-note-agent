import hashlib
import io

import pytest

from app import prepare_runtime_models as models


def test_asr_checks_published_file_and_reuses_weights(tmp_path, monkeypatch):
    payload = b"synthetic weights"
    path = tmp_path / "model.bin"
    requests = []

    def download(*args, **kwargs):
        requests.append(args)
        return io.BytesIO(payload)

    monkeypatch.setattr(models, "ASR_SHA", hashlib.sha256(payload).hexdigest())
    monkeypatch.setattr(models.urllib.request, "urlopen", download)
    models.provision_asr(path)
    models.provision_asr(path)
    assert path.read_bytes() == payload
    assert len(requests) == 1
    path.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="asr_checksum_mismatch"):
        models.provision_asr(path)


@pytest.mark.parametrize("interrupted", [False, True])
def test_bad_download_is_never_published(tmp_path, monkeypatch, interrupted):
    class Download(io.BytesIO):
        def read(self, size=-1):
            chunk = super().read(size)
            if not chunk and interrupted:
                raise OSError("connection closed")
            return chunk

    path = tmp_path / "model.bin"
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *a, **kw: Download(b"partial"))
    with pytest.raises(OSError if interrupted else ValueError):
        models.provision_asr(path)
    assert not path.exists()
    assert not path.with_suffix(".download").exists()


@pytest.mark.parametrize("digest_matches", [False, True])
def test_ollama_checks_digest_after_pull(monkeypatch, digest_matches):
    name = "fixture:latest"
    paths = []

    def request(base, path, data=None):
        paths.append(path)
        if path == "/api/pull":
            assert data == {"model": name, "stream": False}
            return {"status": "success"}
        digest = "expected" if digest_matches and len(paths) == 3 else "unexpected"
        return {"models": [{"name": name, "digest": digest}]}

    monkeypatch.setattr(models, "request", request)
    if digest_matches:
        models.provision_ollama("http://fixture", name, "expected")
    else:
        with pytest.raises(ValueError, match="model_digest_mismatch"):
            models.provision_ollama("http://fixture", name, "expected")
    assert paths == ["/api/tags", "/api/pull", "/api/tags"]
