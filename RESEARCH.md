# Research: Aqara Smart Clothes Drying Rack H1

Protocol findings and design decisions for [the converter](external_converters/aqara-airer-h1.mjs). For installation and usage see [README.md](README.md), for collecting more data see [CAPTURE.md](CAPTURE.md).

The device tests were done on one rack on 2026-12-23 and 2026-12-24. "Reporter" is the user who opened Zigbee2MQTT issues [#27406](https://github.com/Koenkk/zigbee2mqtt/issues/27406) and [#27788](https://github.com/Koenkk/zigbee2mqtt/issues/27788) for the same model.

## Device

- Zigbee model `lumi.airer.acn001`, manufacturer `Aqara`, manufacturer code 4447 (`0x115F`), router, endpoint 1 only.
- Input clusters: 0, 3, 4, 5, 6 (on/off), 8 (level), 768 (color), 1030 (occupancy), 64704 (`0xFCC0`, `manuSpecificLumi`). Output clusters: 10, 25.
- There is no `closuresWindowCovering`, `genAnalogOutput` or `genMultistateOutput`, so the existing Aqara curtain converters do not fit.
- The product name `ZNLYJ13LM` comes from the official manual and [AqaraGateway](https://github.com/niceboygithub/AqaraGateway/blob/2b69a6239e11cfb9c085b0252e05d56f718d1b25/custom_components/aqara_gateway/core/utils.py#L1578).

## Attributes

All are UINT8 on cluster `0xFCC0`. All five can be read, reported and written.

| Attribute | Function | Values |
|---|---|---|
| 679 (`0x02A7`) | Motor | 0 = stop, 1 = up, 2 = down |
| 680 (`0x02A8`) | Position | 0 = top, 100 = bottom. Reported when the motor stops. Writing moves the rack to that position |
| 688 (`0x02B0`) | Air drying | 0 = off, 1 = on |
| 689 (`0x02B1`) | Heat drying | 0 = off requested, 1 = on |
| 690 (`0x02B2`) | Disinfection | 0 = off, 1 = on |

## Evidence

### Reports while using the remote control

| Action | Reports |
|---|---|
| Up | 679=1. The stop report was lost, probably because of a weak signal |
| Down to the bottom | 679=2, then 679=0 and 680=100 |
| Up for about 2 seconds | 679=1, then 679=0 and 680=91 |
| Air drying on, off | 688=1, 688=0 |
| Heat drying on, off | 689=1, 689=0 |
| Disinfection on, off | 690=1, 690=0 |
| Read at the top | All five attributes are 0 |

### Writes

| Write | Result |
|---|---|
| 679=0 while standing still | Accepted. The rack made a sound and did not move |
| 679=0 while moving (three times, up and down) | Accepted and stopped each time. 679=0 and the position were reported within the same second |
| 679=1, 679=2 | Moved up, moved down. No log was kept |
| 680=10 from the top | Moved down a little and stopped by itself. No log was kept. No other target was tested |
| 688, 689 and 690, on and off | Worked. No log was kept |

### Heat drying off

689 reports 0 as soon as off is requested, but the indicator keeps flashing and the rack does not stop at once. The manual describes the flashing as "heat drying is turning off". A second off during that time stopped the rack at once. That this skips a cool-down is an assumption, and it is the reason why the converter never repeats this command by itself.

### Motor direction

The reporter saw 679=2 while pressing up. The tested rack uses 1 for up and 2 for down, which matches the mapping that AqaraGateway uses for the hub resource `14.1.85`. The converter follows the tested rack.

### Occupancy

The cluster 1030 value changed around movements, but it also became 1 while the rack stood still. The manual mentions a presence detection that turns off the UV light when someone is near, so this may be a real sensor. This is not confirmed. The converter keeps the property and changes its Home Assistant device class to `running`.

### Other attributes

- 247 is the usual packed Lumi status report. Tags 101 and 102 match the brightness and color temperature, and tag 112 matches the position.
- 245 had the same value for up, down and stop, so it is not a direction.
- 672 looks like an identifier of the remote control. Do not publish its value.
- The purpose of 673 to 676, 681 to 683, 685, 686, 691 to 695 and the `0x05xx` attributes is unknown. The device declares some of them writable. **Do not write to them to find out.**

## Top and bottom limits

The rack supports custom limits, set with the remote control or the Aqara app. No public source documents a Zigbee attribute or command for them, so the converter does not offer them.

| Source | Finding |
|---|---|
| Official manual ([PDF](https://static-resource.aqara.com/temp/%E8%AF%B4%E6%98%8E%E4%B9%A6%EF%BC%9AAqara%E6%99%BA%E8%83%BD%E6%99%BE%E8%A1%A3%E6%9C%BAH1%E8%AF%B4%E6%98%8E%E4%B9%A6_1656555931326.pdf), Chinese) | Remote control steps, range 0 to 1200 mm. The remote control uses Bluetooth, so its commands are not visible on Zigbee |
| [Sprut.hub #2453](https://github.com/sprut/Hub/issues/2453) | The most complete attribute list for this model, without descriptions |
| [Aqara-LANLink](https://github.com/absent42/Aqara-LANLink/blob/4f972bb1899e0bf0fd351e7ab3aceea7dc66b016/docs/catalogue/by-model/airer_acn001.md) | Read-only travel time for the H1, no limit setting |
| MIoT spec for [`lumi.airer.acn001`](https://miot-spec.org/miot-spec-v2/instance?type=urn:miot-spec-v2:device:airer:0000A00D:lumi-acn001:1) | Writable motion start and end positions, as cloud properties |
| MIoT spec for [`lumi.airer.acn02`](https://miot-spec.org/miot-spec-v2/instance?type=urn:miot-spec-v2:device:airer:0000A00D:lumi-acn02:1) (H1 Lite) | Has a limit command, but it is a different model |

Cloud and hub identifiers are not Zigbee attributes. Aqara curtains set their limits through `0x0407`, which does not appear in the attribute list of this rack. Copying that write could have unknown effects.

Attributes that may be related, for reading only: 674, 681, 682, 683, 685, 686, 694 and 695. [CAPTURE.md](CAPTURE.md) describes how to compare them.

## Design decisions

- **The generated definition is the base.** `m.light()`, `m.occupancy()`, `m.identify()` and OTA use the same parameters as the definition Zigbee2MQTT generates, so nothing is lost.
- **The rack uses the suffix `_airer`.** The light and the cover both use `state`, and the device has only one endpoint. A virtual endpoint name keeps them apart. Home Assistant also needs the suffix on `motor_state` to show opening and closing.
- **Position accepts numbers only**, so an empty value cannot be read as 0 and lower the rack. The percentage is inverted (100 - raw value) to match Home Assistant, where 100 is open.
- **No optimistic updates.** The state changes when the device reports it.
- **Limited retries.** Stop, air drying off and disinfection off are sent again once after a failure. Commands that start something are not repeated, so they cannot run late. Heat drying off is not repeated either (see above).
- **Position commands use a trailing debounce of 1.2 seconds.** Dragging a slider sent 98, 68 and 66 about one second apart, and every write moved the rack. Findings in Zigbee2MQTT 2.14.4 that shaped the implementation:
  - Every MQTT message is handled on its own, without waiting for the previous one. A waiting `convertSet` therefore does not hold up a later stop. It stays pending until the write has finished, so that a failure reaches the normal error log. Replaced and cancelled commands end without a state.
  - The properties of one message are handled one after another. A position together with an up, down or stop command is refused, otherwise it would delay the stop or start the rack again after it.
  - A write that has been handed to the adapter cannot be recalled. Stop is sent at once and repeated when the earlier move has finished, unless a newer motor command was sent. Moves never overlap, so an old target cannot arrive last.
  - The Z-Stack adapter queues requests per device, so there a stop waits for the request before it, including its retries.
  - The state is kept per device in the shared store of zigbee-herdsman-converters. It survives a reload of the converter file, and the pending timer is cleared when the device is removed or Zigbee2MQTT stops.
- **Groups are refused.** Zigbee2MQTT ignores the `endpoints` of a converter for groups and uses the first converter that matches the key. A group-only copy of the light converter therefore comes first, and every rack converter checks that it is addressing a single device. `default` comes first in the endpoint map, so that a group light state is not stored as `state_airer`.
- **Two cluster names are handled.** When the converter is saved without a restart, `0xFCC0` is not registered by name and messages arrive as `64704`.
- **`lumi_specific` is not used**, because it would apply the property meanings of other models.

## Open questions

- Upward and intermediate position targets, and whether the percentage is proportional to the height.
- How long heating continues after off, and whether the end is reported.
- What is reported for obstacles and overload.
- Which attribute, if any, changes when a limit is set.
- What triggers `occupancy`.
- How the light, effects and scenes behave in a real Zigbee group.
