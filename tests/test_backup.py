"""Exercise the Home Assistant agent against a simulated Drime HTTP service."""

import asyncio
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import pytest_asyncio
from aiohttp import ClientSession, TCPConnector, ThreadedResolver, web
from aiohttp.test_utils import TestServer
from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.components.application_credentials import (
    async_setup as setup_application_credentials,
)
from homeassistant.components.backup import (
    AgentBackup,
    BackupAgentError,
    BackupNotFound,
)
from homeassistant.components.backup.manager import BackupManager
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigEntries,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import oauth2
from homeassistant.helpers.config_entry_oauth2_flow import (
    MY_AUTH_CALLBACK_PATH,
    _decode_jwt,
)
from homeassistant.helpers.config_validation import custom_serializer
from homeassistant.helpers.device_registry import async_load as load_device_registry
from homeassistant.helpers.device_registry import async_setup as setup_device_registry
from homeassistant.helpers.entity_registry import async_load as load_entity_registry
from homeassistant.loader import async_setup as setup_loader
from probatio import to_field_list
from yarl import URL

from custom_components.drime_backup import api, application_credentials
from custom_components.drime_backup.backup import DrimeBackupAgent


class FakeDrime:
    """Model requests, storage parts, and the personal drive listing."""

    def __init__(self) -> None:
        self.entries: dict[int, tuple[dict, bytes]] = {}
        self.parts: dict[int, bytes] = {}
        self.fail_metadata = False
        self.fail_part = False
        self.revoked = False
        self.abort_count = 0
        self.trash_ids: list[int] = []
        self.permanent_ids: list[int] = []
        self.next_id = 100
        self.app_folder: dict | None = None
        self.oauth_challenge = ""
        self.refresh_count = 0
        self.revoke_count = 0
        self.oauth_api_tokens: set[str] = set()

    def create(
        self, name: str, parent: int | None, content: bytes, kind: str = "file"
    ) -> dict:
        self.next_id += 1
        item = {
            "id": self.next_id,
            "name": name,
            "parent_id": parent,
            "type": kind,
            "file_size": len(content),
            "hash": str(self.next_id),
        }
        self.entries[self.next_id] = (item, content)
        return item

    async def request(self, request: web.Request) -> web.StreamResponse:
        path = request.match_info["path"]
        if path == "oauth/token":
            assert "Authorization" not in request.headers
            form = await request.post()
            assert form["client_id"] == "test-client-id"
            assert form["client_secret"] == "test-client-secret"
            if form["grant_type"] == "refresh_token":
                assert form["refresh_token"] == "original-refresh"
                self.refresh_count += 1
                self.oauth_api_tokens.discard("Bearer original-access")
                return web.json_response(
                    {
                        "access_token": "rotated-access",
                        "refresh_token": "rotated-refresh",
                        "expires_in": 3600,
                    }
                )
            assert form["grant_type"] == "authorization_code"
            assert form["code"] == "consent-code"
            assert form["redirect_uri"] == MY_AUTH_CALLBACK_PATH
            assert (
                oauth2.compute_code_challenge(form["code_verifier"])
                == self.oauth_challenge
            )
            return web.json_response(
                {
                    "access_token": "original-access",
                    "refresh_token": "original-refresh",
                    "expires_in": 3600,
                    "scope": "files.read files.write folders.write",
                }
            )
        if path == "oauth/revoke":
            form = await request.post()
            assert form["client_id"] == "test-client-id"
            assert form["client_secret"] == "test-client-secret"
            assert form["token"] == "rotated-refresh"
            self.revoke_count += 1
            return web.Response()
        if path.startswith("storage/"):
            assert "Authorization" not in request.headers
            part = int(path.rsplit("/", 1)[1])
            if self.fail_part:
                return web.Response(status=400)
            self.parts[part] = await request.read()
            return web.Response(headers={"ETag": f'"etag-{part}"'})
        token = request.headers.get("Authorization")
        if self.revoked or token not in {
            "Bearer test-token",
            "Bearer original-access",
            "Bearer rotated-access",
        }:
            return web.Response(status=401)
        if token != "Bearer test-token":
            self.oauth_api_tokens.add(token)
        if path == "drive/app-folder":
            assert token != "Bearer test-token"
            return web.json_response({"app_folder": self.app_folder})
        if path == "user/space-usage":
            if token != "Bearer test-token":
                return web.Response(status=403)
            return web.json_response({"used": 96, "available": 100})
        if path.startswith("file-entries/") and path.endswith("/model"):
            item = self.entries.get(int(path.split("/")[1]))
            return (
                web.json_response({"fileEntry": item[0]})
                if item
                else web.Response(status=404)
            )
        if path == "drive/file-entries":
            parent = request.query.get("folderId")
            entries = [
                item
                for item, _ in self.entries.values()
                if item["parent_id"] == (int(parent) if parent else None)
            ]
            page = int(request.query["page"])
            return web.json_response(
                {"data": entries[page - 1 : page], "last_page": max(1, len(entries))}
            )
        if path == "folders":
            data = await request.json()
            item = self.create(data["name"], data["parentId"], b"", "folder")
            return web.json_response({"folder": item})
        if path == "uploads":
            fields = await request.post()
            file = fields["file"]
            if self.fail_metadata and file.filename.endswith(".metadata.json"):
                return web.Response(status=503)
            item = self.create(file.filename, int(fields["parentId"]), file.file.read())
            file.file.close()
            return web.json_response({"fileEntry": item})
        if path == "s3/multipart/create":
            assert (await request.json())["extension"] == "tar"
            self.parts.clear()
            return web.json_response(
                {"key": "uploads/test-object", "uploadId": "test-upload"}
            )
        if path == "s3/multipart/batch-sign-part-urls":
            (number,) = (await request.json())["partNumbers"]
            return web.json_response(
                {
                    "urls": [
                        {
                            "partNumber": number,
                            "url": f"https://test-storage.invalid/storage/{number}",
                        }
                    ]
                }
            )
        if path == "s3/multipart/complete":
            assert (await request.json())["parts"] == [
                {"PartNumber": n, "ETag": f'"etag-{n}"'} for n in self.parts
            ]
            return web.json_response({"status": "success"})
        if path == "s3/multipart/abort":
            self.abort_count += 1
            return web.json_response({"status": "success"})
        if path == "s3/entries":
            data = await request.json()
            assert data["filename"] == "test-object"
            content = b"".join(self.parts.values())
            assert data["size"] == len(content)
            return web.json_response(
                {
                    "fileEntry": self.create(
                        data["clientName"], data["parentId"], content
                    )
                }
            )
        if path.startswith("file-entries/download/"):
            stored = self.entries.get(int(path.rsplit("/", 1)[1]))
            return web.Response(body=stored[1]) if stored else web.Response(status=404)
        if path == "file-entries/delete":
            data = await request.json()
            for entry_id in data["entryIds"]:
                (
                    self.permanent_ids if data["deleteForever"] else self.trash_ids
                ).append(entry_id)
                self.entries.pop(entry_id)
            return web.json_response({"status": "success"})
        return web.Response(status=404)


@pytest_asyncio.fixture
async def destination(monkeypatch):
    drime = FakeDrime()
    app = web.Application(client_max_size=32 * 1024**2)
    app.router.add_route("*", "/{path:.*}", drime.request)
    async with (
        TestServer(app) as server,
        ClientSession(connector=TCPConnector(resolver=ThreadedResolver())) as session,
    ):
        monkeypatch.setattr(api, "API_URL", server.make_url("/"))
        original_request = session.request

        def route_request(method, url: URL, **kwargs):
            if url.host == "test-storage.invalid":
                url = server.make_url(url.path)
            return original_request(method, url, **kwargs)

        monkeypatch.setattr(session, "request", route_request)
        client = api.DrimeClient(session, "test-token")
        parent = await client.ensure_folder("Home Assistant")
        folder = await client.ensure_folder("backups_test", parent.id)
        assert await client.ensure_folder("backups_test", parent.id) == folder
        entry = SimpleNamespace(
            runtime_data=client,
            options={},
            session=session,
            server=server,
            data={"folder_id": folder.id},
            title="Drime Backup",
            async_start_reauth=Mock(),
        )
        yield drime, DrimeBackupAgent(Mock(), entry), entry


def agent_backup(size: int) -> AgentBackup:
    return AgentBackup(
        addons=[],
        backup_id="backup123",
        date="2026-12-07T12:00:00+00:00",
        database_included=False,
        extra_metadata={},
        folders=[],
        homeassistant_included=True,
        homeassistant_version="2026.12.0",
        name="Home Assistant test",
        protected=True,
        size=size,
    )


async def upload(
    agent: DrimeBackupAgent, payload: bytes, estimate: int | None = None
) -> list[int]:
    progress = []

    async def stream() -> AsyncIterator[bytes]:
        for start in range(0, len(payload), 765_432):
            yield payload[start : start + 765_432]

    async def open_stream() -> AsyncIterator[bytes]:
        return stream()

    def on_progress(*, bytes_uploaded: int) -> None:
        progress.append(bytes_uploaded)

    await agent.async_upload_backup(
        open_stream=open_stream,
        backup=agent_backup(len(payload) if estimate is None else estimate),
        on_progress=on_progress,
    )
    return progress


@pytest.mark.asyncio
async def test_small_backup_round_trip_and_retention(destination):
    drime, agent, entry = destination
    unrelated = drime.create("photos.tar", entry.data["folder_id"], b"photos")
    payload = b"backup data"
    assert await upload(agent, payload) == [len(payload)]
    assert await upload(agent, payload) == [len(payload)]
    assert await agent.async_list_backups() == [agent_backup(len(payload))]
    stream = await agent.async_download_backup("backup123")
    assert b"".join([chunk async for chunk in stream]) == payload
    await agent.async_delete_backup("backup123")
    assert len(drime.trash_ids) == 2
    assert unrelated["id"] in drime.entries
    assert await agent.async_list_backups() == []
    with pytest.raises(BackupNotFound):
        await agent.async_get_backup("backup123")


@pytest.mark.asyncio
async def test_multipart_stores_actual_size_and_rejects_corruption(destination):
    drime, agent, _ = destination
    payload = b"A" * api.PART_SIZE + b"tail"
    assert await upload(agent, payload, len(payload) + 512) == [
        api.PART_SIZE,
        len(payload),
    ]
    assert await agent.async_get_backup("backup123") == agent_backup(len(payload))
    stream = await agent.async_download_backup("backup123")
    assert b"".join([chunk async for chunk in stream]) == payload
    item, original = next(
        (item, data)
        for item, data in drime.entries.values()
        if item["name"].endswith(".tar")
    )
    drime.entries[item["id"]] = (item, b"B" + original[1:])
    stream = await agent.async_download_backup("backup123")
    with pytest.raises(BackupAgentError, match="SHA-256"):
        _ = [chunk async for chunk in stream]


@pytest.mark.asyncio
async def test_failed_upload_can_be_retried(destination):
    drime, agent, _ = destination
    drime.fail_part = True
    payload = b"A" * api.DIRECT_UPLOAD_LIMIT
    with pytest.raises(BackupAgentError, match="400"):
        await upload(agent, payload)
    assert drime.abort_count == 1
    drime.fail_part = False
    drime.fail_metadata = True
    with pytest.raises(BackupAgentError, match="503"):
        await upload(agent, payload)
    assert await agent.async_list_backups() == []
    drime.fail_metadata = False
    assert await upload(agent, payload) == [len(payload)]
    assert len(drime.trash_ids) == 1
    assert await agent.async_list_backups() == [agent_backup(len(payload))]


@pytest.mark.asyncio
async def test_expired_token_starts_reauth(destination):
    drime, agent, entry = destination
    drime.revoked = True
    with pytest.raises(BackupAgentError, match="Reconnect"):
        await agent.async_list_backups()
    entry.async_start_reauth.assert_called_once()


@pytest.mark.asyncio
async def test_permanent_option_applies_to_explicit_deletion(destination):
    drime, agent, entry = destination
    entry.options["delete_permanently"] = True
    drime.fail_metadata = True
    with pytest.raises(BackupAgentError, match="503"):
        await upload(agent, b"configuration")
    drime.fail_metadata = False
    await upload(agent, b"configuration")
    assert len(drime.trash_ids) == 1
    assert drime.permanent_ids == []
    await agent.async_delete_backup("backup123")
    assert len(drime.permanent_ids) == 2


@pytest.mark.asyncio
async def test_quota_is_treated_as_total_storage(destination):
    _, _, entry = destination
    usage = await entry.runtime_data.get_storage_usage()
    assert (usage.used, usage.remaining, usage.total, usage.state) == (
        96,
        4,
        100,
        "critical",
    )


@pytest_asyncio.fixture
async def hass_location(destination, monkeypatch, tmp_path):
    drime, _, fake_entry = destination
    source = Path(__file__).resolve().parents[1] / "custom_components" / "drime_backup"
    shutil.copytree(source, tmp_path / "custom_components" / "drime_backup")
    hass = HomeAssistant(str(tmp_path))
    hass.config.skip_pip = True
    setup_loader(hass)
    setup_device_registry(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    await load_device_registry(hass, load_empty=True)
    await load_entity_registry(hass, load_empty=True)
    # Run Home Assistant's normal integration loader and backup platform discovery.
    # Starting Home Assistant's HTTP stack is unnecessary for a config entry flow.
    hass.config.components.add("backup")
    hass.config.components.add("my")
    await setup_application_credentials(hass, {})
    hass.config.components.add("application_credentials")
    manager = BackupManager(hass, Mock())
    await manager.load_platforms()
    monkeypatch.setattr(
        "custom_components.drime_backup.async_get_clientsession",
        lambda hass: fake_entry.session,
    )
    monkeypatch.setattr(
        "custom_components.drime_backup.config_flow.async_get_clientsession",
        lambda hass: fake_entry.session,
    )
    monkeypatch.setattr(
        oauth2, "async_get_clientsession", lambda hass: fake_entry.session
    )
    monkeypatch.setattr(
        application_credentials,
        "async_get_clientsession",
        lambda hass: fake_entry.session,
    )
    monkeypatch.setattr(
        application_credentials,
        "OAUTH_TOKEN_URL",
        str(fake_entry.server.make_url("/oauth/token")),
    )
    monkeypatch.setattr(
        application_credentials,
        "OAUTH_REVOKE_URL",
        str(fake_entry.server.make_url("/oauth/revoke")),
    )
    return hass, manager, drime, fake_entry


async def start_flow(hass, selection):
    flow = await asyncio.wait_for(
        hass.config_entries.flow.async_init(
            "drime_backup", context={"source": SOURCE_USER}
        ),
        timeout=15,
    )
    assert flow["type"] is FlowResultType.MENU
    assert flow["menu_options"] == ["oauth_login", "api_token"]
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": selection}
    )


@pytest.mark.asyncio
async def test_home_assistant_setup_registers_and_unloads_location(hass_location):
    hass, manager, _, fake_entry = hass_location
    flow = await start_flow(hass, "api_token")
    assert flow["type"] is FlowResultType.FORM
    fields = to_field_list(flow["data_schema"], custom_serializer=custom_serializer)
    assert {field["name"] for field in fields} == {"access_token", "folder_name"}
    result = await asyncio.wait_for(
        hass.config_entries.flow.async_configure(
            flow["flow_id"],
            {"access_token": "test-token", "folder_name": "backups_test"},
        ),
        timeout=15,
    )
    await asyncio.wait_for(hass.async_block_till_done(), timeout=15)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    location_id = f"drime_backup.{fake_entry.data['folder_id']}"
    assert isinstance(manager.backup_agents[location_id], DrimeBackupAgent)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await asyncio.wait_for(hass.async_block_till_done(), timeout=15)
    assert location_id not in manager.backup_agents


async def exchange_callback(hass, drime, flow):
    assert flow["type"] is FlowResultType.EXTERNAL_STEP
    url = URL(flow["url"])
    assert url.host == "app.drime.cloud"
    assert url.path == "/oauth/authorize"
    assert url.query["redirect_uri"] == MY_AUTH_CALLBACK_PATH
    assert url.query["scope"] == "files.read files.write folders.write"
    assert url.query["code_challenge_method"] == "S256"
    assert "client_secret" not in url.query
    drime.oauth_challenge = url.query["code_challenge"]
    state = _decode_jwt(hass, url.query["state"])
    assert state["flow_id"] == flow["flow_id"]
    step = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": "consent-code", "state": state}
    )
    assert step["type"] is FlowResultType.EXTERNAL_STEP_DONE
    return await hass.config_entries.flow.async_configure(flow["flow_id"])


@pytest.mark.asyncio
async def test_oauth_sign_in_rotates_tokens_and_keeps_api_token_working(hass_location):
    hass, manager, drime, fake_entry = hass_location
    api_flow = await start_flow(hass, "api_token")
    api_result = await hass.config_entries.flow.async_configure(
        api_flow["flow_id"],
        {"access_token": "test-token", "folder_name": "backups_test"},
    )
    missing = await start_flow(hass, "oauth_login")
    assert missing["type"] is FlowResultType.ABORT
    assert missing["reason"] == "missing_credentials"
    await async_import_client_credential(
        hass, "drime_backup", ClientCredential("test-client-id", "test-client-secret")
    )
    drime.app_folder = drime.create("Home Assistant Backups", None, b"", "folder")
    step = await start_flow(hass, "oauth_login")
    # HTTP requests with a single credential skip this picker. The flow API lacks an HTTP request context.
    assert step["step_id"] == "pick_implementation"
    auth_step = await hass.config_entries.flow.async_configure(
        step["flow_id"], {"implementation": "drime_backup"}
    )
    folder_step = await exchange_callback(hass, drime, auth_step)
    assert folder_step["step_id"] == "oauth_folder"
    result = await hass.config_entries.flow.async_configure(
        folder_step["flow_id"], {"folder_name": "backups_oauth"}
    )
    await asyncio.wait_for(hass.async_block_till_done(), timeout=15)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert (
        drime.entries[entry.data["folder_id"]][0]["parent_id"] == drime.app_folder["id"]
    )
    agent = manager.backup_agents[f"drime_backup.{entry.data['folder_id']}"]
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "token": {**entry.data["token"], "expires_at": 0}}
    )
    assert await asyncio.gather(
        agent.async_list_backups(), agent.async_list_backups()
    ) == [[], []]
    assert drime.refresh_count == 1
    assert "Bearer rotated-access" in drime.oauth_api_tokens
    assert entry.data["token"]["refresh_token"] == "rotated-refresh"
    assert await upload(agent, b"OAuth backup content") == [20]
    assert api_result["result"].state is ConfigEntryState.LOADED
    assert (
        await manager.backup_agents[
            f"drime_backup.{fake_entry.data['folder_id']}"
        ].async_list_backups()
        == []
    )

    drime.app_folder = drime.create("Different app folder", None, b"", "folder")
    reauth = await hass.config_entries.flow.async_init(
        "drime_backup",
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    assert reauth["step_id"] == "oauth_reauth"
    auth_step = await hass.config_entries.flow.async_configure(reauth["flow_id"], {})
    rejected = await exchange_callback(hass, drime, auth_step)
    assert rejected["reason"] == "oauth_wrong_folder"
    assert entry.data["token"]["refresh_token"] == "rotated-refresh"
    assert await hass.config_entries.async_remove(entry.entry_id) == {
        "require_restart": False
    }
    assert drime.revoke_count == 1
