"""已认证上传与账号注销并发时，不得晚于清理枚举落下孤儿对象。"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_db
from app.main import app
from app.models.data_rights import DataJob
from app.models.upload_session import FileUploadSession
from app.models.user import User
from app.services.governance import data_rights
from app.workers.data_rights_worker import run_data_rights_once
from tests.conftest import TestSessionLocal, test_engine
from tests.integration.test_data_rights import isolated_storage as isolated_storage


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint,mime", [("/files/upload", "text/plain"), ("/auth/me/avatar", "image/png")]
)
async def test_authenticated_upload_finishes_before_account_cleanup(
    db, test_user, auth_headers, isolated_storage, monkeypatch, tmp_path, endpoint, mime
):
    """存储写入处放并发屏障，验证清理不能越过已认证的在途上传。"""
    owner_id = test_user.id
    entered, release = asyncio.Event(), asyncio.Event()
    original_put = isolated_storage.put_object

    async def delayed_put(key, data, content_type):
        entered.set()
        await release.wait()
        return await original_put(key, data, content_type)

    async def sessions():
        async with TestSessionLocal() as session:
            yield session

    monkeypatch.setattr(isolated_storage, "put_object", delayed_put)
    monkeypatch.setattr("app.api.v1.files.storage", isolated_storage)
    monkeypatch.setattr("app.services.storage_service.storage", isolated_storage)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = sessions
    upload = None
    deletion = None

    async def finish(identifier):
        for _ in range(20):
            await run_data_rights_once(test_engine)
            async with TestSessionLocal() as status_db:
                job = await status_db.get(DataJob, uuid.UUID(identifier))
                if job.status in {"completed", "failed"}:
                    assert job.status == "completed", job.error
                    return
        raise AssertionError("synthetic account cleanup did not finish")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
        ) as api:
            upload = asyncio.create_task(
                api.post(
                    "/api/v1" + endpoint,
                    headers=auth_headers,
                    files={"file": ("synthetic.png", b"synthetic upload bytes", mime)},
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            deletion = asyncio.create_task(
                api.post(
                    "/api/v1/me/data/delete",
                    headers=auth_headers,
                    json={"scope": "all_account", "confirmed": True},
                )
            )
            done, _ = await asyncio.wait({deletion}, timeout=0.2)
            admitted_early = bool(done)
            if admitted_early:
                response = await deletion
                assert response.status_code == 202
                await finish(response.json()["id"])
            release.set()
            uploaded = await upload
            if not admitted_early:
                response = await deletion
                assert response.status_code == 202
                await finish(response.json()["id"])
            async with TestSessionLocal() as proof:
                assert await proof.scalar(select(User.id).where(User.id == owner_id)) is None
            remaining = [entry for entry in tmp_path.rglob("*") if entry.is_file()]
            print(
                {
                    "endpoint": endpoint,
                    "deletion_admitted_before_upload": admitted_early,
                    "upload_status": uploaded.status_code,
                    "orphan_objects": len(remaining),
                }
            )
            assert remaining == []
            assert not admitted_early
            assert uploaded.status_code in {200, 201}
    finally:
        release.set()
        for task in (upload, deletion):
            if task is not None and not task.done():
                task.cancel()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


async def multipart_fixture(db, user, store):
    key = f"files/{user.id}/synthetic-multipart.bin"
    upload_id = await store.create_multipart(key, "application/octet-stream")
    etag = await store.upload_part(key, upload_id, 1, b"data")
    session = FileUploadSession(
        user_id=user.id,
        filename="synthetic.bin",
        mime_type="application/octet-stream",
        size_bytes=4,
        total_chunks=1,
        uploaded_chunks=[0],
        file_hash="synthetic-hash",
        s3_upload_id=upload_id,
        s3_key=key,
        s3_parts=[{"PartNumber": 1, "ETag": etag}],
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db.add(session)
    await db.commit()
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind", ["direct", "avatar", "multipart_create", "multipart_part", "multipart_complete"]
)
async def test_every_upload_writer_rechecks_a_stale_authenticated_user(
    db, test_user, auth_headers, isolated_storage, monkeypatch, kind
):
    """认证完成后才停用账户，五个存储写入口均必须在写入前重新拒绝。"""
    owner_id = test_user.id
    session = await multipart_fixture(db, test_user, isolated_storage)
    entered, release = asyncio.Event(), asyncio.Event()
    guard = data_rights.lock_storage_write
    writes = []

    async def delayed_guard(write_db, user):
        entered.set()
        await release.wait()
        await guard(write_db, user)

    async def sessions():
        async with TestSessionLocal() as connection:
            yield connection

    operation = {
        "direct": "put_object",
        "avatar": "put_object",
        "multipart_create": "create_multipart",
        "multipart_part": "upload_part",
        "multipart_complete": "complete_multipart",
    }[kind]
    original = getattr(isolated_storage, operation)

    async def observe(*args, **kwargs):
        writes.append(operation)
        return await original(*args, **kwargs)

    monkeypatch.setattr(isolated_storage, operation, observe)
    monkeypatch.setattr("app.api.v1.files.storage", isolated_storage)
    monkeypatch.setattr("app.services.storage_service.storage", isolated_storage)
    monkeypatch.setattr(data_rights, "lock_storage_write", delayed_guard)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = sessions
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            if kind in {"direct", "avatar"}:
                endpoint = "/files/upload" if kind == "direct" else "/auth/me/avatar"
                sending = api.post(
                    "/api/v1" + endpoint,
                    headers=auth_headers,
                    files={"file": ("test.png", b"data", "image/png")},
                )
            elif kind == "multipart_create":
                sending = api.post(
                    "/api/v1/files/upload-session",
                    headers=auth_headers,
                    json={
                        "filename": "new.bin",
                        "mimeType": "application/octet-stream",
                        "sizeBytes": 4,
                        "totalChunks": 1,
                    },
                )
            elif kind == "multipart_part":
                sending = api.put(
                    f"/api/v1/files/upload-session/{session.id}/chunk/0",
                    headers=auth_headers,
                    files={"chunk": ("chunk", b"next", "application/octet-stream")},
                )
            else:
                sending = api.post(
                    f"/api/v1/files/upload-session/{session.id}/complete", headers=auth_headers
                )
            request_task = asyncio.create_task(sending)
            await asyncio.wait_for(entered.wait(), 5)
            async with TestSessionLocal() as admin:
                user = await admin.get(User, owner_id)
                user.is_active = False
                await admin.commit()
            release.set()
            response = await request_task
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "AUTH_ACCOUNT_DISABLED"
            assert writes == []
    finally:
        release.set()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.asyncio
async def test_multipart_replacement_relocks_after_its_intermediate_commit(
    db, test_user, auth_headers, isolated_storage, monkeypatch, tmp_path
):
    """同哈希元数据不一致会先提交旧会话中止；新建分片前仍需重新取锁。"""
    await multipart_fixture(db, test_user, isolated_storage)
    entered, release = asyncio.Event(), asyncio.Event()
    guard = data_rights.lock_storage_write

    async def delayed_guard(write_db, user):
        entered.set()
        await release.wait()
        await guard(write_db, user)

    async def sessions():
        async with TestSessionLocal() as connection:
            yield connection

    monkeypatch.setattr("app.api.v1.files.storage", isolated_storage)
    monkeypatch.setattr(data_rights, "lock_storage_write", delayed_guard)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = sessions
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            uploading = asyncio.create_task(
                api.post(
                    "/api/v1/files/upload-session",
                    headers=auth_headers,
                    json={
                        "filename": "replacement.bin",
                        "mimeType": "application/octet-stream",
                        "sizeBytes": 8,
                        "totalChunks": 1,
                        "fileHash": "synthetic-hash",
                    },
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            deletion = await api.post(
                "/api/v1/me/data/delete",
                headers=auth_headers,
                json={"scope": "all_account", "confirmed": True},
            )
            assert deletion.status_code == 202
            release.set()
            assert (await uploading).status_code == 403
            assert [entry for entry in tmp_path.rglob("*") if entry.is_file()] == []
    finally:
        release.set()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
