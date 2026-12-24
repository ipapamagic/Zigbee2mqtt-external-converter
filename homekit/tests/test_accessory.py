"""End-to-end tests against Home Assistant and a HomeKit controller."""

import asyncio
import hashlib
import importlib
import json
from pathlib import Path
import socket

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall
from homeassistant.helpers import issue_registry as ir

from .conftest import (
    AIR,
    COVER,
    DOMAIN,
    ENTITIES,
    HEAT,
    UV,
    Controller,
    Home,
    free_port,
)

# HAP short types
COVERING, SWITCH = "8C", "49"
CURRENT, TARGET, MOTION, HOLD, ON = "6D", "7C", "72", "6F", "25"


def pin(home: Home) -> str:
    return home.entry.runtime_data.driver.state.pincode.decode()


def notifications(home: Home) -> list[str]:
    return [
        n["message"]
        for n in home.hass.data["persistent_notification"].values()
        if n["notification_id"].startswith(DOMAIN)
    ]


async def paired(home: Home, pair) -> Controller:
    assert (await home.add_entry())["type"] == "create_entry"
    assert home.entry.state is ConfigEntryState.LOADED
    return await pair(home.port, pin(home))


async def test_one_accessory_with_four_services(home: Home, pair) -> None:
    assert (await home.add_entry())["type"] == "create_entry"
    assert pin(home) in notifications(home)[0]

    phone = await pair(home.port, pin(home))
    await home.hass.async_block_till_done()
    assert notifications(home) == []

    assert [a["aid"] for a in phone.accessories] == [1, 2]
    services = {
        s["iid"]: (
            s["type"].split("-")[0].lstrip("0").upper(),
            [c["iid"] for c in s["characteristics"]],
        )
        for s in phone.airer["services"]
    }
    # Paired Apple devices cache these numbers: this must never change, only grow.
    assert services == {
        1: ("3E", [2, 3, 4, 5, 6, 7]),
        20: (COVERING, [21, 22, 23, 24, 25]),
        100: (SWITCH, [101, 102, 103]),
        120: (SWITCH, [121, 122, 123]),
        140: (SWITCH, [141, 142, 143]),
    }
    covering = next(s for s in phone.airer["services"] if s["iid"] == 20)
    assert covering["primary"] is True
    assert covering["linked"] == [100, 120, 140]
    for name in ("風乾", "烘乾", "消毒"):
        phone.iid(SWITCH, ON, name)


async def test_commands_reach_only_the_right_entity(home: Home, pair) -> None:
    phone = await paired(home, pair)
    target = phone.iid(COVERING, TARGET)
    cases = [
        (target, 100, "cover.open_cover", {"entity_id": COVER}),
        (target, 0, "cover.close_cover", {"entity_id": COVER}),
        (target, 30, "cover.set_cover_position", {"entity_id": COVER, "position": 30}),
        (phone.iid(COVERING, HOLD), True, "cover.stop_cover", {"entity_id": COVER}),
    ]
    for name, entity_id in (("風乾", AIR), ("烘乾", HEAT), ("消毒", UV)):
        char = phone.iid(SWITCH, ON, name)
        cases.append((char, True, "switch.turn_on", {"entity_id": entity_id}))
        cases.append((char, False, "switch.turn_off", {"entity_id": entity_id}))
    for char, value, service, data in cases:
        assert await phone.put(char, value) == {}
        await home.hass.async_block_till_done()
        assert home.take_calls() == [(service, data)]
    await phone.put(phone.iid(COVERING, HOLD), False)
    await home.hass.async_block_till_done()
    assert home.take_calls() == []


async def test_nothing_is_sent_by_starting_pairing_or_reading(home: Home, pair) -> None:
    phone = await paired(home, pair)
    await phone.get(phone.iid(COVERING, CURRENT), phone.iid(SWITCH, ON, "烘乾"))
    await home.hass.config_entries.async_reload(home.entry.entry_id)
    await home.hass.async_block_till_done()
    assert home.take_calls() == []


async def test_state_follows_home_assistant(home: Home, pair) -> None:
    phone = await paired(home, pair)
    ids = [phone.iid(COVERING, c) for c in (CURRENT, TARGET, MOTION)]

    async def covering() -> list[int]:
        values = await phone.get(*ids)
        return [values[i]["value"] for i in ids]

    assert await covering() == [40, 40, 2]
    # Started with the remote: the position stays put until the airer stops.
    home.set_airer("opening", 40)
    assert await covering() == [40, 100, 1]
    home.set_airer("open", 78)
    assert await covering() == [78, 78, 2]
    home.set_airer("closing", 78)
    assert await covering() == [78, 0, 0]
    home.set_airer("closed", 0)
    assert await covering() == [0, 0, 2]
    # Started from Apple Home: keep the requested target.
    await phone.put(ids[1], 60)
    home.set_airer("opening", 0)
    assert await covering() == [0, 60, 1]

    for name, entity_id in (("風乾", AIR), ("烘乾", HEAT), ("消毒", UV)):
        char = phone.iid(SWITCH, ON, name)
        for state in ("on", "off"):
            home.set_switch(entity_id, state)
            assert (await phone.get(char))[char]["value"] == (state == "on")


async def test_changes_are_pushed(home: Home, pair) -> None:
    phone = await paired(home, pair)
    heat = phone.iid(SWITCH, ON, "烘乾")
    received = asyncio.Event()
    events = []

    def on_event(data: dict) -> None:
        if data:
            events.append(data)
            received.set()

    phone.pairing.dispatcher_connect(on_event)
    await phone.pairing.subscribe([heat])
    home.set_switch(HEAT, "on")
    await asyncio.wait_for(received.wait(), 5)
    assert events[-1][heat]["value"] in (True, 1)


@pytest.mark.parametrize("lost", ["unavailable", None])
async def test_unavailable_is_not_shown_as_off(home: Home, pair, lost) -> None:
    phone = await paired(home, pair)
    heat = phone.iid(SWITCH, ON, "烘乾")
    if lost:
        home.set_switch(HEAT, lost)
    else:
        home.hass.states.async_remove(HEAT)
    assert (await phone.get(heat))[heat]["status"] != 0
    assert (await phone.put(heat, True))[heat]["status"] != 0
    await home.hass.async_block_till_done()
    assert home.take_calls() == []
    # Stopping the motor must still work while a switch is missing.
    await phone.put(phone.iid(COVERING, HOLD), True)
    await home.hass.async_block_till_done()
    assert [c[0] for c in home.take_calls()] == ["cover.stop_cover"]
    home.set_switch(HEAT, "on")
    assert (await phone.get(heat))[heat]["value"] in (True, 1)


async def test_failed_command_is_undone_and_not_retried(home: Home, pair) -> None:
    phone = await paired(home, pair)
    home.fail = True
    heat, target = phone.iid(SWITCH, ON, "烘乾"), phone.iid(COVERING, TARGET)
    await phone.put(heat, True)
    await phone.put(target, 90)
    await home.hass.async_block_till_done()
    assert len(home.take_calls()) == 2
    values = await phone.get(heat, target)
    assert values[heat]["value"] in (False, 0)
    assert values[target]["value"] == 40


@pytest.fixture
def quick_check(monkeypatch: pytest.MonkeyPatch, home: Home) -> None:
    accessory = importlib.import_module(f"custom_components.{DOMAIN}.accessory")
    monkeypatch.setattr(accessory, "CONFIRM_SECONDS", 0.5)


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize(
    ("name", "entity_id"), [("風乾", AIR), ("烘乾", HEAT), ("消毒", UV)]
)
async def test_undelivered_switch_command_is_undone(
    home: Home, pair, quick_check, name: str, entity_id: str, on: bool
) -> None:
    """The service succeeds, but the airer never gets the message."""
    home.set_switch(entity_id, "on" if on else "off")
    phone = await paired(home, pair)
    char = phone.iid(SWITCH, ON, name)
    pushed: asyncio.Queue = asyncio.Queue()
    phone.pairing.dispatcher_connect(lambda data: data and pushed.put_nowait(data))
    await phone.pairing.subscribe([char])

    await phone.put(char, not on)
    assert (await phone.get(char))[char]["value"] == (not on)
    async with asyncio.timeout(5):
        while (await pushed.get()).get(char, {}).get("value") != on:
            pass
    assert (await phone.get(char))[char]["value"] == on
    assert len(home.take_calls()) == 1  # never sent again


@pytest.mark.parametrize("target", [100, 0, 70])
async def test_undelivered_position_is_undone(
    home: Home, pair, quick_check, target: int
) -> None:
    phone = await paired(home, pair)
    char = phone.iid(COVERING, TARGET)
    await phone.put(char, target)
    assert (await phone.get(char))[char]["value"] == target
    await asyncio.sleep(0.8)
    assert (await phone.get(char))[char]["value"] == 40
    assert len(home.take_calls()) == 1


async def test_delivered_commands_are_kept(home: Home, pair, quick_check) -> None:
    phone = await paired(home, pair)
    heat, target = phone.iid(SWITCH, ON, "烘乾"), phone.iid(COVERING, TARGET)
    await phone.put(heat, True)
    await phone.put(target, 70)
    home.set_switch(HEAT, "on")
    home.set_airer("opening", 40)
    await asyncio.sleep(0.8)
    values = await phone.get(heat, target)
    assert values[heat]["value"] == 1
    assert values[target]["value"] == 70  # still moving


async def test_only_the_last_command_is_checked(home: Home, pair, quick_check) -> None:
    phone = await paired(home, pair)
    target = phone.iid(COVERING, TARGET)
    await phone.put(target, 70)
    await asyncio.sleep(0.3)
    await phone.put(target, 90)
    await asyncio.sleep(0.3)  # past the first check, before the second
    assert (await phone.get(target))[target]["value"] == 90
    await asyncio.sleep(0.4)
    assert (await phone.get(target))[target]["value"] == 40


@pytest.mark.parametrize("newer_fails", [False, True])
@pytest.mark.parametrize(
    ("service", "char", "older", "newer", "reported"),
    [
        ("switch.turn_on", (SWITCH, ON, "烘乾"), 1, 1, 0),
        ("cover.set_cover_position", (COVERING, TARGET), 70, 90, 40),
    ],
)
async def test_late_failure_does_not_undo_a_newer_command(
    home: Home,
    pair,
    quick_check,
    service: str,
    char: tuple,
    older: int,
    newer: int,
    reported: int,
    newer_fails: bool,
) -> None:
    phone = await paired(home, pair)
    target = phone.iid(*char)
    running: list[asyncio.Future] = []

    async def wait_for_result(_call: ServiceCall) -> None:
        running.append(asyncio.get_running_loop().create_future())
        await running[-1]

    home.hass.services.async_register(*service.split("."), wait_for_result)

    async def shown() -> int:
        return (await phone.get(target))[target]["value"]

    await phone.put(target, older)
    await phone.put(target, newer)
    assert len(running) == 2
    running[0].set_exception(RuntimeError("late failure"))
    await asyncio.sleep(0.05)
    assert await shown() == newer

    if newer_fails:
        running[1].set_exception(RuntimeError("failure"))
        await asyncio.sleep(0.05)  # undone at once, long before the check
    else:
        running[1].set_result(None)
        await asyncio.sleep(0.05)
        assert await shown() == newer
        await asyncio.sleep(0.6)  # never reported: the check still undoes it
    assert await shown() == reported
    assert len(running) == 2  # never sent again


@pytest.mark.parametrize("fail", [True, False])
async def test_unknown_goes_back_to_the_value_before(
    home: Home, pair, quick_check, fail: bool
) -> None:
    home.set_switch(HEAT, "unknown")
    home.set_airer("unknown", None)
    phone = await paired(home, pair)
    heat, target = phone.iid(SWITCH, ON, "烘乾"), phone.iid(COVERING, TARGET)
    before = (await phone.get(target))[target]["value"]
    home.fail = fail
    await phone.put(heat, True)
    await phone.put(target, 90)
    await asyncio.sleep(0 if fail else 0.8)
    values = await phone.get(heat, target)
    assert values[heat]["value"] == 0
    assert values[target]["value"] == before

    # Known to be on, then unknown: a lost "off" must not look like off.
    home.set_switch(HEAT, "on")
    home.set_switch(HEAT, "unknown")
    await phone.put(heat, False)
    await asyncio.sleep(0 if fail else 0.8)
    assert (await phone.get(heat))[heat]["value"] == 1


async def test_refused_command_is_undone(home: Home, pair) -> None:
    home.set_switch(HEAT, "on")
    phone = await paired(home, pair)
    heat = phone.iid(SWITCH, ON, "烘乾")
    home.set_switch(HEAT, "unavailable")
    assert (await phone.put(heat, False))[heat]["status"] != 0
    home.set_switch(HEAT, "unknown")
    assert (await phone.get(heat))[heat]["value"] == 1


async def test_unloading_cancels_the_check(
    home: Home,
    pair,
    quick_check,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    phone = await paired(home, pair)
    airer = home.entry.runtime_data.driver.accessory.accessories[2]
    reverted: list[str] = []
    monkeypatch.setattr(airer, "_revert", reverted.append)
    await phone.put(phone.iid(SWITCH, ON, "烘乾"), True)
    await home.hass.config_entries.async_unload(home.entry.entry_id)
    await asyncio.sleep(0.8)
    assert reverted == []
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


async def test_pairing_and_layout_survive_reload_and_missing_entities(
    home: Home, pair
) -> None:
    phone = await paired(home, pair)
    before = phone.airer["services"]
    state = home.entry.runtime_data.driver.state
    identity = (state.mac, state.config_version)
    await phone.pairing.close()

    for entity_id in ENTITIES:
        home.hass.states.async_remove(entity_id)
    assert await home.hass.config_entries.async_reload(home.entry.entry_id)
    state = home.entry.runtime_data.driver.state
    assert (state.mac, state.config_version) == identity
    assert state.paired
    assert notifications(home) == []

    again = await pair.connect(phone.pairing.pairing_data)

    def layout(services: list) -> list:
        return [
            (s["iid"], s["type"], [c["iid"] for c in s["characteristics"]])
            for s in services
        ]

    assert layout(again.airer["services"]) == layout(before)


async def test_removing_deletes_only_our_pairing(home: Home) -> None:
    await home.add_entry()
    storage = Path(home.hass.config.path(".storage"))
    other = storage / "homekit.someone.state"
    other.write_text("{}")
    assert list(storage.glob(f"{DOMAIN}.*.state"))
    await home.hass.config_entries.async_remove(home.entry.entry_id)
    assert not list(storage.glob(f"{DOMAIN}.*"))
    assert other.exists()
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", home.port))


async def test_damaged_pairing_file_is_not_replaced(home: Home) -> None:
    await home.add_entry()
    entry_id = home.entry.entry_id
    await home.hass.config_entries.async_unload(entry_id)
    path = next(Path(home.hass.config.path(".storage")).glob(f"{DOMAIN}.*.state"))
    path.write_text("broken")
    await home.hass.config_entries.async_setup(entry_id)
    assert home.entry.state is ConfigEntryState.SETUP_ERROR
    assert path.read_text() == "broken"


async def test_port_taken_later_is_retried(home: Home) -> None:
    await home.add_entry()
    await home.hass.config_entries.async_unload(home.entry.entry_id)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", home.port))
        sock.listen()
        await home.hass.config_entries.async_setup(home.entry.entry_id)
        assert home.entry.state is ConfigEntryState.SETUP_RETRY
    await home.hass.config_entries.async_reload(home.entry.entry_id)
    assert home.entry.state is ConfigEntryState.LOADED


async def test_next_to_the_built_in_bridge(home: Home, pair) -> None:
    """The built-in bridge keeps running untouched; duplicates are only reported."""
    hass = home.hass
    built_in_port = free_port()
    flow = hass.config_entries.flow
    await flow.async_init(
        "homekit",
        context={"source": "import"},
        data={
            "name": "HASS Bridge",
            "port": built_in_port,
            "ip_address": "127.0.0.1",
            "filter": {"include_domains": ["cover", "switch"]},
        },
    )
    await hass.async_block_till_done()
    built_in = hass.config_entries.async_entries("homekit")[0]
    assert built_in.state is ConfigEntryState.LOADED

    def snapshot() -> tuple:
        homekit = built_in.runtime_data.homekit
        files = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(hass.config.path(".storage")).glob("homekit.*.state")
        }
        return (
            json.dumps([dict(built_in.data), dict(built_in.options)], sort_keys=True),
            id(homekit),
            homekit.driver.state.mac,
            homekit.driver.state.config_version,
            sorted(homekit.bridge.accessories),
            files,
        )

    before = snapshot()
    assert len(before[4]) == 4  # one accessory per entity: what this project replaces
    assert before[5]

    assert (await home.add_entry(port=built_in_port))["errors"] == {
        "port": "port_in_use"
    }
    for unfinished in flow.async_progress():
        flow.async_abort(unfinished["flow_id"])
    phone = await paired(home, pair)
    assert len(phone.accessories) == 2
    issues = ir.async_get(hass)
    issue_id = f"duplicate_exposure_{home.entry.entry_id}"
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue
    for entity_id in ENTITIES:
        assert entity_id in issue.translation_placeholders["bridges"]

    await hass.config_entries.async_reload(home.entry.entry_id)
    await hass.async_block_till_done()
    assert snapshot() == before

    # The user excludes the entities: the warning goes away by itself.
    hass.config_entries.async_update_entry(
        built_in,
        options={
            **built_in.options,
            "filter": {
                "include_domains": ["cover", "switch"],
                "exclude_entities": ENTITIES,
            },
        },
    )
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    # Rolling back: including them again brings the warning back.
    hass.config_entries.async_update_entry(
        built_in, options={**built_in.options, "filter": {"include_entities": [HEAT]}}
    )
    await hass.async_block_till_done()
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert HEAT in issue.translation_placeholders["bridges"]
    assert COVER not in issue.translation_placeholders["bridges"]

    await hass.config_entries.async_remove(home.entry.entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert built_in.state is ConfigEntryState.LOADED


async def test_translations_match() -> None:
    folder = (
        Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"
    )

    def keys(value, prefix="") -> set[str]:
        if not isinstance(value, dict):
            return {prefix}
        return {k for name, v in value.items() for k in keys(v, f"{prefix}.{name}")}

    en, zh = (json.loads((folder / f"{n}.json").read_text()) for n in ("en", "zh-Hant"))
    assert keys(en) == keys(zh)
