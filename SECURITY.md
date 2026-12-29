# Security policy

## Supported versions

Only the latest release gets security fixes. To stay current, update Delta M-Series in the Marketplace.

## Reporting a vulnerability

Report it privately through GitHub: <https://github.com/funkadelic/ha-delta-m-series/security/advisories/new>. Please don't open a public issue for a suspected vulnerability.

Include your Delta M-Series and Home Assistant versions, the inverter model, the steps to reproduce it, and what happened. Remove the inverter's serial number and its Bluetooth and ZigBee addresses from any logs or captures first.

One person maintains this integration in their spare time, so there is no guaranteed response or fix time.

## Known limits

These come from the inverter, so they don't need a report:

- **The inverter's Bluetooth has no authentication.** Anyone in Bluetooth range can connect to it with the M Professional app, read it and change its settings. The integration can't prevent that.
- **The Bluetooth link is not encrypted.** Anyone in range can read the values the inverter sends.

The integration has no controls for changing settings. It sends a fixed list of requests, each one checked in the tests against what M Professional sends, and has no way to send anything else.

Do report a way to make the integration send the inverter anything outside that list, a serial number or address that shows up in a [diagnostics download](README.md#diagnostics), or a Bluetooth packet that crashes the integration or affects anything beyond its own sensors.
