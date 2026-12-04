# Radiator Sensors for Home Assistant

[![Validate](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/actions/workflows/validate.yml/badge.svg)](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/actions/workflows/validate.yml)
[![Tests](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/actions/workflows/tests.yml/badge.svg)](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/actions/workflows/tests.yml)

A Home Assistant integration for the **RadiatorBalans** sensor boards. The
boards measure the temperature of the pipe going into and coming out of each
radiator, so that a heating system can be balanced: a radiator that lets too
much water through sends it back almost as hot as it came in, which makes a
heat pump switch on and off too often.

The boards publish their probes to your MQTT broker. This integration turns
those probes into **radiators**: you tell it which probe sits on which
radiator, and it gives you one device per radiator with

- inlet temperature
- outlet temperature
- temperature difference (inlet minus outlet), the number you balance on

It does the same for a heat pump with its buffer tank, a floor heating
manifold and its loops, when probes are mapped to those.

It also brings three [dashboard cards](#dashboard-cards): the heat pump with
its buffer tank, the floor heating and the radiators, each as a drawing with
its temperatures.

Everything is local: the integration talks to your own MQTT broker and
nothing else.

## What you need

- Home Assistant 2026.5 or later.
- The [MQTT integration](https://www.home-assistant.io/integrations/mqtt/),
  connected to the broker the sensor boards use (for example the Mosquitto
  add-on).
- One or more RadiatorBalans sensor boards on sensor firmware 1.4.0 or later.

The boards themselves, with their probes, signal strength, firmware update and
battery, appear in Home Assistant through the MQTT integration without this
integration. This integration adds the radiator on top. A probe's temperature
therefore shows twice: under its board, by probe ID, and under its radiator,
by name. The radiator's entities belong to the radiator, so replacing a probe
keeps their history.

## Install

### With HACS

1. In HACS open the menu (three dots) and choose **Custom repositories**.
2. Add `https://github.com/Connect-and-Exchange/radiatorbalans-HACS` with the
   type **Integration**.
3. Find **Radiator Sensors** in HACS, download it, and restart Home Assistant.

### By hand

Copy the folder `custom_components/radiator_sensors` from the
[latest release](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/releases/latest)
to `config/custom_components/radiator_sensors` on your Home Assistant, and
restart Home Assistant.

## Set up

As soon as a sensor board announces a probe on the broker, Home Assistant
shows **Radiator Sensors (home)** as discovered under
Settings → Devices & services. Choose **Add** and give the number of
radiators.

One entry is one **site**: the Site setting of the boards, `home` unless you
changed it. Two sites on one broker give two entries.

Without a board on the network yet: Add integration → Radiator Sensors, and
fill in the site (`home`), the topic base (`cande-rs`) and the number of
radiators.

The radiators are created with a number ("Radiator 1", "Radiator 2", ...).

## Name radiators and map probes

Devices & services → Radiator Sensors → **Configure** opens a menu. It comes
back after every change, so you can do several radiators in a row; end with
**Done**.

| Menu | What it does |
|---|---|
| Map probes to a radiator | Choose a radiator, then its inlet and its outlet probe. Each probe is listed with its ID, its temperature now, its board, and where it is mapped already. "—" clears a side. |
| Name a radiator | Name and floor (0 is the ground floor). The device in Home Assistant is renamed with it. |
| Number of radiators | Adds radiators, or removes the ones above the number together with their devices and mapping. |
| Map probes to the heat pump, to the floor heating manifold, to a floor loop | See "Heat pump and floor heating". |

**Which probe is which?** Warm one by hand, open "Map probes" again and look
for the temperature that went up.

A side holds one probe. Mapping a probe to a side that is taken clears the
probe that was there.

The mapping is stored on the MQTT broker, not in Home Assistant. A
RadiatorBalans display on the same broker uses the same mapping, and a change
made on the display shows in Home Assistant at once.

## Entities

### Per radiator

| Entity | Notes |
|---|---|
| Inlet temperature, Outlet temperature | Unavailable when the side has no probe, the probe is offline, its board is offline, or the probe has been silent too long |
| Temperature difference | Inlet minus outlet. Unavailable when either side is |
| Inlet probe, Outlet probe | The ID of the mapped probe. Diagnostic, disabled by default |
| On battery | On when a sensor board behind the radiator has lost its USB power and runs on its backup battery. Diagnostic |
| Battery low | On when the battery of such a board is low. Diagnostic |
| Battery level | `empty`, `low`, `good` or `full`: the worst of the boards behind the radiator. Diagnostic; from sensor firmware 1.12.0 |
| Battery | Per cent, the lowest of the boards behind the radiator. Only for boards that report a percentage (the installer clamp). Diagnostic; from sensor firmware 1.12.0 |
| Charging | On when a board behind the radiator is charging its battery. Diagnostic; from sensor firmware 1.12.0 |

A radiator's two probes can be on two boards. The battery entities look at
both: one board in trouble is enough to turn "On battery" or "Battery low" on.

"Battery level", "Battery" and "Charging" are created the first time a board
behind the radiator reports the value. With boards on older firmware, or
boards without a battery, they do not appear.

### Per site

On the device "Radiator Sensors home": Probes found, Probes not mapped,
Radiators complete, Boards on battery, Boards with low battery.

### Heat pump and floor heating

A probe can also measure a point of the heat pump installation or of the floor
heating. Each of these becomes a device as soon as a probe is mapped to it;
with radiators only, nothing extra appears.

| Device | Places | Entities |
|---|---|---|
| Heat pump | Heat pump supply and return, buffer inlet, buffer outlet, buffer tank, system supply and return | A temperature per place that has a probe; "Heat pump temperature difference" and "System temperature difference" once both of their places have a probe |
| Floor heating manifold | The manifold's supply and return | Supply temperature, Return temperature, Temperature difference |
| Floor loop 1 to 32 | Inlet and outlet of the loop | Inlet temperature, Outlet temperature, Temperature difference |

These devices have the same battery entities as a radiator. A place whose
mapping is cleared becomes unavailable and keeps its entity, so a probe can be
replaced without losing history; what is still without a probe at the next
start of Home Assistant is removed.

## Dashboard cards

The integration brings three cards for a dashboard, drawn after the screens of
the 7" display. They need no settings: each finds its own entities. Edit a
dashboard, choose "Add card" and search for "Radiator Sensors".

![The three cards](images/cards.png)

| Card | Type | Shows |
|---|---|---|
| Heat pump | `custom:radiator-sensors-heat-pump-card` | Heat pump, buffer tank and pump in one drawing, with the seven temperatures and the two differences |
| Floor heating | `custom:radiator-sensors-floor-card` | The manifold and each loop that has a probe, with supply, return and difference |
| Radiators | `custom:radiator-sensors-radiators-card` | Each radiator with inlet, outlet and difference; a battery mark when its board runs on battery or its battery is low |

Click a value to open its history. A place without a probe shows a dash. The
heat pump and floor heating cards say what to do while nothing is mapped to
them yet.

Optional settings, in the card's editor or in YAML:

```yaml
type: custom:radiator-sensors-radiators-card
title: Upstairs          # another title
show_title: true         # false hides the title
site: home               # only with more than one site
radiators: [4, 5, 6]     # radiators card only: show these numbers
```

The colours follow your theme. A theme can set
`radiator-sensors-supply-color`, `radiator-sensors-return-color`,
`radiator-sensors-marker-color` and `radiator-sensors-manifold-color`.

After an update of the integration, restart Home Assistant and reload the
browser page; the app may need "Reload resources" or a restart.

## Boards that stop sending

A fixed sensor board that loses power is reported offline by the broker within
about a minute, and its radiators become unavailable.

A battery-powered installer clamp sleeps between readings, so the broker keeps
calling it online even when its battery is empty. The integration therefore
also watches for silence: a probe whose temperature has not arrived for three
of its board's reporting intervals plus 15 seconds, and at least 120 seconds,
becomes unavailable until the next reading arrives.

## Actions

For scripts and automations. Each takes an optional `site`, needed only when
more than one site is set up.

| Action | Fields |
|---|---|
| `radiator_sensors.map_probe` | `probe_id`, `radiator`, `side` (`inlet` or `outlet`) |
| `radiator_sensors.map_plant_probe` | `probe_id`, `point` (`hp_supply`, `hp_return`, `buffer_in`, `buffer_out`, `buffer_tank`, `system_supply`, `system_return`) |
| `radiator_sensors.map_floor_probe` | `probe_id`, `loop` (1 to 32; 0 is the manifold), `side` |
| `radiator_sensors.unmap_probe` | `probe_id` |

## Good to know

- At its first start the integration waits 5 seconds after the broker
  connects, then creates the radiators that are not on the broker yet.
  Radiators that are already there keep their names.
- Removing the integration leaves the mapping on the broker. Adding it again
  brings the same radiators and mapping back.
- The floor of a radiator suggests an area ("Ground floor", "First floor")
  when its device is first created. Change the area in Home Assistant as you
  like.
- A board reports its power and battery in a message the broker does not keep.
  After a restart of Home Assistant these are unknown until the board's next
  message, 30 seconds by default.
- Entity names are available in English and Dutch and follow the language of
  your Home Assistant.

<details>
<summary>The MQTT topics, for those who want to look on the broker</summary>

The integration reads, under `cande-rs/<site>/`:

```
probe/<ID>/temperature     45.31
probe/<ID>/status          online | offline
probe/<ID>/info            {"board": "...", "lwt": "tele/<board>/LWT", ...}
```

and, per board, `tele/<board>/LWT` and `tele/<board>/STATE`.

It reads and writes the mapping, as retained messages:

```
probe/<ID>/map             {"radiator": 7, "side": "inlet"}
probe/<ID>/map             {"plant": "hp_supply"}
probe/<ID>/map             {"floor": 4, "side": "inlet"}
radiator/<n>/config        {"name": "Bedroom 1", "floor": 1}
```

An empty retained message removes a mapping or a radiator.

</details>

## Troubleshooting

- **Nothing is discovered.** Check that the MQTT integration is connected, and
  that the board publishes: in the MQTT integration choose "Listen to a topic"
  and enter `cande-rs/#`.
- **A radiator's temperatures are unavailable.** Open Configure → "Map probes
  to a radiator" and check that both sides have a probe, and that the probe
  shows a temperature there.
- **Something else.** Download the diagnostics (the three-dot menu of the
  integration) and open an
  [issue](https://github.com/Connect-and-Exchange/radiatorbalans-HACS/issues)
  with it. The diagnostics hold probe IDs, board names and the mapping; no
  passwords.

## Development

The tests run against the Home Assistant version named in
`tests/requirements.txt` and need Python 3.14:

```
pip install -r tests/requirements.txt
pytest tests
```

## License

[MIT](LICENSE)
