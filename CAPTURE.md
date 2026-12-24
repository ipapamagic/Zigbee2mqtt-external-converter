# Collecting device data

These steps collect data that is still missing for the Aqara Smart Clothes Drying Rack H1 (`lumi.airer.acn001`). The findings so far are in [RESEARCH.md](RESEARCH.md).

Operate the rack with its remote control only. The Zigbee messages below read values and never write.

## Before you start

- Empty the rack and keep people, pets and objects away from the area below it. Stay in the room with the remote control at hand, and know how to cut the power.
- ⚠️ **Do not switch the power off and on repeatedly.** Five times in a row resets the rack to factory settings, removes it from Zigbee2MQTT and unpairs all remote controls.
- Do not look at the UV light or stand below it. Do not hang clothes while testing heat drying.
- Set the Zigbee2MQTT log level to `debug`, and set it back afterwards.
- Write down the time, to the second, and what happened at every step.

**Before you share a log**, remove `network_key` and device addresses. Leave out attribute `672`, which may identify the remote control. Never share the complete `configuration.yaml` or `database.db`.

## 1. Position scale

Goal: find out whether the percentage is proportional to the height.

1. Move to the top and wait until the rack stops by itself. Wait 5 more seconds.
2. Move down and stop at about 1/4, 1/2 and 3/4. Each time wait 5 seconds and measure the height of the rod.
3. Move to the bottom, wait until it stops by itself, and measure the height.
4. Do the same on the way up.
5. Repeat everything once.

The log shows a report like this after every stop. `680` is the raw position (0 = top, 100 = bottom):

```
Received Zigbee message from '<name>', type 'attributeReport', cluster 'manuSpecificLumi', data '{"679":0,"680":33}'
```

The result is usable if both rounds differ by no more than 1 and the value always changes in the same direction as the height.

## 2. Top and bottom limits

Goal: find out whether an attribute changes when a limit is set with the remote control. The key combinations come from pages 9 and 10 of the official manual. The manual describes them for a rack that is not paired, so they may not work while it is paired.

- ⚠️ Deleting the limits is **brightness +** and **light**. **Brightness +** and **disinfection** is a factory reset. **Brightness -** and **light** pairs a remote control.
- After the limits are deleted, the rod can move to its physical limits (0 to 120 cm according to the manual).
- If the rack moves while you hold up or down, release the button, stop the rack, write it down and do not continue.
- Deleting may remove both limits. You need the heights from step 1 to restore them.

### Snapshot

Take a snapshot only when the rack has stopped. Publish this to `zigbee2mqtt/<friendly_name>/set`:

```json
{"read": {"cluster": 64704, "attributes": [674, 679, 680, 681, 682, 683, 685, 686, 694, 695], "options": {"manufacturerCode": 4447}}}
```

This is a standard read. The log shows `Read result of '64704': {...}`. The purpose of most of these attributes is unknown. **Never write to them.**

### Steps

1. Move to the top, measure the height, take **snapshot 1**. Move to the bottom, measure the height, take **snapshot 2**.
2. Move up and stop about 10 cm above the bottom. Take **snapshot 3**.
3. Hold **down** for 5 seconds. Two short beeps mean success, one long beep means failure. Wait 10 seconds and take **snapshot 4**. After a long beep, stop here and do not delete the limits to try again.
4. Move up about 20 cm, stop, then move down and let the rack stop by itself. Measure the height and take **snapshot 5**.
5. Restore: hold **brightness +** and **light** for 5 seconds. After two short beeps wait 10 seconds and take **snapshot 6**. Move to the bottom, measure the height and take **snapshot 7**.
   - Same height as in step 1: restored.
   - Lower than in step 1: a limit had been set before. Stop at the bottom height from step 1 and hold **down** for 5 seconds. Check the top in the same way and use **up**.

### Reading the result

| Result | Meaning |
|---|---|
| An attribute changes between snapshots 3 and 4 and changes back in snapshot 6 | Candidate for the limit status. Repeat to confirm. Seeing a status does not show how to write it |
| The limit works but no attribute changes | The limit is only stored inside the device |
| `680` is 100 in snapshot 5 | The percentage is recalculated for the new limit |
| `680` is below 100 in snapshot 5 | The percentage still uses the physical range, so 0% cannot be reached |

## Reading the current values

If a stop report is lost, read the position, motor and function states directly. This does not write anything or move the rack. Wait until the rack has stopped, then publish this to `zigbee2mqtt/<friendly_name>/set`:

```json
{"read": {"cluster": 64704, "attributes": [679, 680, 688, 689, 690], "options": {"manufacturerCode": 4447}}}
```

## 3. Limit commands from the Aqara app

Only needed if step 2 shows no attribute. It requires an Aqara Zigbee 3.0 hub and a separate Zigbee sniffer.

A Zigbee device can only be in one network, so the rack has to leave Zigbee2MQTT for this test. A factory reset may delete the limits and unpair the remote control, and automations stop working in the meantime.

1. Write down the current top and bottom heights and back up the Zigbee2MQTT data directory. Do not delete the device in Zigbee2MQTT, so that its name is kept.
2. Start the capture before pairing the rack with the hub. Without the pairing messages the capture cannot be decrypted.
3. In the app, set the bottom limit, delete it and set it again. Do this three times and write down the times.
4. Reset the rack, pair it with Zigbee2MQTT again, and check the heights, the light, the motor and the remote control.

The manual asks for one full run after installation: first to the physical top, then to the physical bottom. Whether this is also needed after a factory reset is unknown.

A capture contains the network key. **Do not publish it.**

## Adding a new control

A new write is only added to the converter when:

1. A capture or a repeatable change shows the attribute, its type and the meaning of each value.
2. There is a proven way to undo the change.
3. It was tested on a real rack with the smallest possible movement and someone present.
