# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.2] - 2027-01-02

### Changed

- Infrared receiver, on Home Assistant 2027.1 and later: its state, the time of the last signal,
  changes only when an integration that listens to it recognizes the signal. This is a change in
  Home Assistant; before, every captured signal changed it.
- **Marketplace connectivity filter** - the manifest declares `infrared` and `network`.

## [1.1.1] - 2026-12-30

### Fixed

- Firmware update entity, with firmware after 4.1.3: that firmware answers with an error when it
  could not read its update source, for example without internet. The entity then still shows the
  installed version, a repair for an incomplete kernel and an update that runs, instead of staying
  unknown after a start of Home Assistant; its `message` says why the check failed. The next check
  comes after 15 minutes, then after twice as long each time, up to 6 hours, since such a check can
  keep the Hub busy for minutes. A reconnect and a good check start again at 15 minutes. A Hub that
  does not answer at all is asked every 15 minutes, as before.

## [1.1.0] - 2026-12-30

### Added

- Export to Harmony-NG: a light's white and colour. A light with a colour temperature gets a
  White slider, from its warmest to its coldest, and one with colours a Color slider, all hues at
  full saturation. A light with only colours, such as an RGB strip, gets the White slider too, from
  2000 to 6500 K: Home Assistant mixes that white from its colours. The state reports tell the Hub
  which of the two the light shows, and its value. Both need firmware with the capability
  `ha_light_color`; an older Hub gets the same export as before.
- Export to Harmony-NG: thermostats and air conditioners (`climate` entities). Each becomes a Hub
  device with its target Temperature, a Mode and a Fan select, and On, Off and Toggle, those it has.
  The range of the target starts and ends at a whole step, also when the thermostat's own limits do
  not: one that works in Fahrenheit may start at 7.2 °C, and with steps of 1 °C its range starts at
  8. The state reports tell the Hub the target, the room's temperature, the mode and the fan speed.
  This needs firmware with the capability `ha_climate`; for an older Hub the export step does not
  offer them. A remote shows the Temperature greyed until its own firmware is updated too.
- Export to Harmony-NG: a key can change a slider by a step instead of setting it to a value: a
  light's brightness and white, a fan's speed, a cover's position, a media player's volume and a
  thermostat's target. The step is added to the value the entity has at that moment. This needs
  firmware with the capability `ha_value_by`; an older Hub gets the same export as before.
- Report state to Harmony-NG: a climate entity can tell whether a Hub device is on, for example an
  air conditioner the Hub sends infrared to.
- The Hub's remote has an `activity_target` attribute: while the Hub starts or stops an activity,
  the one it goes to, `PowerOff` for a power off. Until the change completes, `current_activity`
  is the activity before it, so an automation could tell that one starts, but not which. This needs
  firmware with the capability `activity_target`; on older firmware it stays empty.

### Changed

- Requires Home Assistant 2026.12.0 or newer (before: 2026.11.0).
- The integration is named Harmony-NG, as the project is, in HACS, on Home Assistant's
  integrations page and in the setup and options dialogs. The `harmony_ng` domain, entity ids
  and existing config entries stay as they are.
- Report state to Harmony-NG: a level that a key set or changed on an exported entity, such as a
  light's brightness or a thermostat's target, is reported after 0.2 seconds instead of 2, so the
  remote's screen shows the new value sooner. Reports still go at most once a second.
- A lost connection to the Hub is logged as information, not as an error: the Hub restarts after
  every update.

### Fixed

- Every Hub has its own repairs. With several Hubs, a repair of one took the place of the same
  repair of another, which then no longer showed. A repair that was ignored shows once more after
  the update.
- No more use of what Home Assistant removes in 2027.10, 2027.12 and 2028.2 (`UNDEFINED`,
  `UndefinedType`, unpacking a `DeviceInfo`, a device's `config_entries`, the `ATTR_` constants of
  the climate, light, fan, media player and remote integrations), nor the warnings about it.
- The connection to the Hub survives an error while an event is handled. Before, the integration
  got no more events, did not connect again and answered no command until a reload.
- A token the Hub no longer takes, or authentication turned on in the Hub, asks for a new token
  at once. Before, the entities stayed unavailable without a reason until a restart.
- One failed read of the Hub's devices and activities no longer makes every entity unavailable
  until the next change on the Hub: the entities stay and the read is tried again after 30 s.
- An event that arrives during such a read is kept, for example an activity that starts.
- The infrared emitters send commands with repeats, such as those of Marantz receivers. They
  failed because the gap between two repeats is longer than the Hub takes; it is cut to 65.5 ms.
- An action the Hub refuses shows the Hub's reason. Many of them said that the Hub was busy with
  another activity change.
- A remote that two Hubs list, because it was paired with another Hub while the first was off or out
  of range, is one device, with the Hub that heard it last. Before, it had a second device without
  entities, and in some cases the connection to a Hub ended. When the remote changes Hubs, its
  device and entities go along with their names, history and automations. A repair offers to unpair
  it from the Hub it left, and does so only after you confirm.
- One remote listed in two slots of a Hub is told in the log and no longer ends the connection.
- Export to Harmony-NG: a long error of a failed command no longer closes the connection to the
  Hub; an area with a long name no longer makes the Hub refuse the whole export; and a device that
  is part of another, such as an outlet of a power strip, is in the area of that one.
- Export to Harmony-NG: the preview and the documentation tell what the remotes show today, and
  what stays on the Hub when the integration is removed.

## [1.0.1] - 2026-12-19

### Fixed

- Home Assistant reads the Hub's devices and activities again after they change. A change was
  read 2 seconds later, and any event from the Hub in those 2 seconds cancelled the read. After
  an export the Hub always sends one, so the integration kept the devices as they were before
  it: names changed by the export, and devices added or removed on the Hub, showed only after a
  restart, a reload or the next change on the Hub. The same happened after a reconnect that
  missed events.
- The way back after the connection to the Hub dropped is logged once, as the loss is.

## [1.0.0] - 2026-12-19

### Added

- Export to Harmony-NG shows a preview before anything is sent: each Hub device with its area,
  kind, commands and whether it reports its state, the changes against what the Hub holds now
  (new, renamed and leaving devices, commands gained and lost), what is left out and why, and
  what the remotes show. Save sends it; Change the selection goes back with the selection kept.
- The remote Button `event` entities fire `tap`, with a new `press_type` attribute. Since
  Harmony-NG 4.0.1 a key that also has a long or double press sends one `tap` for a short press
  (and for a long press the Hub recognises only on its release), and press and release with
  `pressType` `long` or `double` otherwise; until now Home Assistant missed those taps. A remote
  slot's key a client tapped fires `tap` too.

### Changed

- A Hub device takes the entity's own name in Home Assistant alone (the name set on it, or the
  one Home Assistant keeps when its device is renamed), instead of the device's name followed by
  it ("Switch Pedonale", not "Shelly 1 Gen4 - Pedonale Switch Pedonale"). Entities without one
  keep their full name. Exported devices are renamed at the first connect after the update;
  command names stay, so key bindings keep working. Two scenes, scripts or buttons of an area
  that would get the same label keep their full names.
- A name another Hub device already has (its name or id, or that of a Home Assistant device the
  Hub keeps as not exported) gets the area, then a number, instead of being refused. The Hub
  never refuses a catalog for such a name, so a rename in Home Assistant, or this update's
  renames, cannot leave the exported devices without a bridge.
- Home Assistant devices the Hub keeps as not exported count toward the 64 it holds.
- The device that holds an area's scenes, scripts and buttons is named "Actions" and the area
  ("Actions Living room"), instead of "Scenes".
- What the catalog leaves out (more than 64 devices, more than 24 scenes, scripts and buttons
  in an area, an entity that is disabled or offers no command) no longer refuses the export:
  the preview lists it, and the rest is exported.
- The repository moved to the Harmony-NG organization: it is now
  `https://github.com/Harmony-NG/ha-harmony-ng`. The old address redirects, so HACS installs
  that added it as a custom repository keep getting updates.

### Fixed

- The repair that says the Hub refused the export now goes away when the export is changed
  back to the one the Hub holds (an entity renamed back, for example), or emptied. That
  catalog was not sent again, as nothing had changed since the Hub accepted it, and an emptied
  export sent nothing, so the repair stayed until another change or a reconnect.

## [0.1.17] - 2026-12-14

### Added

- Export to Harmony-NG: an options step that turns Home Assistant entities into Hub devices,
  following section 12 of the Harmony-NG API (the Home Assistant bridge, roadmap 4.5 step 1).
  Lights, switches, input booleans, fans, covers and media players become one device each,
  the scenes, scripts and buttons of an area one device together. The entry's own WebSocket is
  the bridge: it sends the catalog at every connect and after changes, and runs the Hub's
  commands as service calls, each answered within 1.5 seconds. Repairs say when the Hub
  refuses the export. Needs firmware with the bridge, authentication on and an admin token;
  nothing changes for entries that export nothing.
- A Power switch and an Input select per configured device, disabled by default (Harmony-NG
  roadmap 4.7). The switch powers the device as the Hub's activities do and shows the power the
  Hub reports for it (device state, firmware with `device_state`); the select sends the
  device's `Input<Name>` commands. Without a known state the switch's state is assumed.
- Report state to Harmony-NG (Harmony-NG roadmap 4.1): Home Assistant reports the state of the
  exported entities, and of the plain Hub devices whose state source is Home Assistant, each
  from the entity chosen in a new options step. One report for every device, changes within
  2 seconds, at least every 30 seconds, at once after a reconnect; every answer of the Hub is
  handled, and a repair shows a refusal. Needs firmware with `device_state_reports`.

### Changed

- The options open on a menu: the remote settings, Export to Harmony-NG and Report state to
  Harmony-NG. Saving the settings keeps the export and the state mapping.
- A remote that reports its unit id for the first time is re-keyed in place: it keeps its
  device and entities, and the entry no longer reloads (Harmony-NG roadmap 4.8).

### Fixed

- The `harmony_ng.bt_key` action no longer falls back to `POST /api/bt-key` while the
  WebSocket is down: the Hub has no such REST route. It fails at once with a connection error,
  as a press, hold or release already does.
- The Hub's capabilities are read again at every reconnect, so the bridge and the state reports
  see what a Hub updated while Home Assistant runs offers, without a reload of the entry.

## [0.1.16] - 2026-12-05

### Added

- The `harmony_ng.sleep_timer` action: powers the running activity off after the given minutes
  (1 to 240), as the remote's Sleep Timer does; a new value moves the end of a running timer,
  `0` cancels it. The Sleep timer sensor shows the result. Needs firmware with the sleep timer.

### Changed

- Firmware updates on a Hub that reports `update_run` (harmony-ng with upstream pull request
  328): the update entity tells the install it started from earlier runs. A failure left from an
  earlier attempt, or from another client's attempt, is never reported as this install's; this
  install's failure is reported as soon as its run, seen running, fails. When the pushed state
  does not tell after 30 seconds, one read of the Hub's update state decides, so an install
  never waits the full 10 minutes for nothing. The result is taken when the follow ends, so an
  update another client starts right after it is not mixed in.

## [0.1.15] - 2026-12-04

### Added

- A Sleep timer sensor on the Hub: when the Hub's activity sleep timer will power the running
  activity off, with the activity, the minutes and the reason of the last change (started,
  cancelled, activity changed, one minute left, ran out) as attributes. Unknown while no timer
  runs; unavailable on firmware without the sleep timer.

## [0.1.14] - 2026-12-04

### Added

- A Commands `event` entity for each MQTT-type ("virtual") device, which fires on every command
  the Hub sends to that device: from a remote key, an activity step, the Hub's web UI or Home
  Assistant. Automations can now act on those commands. Reported by @PlastikSchmelzer in
  [harmony-ng issue 364](https://github.com/iranl/harmony-ng/issues/364); Refs #72.
- A Button `event` entity on the Hub device for keys that come from no RF remote: a Bluetooth
  remote's keys, and button presses posted to the Hub without a slot or a device.

### Fixed

- Button events without a remote slot no longer fire on the remote in slot 1. Commands sent to
  MQTT-type devices and Bluetooth remote keys appeared there as key presses, and a remote key
  bound to an MQTT-type device fired twice. Automations that used the slot 1 remote's entity for
  Bluetooth remote keys need the Hub's Button entity instead. Refs #72.

## [0.1.13] - 2026-12-03

### Removed

- The MQTT transport. The integration now talks to the Hub only over its REST API and its
  WebSocket, as decided in
  [Harmony-NG discussion 351](https://github.com/iranl/harmony-ng/discussions/351): one path to
  build and test, and the coming Home Assistant bridge needs the WebSocket anyway. The config flow
  no longer asks for a transport, and reconfigure changes only host, port and token. The Hub's own
  MQTT, including Home Assistant MQTT discovery, is not affected and stays available for users
  without this integration.

### Changed

- Entries set up on MQTT move to the API transport automatically on the first start, on the Hub
  address stored when they were added. Entities, devices and their ids stay as they are. The Hub's
  API port must be reachable from Home Assistant; an entry that keeps retrying is fixed with
  Reconfigure. An entry without a stored address gets a repair issue that asks to reconfigure it
  with the Hub's host and port.

## [0.1.12] - 2026-11-29

### Added

- Firmware update progress: the update entity shows the install as in progress from the request
  until the Hub has installed the update and restarted its services, with the Hub's current step,
  and reports why an update failed. A second click, or an update started from the Hub's web UI,
  is followed instead of failing; an update refused during an activity switch says so.
- A repair issue while a firmware update has left the Hub without a bootable kernel, asking to
  run the update again without restarting the Hub.
- On firmware that pushes its update state (harmony-ng v4 and later), the install's progress and
  its result arrive at once on the WebSocket and on MQTT, without polling; a failed install over
  MQTT is reported when it fails instead of after ten minutes.

### Changed

- The update entity follows the Hub's own answer about an update (firmware 3.1 and later): it
  offers installing the same version again to finish an update whose kernel write failed, and a
  lower version when the Hub offers one. A release that installs only with the release bundle,
  such as the next major version, is shown with its release page and without Install, instead of
  an Install that would fail.

## [0.1.11] - 2026-11-10

### Fixed

- Device information was written only when the entities were added, at startup or a reload. The
  Hub's device kept its old firmware version after a firmware update, a remote kept its old
  firmware after an update, and a device renamed on the Hub kept its old name. They now follow
  the Hub on the next update. A value the Hub does not report yet leaves the device as it is, and
  a name set in Home Assistant stays in front.

## [0.1.10] - 2026-11-10

### Fixed

- A remote swapped into an RF slot that already had one (one remote unpaired, another paired in
  its place) was not followed: Home Assistant kept the old remote's device with the slot's
  entities and created nothing for the new one until a reload, after which the old device was
  left behind. Remote entities are now keyed by the remote itself, so the new remote gets its
  device and entities at once.

### Changed

- Remotes, Bluetooth hosts and configured devices the Hub no longer reports are removed with
  their entities, also when that happened while Home Assistant was not running; the user no
  longer deletes them by hand. Commands removed from a configured device lose their buttons.
  Nothing is removed while the Hub's RF or Bluetooth service is not running. A remote, host or
  device that comes back gets the entity ids, names and areas it had.

## [0.1.9] - 2026-11-09

### Added

- The Hub's remote has an `activity_queued` attribute: the activity the Hub starts when the
  running activity change completes (`PowerOff` for a power off), null when none. It needs
  firmware with the activity request queue (harmony-ng pull request 105) and is always null on
  older firmware.

### Changed

- Activity requests during a switch: firmware with the activity request queue no longer refuses
  an activity start or power off while the Hub switches activities. It answers "queued" and runs
  the latest request when the switch completes. The integration already takes that reply as a
  success on the API and MQTT transports, now covered by tests; firmware without the queue still
  refuses as busy. The README and the integration specification describe it, and the
  repository's copy of the firmware specification follows the firmware's.
- The client library is tested against the firmware's payloads recorded with the request queue.

## [0.1.8] - 2026-11-09

### Fixed

- MQTT discovery repair: on a Hub that publishes Home Assistant MQTT discovery (the firmware
  default), a repair called the Hub's discovery device "old MQTT entities left behind" and
  offered to delete it; the Hub then published it again. The firmware keeps its discovery on
  purpose, next to this integration. The repair now appears only while the Hub reports
  discovery off, and only for the device that names this Hub. The Hub reports the setting over
  WebSocket, and over MQTT from firmware that sends it in its `hub` object; while the setting is
  unknown there is no repair.

### Changed

- Documentation: the repository's copy of the firmware specification is version 1.1, and the
  integration specification and architecture document describe the integration as built:
  infrared capture, MQTT command ids, the remote model, boot time, the battery report, the
  Hub's own MQTT discovery, activities and Bluetooth.

## [0.1.7] - 2026-11-09

### Fixed

- PowerOff listed twice: the Hub lists PowerOff with the activities, so the activity select
  offered it twice, the remote's activity list included it, the options offered it as the
  default activity, and a "Start PowerOff" button duplicated the Power off button. The Hub's
  entry is now left out, as the core integration does, and the extra button is removed. The
  remote still reports PowerOff as its current activity while the Hub is off.

## [0.1.6] - 2026-11-09

### Fixed

- Remote model: after the Hub's RF service restarts, some firmware reports the remote's model
  as unknown until the remote reboots, and the integration cleared the device's model (and its
  default name). The model the Hub reported before for the same remote is now kept, also when
  Home Assistant starts while the Hub does not know it yet. Another remote has another unit id
  and does not inherit it.

## [0.1.5] - 2026-11-09

### Fixed

- Infrared receiver: a request to start capture that failed was not tried again, so capture
  stayed off until the Hub sent another status. A request sent the moment the Hub comes back
  online can be lost, because the Hub reports online before it listens for commands over
  MQTT. A failed request is now tried again every 30 seconds while the Hub does not report
  capture on, and the failure is logged once.

### Changed

- The repository's copy of the firmware specification matches the firmware again: the
  `remote_rf` button source, the remote renames, and the Bluetooth and RF status as the firmware
  writes them.

## [0.1.4] - 2026-11-08

### Fixed

- Infrared receiver: the Hub starts every boot with capture off, and the receiver turned it on
  only when the entity was added. After a Hub restart it stayed silent. Capture is now turned
  on again whenever the Hub comes back, or when the Hub reports it off: in a new status, in
  its `ir_capture` WebSocket event, or in the republished MQTT `hub` object.

### Changed

- The client library is tested against the firmware's recorded infrared capture: a real
  `ir_received` event, the capture toggle's reply and the raw infrared request that sends the
  timings back.

## [0.1.3] - 2026-11-07

### Added

- Per remote, a "Last battery report" sensor: when the remote last reported its battery, from
  firmware that sends `reported_at`. A battery block the Hub never received (`reported_at`
  null) is unknown, whatever placeholder numbers it carries.
- Last boot uses the Hub's `boot_time` when the firmware sends it. Over MQTT, the Hub status
  the Hub republishes (once its clock is set, on a configuration change) now reaches the
  integration's state instead of waiting for the next reconnect.

### Fixed

- Last boot crept forward: it was the Hub's uptime subtracted from the time of the latest
  event, and the uptime only changes with a snapshot. It is now computed once per snapshot
  when the firmware has no `boot_time`.
- Bluetooth hosts always showed disconnected and the stack not running. The Hub forwards the
  Bluetooth daemon's status file, which has a connected flag per host but no top-level
  `connected` or `running`; the parser required the top-level flag. The connected host is now
  read from the file's `host` entry, whose top-level `target` is the physical remote.
- Firmware update entity: a failed release check stayed unknown for a day, until the next daily
  check. Right after the Hub boots the check can fail before the Hub reaches the internet. A
  failed check is now retried after 15 minutes, the check also runs whenever the Hub reconnects,
  and a failure is logged once.

### Changed

- Remote battery voltage is shown in volts with two decimals ("3.70 V"). In a locale that writes
  a dot as the thousands separator, "3701 mV" read as "3.701 mV". New installs get volts; an
  existing sensor keeps its unit until you change it in the entity settings.
- The Hub's Busy sensor reads "Busy" or "Idle" instead of "Running" or "Not running".

## [0.1.2] - 2026-11-07

### Added

- One button per activity on the Hub, which starts it.
- One button per command on each configured device, disabled by default.

### Fixed

- Bluetooth hosts: the address was read from a key the Hub does not send, so all hosts
  shared an empty address and only one connectivity sensor was created. Each host now gets
  its own sensor; the leftover sensor with the empty address is removed.
- Remote battery, voltage and charging show unknown until the remote's first report,
  instead of the Hub's 0 % placeholder.
- MQTT transport: device and activity types were read from the message type field.
- The link to the Hub's web UI is shown on the MQTT transport too.
- The firmware release check gets up to two minutes to answer, on REST and MQTT alike. The
  Hub retries its downloads, so a check on a slow network outlasted the 10 s request limit.
- The client library is tested against payloads recorded from the firmware.

### Changed

- Remote devices are named and modelled after the product the Hub reports (for example
  "Harmony Ultimate"), with the slot number only when two remotes share a product. The
  device updates in place when the product becomes known; entity ids and names set by the
  user stay as they are.
- Firmware that does not report the product yet names every touchscreen remote `elite`.
  That guess is no longer shown: such a remote is a "Harmony remote" without a model until
  the firmware reports it. Companion and Smart Control remotes keep their names.
- README: the MQTT transport is documented (it shipped in 0.1.0 but was listed as coming
  later), and the event example uses the remote's current entity id.

## [0.1.1] - 2026-11-06

### Fixed

- Brand icon: a compact `h·ng` mark replaces the full wordmark in the square icon, which
  shrank to an unreadable size on the discovery card and in integration lists. The wide
  wordmark stays as the logo.
- Brand images follow the brands image specification: trimmed to the subject, logos at the
  preferred 256 and 512 pixel heights, interlaced and losslessly optimized.

## [0.1.0] - 2026-11-06

First release. Home Assistant integration for a Logitech Harmony Hub running the
open-source [harmony-ng](https://github.com/iranl/harmony-ng) firmware with the
event bus (`api_version` 2 or newer). Requires Home Assistant 2026.11.0 or newer.

### Added

- Config flow with mDNS discovery of `_harmony-ng._tcp`, manual setup by address,
  reauthentication and reconfiguration; optional Personal Access Token when the
  Hub has authentication enabled.
- Two transports: REST and WebSocket (default) with push updates from the Hub's
  event bus, and MQTT through Home Assistant's MQTT integration.
- `remote` entity per Hub with the attributes and services of the core Harmony
  integration (`turn_on` with activity, `turn_off`, `send_command` with device,
  repeats, delay and hold), plus one `remote` per configured device.
- Activity select, activity state, firmware, last-boot and busy sensors; a
  firmware `update` entity that checks the Hub's release once a day.
- Per paired RF remote: battery, voltage, charging and configuration-sync
  sensors, wake and sleep buttons, an `event` entity for key presses.
- Bluetooth hosts as connectivity sensors.
- Infrared emitters for the front blaster and the two emitter jacks, usable by
  Home Assistant's infrared integrations as their transmitter; infrared
  receiver entity, disabled by default, for firmware that supports capture.
- Services: `ir_send`, `bt_key`, `activity_help`, `activity_help_answer`,
  `activity_cancel`, `sync`.
- Device triggers, diagnostics, repair issues for offline Hubs and discovery,
  debug logging from the entry menu, translations in English.
- Vendored `pyharmonyng` client library (REST and WebSocket).
- Harmony NG brand images served by the integration.
- Quality scale `platinum`: every Bronze to Platinum rule done or exempt.

[Unreleased]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v1.1.1...HEAD
[1.1.1]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.17...v1.0.0
[0.1.17]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.16...v0.1.17
[0.1.16]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.15...v0.1.16
[0.1.15]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.14...v0.1.15
[0.1.14]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.13...v0.1.14
[0.1.13]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.12...v0.1.13
[0.1.12]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.11...v0.1.12
[0.1.11]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.10...v0.1.11
[0.1.10]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.9...v0.1.10
[0.1.9]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.8...v0.1.9
[0.1.8]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.7...v0.1.8
[0.1.7]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.6...v0.1.7
[0.1.6]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.5...v0.1.6
[0.1.5]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/Harmony-NG/ha-harmony-ng/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/Harmony-NG/ha-harmony-ng/releases/tag/v0.1.0
