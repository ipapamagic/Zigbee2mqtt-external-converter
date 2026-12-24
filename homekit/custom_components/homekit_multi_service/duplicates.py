"""Find built-in HomeKit bridges that also expose our entities. Strictly read-only."""

import logging

import probatio

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entityfilter import FILTER_SCHEMA

from .const import CONF_PRIMARY, CONF_SECONDARY, DOMAIN

_LOGGER = logging.getLogger(__name__)

HOMEKIT_DOMAIN = "homekit"
CONF_FILTER = "filter"
ISSUE_DUPLICATE = "duplicate_exposure"


def _issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_DUPLICATE}_{entry.entry_id}"


@callback
def async_delete_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the repair issue of one config entry."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


@callback
def async_find_duplicates(
    hass: HomeAssistant, entity_ids: list[str]
) -> dict[str, list[str]]:
    """Return which of the entities each enabled built-in bridge includes."""
    found: dict[str, list[str]] = {}
    for entry in hass.config_entries.async_entries(
        HOMEKIT_DOMAIN, include_ignore=False, include_disabled=False
    ):
        raw = entry.options.get(CONF_FILTER, entry.data.get(CONF_FILTER, {}))
        try:
            included = FILTER_SCHEMA(raw).get_filter()
        except probatio.Invalid:
            _LOGGER.warning("Cannot read the filter of HomeKit entry %s", entry.title)
            continue
        if matches := [entity_id for entity_id in entity_ids if included(entity_id)]:
            found[entry.title] = matches
    return found


@callback
def async_update_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or clear the repair issue about duplicates."""
    found = async_find_duplicates(
        hass, [entry.options[CONF_PRIMARY], *entry.options[CONF_SECONDARY]]
    )
    if not found:
        async_delete_issue(hass, entry)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_DUPLICATE,
        translation_placeholders={
            "name": entry.title,
            "bridges": "\n".join(
                f"- {title}: {', '.join(ids)}" for title, ids in found.items()
            ),
        },
    )
