"""Config flow, options flow, several accessories and other kinds of covers."""

import asyncio
from pathlib import Path
import time
from typing import Any

from aiohomekit.exceptions import HomeKitException
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir

from .conftest import AIR, COVER, DOMAIN, ENTITIES, HEAT, UV, Home, free_port
from .test_accessory import (
    COVERING,
    CURRENT,
    MOTION,
    ON,
    SWITCH,
    TARGET,
    paired,
)

BLIND = "cover.blind"
LAMP = "switch.lamp"


def errors(result: dict[str, Any]) -> dict[str, str]:
    assert result["type"] == "form"
    return result["errors"]


async def pair_entry(entry, pair):
    pin = entry.runtime_data.driver.state.pincode.decode()
    return await pair(entry.options["port"], pin)


async def test_creates_what_was_chosen(home: Home) -> None:
    result = await home.add_entry()
    assert result["title"] == "晾衣機"
    assert home.entry.options == {
        "name": "晾衣機",
        "primary": COVER,
        "secondary": [AIR, HEAT, UV],
        "port": home.port,
        "labels": {AIR: "風乾", HEAT: "烘乾", UV: "消毒"},
    }


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"name": " "}, {"name": "invalid_name"}),
        ({"name": "!?"}, {"name": "invalid_name"}),
        ({"name": "x" * 65}, {"name": "invalid_name"}),
        ({"primary": "cover.missing"}, {"primary": "entity_not_found"}),
        ({"secondary": [AIR, "switch.missing"]}, {"secondary": "entity_not_found"}),
        ({"secondary": [AIR, HEAT, AIR]}, {"secondary": "entity_duplicated"}),
        ({"primary": "cover.tilt_only"}, {"primary": "cover_not_supported"}),
        ({"primary": "cover.garage"}, {"primary": "cover_not_supported"}),
    ],
)
async def test_rejects_wrong_input(home: Home, changes: dict, expected: dict) -> None:
    home.hass.states.async_set("cover.tilt_only", "open", {"supported_features": 16})
    home.hass.states.async_set(
        "cover.garage", "open", {"supported_features": 15, "device_class": "garage"}
    )
    assert errors(await home.add_entry(**changes)) == expected
    assert not home.hass.config_entries.async_entries(DOMAIN)

    # The options flow applies the same rules and leaves the entry alone.
    await home.add_entry()
    before = dict(home.entry.options)
    assert errors(await home.change_options(home.entry, **changes)) == expected
    assert dict(home.entry.options) == before


async def test_rejects_unsupported_domains(home: Home) -> None:
    """Neither the form nor the check behind it lets other domains through."""
    from custom_components.homekit_multi_service import config_flow

    home.hass.states.async_set("light.lamp", "on")
    for changes in ({"primary": LAMP}, {"secondary": ["light.lamp"]}):
        with pytest.raises(Exception, match="belongs to domain"):
            await home.add_entry(**changes)

    home.hass.states.async_set(LAMP, "on")
    base = {"name": "x", "primary": COVER, "secondary": [], "port": free_port()}
    for changes, expected in (
        ({"primary": LAMP}, {"primary": "domain_not_supported"}),
        ({"secondary": ["light.lamp"]}, {"secondary": "domain_not_supported"}),
        ({"secondary": [COVER]}, {"secondary": "primary_is_secondary"}),
    ):
        assert config_flow._validate(home.hass, base | changes, None) == expected


async def test_primary_only_and_clearing_the_switches(home: Home, pair) -> None:
    await home.add_entry()
    assert (await home.change_options(home.entry, secondary=None))["type"] == (
        "create_entry"
    )
    assert home.entry.options["secondary"] == []
    phone = await pair_entry(home.entry, pair)
    assert [s["iid"] for s in phone.airer["services"]] == [1, 20]


async def test_options_keep_the_pairing_and_every_service_number(
    home: Home, pair
) -> None:
    phone = await paired(home, pair)
    data = phone.pairing.pairing_data
    await phone.pairing.close()
    heat, uv = (phone.iid(SWITCH, ON, name) for name in ("烘乾", "消毒"))
    state = home.entry.runtime_data.driver.state
    mac, version = state.mac, state.config_version
    home.hass.states.async_set(LAMP, "off", {"friendly_name": "Lamp"})

    # Remove the first switch, reorder the others, add one, rename, change the port.
    port = free_port()
    await home.change_options(
        home.entry, name="Airer", secondary=[LAMP, UV, HEAT], port=port
    )
    assert home.entry.title == "Airer"
    assert home.entry.state is ConfigEntryState.LOADED
    state = home.entry.runtime_data.driver.state
    assert (state.mac, state.paired) == (mac, True)
    assert state.config_version > version  # tells Apple Home to read the list again

    phone = await pair.connect({**data, "AccessoryPort": port})
    for char, entity_id in ((heat, HEAT), (uv, UV)):
        await phone.put(char, True)
        await home.hass.async_block_till_done()
        assert home.take_calls() == [("switch.turn_on", {"entity_id": entity_id})]
    lamp = phone.iid(SWITCH, ON, "Lamp")
    iids = [s["iid"] for s in phone.airer["services"]]
    assert 100 not in iids  # the number of the removed switch is not given away
    assert lamp[1] == 161
    await phone.pairing.close()

    # Choosing it again gives it the old number back.
    await home.change_options(home.entry, secondary=[LAMP, AIR])
    phone = await pair.connect({**data, "AccessoryPort": port})
    assert sorted(s["iid"] for s in phone.airer["services"]) == [1, 20, 100, 160]


async def test_accessories_are_isolated(home: Home, pair) -> None:
    hass = home.hass
    hass.states.async_set(BLIND, "open", {"supported_features": 15})
    hass.states.async_set(LAMP, "off", {"friendly_name": "Lamp"})
    first = (await home.add_entry())["result"]

    # Nothing can be in two accessories, and every bridge needs its own port.
    other = {"name": "Blind", "primary": BLIND, "secondary": [LAMP]}
    assert errors(await home.add_entry(**other)) == {"port": "port_in_use"}
    other["port"] = free_port()
    assert errors(await home.add_entry(**other | {"secondary": [HEAT]})) == {
        "secondary": "entity_in_other_entry"
    }
    assert errors(await home.add_entry(**other | {"primary": COVER})) == {
        "primary": "entity_in_other_entry"
    }
    second = (await home.add_entry(**other))["result"]
    assert errors(await home.change_options(second, secondary=[AIR])) == {
        "secondary": "entity_in_other_entry"
    }

    assert first.state is second.state is ConfigEntryState.LOADED
    drivers = [entry.runtime_data.driver for entry in (first, second)]
    assert drivers[0].state.mac != drivers[1].state.mac
    assert drivers[0].accessory.display_name != drivers[1].accessory.display_name

    one, two = await pair_entry(first, pair), await pair_entry(second, pair)
    wrong = {**one.pairing.pairing_data, "AccessoryPort": second.options["port"]}
    with pytest.raises(HomeKitException):
        await pair.connect(wrong)
    await two.put(two.iid(SWITCH, ON, "Lamp"), True)
    await hass.async_block_till_done()
    assert home.take_calls() == [("switch.turn_on", {"entity_id": LAMP})]

    # A problem in one does not show in the other.
    hass.states.async_set(HEAT, "unavailable")
    lamp, heat = two.iid(SWITCH, ON, "Lamp"), one.iid(SWITCH, ON, "烘乾")
    assert (await two.get(lamp))[lamp].get("status", 0) == 0
    assert (await one.get(heat))[heat]["status"] != 0

    # Changing or removing one leaves the other running and paired.
    await home.change_options(first, name="Airer")
    await hass.config_entries.async_remove(first.entry_id)
    assert second.runtime_data.driver is drivers[1]
    assert (await two.get(lamp))[lamp].get("status", 0) == 0
    files = Path(hass.config.path(".storage")).glob(f"{DOMAIN}.*.state")
    assert [p.name for p in files] == [f"{DOMAIN}.{second.entry_id}.state"]


async def test_duplicate_issues_are_separate(home: Home) -> None:
    hass = home.hass
    hass.states.async_set(BLIND, "open", {"supported_features": 15})
    first = (await home.add_entry())["result"]
    second = (
        await home.add_entry(name="B", primary=BLIND, secondary=[], port=free_port())
    )["result"]
    await hass.config_entries.flow.async_init(
        "homekit",
        context={"source": "import"},
        data={
            "name": "HASS Bridge",
            "port": free_port(),
            "ip_address": "127.0.0.1",
            "filter": {"include_entities": [HEAT, BLIND]},
        },
    )
    await hass.async_block_till_done()
    issues = ir.async_get(hass)

    def bridges(entry) -> str | None:
        issue = issues.async_get_issue(DOMAIN, f"duplicate_exposure_{entry.entry_id}")
        return issue and issue.translation_placeholders["bridges"]

    assert HEAT in bridges(first)
    assert BLIND not in bridges(first)
    assert BLIND in bridges(second)
    await hass.config_entries.async_unload(first.entry_id)
    assert bridges(first) is None
    assert BLIND in bridges(second)


async def test_suggested_port_is_free(home: Home) -> None:
    flow = home.hass.config_entries.flow

    async def suggested() -> int:
        form = await flow.async_init(DOMAIN, context={"source": "user"})
        flow.async_abort(form["flow_id"])
        [port] = [k for k in form["data_schema"].schema if k.schema == "port"]
        return port.description["suggested_value"]

    port = await suggested()
    entry = (await home.add_entry(port=port))["result"]
    await home.hass.config_entries.async_unload(entry.entry_id)
    assert await suggested() != port  # reserved even while it is not running


async def test_cover_without_position(home: Home, pair) -> None:
    def blind(state: str) -> None:
        home.hass.states.async_set(BLIND, state, {"supported_features": 3})

    blind("closed")
    entry = (await home.add_entry(name="B", primary=BLIND, secondary=[]))["result"]
    phone = await pair_entry(entry, pair)
    ids = [phone.iid(COVERING, c) for c in (CURRENT, TARGET, MOTION)]

    async def covering() -> list[int]:
        values = await phone.get(*ids)
        return [values[i]["value"] for i in ids]

    assert await covering() == [0, 0, 2]
    for value, service, target in (
        (70, "cover.open_cover", 100),
        (30, "cover.close_cover", 0),
    ):
        await phone.put(ids[1], value)
        await home.hass.async_block_till_done()
        assert home.take_calls() == [(service, {"entity_id": BLIND})]
        assert (await covering())[1] == target
    blind("opening")
    assert await covering() == [0, 100, 1]
    blind("open")
    assert await covering() == [100, 100, 2]


async def test_target_is_kept_while_the_position_is_reported(home: Home, pair) -> None:
    """Many covers report the target itself while they are still moving."""
    phone = await paired(home, pair)
    target = phone.iid(COVERING, TARGET)
    for state, value, positions in (
        ("opening", 60, (45, 59, 60)),
        ("closing", 20, (50, 21, 20)),
    ):
        await phone.put(target, value)
        for position in positions:
            home.set_airer(state, position)
            assert (await phone.get(target))[target]["value"] == value
        home.set_airer("open", value)
        assert (await phone.get(target))[target]["value"] == value


async def test_rapid_commands_across_services(home: Home, pair, monkeypatch) -> None:
    """Every command is sent once, in order, and one check runs per entity."""
    from custom_components.homekit_multi_service import accessory

    monkeypatch.setattr(accessory, "CONFIRM_SECONDS", 0.5)
    phone = await paired(home, pair)
    heat, uv = (phone.iid(SWITCH, ON, name) for name in ("烘乾", "消毒"))
    target = phone.iid(COVERING, TARGET)
    for on in (True, False, True):
        await phone.put(heat, on)
    await phone.put(uv, True)
    for position in (10, 20, 30):
        await phone.put(target, position)
    home.hass.states.async_set(UV, "on")  # only this one is confirmed
    await home.hass.async_block_till_done()

    assert [
        (service.split(".")[1], data["entity_id"], data.get("position"))
        for service, data in home.take_calls()
    ] == [
        ("turn_on", HEAT, None),
        ("turn_off", HEAT, None),
        ("turn_on", HEAT, None),
        ("turn_on", UV, None),
        ("set_cover_position", COVER, 10),
        ("set_cover_position", COVER, 20),
        ("set_cover_position", COVER, 30),
    ]
    values = await phone.get(heat, uv, target)
    assert [values[c]["value"] for c in (heat, uv, target)] == [1, 1, 30]
    await asyncio.sleep(0.8)
    values = await phone.get(heat, uv, target)
    assert [values[c]["value"] for c in (heat, uv, target)] == [0, 1, 40]
    assert home.take_calls() == []


async def test_all_airer_entities_are_covered(home: Home) -> None:
    await home.add_entry()
    accessory = home.entry.runtime_data.driver.accessory.accessories[2]
    assert accessory.entity_ids == ENTITIES


async def test_slow_pairing_writes_are_not_lost(home: Home, pair, monkeypatch) -> None:
    """Saving the options right after pairing must not load an old pairing file."""
    from pyhap.accessory_driver import AccessoryDriver

    phone = await paired(home, pair)
    data = phone.pairing.pairing_data
    await phone.pairing.close()
    persist = AccessoryDriver.persist

    def slow_persist(driver: AccessoryDriver) -> None:
        time.sleep(0.4)
        persist(driver)

    monkeypatch.setattr(AccessoryDriver, "persist", slow_persist)
    driver = home.entry.runtime_data.driver
    driver.state.config_version = 1234
    driver.async_persist()
    await home.hass.config_entries.async_reload(home.entry.entry_id)
    assert home.entry.runtime_data.driver.state.config_version == 1234
    await pair.connect(data)

    # Nor may a late write bring back the pairing of a removed accessory.
    home.entry.runtime_data.driver.async_persist()
    await home.hass.config_entries.async_remove(home.entry.entry_id)
    await asyncio.sleep(0.8)
    assert not list(Path(home.hass.config.path(".storage")).glob(f"{DOMAIN}.*"))
