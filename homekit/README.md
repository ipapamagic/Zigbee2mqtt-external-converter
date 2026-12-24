# HomeKit Multi-Service Accessory

A custom integration for Home Assistant (`homekit_multi_service`) that combines entities of your choice into **one** Apple Home accessory. It works with any suitable entities, not only the drying rack.

| Option | Supported | HomeKit service |
|---|---|---|
| Main entity (one) | `cover` | WindowCovering |
| Switches (none or more) | `switch` | One Switch each, in the same accessory |
| Name | 1 to 64 characters | Accessory name |

Every accessory has **its own bridge, port and pairing**. The built-in HomeKit Bridge is never changed.

> **Status:** tested with Home Assistant 2026.12.3, simulated entities and a simulated HomeKit controller. **Not yet tested with an iPhone and real devices.** See [Not confirmed](#not-confirmed).

## Why not an existing solution

- **The built-in HomeKit Bridge** creates one accessory per entity and cannot combine them.
- **[hass-homekit-grouped](https://github.com/carles2m/hass-homekit-grouped)** (version 0.7.2) supports a fixed set of devices, without covers or a choice of entities.

## Installation

**This creates a new bridge that you pair separately in Apple Home.** Entities that the built-in HomeKit Bridge also provides would appear twice.

1. Check in **Settings > About** that Home Assistant Core is **2026.12.3 or later**. Older versions may not load the integration. Back up Home Assistant.
2. In the options of the built-in HomeKit Bridge, **exclude the entities you want to combine**. Do not delete or reset that bridge, so that your other accessories stay paired. Apple Home scenes and automations that use the excluded entities stop working and have to be set up again.
3. Copy the directory `custom_components/homekit_multi_service` to `/config/custom_components/` and restart Home Assistant.
4. Go to **Settings > Devices & services > Add integration**, search for **HomeKit Multi-Service Accessory**, select the entities and submit.
5. A Home Assistant notification shows the bridge name (`HA Multi-Service XXXX`) and the pairing code. In the Home app on your iPhone choose **Add Accessory > More options**, select that bridge and enter the code. Confirm that you want to add an uncertified accessory.

To try it first, do step 2 last. You will see duplicate accessories until then. While entities are duplicated, **Settings > System > Repairs** lists the bridges and entities. The integration only reads the settings of the built-in bridge and **does not change them for you**.

If pairing fails although the code is correct, try again. The way HAP-python handles pairing data can make a small share of attempts fail (about 1% with the test controller, unknown for iPhones).

- Every accessory needs its own port. The form suggests a free one, starting at `21080`. The iPhone and the home hub must be able to reach it, and mDNS must work. In Docker, Home Assistant needs host networking.
- Home Assistant may list the new bridge as discovered. Ignore it there and **do not** add it to Home Assistant.

### Example: Aqara Smart Clothes Drying Rack H1

Your entity IDs depend on the name of the device.

| Field | Value |
|---|---|
| Name | `Drying rack` |
| Main entity | `cover.drying_rack_airer` |
| Switches | `switch.drying_rack_air_drying`, `switch.drying_rack_heat_drying`, `switch.drying_rack_disinfection` |

Read [Safety](#safety) before you use it.

## Rejected settings

- An entity that does not exist, has an unsupported type or is selected twice.
- The main entity also selected as a switch.
- An entity that already belongs to another accessory of this integration.
- A cover that cannot open or close, or a **garage door, gate or door**. HomeKit asks for confirmation before it opens these, and presenting them as a window covering would skip that.
- A port that is already in use, including by a disabled bridge.

## Changing an accessory

You can change the name, entities and port in the settings of the integration. **The pairing is kept.**

- Every switch has a fixed number in HomeKit. Adding, removing or reordering switches never makes a scene control a different switch. The number of a removed switch is not given to another entity, and you get it back when you select the same entity again.
- The number of the main entity stays the same when you replace it, so existing scenes then control the new cover.
- Switch names are taken from the Home Assistant entity names when you save. The accessory name at the start is removed (`Drying rack Heat drying` becomes `Heat drying`). After renaming an entity in Home Assistant, save the settings again.
- After changing an entity ID in Home Assistant, select the entity again. It counts as a new switch, so scenes have to be set up again.

## Disabling and removing

1. Choose one:
   - **Disable it for now:** select **Disable** in the menu of the integration. The pairing is kept, and you can enable it again.
   - **Remove it:** remove the bridge in the Home app first, then delete the entry in Home Assistant. This only deletes `/config/.storage/homekit_multi_service.<entry_id>.state`. Other accessories are not affected.
2. Include the entities in the built-in HomeKit Bridge again. They appear as new accessories, so rooms, scenes and automations have to be set up again.
3. If you no longer need the integration, delete `/config/custom_components/homekit_multi_service` and restart Home Assistant.

## Behavior

- Position `100` is fully open and `0` is fully closed, as in Home Assistant. 100 calls `open_cover`, 0 calls `close_cover`, and other values call `set_cover_position`.
- For a cover without position support, 50 and above means open and lower values mean close. Tilt is not supported.
- When any entity is `unavailable` or missing, **the whole accessory shows "No Response"**, so that an unreachable device is not shown as off. Entities that are still available accept commands, such as stop.
- When an entity is `unknown`, its switch shows off or the last known state. **This does not confirm that it is off.**
- Five seconds after a command, Apple Home is synchronized with the state in Home Assistant again. If a command did not reach the device, **a switch you turned off jumps back to on**, and the target position is restored. In that case check the device itself.
- With a slow device the display may jump back first and update when the report arrives.
- When Home Assistant reports a failed command, the display is restored at once and the failure is logged. A late failure of an older command does not change the display of a newer one.
- **The integration never repeats a command.**

## Safety

- Apple Home also works while you are away. **Check the area before you use a device that heats, moves or uses UV light**, and do not put it in scenes or automations that run unattended.
- The main entity is a window covering in Apple Home. **A Siri command or scene such as "open all the blinds" may move it.**
- For the drying rack, also read the [safety notes in the main README](../README.md#safety).

## Not confirmed

- Whether the Home app shows a single tile. All services are in one accessory, but Apple decides how it is displayed. If they are shown separately, choose **Show as Single Tile** in the accessory settings.
- Whether the Home app offers a stop button. The integration supports the HomeKit stop command (HoldPosition), but the app may not show it. **If there is no button, stop the device with its remote control or in Home Assistant.**
- Whether switch names changed in the Home app are kept after Home Assistant restarts.
- mDNS discovery and pairing on a real network.

## Development

Requires Python 3.14.2 or later. The tests start a real Home Assistant 2026.12.3, pair with `aiohomekit` as the controller and use simulated entities. Connections only use `127.0.0.1`, and mDNS is replaced, so nothing appears on your network. On the first run Home Assistant downloads the packages it needs.

Run this from the root of the repository:

```sh
cd homekit
VENV=$(mktemp -d)/venv
python3.14 -m venv "$VENV"
"$VENV/bin/pip" install -r requirements-test.txt
"$VENV/bin/python" -m pytest
"$VENV/bin/ruff" check . && "$VENV/bin/ruff" format --check .
```

Do not change the `aid` and `iid` values in `const.py`. Paired Apple devices use them to recognize the accessory and its services.
