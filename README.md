# Delta M-Series solar inverters

[![Build](https://github.com/funkadelic/ha-delta-m-series/actions/workflows/tests.yml/badge.svg)](https://github.com/funkadelic/ha-delta-m-series/actions/workflows/tests.yml)
[![Codecov](https://img.shields.io/codecov/c/github/funkadelic/ha-delta-m-series?logo=codecov)](https://codecov.io/gh/funkadelic/ha-delta-m-series)
[![Release](https://img.shields.io/github/release/funkadelic/ha-delta-m-series.svg)](https://github.com/funkadelic/ha-delta-m-series/releases)
[![License](https://img.shields.io/github/license/funkadelic/ha-delta-m-series.svg)](LICENSE)
[![HACS](https://img.shields.io/badge/HACS-Default-blue.svg)](https://github.com/hacs/default)

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/custom_components/delta_m_series/brand/icon.png" alt="A Delta M-series solar inverter" width="200"></picture>

A Home Assistant integration for Delta M-series solar inverters (tested on the M4-TL-US and M8-TL-US, with [other models](#supported-inverters) set up as untested). It reads live production data from the inverter over Bluetooth, through a Bluetooth adapter on Home Assistant or an ESPHome Bluetooth proxy. You can add each inverter to the Energy dashboard as a solar production source.

The integration reads data and has no controls for changing the inverter's settings. It needs no cloud account and no wiring, and it contacts nothing on the internet unless you turn on the [firmware update check](#firmware-update-check).

[![Open your Home Assistant instance and open Delta M-Series in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=funkadelic&repository=ha-delta-m-series&category=integration)

## What you can use it for

- Track each inverter's solar production in the Energy dashboard, hour by hour.
- Compare the PV strings to spot one that is shaded or has stopped producing.
- Get a notification when an inverter logs an event, such as a fault.
- Run the dishwasher or charge a car while the solar production can cover it.

[Automation examples](#automation-examples) has two automations to start from.

## Features

Each inverter appears as its own device in Home Assistant, with these sensors:

| Sensor                | Unit of measure |
| --------------------- | --------------- |
| Lifetime energy       | kWh             |
| Today's energy        | kWh             |
| AC power              | W               |
| AC voltage            | V               |
| AC current            | A               |
| AC frequency          | Hz              |
| PV power              | W               |
| PV1, PV2, PV3 voltage | V               |
| PV1, PV2, PV3 current | A               |
| Status code           | none            |
| Error code            | none            |
| Last event            | date and time   |
| Firmware version      | none            |
| ZigBee status         | none            |
| ZigBee signal         | dBm             |
| ZigBee PAN ID         | none            |

A PV string is a group of solar panels wired to one input. The number of PV voltage and current sensors depends on the model; see [Supported inverters](#supported-inverters). Status code and Error code are the raw numbers the inverter sends. The ZigBee sensors cover the link between the inverter and a gateway such as Tesla's Solar Gateway.

**Firmware version** is the inverter's system firmware. The device page also shows the model, the serial number and all three firmware versions (system, power and safety). The power and safety firmware versions appear once the inverter is awake.

At night the inverter stops answering for the AC and PV string sensors, so they show as unavailable. **PV power** still answers and shows 0 W.

**PV power** reads low, so use **AC power** for what the inverter produces. PV power is what comes in from the panels and should be slightly above AC power, because some is lost in the conversion. Over three days of hourly averages, it was about 7% below AC power on our M4-TL-US and 2% below on our M8-TL-US. AC power was within 2% of an Emporia Vue 2 energy monitor in the service panel. The inverter itself reports the low number.

This is an M8-TL-US on its device page, with the [firmware update check](#firmware-update-check) turned on:

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/docs/images/device-page.png" alt="The device page. Sensors card: AC current, frequency, power and voltage, Lifetime energy, PV power, current and voltage of three PV strings, and Today's energy. Configuration card: the Pause polling switch. Diagnostic card: Error code, Firmware update, Firmware version, Last event, Status code, ZigBee PAN ID, ZigBee signal and ZigBee status" width="838"></picture>

### How often it updates

- While the inverter is producing, Home Assistant reads it every 30 seconds.
- Once the inverter goes to sleep (it has stopped producing, usually around dusk), it is read every 5 minutes, and every 30 minutes after sunset. That leaves the M Professional or M Tool app more time to connect. Reading speeds up again when the inverter wakes.
- **Today's energy** resets at midnight on the inverter. It can take up to about an hour for the reset to show.
- The ZigBee sensors are read every 5 minutes by day and about every 30 minutes at night, and the event log once an hour.

### Outages

The inverter keeps producing while Home Assistant can't reach it, for example during a pause or a restart, and it stores its own power curve. Once the connection is back, the integration reads that curve and fills the missing hours of **Lifetime energy** and **AC power** in Home Assistant's long-term statistics. The Energy dashboard then shows the production in the hours it happened, not all at once.

To read the curve, the integration first sends the inverter the range of samples to return. None of its other requests send a value. The M Professional app sends the same range requests, and tests on the M4-TL-US and M8-TL-US found no changed settings.

- It covers outages of 10 minutes to 16 hours. Longer ones stay as they are.
- If an outage can't be filled, because it was too long, the numbers don't match or writing them keeps failing, Home Assistant shows an issue under **Settings > Repairs** with the time of the outage. A pause of more than 16 hours counts too. **Lifetime energy** is still right, but the missed production then shows in the hour the connection came back.
- The inverter stores one sample every 5 minutes without a time, so energy near the edge of an hour can land in the hour next to it.
- **Today's energy** and the detailed history graphs are not filled.

### Event log

The inverter keeps its last 20 events, the same list M Professional shows as System Log. The **Last event** sensor shows when the newest one happened, and its `events` attribute holds the whole list. Home Assistant reads the log once an hour, so a new event can take that long to appear. The times come from the inverter's own clock, read as Home Assistant's time zone.

To show the list as a table, add a Markdown card to a dashboard. Replace `sensor.m4_tl_us_7890_last_event` with the entity ID of your own **Last event** sensor, which its settings dialog shows:

```yaml
type: markdown
title: Inverter events
content: |-
  | Time | Event | Change |
  |------|-------|--------|
  {% for e in state_attr('sensor.m4_tl_us_7890_last_event', 'events') or [] -%}
  | {{ (e.time or 'unknown') | replace('T', ' ') }} | {{ e.event or e.raw }} | {{ e.change or 'unknown' }} |
  {% endfor %}
```

An event the integration can't name yet shows its raw bytes instead. An event without a readable date shows `unknown` as its time, and the **Last event** sensor skips it.

### Pause polling

Each inverter has a **Pause polling** switch on its device page. Turn it on and Home Assistant disconnects from that inverter and stays away until you turn it off. Use it when you want to connect with Delta's M Professional or M Tool app, because the inverter accepts one Bluetooth connection at a time and Home Assistant normally holds it. For what the sensors show during a pause, see [Using the M Professional or M Tool app](#using-the-m-professional-or-m-tool-app).

### Firmware update check

Home Assistant can tell you when newer firmware is listed for an M4-TL-US or M8-TL-US. This is off by default, because it is the only thing in the integration that uses the internet.

To turn it on, open the inverter's device page, select the disabled **Firmware update** entity, open its settings and turn on **Enabled**. Do this for each inverter you want checked. To stop the check, disable the entity again.

- Once a day, and when Home Assistant starts, it makes one web request per enabled inverter for a list of firmware files, to the same server the M Professional app uses. That server is on the domain of Delta Networks (Xiamen), which appears to be a Delta group company. It sends nothing about your inverter, but the server sees your IP address, as with any website.
- **Firmware update** shows **Update available** or **Up-to-date**. Select it to see the installed and the latest version. It never downloads or installs firmware; use the M Professional or M Tool app for that.
- The list doesn't say which models a version is for, so check in the app before you update.
- The connection to that server is not encrypted, and the list isn't documented. If it goes away, the entity keeps the last version it saw, or shows as unknown after a restart.

### Diagnostics

Choose **Download diagnostics** on the inverter's device page (**Settings > Devices & services > Delta M-Series**, then the inverter) to get a file for troubleshooting. Home Assistant reads the inverter right away for it. The file holds:

- The latest readings, firmware versions, polling state and Bluetooth signal
- The event log, with the raw bytes of every event
- The ZigBee status, signal and PAN ID
- Eight raw values the M Professional app reads all the time. Some may be fault flags, so download the file during a fault if you can.

The file leaves out the inverter's serial number and its Bluetooth and ZigBee addresses.

## What you need

- A Delta M-series US inverter from [Supported inverters](#supported-inverters).
- Home Assistant 2026.12 or newer.
- A Bluetooth adapter on Home Assistant in range of the inverter, or an ESPHome Bluetooth proxy near it. [Set up](#set-up) has the details.

## Supported inverters

| Model | Tested | PV strings with sensors created in HA |
| ----- | ------ | ------------------------------------- |
| M4-TL-US | Yes | 2 |
| M5-TL-US | No | 2 |
| M6-TL-US | No | 3 |
| M8-TL-US | Yes | 3 |
| M10-TL-US | No | 2 |
| M10-4-TL-US | No | 3 of 4 |

The integration sets up the untested models like the tested ones. For each, Home Assistant also shows an issue under **Settings > Repairs** with a link to a GitHub report that has the model and the integration version filled in. Please send it with the [diagnostics file](#diagnostics) attached.

The M10-4-TL-US has four PV strings, but only the first three (PV1-PV3) get their own sensors; the **PV power** sensor still includes the fourth. Adding PV4 needs a Bluetooth log of M Professional reading an M10-4-TL-US. If you own one and use Android, turn on **Bluetooth HCI snoop log** in Developer options, open the screen in M Professional that shows live PV readings, then open an [issue](https://github.com/funkadelic/ha-delta-m-series/issues) saying you have a log. The log holds the inverter's serial number, so don't attach it to the public issue.

See Delta's [M-series page](https://www.delta-americas.com/en-US/products/Solar-Inverters/3998) for the full range.

## Install

The easiest way to add the integration is the **Open your Home Assistant instance** button at the top of this page. It opens Delta M-Series in the Marketplace. Select **Install**, restart Home Assistant if it asks you to, then continue with [Set up](#set-up).

To add it by hand instead:

1. Go to **Settings > Marketplace**, select **Add from link**, enter `https://github.com/funkadelic/ha-delta-m-series` and select **Add**. Adding a repository this way needs a GitHub account; if GitHub is not connected yet, the Marketplace asks you to connect it.
2. Open **Delta M-Series** and select **Install**. Restart Home Assistant if it asks you to.
3. Continue with [Set up](#set-up).

## Set up

Home Assistant needs a Bluetooth adapter in range of the inverter, or an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy/) near it. A proxy is a small Wi-Fi or Ethernet device that extends Home Assistant's Bluetooth range. It must allow active connections (`active: true`, the default on ESP32 boards).

The Bluetooth connection to each inverter has to be strong and steady. With a weak one, readings fail now and then and the sensors drop in and out. ESPHome Bluetooth proxies are supported, and that is how the maintainer reads his two Delta inverters.

1. Close M Professional or M Tool if it is connected. The inverter accepts one Bluetooth connection at a time and can't be found while an app holds it.
2. Go to **Settings > Devices & services**. Home Assistant finds the inverter by its Bluetooth name and shows it as discovered. Select **Add**, then confirm.
3. If it is not listed, select **Add integration**, choose **Delta M-Series** and pick the inverter. Inverters you dismissed or ignored earlier are listed too.
4. Repeat for each inverter. Every inverter is its own device.

There is nothing to enter. Home Assistant reads the model and serial number from the inverter.

## Home Assistant Energy dashboard

**Lifetime energy** works as a solar source in Home Assistant's Energy dashboard.

1. Go to **Settings > Dashboards > Energy**.
2. Under **Solar panels**, select **Add solar production**.
3. For **Solar production energy**, choose the inverter's **Lifetime energy** sensor. With multiple inverters, add each one separately.
4. For **Solar production power**, choose the inverter's **AC power** sensor. The Energy dashboard then shows what your inverters are producing right now, on its **Now** tab.

If another meter in Home Assistant already measures the same solar production, add only one of them. With both, the dashboard counts your production twice.

## Ready-made dashboard

There are two dashboards you can copy, one for [a single inverter](docs/dashboards/one-inverter.yaml) and one for [two inverters](docs/dashboards/two-inverters.yaml). Both use only cards that come with Home Assistant. They have four tabs: Overview, Details, Grid and Event log. A notice appears at the top of the Overview when an inverter reports an error or status code other than 0, stops responding or has logged an event in the last 14 days.

1. Copy the file into a text editor and replace the example names, such as `m4_tl_us_7890`, with the ones in your own entity IDs. The comments at the top of the file list what to change.
2. In Home Assistant, go to **Settings > Dashboards**, add a new dashboard from scratch and open it.
3. Select the pencil to edit it, then choose **Raw configuration editor** from the three-dot menu.
4. Replace everything there with your edited text and save.

With one inverter, the Overview shows its production, and Details shows each PV string:

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/docs/images/dashboard-one-overview.png" alt="Overview tab for one inverter: a notice about a logged event, power now, energy today and lifetime energy, energy per day for the last 7 days, and AC power and energy per hour for one day." width="838"></picture>

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/docs/images/dashboard-one-details.png" alt="Details tab for one inverter: PV power and AC power, voltage and current of three PV strings, and the status code, error code and ZigBee tiles." width="838"></picture>

With two, the Overview adds combined totals, each inverter's share of the power and stacked charts:

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/docs/images/dashboard-two-overview.png" alt="Overview tab for two inverters: combined power and energy, the share of each inverter, the numbers of each inverter, and stacked charts of AC power, energy per hour and energy per day." width="838"></picture>

The Grid tab puts both inverters on the same charts. If both lines move together, look at the grid or the wiring they share. If only one moves, look at that inverter:

<picture><img src="https://raw.githubusercontent.com/funkadelic/ha-delta-m-series/main/docs/images/dashboard-two-grid.png" alt="Grid tab for two inverters: AC voltage, AC frequency and AC current, each with both inverters on one chart and a note on what is normal and what to look for." width="838"></picture>

## Automation examples

To use one, go to **Settings > Automations & scenes**, create a new automation, choose **Edit in YAML** from the three-dot menu and paste it in. Replace the entity ID with the one from your own inverter. Both show their message in Home Assistant's notifications; to get it on your phone, swap the action for your phone's notify action.

### Tell me when the inverter logs an event

The event log is read once an hour, so the message can come up to an hour after the event.

```yaml
alias: Inverter logged an event
triggers:
  - trigger: state
    entity_id: sensor.m4_tl_us_7890_last_event
    not_from:
      - unavailable
      - unknown
    not_to:
      - unavailable
      - unknown
actions:
  - action: persistent_notification.create
    data:
      title: Inverter event
      message: >-
        {{ (trigger.to_state.attributes.events | selectattr('time') | first).event or 'An event without a known name' }}
```

### Tell me when there is plenty of sun

This one waits until **AC power** has been above 3000 W for 10 minutes. Pick a number that fits your inverter.

```yaml
alias: Plenty of solar power
triggers:
  - trigger: power.crossed_threshold
    target:
      entity_id: sensor.m4_tl_us_7890_ac_power
    options:
      threshold:
        type: above
        value:
          number: 3000
          unit_of_measurement: W
      for: "00:10:00"
actions:
  - action: persistent_notification.create
    data:
      title: Plenty of solar power
      message: A good time to run the dishwasher.
```

## Using the M Professional or M Tool app

An inverter accepts one Bluetooth connection at a time, and by day Home Assistant holds it, so the M Professional or M Tool app can't connect. Turn on **Pause polling** on the inverter's device page and Home Assistant disconnects and leaves that inverter alone until you turn the switch off again. A restart of Home Assistant does not end the pause. Each inverter has its own switch.

While paused, **Lifetime energy**, **Today's energy**, **Last event** and **Firmware version** keep their last value, and the other sensors are unavailable. If Home Assistant restarts during a pause, **Last event** is unavailable too until you turn the switch off. **Lifetime energy** catches up once polling resumes. **Today's energy** does too, unless the pause runs past midnight: what the inverter produced after you paused it is then missing from that day.

## Updating and removing

Updates arrive through the Marketplace. Home Assistant shows an update for Delta M-Series under **Settings**, and you install it there.

To remove an inverter, go to **Settings > Devices & services > Delta M-Series**, open the three-dot menu of that inverter and select **Delete**. To remove the integration itself, delete every inverter first, then uninstall Delta M-Series in the Marketplace.

Removing it changes nothing on the inverter.

## Troubleshooting

### Home Assistant doesn't find the inverter

- An app is connected. The inverter stops announcing itself while M Professional, M Tool or anything else holds its one connection. Close the app and wait about a minute.
- The inverter is out of range. Move the Bluetooth adapter or proxy closer.
- The proxy doesn't allow active connections. Check that its ESPHome configuration has `bluetooth_proxy:` with `active: true`.

### The sensors are unavailable at night

That is normal. The inverter sleeps without sun and stops answering for the AC and PV string sensors. They return in the morning.

### Repairs shows "No readings from" an inverter

Home Assistant hasn't been able to read the inverter for 2 hours or more, day or night. Check that the proxy or adapter has power and is online, and close any app connected to the inverter. The issue goes away with the next reading. While **Pause polling** is on, it doesn't appear.

### Readings drop in and out during the day

The Bluetooth signal is too weak. The [diagnostics file](#diagnostics) shows the signal strength of the inverter as Home Assistant last heard it, and which adapter or proxy heard it. As a rough guide, the maintainer's M8-TL-US sits around -82 dBm at its proxy and still loses a reading now and then. Closer to 0 is stronger. Move the adapter or proxy nearer to the inverter, or add a second proxy.

### Reporting a problem

Open an issue at <https://github.com/funkadelic/ha-delta-m-series/issues>. Say which inverter model you have, your Delta M-Series and Home Assistant versions, and whether you use a Bluetooth adapter or a proxy, and attach the [diagnostics file](#diagnostics).

For a suspected security problem, follow [SECURITY.md](SECURITY.md) and don't open a public issue.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).
