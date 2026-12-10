"""Diagnostic entities for the Drime Backup service."""

from dataclasses import dataclass
from datetime import timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from . import _LOGGER, DrimeConfigEntry
from .api import DrimeError, InvalidToken, PermissionDenied, StorageUsage
from .const import CONF_FOLDER_ID, DOMAIN


@dataclass(frozen=True, slots=True)
class DriveStatus:
    """The location's connectivity and optional account usage."""

    hash: str
    storage: StorageUsage | None
    storage_access_required: bool = False


class DrimeCoordinator(DataUpdateCoordinator[DriveStatus]):
    """Poll the backup location and account quota independently."""

    def __init__(self, hass: HomeAssistant, entry: DrimeConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(minutes=15),
        )
        self._entry = entry

    async def _async_update_data(self) -> DriveStatus:
        client = self._entry.runtime_data
        try:
            folder = await client.get_folder(self._entry.data[CONF_FOLDER_ID])
            usage = None
            try:
                usage = await client.get_storage_usage()
            except PermissionDenied:
                return DriveStatus(folder.hash, None, storage_access_required=True)
            except InvalidToken:
                raise
            except DrimeError:
                _LOGGER.debug("Drime quota unavailable; will retry on the next poll")
        except InvalidToken as err:
            self._entry.async_start_reauth(self.hass)
            raise UpdateFailed("Drime authorization expired") from err
        except DrimeError as err:
            raise UpdateFailed(str(err)) from err
        return DriveStatus(folder.hash, usage)


STORAGE_ENTITIES = tuple(
    SensorEntityDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=2,
        entity_registry_enabled_default=key != "total",
    )
    for key in ("used", "remaining", "total")
)
DRIVE_STATE = SensorEntityDescription(
    key="drive_state",
    translation_key="drive_state",
    entity_category=EntityCategory.DIAGNOSTIC,
    device_class=SensorDeviceClass.ENUM,
    options=[
        "connected",
        "storage_access_required",
        "normal",
        "low",
        "critical",
        "full",
    ],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DrimeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a service page and storage diagnostics."""
    coordinator = DrimeCoordinator(hass, entry)
    await coordinator.async_refresh()
    folder_hash = coordinator.data.hash if coordinator.data else ""
    url = (
        f"https://app.drime.cloud/drive/folders/{folder_hash}"
        if folder_hash
        else "https://app.drime.cloud/drive"
    )
    device = DeviceInfo(
        identifiers={(DOMAIN, str(entry.data[CONF_FOLDER_ID]))},
        entry_type=DeviceEntryType.SERVICE,
        name=entry.title,
        manufacturer="Drime",
        model="Cloud backup",
        configuration_url=url,
    )
    async_add_entities(
        DrimeSensor(coordinator, device, description)
        for description in (DRIVE_STATE, *STORAGE_ENTITIES)
    )


class DrimeSensor(CoordinatorEntity[DrimeCoordinator], SensorEntity):
    """Present one diagnostic on the Drime service."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DrimeCoordinator,
        device: DeviceInfo,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_device_info = device
        self._attr_unique_id = (
            f"{coordinator.config_entry.data[CONF_FOLDER_ID]}_{description.key}"
        )

    @property
    def available(self) -> bool:
        """Report quota sensors as unavailable when Analytics access is missing."""
        return super().available and (
            self.entity_description.key == "drive_state"
            or self.coordinator.data.storage is not None
        )

    @property
    def native_value(self) -> str | int | None:
        """Return the measured value or folder connection state."""
        storage = self.coordinator.data.storage if self.coordinator.data else None
        key = self.entity_description.key
        if key == "drive_state":
            if self.coordinator.data and self.coordinator.data.storage_access_required:
                return "storage_access_required"
            return storage.state if storage else "connected"
        if storage:
            return {
                "used": storage.used,
                "total": storage.total,
                "remaining": storage.remaining,
            }[key]
        return None
