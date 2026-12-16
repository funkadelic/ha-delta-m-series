# Delta M-Series

A Home Assistant integration for Delta M-series solar inverters (M4-TL-US and M8-TL-US). It reads live production data over Bluetooth LE, using Home Assistant's Bluetooth stack and your ESPHome Bluetooth proxies.

The integration only reads. It never sends a write command to the inverter. There is no cloud service and no wiring.

## Status

Early release. Add this repository to HACS as a custom repository to install it. It needs Home Assistant 2026.12 or newer.

The M4-TL-US and the M8-TL-US are both tested.

## What you get

Each inverter is its own device in Home Assistant, with these sensors:

- Lifetime energy and Today's energy
- AC power, AC voltage, AC current and AC frequency
- PV power, plus PV voltage and PV current for each PV string (two on the M4-TL-US, three on the M8-TL-US)
- Status code and Error code, shown as the raw numbers the inverter sends. We don't know yet what the numbers mean.
- ZigBee status, ZigBee signal and ZigBee PAN ID, for the link between the inverter and a gateway such as Tesla's. They update every 5 minutes by day and about every 30 minutes at night.

The device page shows the model, the serial number and the firmware versions. The power and safety versions appear once the inverter is awake.

At night the inverter stops answering for the AC and PV string sensors, so they show as unavailable. PV power still answers and shows 0 W.

### Event log

The inverter keeps its last 20 events, the same list M Professional shows as System Log. The Last event sensor shows when the newest one happened, and its `events` attribute holds the whole list. Home Assistant reads the log once an hour, so a new event can take that long to appear. The times come from the inverter's own clock, read as Home Assistant's time zone.

To show the list as a table, add a Markdown card to a dashboard. Replace the entity name with your own:

```yaml
type: markdown
title: Inverter events
content: |-
  | Time | Event | Change |
  |---|---|---|
  {% for e in state_attr('sensor.m4_tl_us_7890_last_event', 'events') or [] -%}
  | {{ (e.time or 'unknown') | replace('T', ' ') }} | {{ e.event or e.raw }} | {{ e.change or 'unknown' }} |
  {% endfor %}
```

An event the integration can't name yet shows its raw bytes instead. An event without a readable date shows `unknown` as its time, and the Last event sensor skips it.

### Diagnostics

Choose Download diagnostics on the inverter's device page to get a file for troubleshooting. Home Assistant reads the inverter right away for it. The file holds:

- The latest readings, firmware versions, polling state and Bluetooth signal
- The event log, with the raw bytes of every event
- The ZigBee status, signal and PAN ID
- Eight raw values the M Professional app reads all the time. Some may be fault flags, so a file downloaded during a fault is especially useful.

The file leaves out the inverter's serial number and its Bluetooth and ZigBee addresses.

## Using M Professional

An inverter accepts one Bluetooth connection at a time, and by day Home Assistant holds it, so the M Professional app can't connect. Turn on Pause polling on the inverter's device page and Home Assistant disconnects and leaves that inverter alone until you turn the switch off again, also after a restart. Each inverter has its own switch.

While paused, Lifetime energy, Today's energy and Last event keep their last value, and the other sensors are unavailable. If Home Assistant restarts during a pause, Last event is unavailable too until you turn the switch off. Lifetime energy catches up once polling resumes. Today's energy does too, unless the pause runs past midnight: what the inverter produced after you paused it is then missing from that day.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).
