"""Fase 4 — E3: armazenamento fora do disco local (abstração S3/R2).

O backend local (padrão) mantém o comportamento atual; o backend S3
guarda a chave do objeto no banco e o front baixa por URL pré-assinada.
O worker de render e o de publicação passam a poder rodar em máquinas
diferentes: quem precisa do arquivo em disco materializa uma cópia
local com ``materialize()``.
"""

import pytest

from viralpanel.config import Settings
from viralpanel.storage import (
    LocalStorageBackend,
    S3StorageBackend,
    StorageManager,
    build_backend,
)


class FakeS3Client:
    """Fake mínimo do cliente boto3 (put/get/head/delete/presigned)."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.calls: list[str] = []

    def put_object(self, Bucket, Key, Body):
        self.calls.append("put_object")
        self.objects[Key] = bytes(Body)

    def get_object(self, Bucket, Key):
        self.calls.append("get_object")
        if Key not in self.objects:
            raise KeyError(Key)

        class Body:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

        return {"Body": Body(self.objects[Key])}

    def head_object(self, Bucket, Key):
        self.calls.append("head_object")
        if Key not in self.objects:
            raise KeyError(Key)
        return {}

    def delete_object(self, Bucket, Key):
        self.calls.append("delete_object")
        self.objects.pop(Key, None)

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.calls.append("generate_presigned_url")
        return (
            f"https://bucket.example/{Params['Key']}?expires={ExpiresIn}&sig=fake"
        )


def test_local_backend_roundtrip(tmp_path):
    backend = LocalStorageBackend(tmp_path)
    assert not backend.exists("runs/r1/assets/final.mp4")
    backend.write_bytes("runs/r1/assets/final.mp4", b"fake-video")
    assert backend.exists("runs/r1/assets/final.mp4")
    assert backend.read_bytes("runs/r1/assets/final.mp4") == b"fake-video"
    assert backend.presigned_url("runs/r1/assets/final.mp4", 60) is None
    backend.delete("runs/r1/assets/final.mp4")
    assert not backend.exists("runs/r1/assets/final.mp4")


def test_local_backend_rejects_key_escaping_storage(tmp_path):
    backend = LocalStorageBackend(tmp_path)
    with pytest.raises(ValueError, match="escapa do storage"):
        backend.write_bytes("../fora.txt", b"x")


def test_s3_backend_roundtrip_with_prefix():
    client = FakeS3Client()
    backend = S3StorageBackend(
        bucket="viralpanel", prefix="saas", client=client
    )
    backend.write_bytes("runs/r1/assets/final.mp4", b"fake-video")
    assert "saas/runs/r1/assets/final.mp4" in client.objects
    assert backend.exists("runs/r1/assets/final.mp4")
    assert backend.read_bytes("runs/r1/assets/final.mp4") == b"fake-video"
    url = backend.presigned_url("runs/r1/assets/final.mp4", 3600)
    assert url.startswith("https://bucket.example/saas/runs/r1/assets/final.mp4")
    backend.delete("runs/r1/assets/final.mp4")
    assert not backend.exists("runs/r1/assets/final.mp4")


def test_s3_backend_requires_bucket():
    with pytest.raises(ValueError, match="STORAGE_S3_BUCKET"):
        S3StorageBackend(bucket="", client=FakeS3Client())


def test_build_backend_local_is_default(tmp_path):
    settings = Settings(_env_file=None, storage_dir=str(tmp_path))
    backend = build_backend(settings)
    assert isinstance(backend, LocalStorageBackend)


def test_build_backend_unknown_raises():
    """Backend desconhecido falha já na criação das Settings (fail-closed)."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="STORAGE_BACKEND inválido"):
        Settings(_env_file=None, storage_backend="gcs")


def test_settings_s3_without_bucket_fails_closed():
    with pytest.raises(ValueError, match="STORAGE_S3_BUCKET"):
        Settings(_env_file=None, storage_backend="s3", storage_s3_bucket="")


def test_object_key_format():
    assert StorageManager.object_key_for("run-1", "final.mp4") == (
        "runs/run-1/assets/final.mp4"
    )


def test_materialize_local_returns_path(tmp_path):
    manager = StorageManager(base_dir=tmp_path)
    target = tmp_path / "runs" / "r1" / "assets" / "final.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"v")
    assert manager.materialize(str(target)) == target
    rel = manager.materialize("runs/r1/assets/final.mp4")
    assert rel == target


def test_materialize_s3_downloads_to_local(tmp_path):
    client = FakeS3Client()
    client.objects["runs/r1/assets/final.mp4"] = b"do-bucket"
    manager = StorageManager(
        base_dir=tmp_path,
        backend=S3StorageBackend(bucket="b", client=client),
    )
    local = manager.materialize("runs/r1/assets/final.mp4")
    assert local.read_bytes() == b"do-bucket"
    assert local.is_file()


def test_upload_file_uses_backend(tmp_path):
    client = FakeS3Client()
    manager = StorageManager(
        base_dir=tmp_path,
        backend=S3StorageBackend(bucket="b", client=client),
    )
    src = tmp_path / "orig.mp4"
    src.write_bytes(b"bytes")
    key = manager.upload_file(src, "runs/r9/assets/final.mp4")
    assert key == "runs/r9/assets/final.mp4"
    assert client.objects["runs/r9/assets/final.mp4"] == b"bytes"
