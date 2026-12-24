"""Config and options flow for the HomeKit multi-service accessory."""

import socket
from typing import Any

import probatio

from homeassistant.components.cover import (
    DOMAIN as COVER_DOMAIN,
    CoverDeviceClass,
    CoverEntityFeature,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_SUPPORTED_FEATURES,
    CONF_NAME,
    CONF_PORT,
)
from homeassistant.core import HomeAssistant, State, callback, split_entity_id
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)

from .accessory import homekit_name
from .const import CONF_LABELS, CONF_PRIMARY, CONF_SECONDARY, DEFAULT_PORT, DOMAIN
from .duplicates import HOMEKIT_DOMAIN

SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): TextSelector(),
        probatio.Required(CONF_PRIMARY): EntitySelector(
            EntitySelectorConfig(domain=COVER_DOMAIN)
        ),
        # No default: a cleared field is left out, and must then mean "none".
        probatio.Optional(CONF_SECONDARY): EntitySelector(
            EntitySelectorConfig(domain=SWITCH_DOMAIN, multiple=True)
        ),
        probatio.Required(CONF_PORT): NumberSelector(
            NumberSelectorConfig(min=1024, max=65535, mode=NumberSelectorMode.BOX)
        ),
    }
)

# HomeKit asks for an unlocked iPhone before opening these. A WindowCovering would
# bypass that, and "open all blinds" would include them.
ENTRANCES = {CoverDeviceClass.DOOR, CoverDeviceClass.GARAGE, CoverDeviceClass.GATE}
REQUIRED_FEATURES = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", port))
        except OSError:
            return False
    return True


@callback
def _reserved_ports(hass: HomeAssistant, own: ConfigEntry | None) -> set[int]:
    """Return the ports of all other bridges, including those stopped right now."""
    entries = hass.config_entries.async_entries
    return {entry.data.get(CONF_PORT) for entry in entries(HOMEKIT_DOMAIN)} | {
        entry.options[CONF_PORT] for entry in entries(DOMAIN) if entry is not own
    }


@callback
def _suggest_port(hass: HomeAssistant) -> int:
    reserved = _reserved_ports(hass, None)
    port = DEFAULT_PORT
    while port in reserved or not _port_is_free(port):
        port += 1
    return port


def _cover_is_supported(state: State) -> bool:
    features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)
    return (
        features & REQUIRED_FEATURES == REQUIRED_FEATURES
        and state.attributes.get(ATTR_DEVICE_CLASS) not in ENTRANCES
    )


@callback
def _validate(
    hass: HomeAssistant, options: dict[str, Any], own: ConfigEntry | None
) -> dict[str, str]:
    """Return the errors by field. `own` is the entry being changed."""
    errors: dict[str, str] = {}
    name = options[CONF_NAME]
    if len(name) > 64 or not homekit_name(name):
        errors[CONF_NAME] = "invalid_name"

    primary = options[CONF_PRIMARY]
    secondary = options[CONF_SECONDARY]
    used = {
        entity_id
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry is not own
        for entity_id in (entry.options[CONF_PRIMARY], *entry.options[CONF_SECONDARY])
    }

    def check(entity_ids: list[str], domain: str) -> str | None:
        # The selector accepts registry ids too. Those have no state.
        if any(hass.states.get(entity_id) is None for entity_id in entity_ids):
            return "entity_not_found"
        if any(split_entity_id(entity_id)[0] != domain for entity_id in entity_ids):
            return "domain_not_supported"
        if used.intersection(entity_ids):
            return "entity_in_other_entry"
        return None

    if error := check([primary], COVER_DOMAIN):
        errors[CONF_PRIMARY] = error
    elif not _cover_is_supported(hass.states.get(primary)):
        errors[CONF_PRIMARY] = "cover_not_supported"

    if primary in secondary:
        errors[CONF_SECONDARY] = "primary_is_secondary"
    elif len(set(secondary)) != len(secondary):
        errors[CONF_SECONDARY] = "entity_duplicated"
    elif error := check(secondary, SWITCH_DOMAIN):
        errors[CONF_SECONDARY] = error

    port = options[CONF_PORT]
    if port in _reserved_ports(hass, own) or (
        (own is None or port != own.options[CONF_PORT]) and not _port_is_free(port)
    ):
        errors[CONF_PORT] = "port_in_use"
    return errors


@callback
def _labels(hass: HomeAssistant, options: dict[str, Any]) -> dict[str, str]:
    """Name the switches now, so that a restart cannot change them.

    "Airer Heat drying" inside the accessory "Airer" becomes "Heat drying".
    """
    labels = {}
    for entity_id in options[CONF_SECONDARY]:
        full = hass.states.get(entity_id).name
        labels[entity_id] = full.removeprefix(f"{options[CONF_NAME]} ")
    return labels


def _parse(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_NAME: user_input[CONF_NAME].strip(),
        CONF_PRIMARY: user_input[CONF_PRIMARY],
        CONF_SECONDARY: user_input.get(CONF_SECONDARY, []),
        CONF_PORT: int(user_input[CONF_PORT]),
    }


class MultiServiceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create an accessory."""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MultiServiceOptionsFlow:
        """Return the flow that changes an accessory."""
        return MultiServiceOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the entities."""
        errors: dict[str, str] = {}
        if user_input is None:
            suggested: dict[str, Any] = {CONF_PORT: _suggest_port(self.hass)}
        else:
            suggested = options = _parse(user_input)
            if not (errors := _validate(self.hass, options, None)):
                return self.async_create_entry(
                    title=options[CONF_NAME],
                    data={},
                    options={**options, CONF_LABELS: _labels(self.hass, options)},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, suggested),
            errors=errors,
        )


class MultiServiceOptionsFlow(OptionsFlowWithReload):
    """Change an accessory without losing its pairing."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the entities."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        suggested = dict(entry.options)
        if user_input is not None:
            suggested = options = _parse(user_input)
            if not (errors := _validate(self.hass, options, entry)):
                self.hass.config_entries.async_update_entry(
                    entry, title=options[CONF_NAME]
                )
                return self.async_create_entry(
                    data={**options, CONF_LABELS: _labels(self.hass, options)}
                )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, suggested),
            errors=errors,
        )
