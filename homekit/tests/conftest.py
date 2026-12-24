"""Boot a real Home Assistant and pair with it as a HomeKit controller.

Everything stays on 127.0.0.1. mDNS is replaced, so nothing is announced on the LAN.
"""

from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
import shutil
import socket
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from aiohomekit.controller.ip.connection import HomeKitConnection
from aiohomekit.controller.ip.pairing import IpPairing
from aiohomekit.exceptions import AuthenticationError
from aiohomekit.protocol import perform_pair_setup_part1, perform_pair_setup_part2
import pytest

from homeassistant import block_async_io, bootstrap
from homeassistant.components.zeroconf.const import DATA_INSTANCE
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.runner import RuntimeConfig

DOMAIN = "homekit_multi_service"
SOURCE = Path(__file__).parent.parent / "custom_components"
COVER = "cover.liang_yi_ji_airer"
AIR = "switch.liang_yi_ji_air_drying"
HEAT = "switch.liang_yi_ji_heat_drying"
UV = "switch.liang_yi_ji_disinfection"
ENTITIES = [COVER, AIR, HEAT, UV]
NAMES = {AIR: "晾衣機 風乾", HEAT: "晾衣機 烘乾", UV: "晾衣機 消毒"}
AIRER = {"name": "晾衣機", "primary": COVER, "secondary": [AIR, HEAT, UV]}
COVER_FEATURES = 15  # open, close, set position, stop


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class Home:
    """A running Home Assistant with a fake airer."""

    hass: HomeAssistant
    port: int
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    fail: bool = False
    zeroconf: Any = None

    def set_airer(self, state: str, position: int | None) -> None:
        self.hass.states.async_set(
            COVER,
            state,
            {"supported_features": COVER_FEATURES, "current_position": position},
        )

    def set_switch(self, entity_id: str, state: str) -> None:
        self.hass.states.async_set(
            entity_id, state, {"friendly_name": NAMES[entity_id]}
        )

    def take_calls(self) -> list[tuple[str, dict[str, Any]]]:
        calls, self.calls = self.calls, []
        return calls

    async def add_entry(self, **changes: Any) -> dict[str, Any]:
        """Go through the config flow the way the UI does. Defaults to the airer."""
        flow = self.hass.config_entries.flow
        form = await flow.async_init(DOMAIN, context={"source": "user"})
        data = form["data_schema"]({**AIRER, "port": self.port, **changes})
        result = await flow.async_configure(form["flow_id"], data)
        await self.hass.async_block_till_done()
        if result["type"] == "create_entry":
            # Never announce test bridges on the real network.
            assert self.hass.data[DATA_INSTANCE] is self.zeroconf
        return result

    async def change_options(self, entry: ConfigEntry, **changes: Any) -> dict:
        """Go through the options flow. A value of None clears the field."""
        flow = self.hass.config_entries.options
        form = await flow.async_init(entry.entry_id)
        shown = {
            key.schema: key.description["suggested_value"]
            for key in form["data_schema"].schema
        }
        data = {k: v for k, v in {**shown, **changes}.items() if v is not None}
        result = await flow.async_configure(form["flow_id"], form["data_schema"](data))
        await self.hass.async_block_till_done()
        return result

    @property
    def entry(self) -> ConfigEntry:
        return self.hass.config_entries.async_entries(DOMAIN)[0]


_enable_blocking_check = cache(block_async_io.enable)  # allowed once per process


@pytest.fixture
async def home(tmp_path: Path) -> AsyncGenerator[Home]:
    shutil.copytree(
        SOURCE,
        tmp_path / "custom_components",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (tmp_path / "configuration.yaml").write_text(
        f"http:\n  server_host: 127.0.0.1\n  server_port: {free_port()}\n"
    )

    zeroconf = MagicMock()
    for name in (
        "async_register_service",
        "async_update_service",
        "async_unregister_service",
        "async_close",
    ):
        setattr(zeroconf, name, AsyncMock())
    zeroconf.ha_async_close = AsyncMock()

    with (
        patch("homeassistant.components.zeroconf.HaZeroconf", return_value=MagicMock()),
        patch(
            "homeassistant.components.zeroconf.HaAsyncZeroconf", return_value=zeroconf
        ),
        patch("homeassistant.components.zeroconf.install_multiple_zeroconf_catcher"),
        patch(
            "homeassistant.components.zeroconf.ZeroconfDiscovery",
            return_value=AsyncMock(),
        ),
        patch.object(bootstrap.block_async_io, "enable", _enable_blocking_check),
    ):
        hass = await bootstrap.async_setup_hass(
            # Home Assistant installs what its integrations need on the first run.
            RuntimeConfig(config_dir=str(tmp_path))
        )
        assert hass
        assert not hass.config.recovery_mode
        home = Home(hass, free_port(), zeroconf=zeroconf)

        async def record(call: ServiceCall) -> None:
            home.calls.append((f"{call.domain}.{call.service}", dict(call.data)))
            if home.fail:
                raise RuntimeError("simulated failure")

        for service in (
            "open_cover",
            "close_cover",
            "stop_cover",
            "set_cover_position",
        ):
            hass.services.async_register("cover", service, record)
        for service in ("turn_on", "turn_off"):
            hass.services.async_register("switch", service, record)
        home.set_airer("open", 40)
        for entity_id in NAMES:
            home.set_switch(entity_id, "off")

        await hass.async_start()
        await hass.async_block_till_done()
        with patch(
            f"custom_components.{DOMAIN}.bridge.LISTEN_ADDRESSES", ["127.0.0.1"]
        ):
            yield home
            await hass.async_stop(force=True)


class Controller:
    """The Apple side: an encrypted HAP session."""

    def __init__(self, pairing: IpPairing, accessories: list[dict[str, Any]]) -> None:
        self.pairing = pairing
        self.accessories = accessories
        self.events: list[dict] = []

    @property
    def airer(self) -> dict[str, Any]:
        return next(a for a in self.accessories if a["aid"] != 1)

    def iid(self, service: str, char: str, name: str | None = None) -> tuple[int, int]:
        """Find a characteristic by short type, and by service name for switches."""
        for serv in self.airer["services"]:
            chars = {short(c["type"]): c for c in serv["characteristics"]}
            if short(serv["type"]) == service and (
                name is None or chars["23"]["value"] == name
            ):
                return self.airer["aid"], chars[char]["iid"]
        raise KeyError((service, char, name))

    async def get(self, *ids: tuple[int, int]) -> dict:
        return await self.pairing.get_characteristics(ids)

    async def put(self, target: tuple[int, int], value: Any) -> dict:
        return await self.pairing.put_characteristics([(*target, value)])


def short(uuid: str) -> str:
    return uuid.split("-")[0].lstrip("0").upper()


async def _exchange(connection: HomeKitConnection, machine: Any) -> Any:
    request, expected = machine.send(None)
    while True:
        try:
            request, expected = machine.send(
                await connection.post_tlv("/pair-setup", request, expected)
            )
        except StopIteration as done:
            return done.value


@pytest.fixture
async def pair() -> AsyncGenerator[Callable]:
    opened: list[IpPairing] = []

    async def connect(data: dict[str, Any]) -> Controller:
        controller = SimpleNamespace(
            pairings={},
            aliases={},
            _char_cache=MagicMock(get_map=MagicMock(return_value=None)),
        )
        pairing = IpPairing(controller, data)
        opened.append(pairing)
        accessories = await pairing.list_accessories_and_characteristics()
        return Controller(pairing, accessories)

    async def pair_setup(port: int, pin: str) -> dict[str, Any]:
        connection = HomeKitConnection(None, ["127.0.0.1"], port)
        try:
            await connection.ensure_connection()
            salt, key = await _exchange(connection, perform_pair_setup_part1())
            return await _exchange(
                connection, perform_pair_setup_part2(pin, str(uuid4()), salt, key)
            )
        finally:
            await connection.close()

    async def do_pair(port: int, pin: str) -> Controller:
        # HAP-python drops leading zero bytes in the SRP values and aiohomekit pads
        # them, so about 1% of attempts with the right code are refused.
        for attempt in range(4):
            try:
                data = await pair_setup(port, pin)
                break
            except AuthenticationError:
                if attempt == 3:
                    raise
        data |= {
            "AccessoryIP": "127.0.0.1",
            "AccessoryIPs": ["127.0.0.1"],
            "AccessoryPort": port,
            "Connection": "IP",
        }
        return await connect(data)

    do_pair.connect = connect
    yield do_pair
    for pairing in opened:
        await pairing.close()
