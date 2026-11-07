"""数据权利专用永久删除的分页、精确范围与错误边界。"""

import uuid

import pytest
from botocore.exceptions import ClientError

from app.services.storage_service import LocalStorageService, S3StorageService


class VersionClient:
    """只模拟版本列表和删除回包，不宣称是真实 S3 验收。"""

    def __init__(self, versions, *, denied=False):
        self.versions = list(versions)
        self.calls = []
        self.denied = denied

    def get_paginator(self, operation):
        assert operation == "list_object_versions"
        return self

    def paginate(self, **kwargs):
        matching = [item for item in self.versions if item["Key"].startswith(kwargs["Prefix"])]
        for offset in range(0, len(matching), 300):
            page = matching[offset : offset + 300]
            yield {
                "Versions": [x for x in page if not x.get("marker")],
                "DeleteMarkers": [x for x in page if x.get("marker")],
            }

    def delete_objects(self, **kwargs):
        objects = kwargs["Delete"]["Objects"]
        self.calls.append(objects)
        if self.denied:
            return {"Errors": [{"Code": "AccessDenied", "Message": "private detail"}]}
        targets = {(item["Key"], item["VersionId"]) for item in objects}
        self.versions = [
            item for item in self.versions if (item["Key"], item["VersionId"]) not in targets
        ]
        return {}

    def head_object(self, **kwargs):
        if self.denied:
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
        if any(item["Key"] == kwargs["Key"] for item in self.versions):
            return {}
        raise ClientError({"Error": {"Code": "404"}}, "HeadObject")


def make_storage(monkeypatch, client):
    monkeypatch.setattr("app.services.storage_service.boto3.client", lambda *args, **kwargs: client)
    return S3StorageService()


@pytest.mark.asyncio
async def test_s3_purge_removes_every_version_and_marker_for_the_exact_key(monkeypatch):
    key = "artifacts/owner/item"
    versions = [
        {"Key": key, "VersionId": str(index), "marker": index % 7 == 0} for index in range(1005)
    ]
    other = {"Key": key + "-other", "VersionId": "keep"}
    client = VersionClient([*versions, other])
    storage = make_storage(monkeypatch, client)
    await storage.purge_object(key)
    assert client.versions == [other]
    assert [len(batch) for batch in client.calls] == [1000, 5]
    await storage.purge_object(key)
    assert client.versions == [other]


@pytest.mark.asyncio
async def test_s3_delete_error_is_not_a_successful_receipt(monkeypatch):
    client = VersionClient([{"Key": "owned-key", "VersionId": "1"}], denied=True)
    with pytest.raises(ClientError):
        await make_storage(monkeypatch, client).purge_object("owned-key")
    assert client.versions


@pytest.mark.asyncio
async def test_avatar_prefix_is_exact_and_rejects_bucket_or_broad_prefixes(tmp_path, monkeypatch):
    from app.core.config import settings

    owner, other = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(settings, "local_uploads_dir", str(tmp_path))
    storage = LocalStorageService()
    await storage.put_object(f"avatars/{owner}/one.png", b"remove", "image/png")
    await storage.put_object(f"avatars/{owner}/old/two.png", b"remove", "image/png")
    await storage.put_object(f"avatars/{other}/keep.png", b"keep", "image/png")
    for invalid in ("", "/", "avatars/", f"avatars/{owner}", f"avatars/{owner}/../", "files/"):
        with pytest.raises(ValueError):
            await storage.purge_prefix(invalid)
    await storage.purge_prefix(f"avatars/{owner}/")
    assert not (tmp_path / "avatars" / str(owner)).exists()
    assert await storage.get_object(f"avatars/{other}/keep.png") == b"keep"
