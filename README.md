# Zigbee2MQTT external converter for the Aqara Smart Clothes Drying Rack H1

Adds motor, position, drying and disinfection control for the Aqara Smart Clothes Drying Rack H1 to [Zigbee2MQTT](https://www.zigbee2mqtt.io/). Without it, Zigbee2MQTT only detects the light and a few generic features.

This is an unofficial community project. It is not affiliated with Aqara or Zigbee2MQTT.

> ⚠️ **This converter moves a motor and switches a heater and a UV light.** After an up or down command the rack keeps moving until it reaches its limit or receives a stop. Keep the area below it clear, keep the remote control within reach, and do not automate it unattended. Read [Safety](#safety) first.

## Supported device

| Model | Zigbee model | Description |
|---|---|---|
| `ZNLYJ13LM` | `lumi.airer.acn001` | Aqara Smart Clothes Drying Rack H1 (mains powered, router) |

Other models, including the H1 Lite (`ZNLYJ12LM`, `lumi.airer.acn02`), are not supported.

| Feature | Support |
|---|---|
| Light: on/off, brightness, color temperature | Yes, same as the definition Zigbee2MQTT generates |
| `effect`, `power_on_behavior`, `color_temp_startup`, `identify`, `occupancy`, OTA | Kept from the generated definition, not verified on the device by this project |
| Up, down, stop | Yes |
| Move to a position | Yes. Only one target was tested on the device: 90%, starting from the top |
| Air drying, heat drying, disinfection | Yes |
| Setting the top and bottom limits | No. Use the [remote control](#setting-the-limits-with-the-remote-control) |

## Requirements

- Zigbee2MQTT 2.x with external JavaScript enabled. Tested with 2.14.4 (zigbee-herdsman-converters 26.139.0).
- The rack is already paired with Zigbee2MQTT. You do not need to pair it again.
- Home Assistant is optional. Its entities are created through the usual MQTT discovery.

zigbee-herdsman-converters 26.146.0 (December 2026) has no built-in support for this model. If a later version adds it, remove this converter to use the built-in one. Property names and values may differ.

## Installation

External converters run with the full permissions of Zigbee2MQTT. Review [the file](external_converters/aqara-airer-h1.mjs) before you install it.

1. Back up the Zigbee2MQTT data directory.
2. Make sure `configuration.yaml` contains the setting below. Do not add an `external_converters:` list, because Zigbee2MQTT 2.x loads the directory automatically.

   ```yaml
   advanced:
     enable_external_js: true
   ```

3. Install the converter in one of two ways:
   - **Copy the file** `external_converters/aqara-airer-h1.mjs` into the `external_converters` directory inside the data directory:

     | Setup | Directory |
     |---|---|
     | Docker | `/app/data/external_converters/` in the container |
     | Home Assistant add-on | usually `/config/zigbee2mqtt/external_converters/`; check `data_path` in the add-on configuration |
     | From source | `<Zigbee2MQTT directory>/data/external_converters/` |

   - **Use the frontend:** add a converter named `aqara-airer-h1.mjs` on the External converters page, paste the file content and save. Keep the `.mjs` extension.
4. Restart Zigbee2MQTT.

### Check the installation

1. The log shows `Loaded external converter 'aqara-airer-h1.mjs'`.
2. The light still works.
3. Empty the rack and keep the remote control at hand. Stop the rack halfway, then send up followed by stop, and down followed by stop. Check both directions.
4. Set a slightly higher and a slightly lower position. The rack should stop by itself both times.
5. Turn air drying, disinfection and heat drying on and off, one at a time.

### Uninstall

Delete `aqara-airer-h1.mjs` from the directory or the frontend, then restart Zigbee2MQTT. The generated definition is used again. You do not need to pair the rack again.

## Usage

| Property | Access | Values |
|---|---|---|
| `state` | read, write | `ON`, `OFF`, `TOGGLE`: the **light** |
| `brightness`, `color_temp` | read, write | The light |
| `state_airer` | read, write | `OPEN` moves up, `CLOSE` moves down, `STOP` stops |
| `position_airer` | read, write | `0` to `100`. **100 is the top, 0 is the bottom.** Updated when the rack stops, not while it moves |
| `motor_state_airer` | read | `up`, `down`, `stopped`, or `unknown` for a value not seen before |
| `air_drying`, `heat_drying`, `disinfection` | read, write | `true`, `false` |
| `occupancy` | read | It is unknown what triggers it. **Do not use it as a presence sensor.** Home Assistant shows it as `running` |

The drying and disinfection properties have no value until they are first switched or read.

Publish commands to `zigbee2mqtt/<friendly_name>/set`:

```json
{"state_airer": "OPEN"}
```

```json
{"state_airer": "STOP"}
```

```json
{"position_airer": 90}
```

```json
{"air_drying": true}
```

To read the current values from the rack, publish to `zigbee2mqtt/<friendly_name>/get`:

```json
{"position_airer": ""}
```

Home Assistant gets a cover for the rack, a light, and switches for air drying, heat drying and disinfection.

### Position commands are delayed

A slider can send several positions while you drag it. The converter therefore waits 1.2 seconds after a position command and sends only the last one. For example, 98, 68 and 66 sent one second apart move the rack to 66 only.

- `STOP`, `OPEN` and `CLOSE` are not delayed. They cancel a position that has not been sent yet. If another move is still being sent, `OPEN` and `CLOSE` wait until that has finished, `STOP` does not.
- If a position is already being sent when `STOP` arrives, `STOP` is sent at once and again after that position has finished, because the position could arrive last. The rack may beep a second time.
- Do not combine a position with `state_airer` in one message. The position is refused, and the log shows an error.
- Other properties in the same message as a position may have to wait for it. Send them separately.
- A position that keeps changing in less than 1.2 seconds is not sent until the changes end.

### Setting the limits with the remote control

These steps come from page 10 of the [official manual](https://static-resource.aqara.com/temp/%E8%AF%B4%E6%98%8E%E4%B9%A6%EF%BC%9AAqara%E6%99%BA%E8%83%BD%E6%99%BE%E8%A1%A3%E6%9C%BAH1%E8%AF%B4%E6%98%8E%E4%B9%A6_1656555931326.pdf) (Chinese). The manual describes them for a rack that is not paired. Whether they work while it is paired is not confirmed.

| Goal | Remote control | Sound |
|---|---|---|
| Set the top limit | Stop at the height, hold **up** for 5 seconds | Two short beeps: done. One long beep: failed |
| Set the bottom limit | Stop at the height, hold **down** for 5 seconds | Same |
| Delete the limits | Hold **brightness +** and **light** for 5 seconds | Same |

> ⚠️ Holding **brightness +** and **disinfection** instead resets the rack to factory settings and removes it from Zigbee2MQTT. Powering the rack on five times in a row also resets it and unpairs all remote controls.

### Zigbee groups

**Adding the rack to a Zigbee2MQTT group is not recommended.** Group behavior was tested with the real Zigbee2MQTT code and a simulated Zigbee network, not on a device.

- Light commands work in a group.
- Motor, position, drying and disinfection commands are refused for groups, and the log shows an error. **A group `STOP` does not stop the rack.**
- Do not put the rack in a group with curtains. Zigbee2MQTT picks the converter by member order, so either the curtain or the light may stop responding to group commands.
- Do not put it in a group with other Aqara devices. Their group commands may write to the same private cluster, and this converter cannot block that.
- After the rack moves, the group may show `OPEN` or `CLOSE` as its state. Home Assistant may also show a cover for the group, which has no effect on the rack.

## Safety

- **Heat drying produces heat.** Only turn it on while someone is present. After it is turned off, the indicator flashes for a while before heating stops, although `heat_drying` already shows `false`. A second off command during that time stops it at once and may skip the cool-down.
- **Disinfection uses UV light.** Do not look at it or stand below it. According to the manual the rack moves up by itself when disinfection starts, so keep the space above it clear.
- Commands can get lost when the signal is weak. Stop, air drying off and disinfection off are sent again once if sending fails. **Heat drying off is not sent again.** Check that the indicator starts flashing.
- The converter writes only five device-specific attributes, all tested on a real device: motor, position, air drying, heat drying and disinfection.
- Zigbee2MQTT adds generic `read`, `write`, `command`, `zclcommand`, `reset` and scene functions to every device. Do not use `write`, `command`, `zclcommand` or `reset` on the rack.

## Limitations

- The limits cannot be set over Zigbee, because the command is unknown.
- The delay for position commands was tested with the real Zigbee2MQTT code and simulated devices, not on a rack.
- Stopping the rack with its remote control does not cancel a position command that is still waiting, because the converter only sees that the motor stopped, not why.
- The Zigbee adapter may send commands to one device one after another. If the connection is poor, `STOP` can then wait in the adapter until the previous command ends. The converter cannot change that, so keep the remote control within reach.
- It is not confirmed that the percentage is proportional to the height.
- Reports for obstacles or overload are unknown.
- Everything was tested on one rack. A user in [issue #27788](https://github.com/Koenkk/zigbee2mqtt/issues/27788) reported the opposite motor value for up, so check the direction on yours.

## Troubleshooting

| Problem | What to do |
|---|---|
| The converter is not loaded | Check `enable_external_js: true` and the directory, then restart |
| The file was renamed to `.invalid` | Loading failed. Check the log, fix the cause, restore the name `aqara-airer-h1.mjs` and restart |
| The rack properties are missing or do not update | Restart Zigbee2MQTT. Saving the converter without a restart can leave the private cluster unregistered |
| The position or motor state is outdated | The stop report was probably lost. Read the value again with `/get` or the refresh button |
| The rack starts about a second after a position command | This is intended, see [Position commands are delayed](#position-commands-are-delayed) |
| `state` does not move the rack | `state` is the light. Use `state_airer` |
| `Airer position ... ignored` | The message also contained `state_airer`. Send them separately |
| `Invalid airer position` | Use a number from 0 to 100, not a string |
| `... is not supported in groups` | Send the command to the rack, not to a group |
| The rack moves the wrong way | Stop it with the remote control and [open an issue](https://github.com/ipapamagic/Zigbee2mqtt-external-converter/issues) with a debug log. Remove network keys and device addresses first |

## Apple Home

The built-in HomeKit Bridge of Home Assistant shows the rack as several accessories. The optional Home Assistant integration in [homekit/](homekit/README.md) combines them into one.

## Development

The unit tests need Node.js 22.2 or later:

```sh
npm ci
npm test
```

The integration test loads the converter with the real Zigbee2MQTT code. Zigbee and MQTT are simulated, and nothing connects to your network. Run it from this directory:

```sh
WORK=$(mktemp -d)
git clone --depth 1 --branch 2.14.4 https://github.com/Koenkk/zigbee2mqtt.git "$WORK/z2m"
(cd "$WORK/z2m" && npm install --ignore-scripts && npx tsc)
Z2M_DIR="$WORK/z2m" TEST_DIR="$WORK/data" npm run test:integration
```

| Path | Content |
|---|---|
| [external_converters/](external_converters/aqara-airer-h1.mjs) | The converter |
| [test/](test/) | Unit and integration tests |
| [homekit/](homekit/README.md) | Optional HomeKit integration for Home Assistant |
| [RESEARCH.md](RESEARCH.md) | Protocol findings and design decisions |
| [CAPTURE.md](CAPTURE.md) | How to collect missing device data |
