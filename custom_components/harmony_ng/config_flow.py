"""Config flow for Harmony-NG: discovery, manual setup, auth, reauth, reconfigure, options."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any, Final

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_DEFAULT_ACTIVITY,
    CONF_DELAY_SECS,
    CONF_EXPORT,
    CONF_STATE_ENTITIES,
    CONF_TOKEN,
    DEFAULT_DELAY_SECS,
    DEFAULT_PORT,
    DOMAIN,
    PREVIOUS_ACTIVITY,
    TXT_API,
    TXT_AUTH,
    TXT_ID,
    TXT_NAME,
)
from .export import EXPORT_DOMAINS, MAX_FRAME, Catalog
from .preview import describe_export
from .pyharmonyng import (
    CAP_DEVICE_STATE_REPORTS,
    CAP_HA_BRIDGE,
    CAP_HA_CLIMATE,
    MIN_API_VERSION,
    Device,
    HarmonyNgApiError,
    HarmonyNgAuthError,
    HarmonyNgClient,
    HarmonyNgConnectionError,
    HarmonyNgError,
    HarmonyNgUnsupportedError,
    HubStatus,
)

if TYPE_CHECKING:
    from . import HarmonyNgData

_LOGGER = logging.getLogger(__name__)

ERROR_CANNOT_CONNECT = "cannot_connect"
ERROR_INVALID_AUTH = "invalid_auth"
ERROR_AUTH_REQUIRED = "auth_required"
ERROR_NOT_HARMONY_NG = "not_harmony_ng"
ERROR_UNSUPPORTED_FIRMWARE = "unsupported_firmware"
ERROR_HUB_MISMATCH = "hub_mismatch"

USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): cv.string,
        probatio.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
    }
)
TOKEN_SCHEMA = probatio.Schema({probatio.Required(CONF_TOKEN): cv.string})


class ProbeError(Exception):
    """A probe failed with a flow error code."""

    def __init__(self, code: str) -> None:
        """Keep the error code shown in the form."""
        super().__init__(code)
        self.code = code


async def async_probe(flow: ConfigFlow, host: str, port: int, token: str | None) -> HubStatus:
    """Read the Hub's status over REST, mapping library errors to flow error codes."""
    client = HarmonyNgClient(host, async_get_clientsession(flow.hass), port=port, token=token)
    try:
        return await client.get_status()
    except HarmonyNgAuthError as err:
        raise ProbeError(ERROR_INVALID_AUTH if token else ERROR_AUTH_REQUIRED) from err
    except HarmonyNgUnsupportedError as err:
        code = ERROR_NOT_HARMONY_NG if "hub_id" in str(err) else ERROR_UNSUPPORTED_FIRMWARE
        raise ProbeError(code) from err
    except (HarmonyNgConnectionError, HarmonyNgApiError) as err:
        raise ProbeError(ERROR_CANNOT_CONNECT) from err


class HarmonyNgConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow for a Hub."""

    VERSION = 1
    # 1.2: the MQTT transport is gone; async_migrate_entry drops its keys
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Start with nothing known about the Hub."""
        self._host = ""
        self._port: int = DEFAULT_PORT
        self._token: str | None = None
        self._name: str | None = None
        self._auth_required = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HarmonyNgOptionsFlow:
        """Return the options flow."""
        return HarmonyNgOptionsFlow()

    # Manual setup

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host and port, then probe the Hub."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST]
            self._port = user_input[CONF_PORT]
            try:
                status = await async_probe(self, self._host, self._port, None)
            except ProbeError as err:
                if err.code == ERROR_AUTH_REQUIRED:
                    return await self.async_step_auth()
                errors["base"] = err.code
            else:
                return await self._async_probed(status)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    # Discovery

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Handle a Hub found through mDNS."""
        properties = discovery_info.properties
        hub_id = properties.get(TXT_ID)
        if not hub_id:
            return self.async_abort(reason=ERROR_NOT_HARMONY_NG)
        if _txt_int(properties.get(TXT_API)) < MIN_API_VERSION:
            return self.async_abort(reason=ERROR_UNSUPPORTED_FIRMWARE)
        self._host = discovery_info.host
        self._port = discovery_info.port or DEFAULT_PORT
        self._name = properties.get(TXT_NAME) or discovery_info.name.split(".")[0]
        self._auth_required = properties.get(TXT_AUTH) == "1"
        await self.async_set_unique_id(hub_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user confirm the discovered Hub."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if self._auth_required:
                return await self.async_step_auth()
            try:
                status = await async_probe(self, self._host, self._port, None)
            except ProbeError as err:
                if err.code == ERROR_AUTH_REQUIRED:
                    return await self.async_step_auth()
                errors["base"] = err.code
            else:
                return await self._async_probed(status)
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": self._name or "", "host": self._host},
            errors=errors,
        )

    # Authentication

    async def async_step_auth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a Personal Access Token when the Hub requires one."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._token = user_input[CONF_TOKEN]
            try:
                status = await async_probe(self, self._host, self._port, self._token)
            except ProbeError as err:
                errors["base"] = err.code
            else:
                return await self._async_probed(status)
        return self.async_show_form(step_id="auth", data_schema=TOKEN_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The Hub refused the stored token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token and check it against the same Hub."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            token = user_input[CONF_TOKEN]
            try:
                status = await async_probe(
                    self, entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT), token
                )
            except ProbeError as err:
                errors["base"] = err.code
            else:
                if status.hub_id != entry.unique_id:
                    errors["base"] = ERROR_HUB_MISMATCH
                else:
                    return self.async_update_reload_and_abort(
                        entry, data_updates={CONF_TOKEN: token}
                    )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=TOKEN_SCHEMA,
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    # Entry

    async def _async_probed(self, status: HubStatus) -> ConfigFlowResult:
        """The Hub answered over REST; make sure it is new, then create the entry."""
        await self.async_set_unique_id(status.hub_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
        return self.async_create_entry(
            title=self._name or status.hub_name,
            data={CONF_HOST: self._host, CONF_PORT: self._port, CONF_TOKEN: self._token},
        )

    # Reconfiguration

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host, port or token; the Hub id must stay the same."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            token = user_input.get(CONF_TOKEN) or None
            try:
                status = await async_probe(
                    self, user_input[CONF_HOST], user_input[CONF_PORT], token
                )
            except ProbeError as err:
                errors["base"] = ERROR_INVALID_AUTH if err.code == ERROR_AUTH_REQUIRED else err.code
            else:
                if status.hub_id != entry.unique_id:
                    errors["base"] = ERROR_HUB_MISMATCH
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_PORT: user_input[CONF_PORT],
                            CONF_TOKEN: token,
                        },
                    )
        schema = probatio.Schema(
            {
                # An entry migrated without a host is reconfigured from here
                probatio.Required(CONF_HOST, default=entry.data.get(CONF_HOST) or ""): cv.string,
                probatio.Required(
                    CONF_PORT, default=entry.data.get(CONF_PORT, DEFAULT_PORT)
                ): cv.port,
                probatio.Optional(CONF_TOKEN): cv.string,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"name": entry.title},
        )


class HarmonyNgOptionsFlow(OptionsFlowWithReload):
    """The remote's settings, and the entities exported to the Hub.

    The settings reload the entry, as before. The export does not: the bridge sends
    the new catalog on the entry's connection (Harmony-NG docs/API.md section 12).
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer the two steps."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "export", "state"])

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Default activity and inter-command delay, as the core integration offers."""
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(data={**options, **user_input})
        activities = _activity_options(self.config_entry)
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_DEFAULT_ACTIVITY,
                    default=options.get(CONF_DEFAULT_ACTIVITY, PREVIOUS_ACTIVITY),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=activities,
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_DEFAULT_ACTIVITY,
                    )
                ),
                probatio.Required(
                    CONF_DELAY_SECS, default=options.get(CONF_DELAY_SECS, DEFAULT_DELAY_SECS)
                ): probatio.All(probatio.Coerce(float), probatio.Range(min=0, max=10)),
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    def __init__(self) -> None:
        """Start with no export chosen in this flow."""
        super().__init__()
        # The entity ids chosen on the export step, kept for the preview and for a return
        self._chosen: list[str] | None = None
        # What the preview shows: its text, the registry ids and the catalog it describes
        self._preview: str = ""
        self._previewed: list[str] = []
        self._shown: tuple[Any, ...] | None = None

    async def async_step_export(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the entities the Hub gets as devices (API.md 12), then see the preview."""
        entry = self.config_entry
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None or runtime.coordinator.data is None:
            return self.async_abort(reason="not_loaded")
        if not runtime.coordinator.data.has(CAP_HA_BRIDGE):
            return self.async_abort(reason="bridge_firmware_too_old")
        # 12.1: only an admin token, while authentication is on, makes a bridge
        if not entry.data.get(CONF_TOKEN):
            return self.async_abort(reason="bridge_needs_admin")
        try:
            auth = await runtime.coordinator.transport.auth_me()
        except HarmonyNgError:
            return self.async_abort(reason=ERROR_CANNOT_CONNECT)
        if not auth.auth_enabled:
            return self.async_abort(reason="bridge_auth_off")
        if not auth.admin:
            return self.async_abort(reason="bridge_needs_admin")

        registry = er.async_get(self.hass)
        errors: dict[str, str] = {}
        placeholders = {"problems": ""}
        if user_input is not None:
            self._chosen = list(user_input.get(CONF_EXPORT, []))
            check = await _check_export(self.hass, runtime, self._chosen)
            if check.problems or check.catalog is None:
                errors["base"] = "export_refused"
                placeholders["problems"] = "; ".join(check.problems)
            else:
                self._set_preview(runtime, check, check.catalog)
                return await self.async_step_export_preview()
        if self._chosen is not None:
            # Back from the preview: the selection made in this flow
            current = self._chosen
        else:
            current = [
                entity_id
                for registry_id in entry.options.get(CONF_EXPORT, [])
                if (entity_id := er.async_resolve_entity_id(registry, registry_id)) is not None
            ]
        # An older Hub takes no climate entity. One chosen before (the Hub went back to an older
        # version) stays a choice: the form would refuse it, and the preview says it is left out
        domains = [
            domain
            for domain in EXPORT_DOMAINS
            if domain != "climate"
            or runtime.coordinator.data.has(CAP_HA_CLIMATE)
            or any(entity_id.startswith("climate.") for entity_id in current)
        ]
        schema = probatio.Schema(
            {
                # A suggested value, not a default: an emptied field must save no entity
                probatio.Optional(
                    CONF_EXPORT, description={"suggested_value": current}
                ): EntitySelector(EntitySelectorConfig(domain=domains, multiple=True))
            }
        )
        return self.async_show_form(
            step_id="export",
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_export_preview(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what the Hub and the remotes will show; nothing is sent before Save."""
        return self.async_show_menu(
            step_id="export_preview",
            menu_options=["export_save", "export"],
            description_placeholders={"preview": self._preview},
        )

    async def async_step_export_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the previewed export and send its catalog, checked again first."""
        entry = self.config_entry
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None or runtime.coordinator.data is None:
            return self.async_abort(reason="not_loaded")
        # The previewed entities by registry id: an entity id renamed meanwhile is still them
        registry = er.async_get(self.hass)
        chosen = [
            entity_id
            for registry_id in self._previewed
            if (entity_id := er.async_resolve_entity_id(registry, registry_id)) is not None
        ]
        check = await _check_export(self.hass, runtime, chosen)
        if check.problems or check.catalog is None:
            # Something changed while the preview was open: show it on the export step
            return await self.async_step_export({CONF_EXPORT: chosen})
        if _shown(check.catalog) != self._shown:
            # Not what the preview showed (a rename, an area, the Hub's devices): show it again
            self._chosen = chosen
            self._set_preview(runtime, check, check.catalog, changed=True)
            return await self.async_step_export_preview()
        # The export goes to the Hub without a reload of the entry
        self.automatic_reload = False
        runtime.bridge.async_set_export(check.export)
        return self.async_create_entry(data={**entry.options, CONF_EXPORT: check.export})

    def _set_preview(
        self,
        runtime: HarmonyNgData,
        check: ExportCheck,
        catalog: Catalog,
        *,
        changed: bool = False,
    ) -> None:
        """Keep what the preview shows, to save it or to tell that it changed."""
        self._previewed = check.export
        self._shown = _shown(catalog)
        text = _describe(runtime, catalog, check.hub_devices)
        if changed:
            text = f"The export changed while the preview was open: this is the new one.\n\n{text}"
        self._preview = text

    async def async_step_state(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose, per Hub device with the state source `ha`, the entity that reports its state.

        Harmony-NG docs/API.md 13.4: the Hub takes reports for a device whose `stateSource`
        is `ha`; the user sets it on the Hub (its web UI's device editor, or `device-save`).
        """
        entry = self.config_entry
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None or runtime.coordinator.data is None:
            return self.async_abort(reason="not_loaded")
        if not runtime.coordinator.data.has(CAP_DEVICE_STATE_REPORTS):
            return self.async_abort(reason="state_firmware_too_old")
        devices = [
            device
            for device in runtime.coordinator.data.inventory.devices
            if device.state_source == "ha"
        ]
        if not devices:
            return self.async_abort(reason="state_no_device")
        # The field of each device is its name; the Hub does not keep names unique, so a
        # name two devices share takes their ids too
        counts = Counter(device.name for device in devices)
        labels: dict[str, Device] = {}
        for device in devices:
            label = device.name
            if counts[label] > 1 or label in labels:
                label = f"{device.name} ({device.id})"
            labels[label] = device
        registry = er.async_get(self.hass)
        errors: dict[str, str] = {}
        placeholders = {"problems": ""}
        if user_input is not None:
            mapping: dict[str, str] = {}
            problems: list[str] = []
            for label, device in labels.items():
                entity_id = user_input.get(label)
                if not entity_id:
                    continue
                entity = registry.async_get(entity_id)
                if entity is None:
                    problems.append(f"{entity_id} has no unique id")
                elif entity.platform == DOMAIN:
                    problems.append(f"{entity_id} belongs to this integration")
                else:
                    mapping[device.id] = entity.id
            if problems:
                errors["base"] = "state_refused"
                placeholders["problems"] = "; ".join(problems)
            else:
                # The reports start without a reload of the entry
                self.automatic_reload = False
                runtime.reporter.async_set_mapping(mapping)
                return self.async_create_entry(data={**entry.options, CONF_STATE_ENTITIES: mapping})
        current = entry.options.get(CONF_STATE_ENTITIES, {})
        fields: dict[Any, Any] = {}
        for label, device in labels.items():
            entity_id = (
                er.async_resolve_entity_id(registry, current[device.id])
                if device.id in current
                else None
            )
            key = (
                probatio.Optional(label, description={"suggested_value": entity_id})
                if entity_id
                else probatio.Optional(label)
            )
            fields[key] = EntitySelector(EntitySelectorConfig(domain=list(STATE_DOMAINS)))
        return self.async_show_form(
            step_id="state",
            data_schema=probatio.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )


# The entities whose state the reporter maps (report.state_entry); anything with on and off
STATE_DOMAINS: Final = (
    "binary_sensor",
    "climate",
    "cover",
    "fan",
    "input_boolean",
    "light",
    "media_player",
    "remote",
    "switch",
)


@dataclass(frozen=True, slots=True)
class ExportCheck:
    """An export as the Hub would take it, checked before it is shown or saved."""

    export: list[str]
    """The chosen entities' registry ids."""
    problems: list[str]
    """What keeps the Hub from taking it; the export step shows them."""
    catalog: Catalog | None = None
    """The catalog as it would be sent; None when an entity has no registry id or is
    this integration's."""
    hub_devices: tuple[Device, ...] | None = None
    """The Hub's devices, read for this check; None when they could not be read."""


async def _check_export(
    hass: HomeAssistant, runtime: HarmonyNgData, entity_ids: list[str]
) -> ExportCheck:
    """Check the chosen entities against the Hub's devices as they are now.

    The catalog is built as it would be sent, against the devices the Hub holds now
    (their names are taken, 12.2), so the checks are the Hub's own: an entity without a
    stable id, this integration's entities, the frame size. What the catalog leaves out
    (12.2: 64 devices, 24 commands per grouped device, an entity that is disabled or
    offers no command) does not stop the export: the preview names it.
    """
    registry = er.async_get(hass)
    export: list[str] = []
    problems: list[str] = []
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        if entry is None:
            problems.append(f"{entity_id} has no unique id, so it cannot keep its Hub device")
        elif entry.platform == DOMAIN:
            problems.append(f"{entity_id} belongs to this integration")
        else:
            export.append(entry.id)
    if problems:
        return ExportCheck(export, problems)
    try:
        hub_devices: tuple[Device, ...] | None = (
            await runtime.coordinator.transport.fetch_inventory()
        ).devices
    except HarmonyNgError:
        # Built against the devices last read; the preview says the Hub was not read
        hub_devices = None
    bridge = runtime.bridge
    await bridge.async_instance()
    catalog = bridge.build(export, hub_devices)
    if catalog.size > MAX_FRAME:
        problems.append(
            f"the export takes {catalog.size} bytes, more than the {MAX_FRAME} the Hub takes"
        )
    return ExportCheck(export, problems, catalog, hub_devices)


def _shown(catalog: Catalog) -> tuple[Any, ...]:
    """Return what the preview of `catalog` shows, to compare two catalogs by."""
    return catalog.to_json(), catalog.left_out


def _describe(
    runtime: HarmonyNgData, catalog: Catalog, hub_devices: tuple[Device, ...] | None
) -> str:
    """Return the preview of `catalog` against the devices the Hub holds now."""
    status = runtime.coordinator.data.ha_bridge if runtime.coordinator.data else None
    # 12.1: the Hub refuses another instance while it holds that instance's devices
    if (
        status is not None
        and status.instance is not None
        and status.devices
        and not runtime.bridge.stores_us(status.instance)
    ):
        return describe_export(catalog, None, other_instance=status.name or status.instance)
    return describe_export(catalog, hub_devices)


def _activity_options(entry: ConfigEntry) -> list[SelectOptionDict]:
    """Return the selectable default activities: previous, then the Hub's."""
    options = [SelectOptionDict(value=PREVIOUS_ACTIVITY, label=PREVIOUS_ACTIVITY)]
    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None and runtime.coordinator.data is not None:
        options.extend(
            SelectOptionDict(value=activity.name, label=activity.name)
            for activity in runtime.coordinator.data.activities
        )
    return options


def _txt_int(value: Any) -> int:
    """Return a TXT record number, 0 when absent or malformed."""
    try:
        return int(value)
    except TypeError, ValueError:
        return 0
