"""Asynchronous client for the Drime personal workspace API."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Self
from urllib.parse import quote

from aiohttp import (
    ClientError,
    ClientResponse,
    ClientSession,
    ClientTimeout,
    ContentTypeError,
    FormData,
)
from yarl import URL

API_URL = URL("https://app.drime.cloud/api/v1/")
REQUEST_TIMEOUT = ClientTimeout(total=60, connect=15)
DOWNLOAD_TIMEOUT = ClientTimeout(total=None, connect=15, sock_read=90)
PART_TIMEOUT = ClientTimeout(total=300, connect=15)
DIRECT_UPLOAD_LIMIT = 5 * 1024**2
PART_SIZE = 8 * 1024**2
MAX_PARTS = 10_000
RETRYABLE = {408, 429, 500, 502, 503, 504}


class DrimeError(Exception):
    """A Drime API operation failed."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class InvalidToken(DrimeError):
    """Drime rejected the access token."""


class PermissionDenied(DrimeError):
    """The token lacks permissions for a Drime operation."""


class EntryMissing(DrimeError):
    """Drime could not find an entry."""


class InvalidFolder(DrimeError):
    """The selected folder is missing or ambiguous."""


class ConnectionFailed(DrimeError):
    """The network request to Drime failed."""


@dataclass(frozen=True, slots=True)
class DriveEntry:
    """A file or folder in the personal workspace."""

    id: int
    name: str
    is_folder: bool
    hash: str
    size: int
    parent_id: int | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        try:
            name, kind = data["name"], data["type"]
            if not isinstance(name, str) or not isinstance(kind, str):
                raise ValueError("missing name or type")
            parent_id = data.get("parent_id")
            return cls(
                id=int(data["id"]),
                name=name,
                is_folder=kind == "folder",
                hash=data.get("hash") or "",
                size=int(data.get("file_size") or 0),
                parent_id=None if parent_id in (None, "") else int(parent_id),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise DrimeError("Drime returned an invalid file entry") from err


@dataclass(frozen=True, slots=True)
class StorageUsage:
    """Personal workspace quota in bytes."""

    used: int
    total: int

    @property
    def remaining(self) -> int:
        """Return remaining space, including when the account is over quota."""
        return max(0, self.total - self.used)

    @property
    def state(self) -> str:
        """Return the state of the account's storage quota."""
        if self.remaining == 0:
            return "full"
        percent = self.remaining / self.total
        if percent <= 0.05:
            return "critical"
        if percent <= 0.10:
            return "low"
        return "normal"


class DrimeClient:
    """Talk to Drime using either a personal or a renewable access token."""

    def __init__(
        self, session: ClientSession, token: str | Callable[[], Awaitable[str]]
    ) -> None:
        self._session = session
        self._token = token

    @asynccontextmanager
    async def _response(
        self,
        method: str,
        url: URL,
        *,
        timeout: ClientTimeout = REQUEST_TIMEOUT,
        allow_redirect_status: bool = False,
        send_token: bool = True,
        **kwargs: Any,
    ) -> AsyncIterator[ClientResponse]:
        authenticated = send_token and url.origin() == API_URL.origin()
        try:
            headers = {}
            if authenticated:
                token = (
                    self._token if isinstance(self._token, str) else await self._token()
                )
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                }
            async with self._session.request(
                method,
                url,
                allow_redirects=False,
                headers=headers,
                timeout=timeout,
                **kwargs,
            ) as response:
                status = response.status
                if status == HTTPStatus.UNAUTHORIZED and authenticated:
                    raise InvalidToken("Drime rejected the access token", status)
                if status == HTTPStatus.FORBIDDEN and authenticated:
                    raise PermissionDenied(
                        "Drime denied access to this operation", status
                    )
                if status == HTTPStatus.NOT_FOUND:
                    raise EntryMissing(
                        "Drime could not find the requested entry", status
                    )
                if status >= 400 or (300 <= status < 400 and not allow_redirect_status):
                    raise DrimeError(f"Drime returned HTTP {status}", status)
                yield response
        except (ClientError, TimeoutError):
            # Discard request URLs from errors because they can contain storage signatures.
            raise ConnectionFailed("The Drime request failed or timed out") from None

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        async with self._response(method, API_URL / path, **kwargs) as response:
            try:
                body = await response.json()
            except (ContentTypeError, ValueError):
                raise DrimeError("Drime returned invalid JSON") from None
        if not isinstance(body, dict) or body.get("status") == "error":
            raise DrimeError("Drime did not complete the requested operation")
        return body

    async def list_entries(self, folder_id: int | None = None) -> list[DriveEntry]:
        """List all pages in one folder. The default is the personal drive root."""
        params = {"workspaceId": "0", "perPage": "100"}
        if folder_id is not None:
            params["folderId"] = str(folder_id)
        page = 1
        entries = []
        while True:
            body = await self._json(
                "GET", "drive/file-entries", params={**params, "page": str(page)}
            )
            data = body.get("data")
            last_page = body.get("last_page")
            if not isinstance(data, list) or not isinstance(last_page, int):
                raise DrimeError("Drime returned an invalid folder listing")
            entries.extend(
                entry
                for item in data
                if (entry := DriveEntry.from_dict(item)).parent_id == folder_id
            )
            if page >= last_page:
                return entries
            page += 1

    async def get_folder(self, folder_id: int) -> DriveEntry:
        """Check that the token can still access the configured folder."""
        body = await self._json("GET", f"file-entries/{folder_id}/model")
        data = body.get("fileEntry") or {}
        entry = DriveEntry.from_dict(data)
        if (
            not entry.is_folder
            or entry.id != folder_id
            or data.get("deleted_at")
            or data.get("is_deleted")
        ):
            raise InvalidFolder("The Drime backup folder could not be found")
        return entry

    async def get_application_folder(self) -> DriveEntry | None:
        """Resolve the application folder provisioned by Drime during OAuth consent."""
        body = await self._json("GET", "drive/app-folder")
        if (folder := body.get("app_folder")) is None:
            return None
        entry = DriveEntry.from_dict(folder)
        if not entry.is_folder:
            raise InvalidFolder("Drime returned an invalid application folder")
        return entry

    async def ensure_folder(
        self, name: str, parent_id: int | None = None
    ) -> DriveEntry:
        """Find or create a uniquely named child folder."""
        matching = [
            entry for entry in await self.list_entries(parent_id) if entry.name == name
        ]
        if matching:
            if len(matching) != 1 or not matching[0].is_folder:
                raise InvalidFolder(
                    "The name matches multiple entries or a file in Drime"
                )
            return matching[0]
        body = await self._json(
            "POST",
            "folders",
            params={"workspaceId": "0"},
            json={"name": name, "parentId": parent_id},
        )
        folder = DriveEntry.from_dict(body.get("folder", {}))
        if not folder.is_folder or folder.name != name or folder.parent_id != parent_id:
            raise InvalidFolder("Drime returned an unexpected folder")
        return folder

    @asynccontextmanager
    async def download(self, entry: DriveEntry) -> AsyncIterator[ClientResponse]:
        """Open a streaming download. Forward the token only to Drime."""
        if not entry.hash:
            raise DrimeError("Drime did not provide the file's download identifier")
        url = API_URL.join(
            URL(f"file-entries/download/{quote(entry.hash, safe='')}", encoded=True)
        )
        for _ in range(6):
            async with self._response(
                "GET", url, timeout=DOWNLOAD_TIMEOUT, allow_redirect_status=True
            ) as response:
                if response.status < 300:
                    yield response
                    return
                if not (location := response.headers.get("Location")):
                    break
                url = url.join(URL(location, encoded=True))
                if url.scheme != "https" or not url.host or url.user is not None:
                    break
        raise DrimeError("Drime returned an invalid download redirect")

    async def rename_folder(self, folder_id: int, name: str) -> None:
        """Rename the selected folder in place."""
        folder = await self.get_folder(folder_id)
        if any(
            item.id != folder_id and item.name == name
            for item in await self.list_entries(folder.parent_id)
        ):
            raise InvalidFolder("Another Drime entry already uses this name")
        await self._json("PUT", f"file-entries/{folder_id}", json={"name": name})

    async def get_storage_usage(self) -> StorageUsage:
        """Read account storage usage with the optional Analytics permission."""
        body = await self._json("GET", "user/space-usage", params={"workspaceId": "0"})
        try:
            # Drime's available field is the quota ceiling, as used by its rclone backend.
            used, total = int(body["used"]), int(body["available"])
            if used < 0 or total < 0:
                raise ValueError("negative quota")
        except (KeyError, TypeError, ValueError) as err:
            raise DrimeError("Drime returned invalid storage usage") from err
        return StorageUsage(used=used, total=total)

    async def delete(self, entry: DriveEntry, *, permanently: bool = False) -> None:
        """Delete one file, moving it to Drime Trash by default."""
        try:
            body = await self._json(
                "POST",
                "file-entries/delete",
                json={"entryIds": [entry.id], "deleteForever": permanently},
            )
        except DrimeError as err:
            if err.status in {404, 422}:
                try:
                    result = await self._json("GET", f"file-entries/{entry.id}/model")
                except EntryMissing:
                    return
                data = result.get("fileEntry", {})
                if not permanently and (
                    data.get("deleted_at") or data.get("is_deleted")
                ):
                    return
            raise
        if body.get("errors"):
            raise DrimeError("Drime could not delete the backup file")

    async def upload_small(
        self, folder_id: int, name: str, content: bytes, mime: str
    ) -> DriveEntry:
        """Upload a small file with Drime's direct upload API."""
        form = FormData()
        form.add_field("parentId", str(folder_id))
        form.add_field("relativePath", name)
        form.add_field("workspaceId", "0")
        form.add_field("file", content, filename=name, content_type=mime)
        result = await self._json("POST", "uploads", data=form)
        return DriveEntry.from_dict(result.get("fileEntry", {}))

    async def upload_multipart(
        self,
        folder_id: int,
        name: str,
        size_hint: int,
        chunks: AsyncIterator[bytes],
        on_progress: Callable[[int], None],
    ) -> DriveEntry:
        """Upload a large archive in parts and register its actual size."""
        mime = "application/x-tar"
        upload = await self._json(
            "POST",
            "s3/multipart/create",
            json={
                "filename": name,
                "mime": mime,
                "size": size_hint,
                "extension": "tar",
                "parentId": folder_id,
                "relativePath": name,
                "workspaceId": 0,
            },
        )
        key, upload_id = upload.get("key"), upload.get("uploadId")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(upload_id, str)
            or not upload_id
        ):
            raise DrimeError("Drime did not provide a multipart upload identifier")
        upload_ref = {"key": key, "uploadId": upload_id}
        parts = []
        size = 0
        try:
            async for chunk in chunks:
                number = len(parts) + 1
                if number > MAX_PARTS:
                    raise DrimeError("The backup exceeded Drime's multipart part limit")
                signed = await self._json(
                    "POST",
                    "s3/multipart/batch-sign-part-urls",
                    json={**upload_ref, "partNumbers": [number]},
                )
                urls = signed.get("urls", [])
                if (
                    not urls
                    or urls[0].get("partNumber") != number
                    or not urls[0].get("url")
                ):
                    raise DrimeError("Drime did not sign the requested upload part")
                etag = await self._put_part(URL(urls[0]["url"], encoded=True), chunk)
                parts.append({"PartNumber": number, "ETag": etag})
                size += len(chunk)
                on_progress(size)
            await self._json(
                "POST", "s3/multipart/complete", json={**upload_ref, "parts": parts}
            )
        except (Exception, asyncio.CancelledError):
            with suppress(DrimeError):
                await self._json("POST", "s3/multipart/abort", json=upload_ref)
            raise

        result = await self._json(
            "POST",
            "s3/entries",
            json={
                "clientName": name,
                "clientMime": mime,
                "clientExtension": "tar",
                "filename": key.rsplit("/", 1)[-1],
                "size": size,
                "parentId": folder_id,
                "relativePath": name,
                "workspaceId": 0,
            },
        )
        return DriveEntry.from_dict(result.get("fileEntry", {}))

    async def _put_part(self, url: URL, chunk: bytes) -> str:
        if url.scheme != "https" or not url.host or url.user is not None:
            raise DrimeError("Drime returned an invalid signed upload URL")
        for attempt in range(3):
            try:
                async with self._response(
                    "PUT", url, data=chunk, timeout=PART_TIMEOUT, send_token=False
                ) as response:
                    if etag := response.headers.get("ETag"):
                        return etag
                    raise DrimeError("Storage did not acknowledge the upload part")
            except DrimeError as err:
                if attempt == 2 or not (
                    isinstance(err, ConnectionFailed) or err.status in RETRYABLE
                ):
                    raise
                await asyncio.sleep(2**attempt)
        raise AssertionError("Unreachable upload retry state")
