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
| Last command | When Home Assistant last sent a command | Yes |
| Last handset signal | When the handset was last heard. Needs a receiver | Yes |
| Horizontal vane | Moves the left and right vane | No |
| Econo cool | Runs the Econo cool program. It switches to cool mode, and leaving cool mode ends it | No |
| Night mode | Runs the night program. Changing the fan or the vertical vane ends it | No |
| Powerful | Starts Powerful mode once. The unit ends it by itself | No |

The entities that start disabled depend on the model. Enable the ones your handset has a button for on the device page.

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
    conditions:
      - condition: not
        conditions:
          - condition: state
            entity_id: climate.mitsubishi_ac
            state: "off"
    actions:
      - action: climate.turn_off
        target:
          entity_id: climate.mitsubishi_ac
```

## Known limitations

- The air conditioner never answers over infrared. Home Assistant shows what was sent, not what the unit did. A command that did not reach the unit still counts as sent.
- Without a receiver, handset changes are not seen.
- A Broadlink remote can send, but it cannot listen all the time, so it does not replace a receiver.
- Temperature, fan, vane and program changes made while the unit is off are sent the next time it turns on.
- Dry and fan-only modes have no target temperature. The thermostat keeps showing the last one, which returns with the next mode that uses it.
- Econo cool, Night mode and Powerful come from the infrared library that ships with Home Assistant. They were not checked against a captured handset.
- Every command carries all settings. Timers are not supported, so a command from Home Assistant may clear a timer that was set on the handset.

## Troubleshooting

- The unit does not react: check that the emitter has a clear view of it, then send Off, which is always transmitted. If the emitter works for other devices, compare your handset with the frame under Supported devices.
- Handset presses are not followed: check that Last handset signal changes when you press a button near the receiver.
- The entities are unavailable: the emitter is offline.
- The integration reports that the emitter no longer exists: set the emitter up again, or select Reconfigure and choose another one.

To report a problem, download the diagnostics from the menu of the integration entry and attach them to an [issue](https://github.com/rtfpessoa/mitsubishi-electric-ir/issues). They contain entity names, the assumed settings and the last infrared frames.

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
