# Harmony-NG

<!-- BEGIN SHARED:repo-sync:badges -->
<!-- Synced by repo-sync on 2027-01-01 -->

[![GitHub Release](https://img.shields.io/github/v/release/Harmony-NG/ha-harmony-ng?style=for-the-badge)](https://github.com/Harmony-NG/ha-harmony-ng/releases)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-donate-yellow?style=for-the-badge&logo=buy-me-a-coffee)](https://www.buymeacoffee.com/alexdelprete)
[![Tests](https://img.shields.io/github/actions/workflow/status/Harmony-NG/ha-harmony-ng/test.yml?style=for-the-badge&label=Tests)](https://github.com/Harmony-NG/ha-harmony-ng/actions/workflows/test.yml)
[![Coverage](https://img.shields.io/codecov/c/github/Harmony-NG/ha-harmony-ng?style=for-the-badge)](https://codecov.io/gh/Harmony-NG/ha-harmony-ng)
[![GitHub Downloads](https://img.shields.io/github/downloads/Harmony-NG/ha-harmony-ng/total?style=for-the-badge)](https://github.com/Harmony-NG/ha-harmony-ng/releases)

<!-- END SHARED:repo-sync:badges -->

Home Assistant integration for a Logitech Harmony Hub running the open-source
[harmony-ng](https://github.com/Harmony-NG/harmony-ng) firmware. The Hub pushes every change over a
WebSocket, so activities, remotes and Bluetooth hosts update in Home Assistant the moment they
change, without polling. The integration replaces the core Harmony integration for these Hubs, which
no longer speak the Logitech protocol.

## Supported devices

- Logitech Harmony Hub (the base of the Elite, Ultimate, Companion and Smart Control bundles)
  running harmony-ng with the event bus (`api_version` 2 or newer). Older harmony-ng releases and
  stock Logitech firmware are not supported.
- RF remotes paired with the Hub: Harmony Elite, Ultimate, Companion and Smart Control. Each remote
  is a device of its own, identified by its unit id when the remote's firmware reports it. With
  several Hubs, a remote belongs to the one that heard it last.
- Bluetooth hosts paired with the Hub appear as connectivity sensors.

## Features

- One `remote` entity per Hub with the attributes and services of the core Harmony integration, so
  existing automations port with a change of entity id: `remote.turn_on` with an activity,
  `remote.turn_off`, `remote.send_command` with device, repeats, delay and hold. While the Hub
  switches activities, its `activity_target` attribute names the one it goes to, `PowerOff` for a
  power off; `current_activity` is still the one before it. It needs firmware with the capability
  `activity_target` and is empty on older firmware. The `activity_queued` attribute names the
  activity the Hub starts next when one was asked for during an activity change.
- Activity select and one button per activity, activity state, firmware and last-boot sensors,
  a busy indicator.
- A Sleep timer sensor: when the Hub's activity sleep timer powers the running activity off
  (set from a remote, the Hub's web UI or its API), with the activity and the minutes as
  attributes; unknown while no timer runs. It needs firmware with the sleep timer and is
  unavailable on older firmware.
- A firmware update entity that follows the Hub's own release check: it offers what the Hub
  offers (also installing the same version again to finish an update whose kernel write
  failed), shows the install's progress until the Hub has restarted, and reports why an update
  failed. A release that installs only with the release bundle, such as the next major version,
  is shown with its release page and without Install. A repair issue appears while an update
  has left the Hub without a bootable kernel.
- Each configured device is a child device of the Hub with its own `remote` entity and one button
  per command it knows. The command buttons are disabled by default; enable the ones you use.
  They send a command from Home Assistant; they do not show commands the Hub sends by itself.
- A configured device that the Hub's activities power on and off also has a Power `switch`, and
  one with input commands (named `Input<Name>`, such as `InputHdmi1`) an Input `select`. Both are
  disabled by default. The switch powers the device as the Hub's activities do: its power on or
  off sequence, else `PowerOn` or `PowerOff`, else its power toggle. On firmware with device
  state (Harmony-NG `device_state`), the switch shows the power the Hub reports for the device,
  and the select its input when the Hub reports one of the input commands' names; otherwise the
  state is assumed.
- Each MQTT-type device (a "virtual" device whose commands the Hub publishes on MQTT) has a
  Commands `event` entity that fires on every command the Hub sends to it, whether from a remote
  key, an activity step, the Hub's web UI or Home Assistant, so Home Assistant can act on it.
- Per remote: battery, voltage, charging and configuration-sync sensors, wake and sleep buttons,
  and an `event` entity for every key press, release and tap. Keys that come from no RF remote,
  such as a Bluetooth remote's, fire the Hub's own Button `event` entity.
- Infrared emitters for the front blaster and the two emitter jacks, usable by Home Assistant's
  infrared integrations (LG, Samsung, Marantz, Dyson and others) as their transmitter.
- Services for device commands on chosen outputs, Bluetooth keys, Help and cancel.
- Discovery through mDNS; manual setup by address also works. Optional Personal Access
  Token when the Hub has authentication enabled.

<!-- BEGIN SHARED:repo-sync:installation -->
<!-- Synced by repo-sync on 2027-01-01 -->

<!-- ha-marketplace:exclude-start -->

## Installation

### Marketplace (Recommended)

Home Assistant 2026.11 and later ship the Marketplace, which replaces HACS. If this
integration is not listed in the catalog, add the repository by link:

1. Open **Settings** → **Marketplace** in your Home Assistant instance (administrators only;
   custom repositories require a GitHub connection)
1. Select **Add from link** in the upper-right corner
1. Enter `https://github.com/Harmony-NG/ha-harmony-ng` and select **Add**
1. Open the repository page, select **Install**, review the version and confirm
1. Restart Home Assistant when a repair asks you to, then add the integration under
   **Settings** → **Devices & services**

### Manual Installation

1. Download the latest release from [GitHub Releases](https://github.com/Harmony-NG/ha-harmony-ng/releases)
1. Extract the `custom_components/harmony_ng` folder
1. Copy it to your Home Assistant `config/custom_components/` directory
1. Restart Home Assistant

<!-- ha-marketplace:exclude-end -->

<!-- END SHARED:repo-sync:installation -->

## Configuration

The Hub is found automatically on the local network. Otherwise add the integration from
**Settings > Devices & services** and enter the Hub's address.

<!-- pyml disable md013 -->

| Parameter | Where | Meaning |
| --- | --- | --- |
| Host, port | setup and reconfigure | The Hub's address and API port, 8089 by default |
| Personal Access Token | setup, reauthenticate, reconfigure | Only when the Hub has authentication enabled; create one in the Hub's web app under Settings, Users and access, Make an access token (role Admin to export entities) |
| Default activity | options | Activity started by `remote.turn_on` without an activity: the previous one or a named one |
| Delay between commands | options | Seconds between the commands of one `remote.send_command` call, 0.4 by default |
| Export to Harmony-NG | options | Home Assistant entities the Hub gets as devices (see below) |

<!-- pyml enable md013 -->

Changing the Hub's address keeps every entity: the Hub is identified by its unit id, never by
its address.

The integration talks to the Hub directly, over its REST API and its WebSocket. Releases up to
0.1.12 could also go through MQTT; that transport was removed in 0.1.13, as decided in
[Harmony-NG discussion 351](https://github.com/Harmony-NG/harmony-ng/discussions/351): one path to
build and test, and the Home Assistant bridge (Harmony-NG 4.0.1) needs the WebSocket anyway. An
entry set up on MQTT moves to the API on the next start, with the same entities, using the Hub
address stored when it was added (kept current by discovery). If that address no longer reaches
the Hub, see Troubleshooting.
The Hub's own MQTT, including Home Assistant MQTT discovery, is not affected and stays available
for those who use the Hub without this integration.

### Exporting entities to the Hub

The options step **Export to Harmony-NG** turns Home Assistant entities into Hub devices, so a
remote key, a screen button or an activity can switch a light, close a blind or run a scene. It
follows section 12 of the Harmony-NG API: the Hub sends each command back to Home Assistant,
which runs it as a service call. The Harmony-NG guide covers the Hub's side:
[Home Assistant devices on the Hub](https://github.com/Harmony-NG/harmony-ng/blob/main/docs/HOME_ASSISTANT.md#11-home-assistant-devices-on-the-hub-the-bridge).

- A light, switch, input boolean, fan, cover, media player or climate entity (a thermostat or an
  air conditioner) becomes one Hub device, with the commands it supports: power on, off and
  toggle, steps such as Brightness + or Volume +, a slider for brightness, speed, position or
  volume, and the media player's sources as one Input command. A light also gets a White slider
  (warm to cold) and a Color slider (all hues, at full saturation), each when it has them and
  the Hub's firmware takes them. On a light with only colours, such as an RGB strip, Home
  Assistant mixes the white from them. A climate entity gets its target Temperature, changed in
  steps of 0.5 °C or 1 °F or more, and a Mode and a Fan select, if the Hub's firmware takes
  them; a remote shows the Temperature greyed until its own firmware is updated too. An air
  conditioner may have other limits or fan speeds in some modes: set it to each of its modes
  once, then sync the remotes. Do this **before** you put a fixed temperature on a key, a screen
  button or an activity step: the Hub keeps it as a place between the limits, so with other
  limits it is another temperature. What an entity once offered stays; to forget it, take the
  entity out of the export, save, and add it again. Presets, swing, humidity and a low and a high
  target at once are not exported. With firmware that takes it, a key can also change a slider by an
  amount you choose, such as 5 % of brightness or half a degree. The scenes, scripts and buttons of
  an area become one device together, named "Actions" and the area's name, such as "Actions Living
  room".
- A Hub device takes the entity's own name in Home Assistant alone (the name you set on it, or
  the one Home Assistant keeps when you rename its device); an entity without one keeps its
  full name, its device's name first. A name another Hub device already has gets the area, then
  a number. Areas follow Home Assistant. The Hub keeps a command's first name, so key bindings
  never break when a name changes.
- Before anything is sent, a preview shows what the Hub will get: each device with its area,
  kind and commands, what changes on the Hub (new, renamed and leaving devices), what is left
  out and why (more than 64 devices, more than 24 scenes, scripts and buttons in an area, an
  entity that is disabled or offers no command, a climate entity on a Hub whose firmware is too
  old for it), and what the remotes show. Choose Save, or Change the selection to go back.
- It needs Harmony-NG 4.0.1 or newer (the `ha_bridge` capability), authentication on, and the
  Personal Access Token of an admin account on this entry. The step says what is missing. It
  also refuses an export too large to send.
- One Home Assistant instance at a time is the Hub's bridge. To move a Hub to another
  instance, make it forget the current one: in the Hub's web app, **Settings > Integrations**,
  the Home Assistant bridge card has a Forget button.
- The Hub refuses commands to exported devices that come through port 8088 (the Logitech
  protocol), or through its MQTT unless it logs in to the broker with a user name and password:
  they would reach Home Assistant without a user.
- Nothing changes while nothing is exported: no catalog, no request, no new entity. Exported
  entities get no Harmony-NG device or entity in Home Assistant.

### Reporting device state to the Hub

On Harmony-NG 4.0.0 or newer (the `device_state_reports` capability), Home Assistant tells the
Hub whether its devices are on, which input they are on, for media players the volume, mute,
playing state and app, and for climate entities the target and room temperature, mode and fan
speed. The Hub shows it, and its activity engine will use power and input to skip
steps that are already done. The Harmony-NG guide covers the Hub's side:
[Device state from Home Assistant](https://github.com/Harmony-NG/harmony-ng/blob/main/docs/HOME_ASSISTANT.md#12-device-state-from-home-assistant).

- Exported entities report their own state: the export marks each of them as reported.
- A plain Hub device, such as an infrared TV, takes its state from an entity you choose in the
  options step **Report state to Harmony-NG**. First set the device's state source to Home
  Assistant on the Hub (the device editor of its web UI); the step lists only those devices.
- One report holds every device. Changes are sent within 2 seconds, and a level that a key set or
  changed on an exported entity almost at once. A report goes at least every 30 seconds, and at
  once after the Hub restarts. A state Home Assistant does not know is sent as unknown, never
  guessed.
- While a Home Assistant instance is the Hub's bridge, only it may report. A repair says so when
  the Hub refuses the reports.

## Actions

Besides the standard `remote` actions, the integration provides:

<!-- pyml disable md013 -->

| Action | What it does |
| --- | --- |
| `harmony_ng.ir_send` | Sends a device command by name on the chosen infrared outputs |
| `harmony_ng.bt_key` | Sends a keyboard key to a paired Bluetooth host |
| `harmony_ng.activity_help` | Re-sends the running activity's start commands and returns the devices whose power is a toggle |
| `harmony_ng.activity_help_answer` | Answers the Help question for one device |
| `harmony_ng.activity_cancel` | Clears a stuck activity change |
| `harmony_ng.sleep_timer` | Powers the running activity off after `minutes` (1 to 240), as the remote's Sleep Timer does; a new value moves the end, `0` cancels it. Needs firmware with the sleep timer and a running activity |
| `harmony_ng.sync` | Pushes the Hub's configuration to the remotes |

<!-- pyml enable md013 -->

All actions target the Hub device; the entity action `harmony_ng.sync` targets the remote entity.

### Triggers and conditions

Every remote has an `event` entity that fires on each key press and release with the key name,
the mapped device and command as attributes; use it with the **event** trigger. A key that also
has a long or double press on the Hub fires one `tap` for a short press, once the Hub has told
the presses apart, and press and release for a long or double press; the `press_type`
attribute says which (`short`, `long` or `double`). A long press the Hub recognises only on its
release is a `tap` too, with `press_type` `long`. Each MQTT-type
device's Commands `event` entity fires the same way for every command the Hub sends to that
device, with the command as attribute, and the Hub's Button `event` entity for keys that come
from no RF remote (a Bluetooth remote's), with the source as attribute. Activity changes
are available as state triggers on the `select` and `sensor` entities and as conditions on the
`remote` entity's state and `current_activity` attribute.

### Examples

```yaml
# Start an activity by name
action: remote.turn_on
target:
  entity_id: remote.living_room_hub
data:
  activity: Watch TV

# Hold volume up on the TV for a second
action: remote.send_command
target:
  entity_id: remote.living_room_hub
data:
  device: LG OLED TV
  command: VolumeUp
  hold_secs: 1

# Act on a key of the physical remote
triggers:
  - trigger: event
    entity_id: event.harmony_ultimate_button
    event_type: press
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.button == 'Menu' }}"

# Act on a command the Hub sends to an MQTT-type device (here a device named Lights)
triggers:
  - trigger: event
    entity_id: event.lights_commands
    event_type: press
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.command == 'PowerToggle' }}"
```

## Data updates

The Hub pushes events over its WebSocket; nothing is polled.
Inventory and activities are read once at startup and again when the Hub reports a configuration
change. If the connection drops, every entity becomes unavailable until the integration reconnects,
which it does with increasing delays up to 30 seconds.

Remotes, Bluetooth hosts and configured devices follow the Hub without a reload. A remote paired
into a slot, including another remote swapped into a slot that already had one, gets its device
and entities on the next update; a host or device the Hub adds does too. A remote, host, device
or command the Hub no longer reports is removed with its entities, also when that happened while
Home Assistant was not running. Nothing is removed while the Hub's RF or Bluetooth service is not
running, so a restart of that service does not remove anything. A remote paired again later gets
the entity ids, names and areas it had. A remote that reports its unit id for the first time keeps
its device and entities: they are re-keyed in place, also without a reload.

With several Hubs, a remote belongs to the one that heard it last. Pair it with another Hub and use
it there: its device and entities move to that Hub with their names, history and automations.

Device information follows the Hub too: the Hub's firmware version after an update, a remote's
firmware, model and name, and the name of a device renamed on the Hub appear on the next update.
A name you set in Home Assistant stays in front.

## Known limitations

- The Hub needs Harmony-NG firmware with the event bus. The integration refuses older firmware
  and raises a repair issue saying so.
- A remote running older firmware does not report its unit id; it is then identified by its
  slot until the id arrives, and re-keyed automatically when it does.
- Infrared emitters send raw timings only; Pronto codes go through the Hub's own device
  commands, not through the emitter entities.
- Firmware that pushes its update state (the `update_state` capability, from Harmony-NG 4.0.0)
  reports an install's progress and result at once. On older firmware the integration reads the
  Hub's update state every few seconds while an install runs.
- A remote's product name (Harmony Ultimate, Elite, 950 and so on) needs firmware that reports
  it. Until then a touchscreen remote is shown as "Harmony remote" without a model.
- Reporting device state needs Harmony-NG 4.0.0 or newer. A cover reports its position but no
  power: Home Assistant has none for it.
- Exporting entities needs Harmony-NG 4.0.1 or newer. A remote lists the exported devices with
  firmware 4.1 or newer; keys and screen buttons bound to them work on every remote.

## Troubleshooting

- **Cannot connect** during setup: check that the Hub answers at `http://<host>:8089` in a browser
  and that no firewall sits between Home Assistant and the Hub.
- **Entities unavailable**: the WebSocket connection to the Hub dropped. The integration
  reconnects by itself; a Hub restart takes about a minute. Diagnostics (three-dot menu of the
  entry) show the last state and the connection flag.
- **Repair issue asking for the Hub's address**: an entry set up on MQTT without a stored Hub
  address. Open the entry, choose Reconfigure and enter the Hub's host and port; the entities keep
  their ids. The Hub found again by discovery fills the address in too.
- **An entry moved from MQTT keeps retrying**: the address stored when it was added no longer
  reaches the Hub, or port 8089 is blocked between Home Assistant and the Hub. Open the entry,
  choose Reconfigure and enter the Hub's current host and port.
- **Repair issue about the Logitech protocol**: the Hub has the legacy protocol enabled, so the
  core Harmony integration can also see it and would create duplicate entities. Disable the
  setting on the Hub or remove the core integration's entry for this Hub.
- **Repair issue about a remote that is still paired**: the remote is used with another Hub now, but
  the Hub it was paired with before still lists it, for example because it was off or out of range
  at the time. Submit the repair to unpair the remote from that Hub. This needs the token of an
  admin account.
- **Commands refused as busy**: the Hub is switching activities; wait for it to finish or use
  `harmony_ng.activity_cancel` if it is stuck. Firmware with the activity request queue does not
  refuse an activity start or power off during a switch: it runs the latest one when the switch
  completes, and the remote's `activity_queued` attribute shows it until then.

## Removal

1. If you export entities to the Hub, clear the selection first (Configure, Export to
   Harmony-NG) and save. Otherwise the Hub keeps the exported devices, without Home Assistant
   behind them.
1. Delete the entry from **Settings > Devices & services**.
1. In the Hub's web app, choose Forget on the Home Assistant bridge card (**Settings >
   Integrations**) if another Home Assistant is to use this Hub, and revoke the Personal Access
   Token you created for Home Assistant.

<!-- BEGIN SHARED:repo-sync:contributing -->
<!-- Synced by repo-sync on 2027-01-01 -->

## Contributing

Contributions are welcome! Please follow these steps:

1. Fork the repository
1. Create a feature branch (`git checkout -b feature/my-feature`)
1. Make your changes
1. Run linting: `pre-commit run --all-files`
1. Commit your changes (`git commit -m "feat: add my feature"`)
1. Push to your branch (`git push origin feature/my-feature`)
1. Open a Pull Request

Please ensure all CI checks pass before requesting a review.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development environment (devcontainer, tests, live
Home Assistant instance) and the Windows caveats.

<!-- END SHARED:repo-sync:contributing -->

<!-- BEGIN SHARED:repo-sync:license -->
<!-- Synced by repo-sync on 2027-01-01 -->

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

<!-- END SHARED:repo-sync:license -->
