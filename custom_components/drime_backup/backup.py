"""Home Assistant backup agent backed by Drime storage."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    BackupNotFound,
    OnProgressCallback,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.async_ import gather_with_limited_concurrency

from . import DrimeConfigEntry
from .api import (
    DIRECT_UPLOAD_LIMIT,
    MAX_PARTS,
    PART_SIZE,
    DrimeError,
    DriveEntry,
    EntryMissing,
    InvalidToken,
)
from .const import CONF_DELETE_PERMANENTLY, CONF_FOLDER_ID, DATA_LISTENERS, DOMAIN

_LOGGER = logging.getLogger(__name__)
_METADATA_SUFFIX = ".metadata.json"
_METADATA_LIMIT = 1024**2
_DOWNLOAD_CHUNK_SIZE = 256 * 1024
_STEM_PATTERN = re.compile(r"ha-(?:id-[A-Za-z0-9_-]{1,80}|hash-[a-f0-9]{64})")


async def async_get_backup_agents(hass: HomeAssistant) -> list[BackupAgent]:
    """Return one destination for each loaded Drime config entry."""
    return [
        DrimeBackupAgent(hass, entry)
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
    ]


@callback
def async_register_backup_agents_listener(
    hass: HomeAssistant, *, listener: Callable[[], None], **kwargs: Any
) -> Callable[[], None]:
    """Register with the backup manager for location changes."""
    listeners = hass.data.setdefault(DATA_LISTENERS, [])
    listeners.append(listener)

    @callback
    def remove_listener() -> None:
        listeners.remove(listener)

    return remove_listener


def _stem(backup_id: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", backup_id):
        return f"ha-id-{backup_id}"
    return f"ha-hash-{sha256(backup_id.encode()).hexdigest()}"


async def _rechunk(stream: AsyncIterator[bytes], size: int) -> AsyncIterator[bytes]:
    pending = bytearray()
    async for chunk in stream:
        view = memoryview(chunk)
        while view:
            take = min(size - len(pending), len(view))
            pending.extend(view[:take])
            view = view[take:]
            if len(pending) == size:
                yield bytes(pending)
                pending.clear()
    if pending:
        yield bytes(pending)


@dataclass(frozen=True, slots=True)
class StoredBackup:
    """The archive and integrity data published by its metadata file."""

    metadata: AgentBackup
    archive: DriveEntry
    digest: str


class DrimeBackupAgent(BackupAgent):
    """Store and retrieve Home Assistant archives in a dedicated Drime folder."""

    domain = DOMAIN

    def __init__(self, hass: HomeAssistant, entry: DrimeConfigEntry) -> None:
        self.name = entry.title
        self.unique_id = str(entry.data[CONF_FOLDER_ID])
        self._folder_id = entry.data[CONF_FOLDER_ID]
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data
        self._lock = asyncio.Lock()

    @contextmanager
    def _backup_errors(self, backup_id: str | None = None) -> Iterator[None]:
        try:
            yield
        except InvalidToken as err:
            self._entry.async_start_reauth(self._hass)
            raise BackupAgentError("Reconnect Drime Backup in Home Assistant.") from err
        except EntryMissing as err:
            if backup_id is not None:
                raise BackupNotFound(
                    f"Drime backup {backup_id} was not found."
                ) from err
            raise BackupAgentError(str(err)) from err
        except DrimeError as err:
            raise BackupAgentError(str(err)) from err

    async def _read_metadata(
        self, item: DriveEntry, archives: dict[int, DriveEntry]
    ) -> StoredBackup | None:
        try:
            async with self._client.download(item) as response:
                data = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    data.extend(chunk)
                    if len(data) > _METADATA_LIMIT:
                        raise ValueError("metadata too large")
            record = json.loads(data)
            if record["version"] != 1:
                raise ValueError("unsupported metadata version")
            metadata = AgentBackup.from_dict(record["backup"])
            filename = _stem(metadata.backup_id)
            archive = archives.get(record["archive_id"])
            if item.name != f"{filename}{_METADATA_SUFFIX}" or not re.fullmatch(
                r"[a-f0-9]{64}", record["sha256"]
            ):
                raise ValueError("invalid backup identity or checksum")
            if (
                archive is None
                or archive.name != f"{filename}.tar"
                or archive.size != metadata.size
            ):
                return None
        except EntryMissing:
            return None
        except (KeyError, TypeError, ValueError, AttributeError):
            _LOGGER.warning(
                "Skipping invalid Drime backup metadata in entry %s", item.id
            )
            return None
        return StoredBackup(metadata, archive, record["sha256"])

    async def _list(self, backup_id: str | None = None) -> dict[str, StoredBackup]:
        entries = await self._client.list_entries(self._folder_id)
        target = _stem(backup_id) if backup_id is not None else None
        archives = {
            item.id: item
            for item in entries
            if not item.is_folder and item.name.endswith(".tar")
        }
        archive_names = {item.name for item in archives.values()}
        metadata = []
        for item in entries:
            if item.is_folder or not item.name.endswith(_METADATA_SUFFIX):
                continue
            stem = item.name.removesuffix(_METADATA_SUFFIX)
            if (
                stem == target if target is not None else _STEM_PATTERN.fullmatch(stem)
            ) and f"{stem}.tar" in archive_names:
                metadata.append(item)
        records = await gather_with_limited_concurrency(
            5, *(self._read_metadata(item, archives) for item in metadata)
        )
        return {
            record.metadata.backup_id: record
            for record in records
            if record is not None
        }

    async def _find(self, backup_id: str) -> StoredBackup:
        if record := (await self._list(backup_id)).get(backup_id):
            return record
        raise BackupNotFound(f"Drime backup {backup_id} was not found.")

    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """Return the complete backups in the configured Drime folder."""
        with self._backup_errors():
            return [record.metadata for record in (await self._list()).values()]

    async def async_get_backup(self, backup_id: str, **kwargs: Any) -> AgentBackup:
        """Return a backup's metadata for Home Assistant."""
        with self._backup_errors(backup_id):
            return (await self._find(backup_id)).metadata

    async def async_download_backup(
        self, backup_id: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        """Download an archive and verify its size and SHA-256."""
        with self._backup_errors(backup_id):
            record = await self._find(backup_id)

        async def stream() -> AsyncIterator[bytes]:
            digest = sha256()
            size = 0
            with self._backup_errors(backup_id):
                async with self._client.download(record.archive) as response:
                    async for chunk in response.content.iter_chunked(
                        _DOWNLOAD_CHUNK_SIZE
                    ):
                        digest.update(chunk)
                        size += len(chunk)
                        yield chunk
            if size != record.metadata.size or digest.hexdigest() != record.digest:
                raise BackupAgentError(
                    "The Drime archive failed its size or SHA-256 check."
                )

        return stream()

    async def _delete_files(self, backup_id: str, *, permanently: bool = False) -> bool:
        stem = _stem(backup_id)
        names = {f"{stem}.tar", f"{stem}{_METADATA_SUFFIX}"}
        matching = [
            item
            for item in await self._client.list_entries(self._folder_id)
            if not item.is_folder and item.name in names
        ]
        # Trash the archive first so a partial deletion cannot advertise an unavailable backup.
        for item in sorted(matching, key=lambda item: not item.name.endswith(".tar")):
            await self._client.delete(item, permanently=permanently)
        return bool(matching)

    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        """Delete the archive and its metadata according to the entry options."""
        with self._backup_errors(backup_id):
            async with self._lock:
                if not await self._delete_files(
                    backup_id,
                    permanently=self._entry.options.get(CONF_DELETE_PERMANENTLY, False),
                ):
                    raise BackupNotFound(f"Drime backup {backup_id} was not found.")

    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        on_progress: OnProgressCallback,
        **kwargs: Any,
    ) -> None:
        """Store an archive and commit it with a metadata file."""
        backup_id = backup.backup_id
        with self._backup_errors():
            async with self._lock:
                if existing := (await self._list(backup_id)).get(backup_id):
                    if existing.metadata.protected == backup.protected:
                        on_progress(bytes_uploaded=existing.metadata.size)
                        return
                    raise DrimeError(
                        "A Drime copy already exists with different encryption settings"
                    )

                # Reconcile files left by an interrupted upload before starting again.
                await self._delete_files(backup_id)
                stem = _stem(backup_id)
                name = f"{stem}.tar"
                # Home Assistant can report a size estimate when encryption changes in flight.
                chunk_size = max(PART_SIZE, (backup.size + MAX_PARTS - 1) // MAX_PARTS)
                chunks = _rechunk(await open_stream(), chunk_size)
                first = await anext(chunks, b"")
                if not first:
                    raise DrimeError("Home Assistant produced an empty backup archive")

                digest = sha256(first)
                size = len(first)
                if size < DIRECT_UPLOAD_LIMIT:
                    archive = await self._client.upload_small(
                        self._folder_id, name, first, "application/x-tar"
                    )
                    on_progress(bytes_uploaded=size)
                else:

                    async def measured_chunks() -> AsyncIterator[bytes]:
                        nonlocal size
                        yield first
                        async for chunk in chunks:
                            size += len(chunk)
                            digest.update(chunk)
                            yield chunk

                    archive = await self._client.upload_multipart(
                        self._folder_id,
                        name,
                        max(backup.size, size),
                        measured_chunks(),
                        lambda uploaded: on_progress(bytes_uploaded=uploaded),
                    )

                if (
                    archive.name != name
                    or archive.size != size
                    or archive.parent_id != self._folder_id
                ):
                    raise DrimeError(
                        "Drime saved the archive with unexpected file details"
                    )
                record = json.dumps(
                    {
                        "version": 1,
                        "backup": replace(backup, size=size).as_dict(),
                        "archive_id": archive.id,
                        "sha256": digest.hexdigest(),
                    },
                    allow_nan=False,
                ).encode()
                if len(record) > _METADATA_LIMIT:
                    raise DrimeError(
                        "Home Assistant produced backup metadata that is too large"
                    )
                metadata = await self._client.upload_small(
                    self._folder_id,
                    f"{stem}{_METADATA_SUFFIX}",
                    record,
                    "application/json",
                )
                if (
                    metadata.name != f"{stem}{_METADATA_SUFFIX}"
                    or metadata.parent_id != self._folder_id
                    or metadata.size != len(record)
                ):
                    raise DrimeError(
                        "Drime saved the backup metadata with unexpected file details"
                    )
