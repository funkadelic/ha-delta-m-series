# Changelog

## [0.8.1](https://github.com/funkadelic/ha-delta-m-series/compare/v0.8.0...v0.8.1) (2027-01-01)


### Other Changes

* add ready-made dashboards for one and two inverters ([#55](https://github.com/funkadelic/ha-delta-m-series/issues/55)) ([d290e55](https://github.com/funkadelic/ha-delta-m-series/commit/d290e5539bfc3f663be1203b5d762761d23edbdf))
* bump actions/create-github-app-token from 3.4.0 to 3.5.0 ([#59](https://github.com/funkadelic/ha-delta-m-series/issues/59)) ([77c0773](https://github.com/funkadelic/ha-delta-m-series/commit/77c077328a8fc3b367341e2f54be638b6064fa33))
* bump amannn/action-semantic-pull-request ([#63](https://github.com/funkadelic/ha-delta-m-series/issues/63)) ([6aa156c](https://github.com/funkadelic/ha-delta-m-series/commit/6aa156c71c9a3a37a0b2aa24120b94a31a7ae6a0))
* bump googleapis/release-please-action ([#58](https://github.com/funkadelic/ha-delta-m-series/issues/58)) ([10653f9](https://github.com/funkadelic/ha-delta-m-series/commit/10653f9e0e4ca4ae9ed9d6a7b24ecfafdbea25b5))
* bump mypy from 2.4.1 to 2.5.0 in the pip group across 1 directory ([#57](https://github.com/funkadelic/ha-delta-m-series/issues/57)) ([669a513](https://github.com/funkadelic/ha-delta-m-series/commit/669a513d7aaf6fa068b84b0d04a50cba26a3ebf4))
* bump SonarSource/sonarqube-scan-action from 8.5.1 to 9.0.0 ([#60](https://github.com/funkadelic/ha-delta-m-series/issues/60)) ([613a2c0](https://github.com/funkadelic/ha-delta-m-series/commit/613a2c019deecbdd075f366d57a186249e54ad90))
* bump the pip-patch group with 2 updates ([#56](https://github.com/funkadelic/ha-delta-m-series/issues/56)) ([91af9e2](https://github.com/funkadelic/ha-delta-m-series/commit/91af9e241433ed951e9a3754a857aff0b4f822a5))
* explain the request that selects power curve samples ([#61](https://github.com/funkadelic/ha-delta-m-series/issues/61)) ([06e4cdb](https://github.com/funkadelic/ha-delta-m-series/commit/06e4cdbef98dcb3f8312b733f9a9d62f3354df8b))
* note that PV power reads low ([#53](https://github.com/funkadelic/ha-delta-m-series/issues/53)) ([a25e2fe](https://github.com/funkadelic/ha-delta-m-series/commit/a25e2fe71202c84d31ddfedc87341ef502dcaa06))
* update the README for the HACS default listing ([#62](https://github.com/funkadelic/ha-delta-m-series/issues/62)) ([6755cfe](https://github.com/funkadelic/ha-delta-m-series/commit/6755cfe68643272ebce6ed33198ab1a3ac5abf18))

## [0.8.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.7.1...v0.8.0) (2026-12-22)


### What's new

- Each inverter has a new **Firmware version** sensor, which shows the system firmware it runs.
- Home Assistant can now tell you when newer firmware is listed for an M4-TL-US or M8-TL-US. This is off by default, because it uses the internet. To turn it on, open the inverter's device page, select the disabled **Firmware update** entity, open its settings and turn on **Enabled**.
- The check only shows the installed and the latest version. To install an update, use the M Professional or M Tool app.

### Added

* add an opt-in firmware update check ([#51](https://github.com/funkadelic/ha-delta-m-series/issues/51)) ([10359bc](https://github.com/funkadelic/ha-delta-m-series/commit/10359bc07c2e1cb8f5eb7a083b1e53c6ec1e09ec))


### Fixed

* stop the Bluetooth hold script losing replies and stalling ([#50](https://github.com/funkadelic/ha-delta-m-series/issues/50)) ([76501e1](https://github.com/funkadelic/ha-delta-m-series/commit/76501e1172fabf02e5159c0ba11751c430a2e24e))


### Changed

* clear open Sonar findings ([#47](https://github.com/funkadelic/ha-delta-m-series/issues/47)) ([80fd8e9](https://github.com/funkadelic/ha-delta-m-series/commit/80fd8e9f738768a28cca5a0890474b32437b6706))


### Other Changes

* set the Snyk Python version to 3.14 ([#49](https://github.com/funkadelic/ha-delta-m-series/issues/49)) ([85d04e6](https://github.com/funkadelic/ha-delta-m-series/commit/85d04e68fadaf79106c4c1f9f652047e3a7fdbfb))
* show the firmware entities in the device page image ([#52](https://github.com/funkadelic/ha-delta-m-series/issues/52)) ([37d685a](https://github.com/funkadelic/ha-delta-m-series/commit/37d685af1624a3ebc746f02c557904a483a4e801))

## [0.7.1](https://github.com/funkadelic/ha-delta-m-series/compare/v0.7.0...v0.7.1) (2026-12-19)


### What's new

- Power, voltage, current and energy readings now update without waiting for the event log, ZigBee and firmware reads, which run in the background.
- The integration's log messages now use the inverter's name instead of its Bluetooth address, and show only the last four digits of its serial number. Connection errors also leave out the address of the Bluetooth proxy or adapter. If you post a log from an earlier version in an issue, remove the addresses and serial number first.
- When an outage can't be filled in because there are no hourly statistics near it, the log now gives that reason. Before, it said the statistics were edited or held a reset.

### Fixed

* keep serial numbers and Bluetooth addresses out of logged errors ([#46](https://github.com/funkadelic/ha-delta-m-series/issues/46)) ([55e2db1](https://github.com/funkadelic/ha-delta-m-series/commit/55e2db18a7c5be356b5a204a252fb3f1bae7d1df))
* keep the Bluetooth address and serial number out of the log ([#41](https://github.com/funkadelic/ha-delta-m-series/issues/41)) ([7de99ef](https://github.com/funkadelic/ha-delta-m-series/commit/7de99ef12b04b609ef2988bc0b3f59218bb8e8d7))
* show live readings without waiting for the event log and ZigBee reads ([#44](https://github.com/funkadelic/ha-delta-m-series/issues/44)) ([b7bf331](https://github.com/funkadelic/ha-delta-m-series/commit/b7bf3313d1e53b58f785c65ae0d43076f6f12e86))


### Changed

* type check readings from the inverter to the sensor ([#45](https://github.com/funkadelic/ha-delta-m-series/issues/45)) ([e28f7d8](https://github.com/funkadelic/ha-delta-m-series/commit/e28f7d88fba334798ecfd207d825cf7066d45db6))


### Other Changes

* bump the pip-patch group with 2 updates ([#43](https://github.com/funkadelic/ha-delta-m-series/issues/43)) ([ab32f64](https://github.com/funkadelic/ha-delta-m-series/commit/ab32f645ecb4cd467b28f7fbde4c5ffdf8c9a049))

## [0.7.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.6.0...v0.7.0) (2026-12-18)


### What's new

- Home Assistant now shows an issue under **Settings > Repairs** when it hasn't been able to read an inverter for 2 hours or more. The issue goes away with the next reading, and you won't see it while **Pause polling** is on.
- You also get an issue there when Home Assistant can't fill in the production it missed during an outage, for example because the outage lasted more than 16 hours. It gives the time of the outage.
- Status code, Error code, ZigBee status, ZigBee PAN ID and the **Pause polling** switch now have their own icons.
- When you add an inverter, the form now says which inverters are in the list: those in Bluetooth range that you haven't set up yet.
- The README has two automation examples: a notification when the inverter logs an event, and one when there is plenty of solar power.

### Added

* add icons, setup help text and automation examples ([#36](https://github.com/funkadelic/ha-delta-m-series/issues/36)) ([3eec151](https://github.com/funkadelic/ha-delta-m-series/commit/3eec151284ccf1096ae10fe2e4d9a43bbceaa612))
* warn in Repairs about an unreachable inverter or an unfilled outage ([#40](https://github.com/funkadelic/ha-delta-m-series/issues/40)) ([ca490be](https://github.com/funkadelic/ha-delta-m-series/commit/ca490be915d19838bc707496b27f139a0ec279b4))


### Fixed

* warn when an outage fill misses the 5-minute statistics ([#37](https://github.com/funkadelic/ha-delta-m-series/issues/37)) ([ffa8b22](https://github.com/funkadelic/ha-delta-m-series/commit/ffa8b2227fa8cfb9fc8423e56427790e34bdeffc))


### Other Changes

* settle three open quality scale rules as exempt ([#39](https://github.com/funkadelic/ha-delta-m-series/issues/39)) ([3b4a55f](https://github.com/funkadelic/ha-delta-m-series/commit/3b4a55f1d06d99c77b03c45ba495ea0e66b52470))

## [0.6.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.5.0...v0.6.0) (2026-12-18)


### What's new

- You can now add the M5-TL-US, M6-TL-US, M10-TL-US and M10-4-TL-US to Home Assistant. These models have not been tested yet, so some readings may be missing or wrong. After you add one, Home Assistant shows an issue under **Settings > Repairs** with a link to send a report.
- On the M10-4-TL-US, only the first three of its four PV strings have their own voltage and current sensors. PV power still includes all four.
- The device page now shows the power and safety firmware versions when either one is 1.1.0. Before, it left both out.

### Added

* set up the other US M-series models as untested ([#26](https://github.com/funkadelic/ha-delta-m-series/issues/26)) ([05b5cde](https://github.com/funkadelic/ha-delta-m-series/commit/05b5cdec054661f633b28cd02732032b4d2edbfa))
* translate the reasons an inverter shows as unavailable ([#30](https://github.com/funkadelic/ha-delta-m-series/issues/30)) ([29ee796](https://github.com/funkadelic/ha-delta-m-series/commit/29ee79652a216a56143b0b9b983f0262cf12f75e))


### Fixed

* decode AC power by the width of the reply ([#25](https://github.com/funkadelic/ha-delta-m-series/issues/25)) ([ce88924](https://github.com/funkadelic/ha-delta-m-series/commit/ce88924b315535d731124038135167ede0ac92b4))
* show power and safety firmware 1.1.0 when it is the real version ([#32](https://github.com/funkadelic/ha-delta-m-series/issues/32)) ([3cec22f](https://github.com/funkadelic/ha-delta-m-series/commit/3cec22f89c1b137fdbd66cb1f3f45d1be3d7425e))


### Changed

* give the energy sensors their own class ([#29](https://github.com/funkadelic/ha-delta-m-series/issues/29)) ([5137450](https://github.com/funkadelic/ha-delta-m-series/commit/5137450ab21e206e9001be46c4764beeb4bcfa28))
* move the optional reads out of the coordinator ([#33](https://github.com/funkadelic/ha-delta-m-series/issues/33)) ([f50d072](https://github.com/funkadelic/ha-delta-m-series/commit/f50d0729cbd1879498c5c6ce3567661bf81b38cc))
* remove two constants nothing reads ([#24](https://github.com/funkadelic/ha-delta-m-series/issues/24)) ([0a86fe5](https://github.com/funkadelic/ha-delta-m-series/commit/0a86fe5fd1d04efb4782933243f4b20753801372))
* tidy the reconnect and disconnect code ([#31](https://github.com/funkadelic/ha-delta-m-series/issues/31)) ([88c97d7](https://github.com/funkadelic/ha-delta-m-series/commit/88c97d777e83c33207895a169a6f6328eb4b16eb))


### Other Changes

* add mutmut mutation testing ([#34](https://github.com/funkadelic/ha-delta-m-series/issues/34)) ([31b92e6](https://github.com/funkadelic/ha-delta-m-series/commit/31b92e6554fd7f360a87ca92eeb1abad211a9599))
* add quality scale file ([#28](https://github.com/funkadelic/ha-delta-m-series/issues/28)) ([5c97cde](https://github.com/funkadelic/ha-delta-m-series/commit/5c97cdec4ffbedcb5f40d206c6f76762e15b877d))
* check the energy guards at their exact limits ([#35](https://github.com/funkadelic/ha-delta-m-series/issues/35)) ([7cc54f0](https://github.com/funkadelic/ha-delta-m-series/commit/7cc54f047f8ef4c3190925e1fdb602d850d57ad2))

## [0.5.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.4.0...v0.5.0) (2026-12-17)


### What's new

- A new Pause polling switch on each inverter's device page disconnects Home Assistant so you can use Delta's M Professional or M Tool app, then reconnects when you turn it off.
- When Home Assistant misses part of the day (a pause, a restart, a Bluetooth dropout), it fills the missing hours of energy and AC power in the statistics from the inverter's own stored power curve, so the Energy dashboard and history graphs show the energy in the hours it was produced.
- Lifetime energy and Today's energy now show kWh on newly added inverters. Inverters added earlier keep Wh until you change the unit in the sensor's settings.

### Added

* add a switch that frees the inverter for M Professional ([#18](https://github.com/funkadelic/ha-delta-m-series/issues/18)) ([52a306d](https://github.com/funkadelic/ha-delta-m-series/commit/52a306d54c8224cd84645dae5b717cd284abee6a))
* fill outages in the statistics from the inverter's power curve ([#19](https://github.com/funkadelic/ha-delta-m-series/issues/19)) ([8b631ad](https://github.com/funkadelic/ha-delta-m-series/commit/8b631adf29f865f12baaedb7caefeaf5b577d9bb))
* show lifetime and today's energy in kWh by default ([#23](https://github.com/funkadelic/ha-delta-m-series/issues/23)) ([62f5fa6](https://github.com/funkadelic/ha-delta-m-series/commit/62f5fa614c2c7a76e882f78048c5aa2c46eb64af))


### Other Changes

* add a security policy ([#20](https://github.com/funkadelic/ha-delta-m-series/issues/20)) ([47242fe](https://github.com/funkadelic/ha-delta-m-series/commit/47242feb93f56d55db2b35857687f835158a87fd))
* add install, setup and troubleshooting to the README ([#22](https://github.com/funkadelic/ha-delta-m-series/issues/22)) ([5797a4f](https://github.com/funkadelic/ha-delta-m-series/commit/5797a4f79cbdcef2b980906e1eb0bb926ef6b234))

## [0.4.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.3.0...v0.4.0) (2026-12-16)


### What's new

- The new Last event sensor shows when the inverter last logged a fault or warning. Its details hold the last 20 events, the same list M Professional shows as System Log. The README has a dashboard card that shows them as a table.
- New ZigBee status, signal and PAN ID sensors show the inverter's link to its gateway, such as Tesla's.
- You can download a diagnostics file from the inverter's device page and attach it to a bug report. It leaves out the serial number and the Bluetooth and ZigBee addresses.

### Added

* show the inverter's event log and ZigBee link ([#16](https://github.com/funkadelic/ha-delta-m-series/issues/16)) ([af1d49c](https://github.com/funkadelic/ha-delta-m-series/commit/af1d49c8aeaaf9f47b16a943edeb5d0f8f85c7fd))

## [0.3.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.2.0...v0.3.0) (2026-12-16)


### What's new

- New sensors for the inverters: PV power, plus the voltage and current of each string (two on the M4-TL-US, three on the M8-TL-US).
- The M8-TL-US is now tested in Home Assistant.
- The device page shows the inverter's firmware versions. The power and safety versions appear once the inverter is awake.
- Status code and Error code show the raw numbers the inverter sends.
- Lifetime energy catches up after an outage of many months. Before, it could stay stuck at the old value.

### Added

* add PV, status code and firmware readings ([#14](https://github.com/funkadelic/ha-delta-m-series/issues/14)) ([ff9fe6c](https://github.com/funkadelic/ha-delta-m-series/commit/ff9fe6cc2a980c336f8819e9bb8752ac9c78592e))


### Other Changes

* bump googleapis/release-please-action ([#13](https://github.com/funkadelic/ha-delta-m-series/issues/13)) ([a222afa](https://github.com/funkadelic/ha-delta-m-series/commit/a222afa9fa36ca600e6509be67fe30ee1620ef2e))
* group Dependabot patch updates separately ([#11](https://github.com/funkadelic/ha-delta-m-series/issues/11)) ([5e39916](https://github.com/funkadelic/ha-delta-m-series/commit/5e3991657da24f81db5ff1d7e89eddea5a791551))
* say we don't know yet what the status and error codes mean ([#15](https://github.com/funkadelic/ha-delta-m-series/issues/15)) ([5bb2b20](https://github.com/funkadelic/ha-delta-m-series/commit/5bb2b2056d087f04d49e9c5f9bbeb31101a3d970))

## [0.2.0](https://github.com/funkadelic/ha-delta-m-series/compare/v0.1.0...v0.2.0) (2026-12-14)


### What's new

- You can now add an inverter without waiting for Home Assistant to prompt you. Go to Settings > Devices & services > Add integration, choose Delta M-Series and pick an inverter in Bluetooth range. Inverters you dismissed or ignored earlier are listed too.
- M Professional has more time to connect at night. Once the sun is down and the inverter is asleep, Home Assistant checks it every 30 minutes instead of every 5. Today's energy can take up to about an hour after midnight to reset.

### Added

* list inverters in range under Add integration ([#10](https://github.com/funkadelic/ha-delta-m-series/issues/10)) ([0f284e7](https://github.com/funkadelic/ha-delta-m-series/commit/0f284e75655e0843e97ed71a546450109734089c))
* poll every 30 minutes while the inverter sleeps at night ([#8](https://github.com/funkadelic/ha-delta-m-series/issues/8)) ([4403c92](https://github.com/funkadelic/ha-delta-m-series/commit/4403c922c1aeccd469baa33b7e4e341201172548))

## 0.1.0 (2026-12-14)


### What's new

- See your Delta M-series solar inverter in Home Assistant over Bluetooth, with no cloud account or extra wiring. You get AC power, voltage, current and frequency, plus today's and lifetime energy. Lifetime energy works as a solar source in the Energy dashboard.
- Home Assistant finds the inverter when it's in range of your Bluetooth adapter or an ESPHome Bluetooth proxy with active connections. Go to Settings > Devices & services and select Add on the discovered inverter. The M4-TL-US is tested. The M8-TL-US is discovered too, but hasn't been tested in Home Assistant yet.
- Your energy totals show right away after a Home Assistant restart. If the connection drops, readings return once the inverter is back in range.
- The integration only reads from the inverter and never changes its settings. The inverter accepts one Bluetooth connection at a time, so M Professional won't list it during the day while Home Assistant is connected.


### Added

* add brand icon ([#5](https://github.com/funkadelic/ha-delta-m-series/issues/5)) ([62145c3](https://github.com/funkadelic/ha-delta-m-series/commit/62145c390c20c1b136ce44bb540ddbd21f376ad8))
* add protocol module, CI and release tooling ([b53a4aa](https://github.com/funkadelic/ha-delta-m-series/commit/b53a4aa34799a36e8cdfa1816d087511b323179d))
* keep readings going through restarts and dropped connections ([#7](https://github.com/funkadelic/ha-delta-m-series/issues/7)) ([effd9b6](https://github.com/funkadelic/ha-delta-m-series/commit/effd9b64cdaf8773cb848d256029bfbb8d16d1c2))
* read M4 inverter energy and power over Bluetooth ([#6](https://github.com/funkadelic/ha-delta-m-series/issues/6)) ([bd7d7e0](https://github.com/funkadelic/ha-delta-m-series/commit/bd7d7e0e013c79fb18a546d0a4ad5f960a3302a4))


### Fixed

* start the first release at 0.1.0 ([#4](https://github.com/funkadelic/ha-delta-m-series/issues/4)) ([a3b8982](https://github.com/funkadelic/ha-delta-m-series/commit/a3b898205f4f198169e485d6ea10378e45f200c5))


### Other Changes

* bump astral-sh/setup-uv from 10.4.0 to 10.4.2 in the actions group ([#3](https://github.com/funkadelic/ha-delta-m-series/issues/3)) ([860d175](https://github.com/funkadelic/ha-delta-m-series/commit/860d17570f5bb463bac621f1efb68f1492cf961a))
