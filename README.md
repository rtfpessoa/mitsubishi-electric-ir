# Mitsubishi Electric IR for Home Assistant

Adds a thermostat for a Mitsubishi Electric air conditioner. It sends infrared through an emitter that Home Assistant already controls, such as a Broadlink RM4 mini.

Built for Home Assistant 2026.12.3 and handsets that use the 144-bit Mitsubishi Electric frame, which starts with `23 CB 26 01 00`. The frames come from the `infrared-protocols` library that ships with Home Assistant.

## Install

1. In Home Assistant, go to Settings > Marketplace and select Add from link.
2. Enter `rtfpessoa/mitsubishi-electric-ir`, add it, then open its page and install it.
3. Restart Home Assistant.
4. Go to Settings > Devices & services > Add integration and choose Mitsubishi Electric IR.
5. Choose the infrared emitter that points at the air conditioner.

To install by hand, copy `custom_components/mitsubishi_electric_ir` to `/config/custom_components/mitsubishi_electric_ir` in place of steps 1 and 2.

## Controls

- Mode: heat/cool, cool, heat, dry, fan only, off
- Temperature: 16 to 31 °C in 1 °C steps
- Fan: auto, quiet, 1 to 4. Some units have three speeds and may ignore 4.
- Vertical vane: auto, 1 (highest) to 5 (lowest), swing

## Limits

- Infrared is one-way. Home Assistant shows the last settings it sent and does not see handset changes.
- Temperature, fan and vane changes made while the unit is off are sent the next time it turns on.
- Dry mode always sends 24 °C, as the library does.
- The horizontal vane is always sent as centre.

## Tests

```bash
pip install pytest-homeassistant==2026.12.3 infrared-protocols==10.9.0 broadlink-async==1.4.1
pytest
```
