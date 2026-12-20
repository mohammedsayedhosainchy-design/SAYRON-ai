"""FastAPI integration tests for SAYRON Stages 1 & 3 (run with pytest on Windows)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def _make_client(session_token: str = "") -> tuple[TestClient, tempfile.TemporaryDirectory[str]]:
    tmp_dir = tempfile.TemporaryDirectory()
    root = Path(tmp_dir.name)
    os.environ["SAYRON_DATA_DIR"] = str(root)
    os.environ["SAYRON_DB_PATH"] = str(root / "test.db")
    os.environ["SAYRON_LOG_FILE"] = str(root / "test.log")
    os.environ["SAYRON_FILES_DIR"] = str(root / "managed_files")
    os.environ["SAYRON_BACKUPS_DIR"] = str(root / "backups")
    os.environ["SAYRON_SESSION_TOKEN"] = session_token

    from app.main import create_app

    client = TestClient(create_app())
    return client, tmp_dir


def test_stage1_and_stage3_crud_flow() -> None:
    token = "test-launch-token-123"
    client, tmp_dir = _make_client(session_token=token)
    headers = {"X-SAYRON-Token": token}
    try:
        with client:
            # Public health check stays reachable
            health = client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["database"]["schema_version"] == 5

            # Protected route rejects missing token
            assert client.get("/api/v1/conversations").status_code == 401

            # Modules & system
            assert client.get("/api/v1/modules", headers=headers).json()["count"] == 18
            assert "python_version" in client.get("/api/v1/system", headers=headers).json()

            # Project -> Conversation -> File Upload -> Message
            proj = client.post(
                "/api/v1/projects",
                json={"name": "Agency Test"},
                headers=headers,
            ).json()["project"]

            conv = client.post(
                "/api/v1/conversations",
                json={"title": "Test Thread", "project_id": proj["id"]},
                headers=headers,
            ).json()["conversation"]

            uploaded = client.post(
                "/api/v1/files",
                files={"file": ("hello.txt", b"hello stage 3", "text/plain")},
                data={"conversation_id": conv["id"]},
                headers=headers,
            ).json()["file"]

            msg_res = client.post(
                f"/api/v1/conversations/{conv['id']}/messages",
                json={"role": "user", "content": "See file", "file_ids": [uploaded["id"]]},
                headers=headers,
            )
            assert msg_res.status_code == 201
            assert len(msg_res.json()["message"]["attachments"]) == 1

            # Rename & search
            renamed = client.patch(
                f"/api/v1/conversations/{conv['id']}",
                json={"title": "Updated Thread"},
                headers=headers,
            )
            assert renamed.status_code == 200
            assert renamed.json()["conversation"]["title"] == "Updated Thread"

            search = client.get("/api/v1/conversations?search=See+file", headers=headers)
            assert search.json()["count"] == 1

            # Settings reject raw secrets
            bad_settings = client.put(
                "/api/v1/settings",
                json={"settings": {"api": {"api_key": "nope"}}},
                headers=headers,
            )
            assert bad_settings.status_code == 400

            # Backup & restore
            backup = client.post("/api/v1/backups", headers=headers).json()["backup"]
            assert client.get("/api/v1/backups", headers=headers).json()["count"] >= 1
            restore = client.post(f"/api/v1/backups/{backup['filename']}/restore", headers=headers)
            assert restore.status_code == 200
            assert restore.json()["ok"] is True

            # Stage 4 chat status reports secret-free metadata
            chat_status = client.get("/api/v1/chat/status", headers=headers)
            assert chat_status.status_code == 200
            assert chat_status.json()["stage"] == 4
            assert isinstance(chat_status.json()["providers"], list)

            # Cleanup managed file
            assert client.delete(f"/api/v1/files/{uploaded['id']}", headers=headers).status_code == 200
    finally:
        tmp_dir.cleanup()
