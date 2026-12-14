# Delta M-Series

A Home Assistant integration for Delta M-series solar inverters (M4-TL-US and M8-TL-US). It reads live production data over Bluetooth LE, using Home Assistant's Bluetooth stack and your ESPHome Bluetooth proxies.

The integration only reads. It never sends a write command to the inverter. There is no cloud service and no wiring.

## Status

Early release. Add this repository to HACS as a custom repository to install it. It needs Home Assistant 2026.12 or newer.

The M4-TL-US is tested. The M8-TL-US is discovered too, but hasn't been tested in Home Assistant yet.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).
