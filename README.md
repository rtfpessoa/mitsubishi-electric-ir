# Mitsubishi Electric IR for Home Assistant

Adds a thermostat for a Mitsubishi Electric air conditioner that is controlled by infrared. It sends commands through an infrared emitter that Home Assistant already controls, such as a Broadlink RM4 mini. With an infrared receiver in the room it also follows what you press on the handset.

## Supported devices

Air conditioners whose handset sends the 144-bit Mitsubishi Electric frame, which starts with `23 CB 26 01 00`. Many MSZ units use it. It was built from a captured handset code and checked against public code sets of other Mitsubishi Electric handsets.

Mitsubishi Heavy Industries units (SRK and DXK models) use a different frame and do not work.

You also need:

- Home Assistant 2026.12 or newer
- A device with an infrared emitter entity, such as a Broadlink remote or an ESPHome board with an infrared LED
- Optional: a device with an infrared receiver entity, such as an ESPHome board with a 38 kHz receiver

## Installation

1. In Home Assistant, go to Settings > Marketplace and select Add from link.
2. Enter `rtfpessoa/mitsubishi-electric-ir`, add it, then open its page and install it. Restart Home Assistant if it asks you to.
3. Go to Settings > Devices & services > Add integration and choose Mitsubishi Electric IR.

To install by hand, copy `custom_components/mitsubishi_electric_ir` to `/config/custom_components/mitsubishi_electric_ir` and restart Home Assistant.

### Setup fields

| Field | Meaning |
|---|---|
| Infrared emitter | The device that sends commands to the air conditioner |
| Infrared receiver | Optional. The device that hears the handset. The field only appears when Home Assistant has a receiver |

To change these later, open the menu of the integration entry and select Reconfigure.

### Settings

Select Configure on the integration entry.

| Setting | Meaning |
|---|---|
| Room temperature sensor | Shown as the current temperature of the thermostat |
| Room humidity sensor | Shown as the current humidity of the thermostat |
| Fan speeds | 3 or 4, not counting auto and quiet |

## Entities

| Entity | What it does | Enabled |
|---|---|---|
| Thermostat | Off, heat/cool, cool, heat, dry and fan only. 16 to 31 °C. Fan speed. Vertical vane from 1 (highest) to 5 (lowest), auto or swing | Yes |
| Turn off after | Minutes until the unit turns itself off. See [Timers](#timers) | Yes |
| Turn back on after | Minutes until it turns itself back on. See [Timers](#timers) | Yes |
| Turns off at, Turns back on at | When the unit switches itself | Yes |
| Cancel timers | Clears the timers in the unit and keeps both settings | Yes |
| Last command | When Home Assistant last sent a command | Yes |
| Last handset signal | When the handset was last heard. Needs a receiver | Yes |
| Horizontal vane | Moves the left and right vane | No |
| Econo cool | Saves energy by adjusting the target temperature and moving the vertical vane. It switches to cool mode. Leaving cool mode or choosing a vane position ends it | No |
| Night mode | Dims the indicator light, silences most beeps and makes the outdoor unit quieter | No |
| Powerful | Starts Powerful mode once. The unit ends it by itself | No |

The entities that start disabled depend on the model. Enable the ones your handset has a button for on the device page.

## Timers

The timers run inside the air conditioner. Home Assistant tells the unit how long to wait, and the unit then switches by itself, also when Home Assistant or the emitter is offline.

Both settings go from 0 to 720 minutes in steps of 10, the smallest step that the unit counts in. 0 means never, which is the default. They apply every time Home Assistant turns the unit on, until you change them.

- Turn off after counts from the moment Home Assistant turns the unit on. Changing the temperature, mode, fan or vane does not restart it.
- Turn back on after counts from the moment the unit turns itself off. It does nothing on its own.
- The unit turns off and back on once. After that it stays on until somebody turns it off, or starts a new run.
- Turning the unit off in Home Assistant clears both timers.
- A setting that you change while its timer runs is sent at once and counts from that moment. Changing Turn off after while the unit is on also starts it when it was not running, for example after Cancel timers.
- Changing Turn back on after before the unit has turned itself off moves only the start. It still counts from the moment of turning off.
- Cancel timers tells the unit to forget both timers. Both settings stay for the next run. It sends the power that Home Assistant shows, so check that first if the handset was used: when it is wrong, Cancel timers also switches the unit.

Every command carries the time that is left, rounded to a step of 10 minutes. A command during a run can therefore move a switch by up to 5 minutes, or delay it by up to 10 when the unit is about to switch. If the exact time has passed by the next command, that command makes the switch itself. Only the action `climate.turn_on` starts a new run instead. Turns off at and Turns back on at show the times that the unit follows.

Good to know:

- Any button of the handset can replace the timers in the unit. Without a receiver, Home Assistant does not hear that and still expects its own.
- According to the manual of a similar model, a power cut clears the timers in the unit. Home Assistant does not notice.

## How the state is updated

The integration never polls. The state changes when Home Assistant sends a command and, with a receiver, when the handset sends one. The state is saved and restored when Home Assistant restarts.

## Use cases

- Turn the air conditioner off when a window opens or nobody is home.
- Start it before you get home, or only when the room is too warm, using a linked room sensor.
- Control it from dashboards, voice assistants and scripts together with devices that have Wi-Fi.
- Notice that somebody used the handset, with a receiver.

## Example

Turn the air conditioner off when a window has been open for two minutes:

```yaml
automation:
  - alias: AC off when the window is open
    triggers:
      - trigger: state
        entity_id: binary_sensor.living_room_window
        to: "on"
        for: "00:02:00"
    actions:
      - action: climate.turn_off
        target:
          entity_id: climate.mitsubishi_ac
```

Leave out a condition that the thermostat is on. It is also off while the unit waits to turn itself back on, and Off is what clears that timer.

## Known limitations

- The air conditioner never answers over infrared. Home Assistant shows what was sent, not what the unit did. A command that did not reach the unit still counts as sent.
- Without a receiver, handset changes are not seen.
- A Broadlink remote can send, but it cannot listen all the time, so it does not replace a receiver.
- While the emitter is offline, the thermostat is unavailable and Home Assistant skips Off for it without an error. Timers in the unit keep running, and nothing in Home Assistant can stop them until the emitter returns. Use the handset instead.
- Temperature, fan, vane and program changes made while the unit is off are sent the next time it turns on. While it waits to turn itself back on, they are sent at once.
- Dry and fan-only modes have no target temperature. The thermostat keeps showing the last one, which returns with the next mode that uses it.
- Powerful comes from the infrared library that ships with Home Assistant. It works on the unit this was tested on, but was not compared with a captured handset.
- Every command carries all settings and both timers. Timers set with the handset are not shown, and a command from Home Assistant replaces them. Use the [timers](#timers) of this integration instead.

## Troubleshooting

- The unit does not react: check that the emitter has a clear view of it, then send Off, which is always transmitted. If the emitter works for other devices, compare your handset with the frame under Supported devices.
- Handset presses are not followed: check that Last handset signal changes when you press a button near the receiver.
- The thermostat, switches, vane, Powerful and Cancel timers are unavailable: the emitter is offline. The timer settings and times stay visible.
- The integration reports that the emitter no longer exists: set the emitter up again, or select Reconfigure and choose another one.

To report a problem, download the diagnostics from the menu of the integration entry and attach them to an [issue](https://github.com/rtfpessoa/mitsubishi-electric-ir/issues). They contain entity names, the assumed settings and the last infrared frames.

## Updating from version 0.3

- The timer settings are now in minutes, not hours. Your settings are converted, but change automations that set them: 1.5 becomes 90.
- A timer that was running in Home Assistant during the update is dropped. Turn the unit off and on again, or change Turn off after, to start one in the unit.

## Going back to an older version

Press Cancel timers first. Versions before 0.4.0 run their timers in Home Assistant and do not know about the ones in the unit. In versions 0.3.x both settings are kept, but shown in hours.

Versions before 0.3.0 have no timers and leave the settings file behind. Delete `/config/.storage/mitsubishi_electric_ir.<entry id>` after installing one and restarting Home Assistant. Otherwise a later update continues with the old settings.

## Removal

1. Go to Settings > Devices & services > Mitsubishi Electric IR and delete the entry.
2. Uninstall it on its Marketplace page, or delete `/config/custom_components/mitsubishi_electric_ir`, then restart Home Assistant.

## Development

Needs Python 3.14.

```bash
pip install -r requirements-test.txt
```

```bash
pytest && ruff check . && mypy --strict custom_components/mitsubishi_electric_ir
```

[quality_scale.yaml](custom_components/mitsubishi_electric_ir/quality_scale.yaml) records how the integration meets each rule of the Home Assistant quality scale. Only integrations that ship with Home Assistant get an official rating.
