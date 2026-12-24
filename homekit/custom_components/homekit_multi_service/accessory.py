"""One HomeKit accessory made of a cover and any number of switches."""

from dataclasses import dataclass
from datetime import datetime
import logging
import re
from typing import Any

from pyhap.accessory import Accessory
from pyhap.accessory_driver import AccessoryDriver
from pyhap.const import CATEGORY_WINDOW_COVERING
from pyhap.service import Service

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .const import (
    ACCESSORY_AID,
    CONFIRM_SECONDS,
    DOMAIN,
    IIDS_PER_SLOT,
    PRIMARY_IID,
    SECONDARY_IID,
)

_LOGGER = logging.getLogger(__name__)

# HAP PositionState values
GOING_TO_MIN = 0
GOING_TO_MAX = 1
STOPPED = 2


@dataclass(frozen=True)
class SwitchConfig:
    """A switch to show. The slot is what Apple Home knows it by."""

    entity_id: str
    label: str
    slot: int


def can_set_position(state: State) -> bool:
    """Return whether the cover can stop at a given position."""
    features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)
    return bool(features & CoverEntityFeature.SET_POSITION)


def homekit_name(text: str) -> str:
    """Drop characters that Apple Home rejects in names. May return ""."""
    return re.sub(r"[^\w '.-]+", " ", text)[:64].strip(" '.-_")


class MultiServiceAccessory(Accessory):
    """A WindowCovering with any number of linked switches.

    The services never depend on the current entity states. An entity that is
    missing at startup therefore cannot change what Apple Home has cached.
    """

    category = CATEGORY_WINDOW_COVERING

    def __init__(
        self,
        hass: HomeAssistant,
        driver: AccessoryDriver,
        name: str,
        serial_number: str,
        cover: str,
        switches: list[SwitchConfig],
    ) -> None:
        """Create the services."""
        name = homekit_name(name)
        super().__init__(driver, name, aid=ACCESSORY_AID)
        self.hass = hass
        self._cover = cover
        self.set_info_service(
            manufacturer="Home Assistant",
            model=DOMAIN,
            serial_number=serial_number,
            firmware_revision="1.0.0",
        )

        self._start_iids_at(PRIMARY_IID)
        covering = self.add_preload_service("WindowCovering", ["Name", "HoldPosition"])
        covering.configure_char("Name", value=name)
        self._current = covering.configure_char("CurrentPosition")
        self._target = covering.configure_char(
            "TargetPosition", setter_callback=self._set_position
        )
        self._motion = covering.configure_char("PositionState", value=STOPPED)
        covering.configure_char("HoldPosition", setter_callback=self._hold)
        self.set_primary_service(covering)

        self._checks: dict[str, CALLBACK_TYPE] = {}
        self._switches: dict[str, Any] = {}
        self._reported: dict[str, bool] = {}
        for switch in switches:
            self._start_iids_at(SECONDARY_IID + switch.slot * IIDS_PER_SLOT)
            covering.add_linked_service(self._add_switch(switch))

    def _start_iids_at(self, iid: int) -> None:
        """Give the next service fixed numbers, whatever was added before it."""
        self.iid_manager.counter = iid - 1

    def _add_switch(self, switch: SwitchConfig) -> Service:
        service = self.add_preload_service(
            "Switch", ["Name", "ConfiguredName"], unique_id=switch.slot
        )
        label = homekit_name(switch.label) or f"Switch {switch.slot + 1}"
        service.configure_char("Name", value=label)
        service.configure_char("ConfiguredName", value=label)

        def set_switch(value: bool) -> None:
            self._call(
                SWITCH_DOMAIN,
                SERVICE_TURN_ON if value else SERVICE_TURN_OFF,
                switch.entity_id,
            )

        self._switches[switch.entity_id] = service.configure_char(
            "On", setter_callback=set_switch
        )
        self._reported[switch.entity_id] = False
        return service

    @property
    def entity_ids(self) -> list[str]:
        """Return every entity behind this accessory."""
        return [self._cover, *self._switches]

    @property
    def available(self) -> bool:
        """Report "No Response" rather than a stale value, e.g. for a heater.

        HAP can only express this for the accessory as a whole.
        """
        return all(self._usable(entity_id) for entity_id in self.entity_ids)

    def _usable(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        return state is not None and state.state != STATE_UNAVAILABLE

    @callback
    def async_attach(self) -> CALLBACK_TYPE:
        """Load the current states and follow changes."""
        for entity_id in self.entity_ids:
            self._sync(entity_id)
        stop_tracking = async_track_state_change_event(
            self.hass, self.entity_ids, self._state_changed
        )

        @callback
        def detach() -> None:
            stop_tracking()
            while self._checks:
                self._checks.popitem()[1]()

        return detach

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        self._sync(event.data["entity_id"])

    @callback
    def _sync(self, entity_id: str) -> bool:
        """Copy an entity state to HomeKit. Return False if there is none."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return False
        if entity_id == self._cover:
            self._sync_cover(state)
        else:
            self._reported[entity_id] = state.state == STATE_ON
            self._switches[entity_id].set_value(self._reported[entity_id])
        return True

    @callback
    def _revert(self, entity_id: str) -> None:
        """Replace a requested value with what Home Assistant last reported."""
        if self._sync(entity_id):
            return
        if entity_id == self._cover:
            self._target.set_value(self._current.value)
        else:
            self._switches[entity_id].set_value(self._reported[entity_id])

    @callback
    def _check_later(self, entity_id: str) -> CALLBACK_TYPE:
        """Verify a command, replacing the check of an earlier one.

        A successful service call only means that the message was published. If
        the device never gets it, no state change or error follows. Without this,
        Apple Home would keep showing "off" for a heater that is still on.

        The returned check also identifies the command: it stays in _checks until
        it runs or a newer command replaces it.
        """
        if cancel := self._checks.pop(entity_id, None):
            cancel()

        @callback
        def check(_now: datetime) -> None:
            del self._checks[entity_id]
            self._revert(entity_id)

        cancel = async_call_later(self.hass, CONFIRM_SECONDS, check)
        self._checks[entity_id] = cancel
        return cancel

    @callback
    def _sync_cover(self, state: State) -> None:
        position = state.attributes.get(ATTR_CURRENT_POSITION)
        if isinstance(position, (int, float)):
            self._current.set_value(position)
        elif not can_set_position(state) and state.state in (
            CoverState.OPEN,
            CoverState.CLOSED,
        ):
            self._current.set_value(100 if state.state == CoverState.OPEN else 0)

        # Apple Home derives the direction from the target, so a move started
        # elsewhere needs one. Reaching the target while still moving is normal for
        # covers that report their position on the way.
        current = self._current.value
        target = self._target.value
        motion = self._motion.value
        if state.state == CoverState.OPENING:
            if target < current or (target == current and motion != GOING_TO_MAX):
                self._target.set_value(100)
            self._motion.set_value(GOING_TO_MAX)
        elif state.state == CoverState.CLOSING:
            if target > current or (target == current and motion != GOING_TO_MIN):
                self._target.set_value(0)
            self._motion.set_value(GOING_TO_MIN)
        else:
            self._target.set_value(current)
            self._motion.set_value(STOPPED)

    def _set_position(self, value: int) -> None:
        state = self.hass.states.get(self._cover)
        if state and self._usable(self._cover) and not can_set_position(state):
            value = 100 if value >= 50 else 0
            self._target.set_value(value)
        # The end points use the plain commands: every cover has them, and they do
        # not depend on how well the device knows its position.
        if value == 100:
            self._call(COVER_DOMAIN, SERVICE_OPEN_COVER, self._cover)
        elif value == 0:
            self._call(COVER_DOMAIN, SERVICE_CLOSE_COVER, self._cover)
        else:
            self._call(
                COVER_DOMAIN,
                SERVICE_SET_COVER_POSITION,
                self._cover,
                {ATTR_POSITION: value},
            )

    def _hold(self, value: bool) -> None:
        if value:
            self._call(COVER_DOMAIN, SERVICE_STOP_COVER, self._cover)

    def _call(
        self,
        domain: str,
        service: str,
        entity_id: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        """Call a service. Raising makes Apple Home show an error immediately."""
        if not self._usable(entity_id):
            # pyhap has already stored the requested value.
            self._revert(entity_id)
            raise HomeAssistantError(f"{entity_id} is unavailable")
        command = self._check_later(entity_id)
        self.hass.async_create_task(
            self._async_call(
                domain,
                service,
                entity_id,
                {ATTR_ENTITY_ID: entity_id, **(data or {})},
                command,
            )
        )

    async def _async_call(
        self,
        domain: str,
        service: str,
        entity_id: str,
        data: dict[str, Any],
        command: CALLBACK_TYPE,
    ) -> None:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except Exception:
            _LOGGER.exception("%s.%s failed for %s", domain, service, entity_id)
            # Never retried. HomeKit already shows the requested value; undo that,
            # unless it now shows the value of a newer command.
            if self._checks.get(entity_id) is command:
                self._revert(entity_id)
