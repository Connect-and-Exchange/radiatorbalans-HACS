"""State of one site, as the MQTT broker holds it.

The broker is the store: probes, the probe-to-radiator mapping and the
radiators themselves are retained messages. This module mirrors them and writes
changes back. Topics (section 5 of the project documentation):

    <base>/<site>/probe/<ID>/temperature   45.31
    <base>/<site>/probe/<ID>/status        online | offline
    <base>/<site>/probe/<ID>/info          {"board": ..., "lwt": ...}
    <base>/<site>/probe/<ID>/map           {"radiator": 7, "side": "inlet"}
                                           {"plant": "hp_supply"}
                                           {"floor": 4, "side": "inlet"}
    <base>/<site>/radiator/<n>/config      {"name": "Bedroom 1", "floor": 1}

A map names one place: a side of a radiator, a point of the heat pump drawing
or a side of a floor loop (loop 0 is the manifold). The heat pump, the manifold
and each loop are a "group" here: what becomes one device beside the radiators.

A probe's info names the LWT topic of its board. The board's state topic is that
topic with its last level replaced by STATE; from sensor firmware 1.5.0 its
message carries the board's power:

    tele/<board>/STATE   {..., "Power": {"Usb": 1, "BatteryV": 3.31, "BatteryLow": 0}}

An installer clamp (sensor firmware 1.7.0, "Kind": "clamp" in its state
message) sleeps between readings and leaves the broker properly each time, so
its LWT stays Online also when it is dead. Such a board is noticed by silence
alone: a probe whose temperature has not come for three intervals of its board
plus 15 s, at least 120 s, is not available. The interval is "TelePeriod" of
the state message, or "interval" of the retained info (firmware 1.8.0). A
board that has sent neither is judged by its LWT only, as before.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.components.mqtt import ReceiveMessage
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later

from .const import (
    BATTERY_CELLS,
    BATTERY_LEVELS,
    BATTERY_STATES,
    DELTA,
    DOMAIN,
    GROUP_PLANT,
    MAX_FLOOR_LOOP,
    MAX_INTERVAL_SECONDS,
    PLANT_DELTAS,
    PLANT_KEYS,
    PROBE_ID_RE,
    SIDES,
    SIDE_INLET,
    SIDE_OUTLET,
    SILENCE_INTERVALS,
    SILENCE_MARGIN_SECONDS,
    SILENCE_MIN_SECONDS,
    floor_group,
    floor_loop_of,
)

_LOGGER = logging.getLogger(__name__)

ADDED = "added"
UPDATED = "updated"
REMOVED = "removed"


@dataclass
class Probe:
    """One DS18B20 probe, known by its hardware ID."""

    probe_id: str
    temperature: float | None = None
    status: str | None = None
    board: str | None = None
    lwt_topic: str | None = None
    has_info: bool = False
    radiator: int | None = None
    # The side on a radiator, or on a floor loop when floor is set.
    side: str | None = None
    # A point of the heat pump drawing, one of PLANT_KEYS.
    plant: str | None = None
    # A floor loop, 0 for the manifold; its side is in side.
    floor: int | None = None
    # True when no temperature came for the silence time of the probe's board.
    silent: bool = False

    @property
    def empty(self) -> bool:
        """Return True when the broker holds nothing about this probe."""
        return (
            self.temperature is None
            and self.status is None
            and not self.has_info
            and self.radiator is None
            and self.plant is None
            and self.floor is None
        )

    @property
    def group(self) -> str | None:
        """Return the group the probe is mapped to: heat pump, manifold or loop."""
        if self.plant is not None:
            return GROUP_PLANT
        if self.floor is not None:
            return floor_group(self.floor)
        return None

    @property
    def slot(self) -> str | None:
        """Return the place inside the group: the plant key or the side."""
        if self.plant is not None:
            return self.plant
        if self.floor is not None:
            return self.side
        return None

    @property
    def target(self) -> int | str | None:
        """Return whose values this probe feeds: a radiator number or a group."""
        return self.radiator if self.radiator is not None else self.group


@dataclass
class BoardPower:
    """Power of one sensor board, as its last state message reported it."""

    usb: bool
    battery_v: float
    battery_low: bool
    # An installer clamp runs on its cell by design: no USB is not a power cut.
    clamp: bool = False
    # Battery state, from sensor firmware 1.12.0; None while a board does not
    # send it. pct only from a board with a Li-ion cell (a clamp); level from
    # every board with a cell; state is charging, full (on its charger or on
    # USB, and full) or discharging.
    pct: int | None = None
    level: str | None = None
    state: str | None = None
    cell: str | None = None

    @property
    def on_battery(self) -> bool:
        """Return True when the board has lost its USB power."""
        return not self.usb and not self.clamp


def silence_seconds(interval: int) -> int:
    """Return how long a board with this interval may be silent."""
    return max(SILENCE_MIN_SECONDS, interval * SILENCE_INTERVALS + SILENCE_MARGIN_SECONDS)


def _interval(value: Any) -> int | None:
    """Read an interval in seconds: a whole number from 1 to the maximum."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > MAX_INTERVAL_SECONDS:
        return None
    return value


def state_topic_for(lwt_topic: str) -> str | None:
    """Return the state topic of the board with this LWT topic, if it has one."""
    if not lwt_topic.endswith("/LWT"):
        return None
    return f"{lwt_topic[:-3]}STATE"


def _flag(value: Any) -> bool | None:
    """Read a 0/1 value of a state message."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def _percent(value: Any) -> int | None:
    """Read a battery percentage of a state message."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= 100:
        return None
    return int(round(value))


def _word(value: Any, known: tuple[str, ...]) -> str | None:
    """Read one of a fixed set of words of a state message."""
    return value if isinstance(value, str) and value in known else None


def _any_bad(bad: list[bool | None]) -> bool | None:
    """Combine the boards of a radiator: one in trouble is enough."""
    if any(bad):
        return True
    if not bad or any(value is None for value in bad):
        return None
    return False


@dataclass
class Radiator:
    """One radiator: a number, a name and a floor."""

    number: int
    name: str
    floor: int | None = None


def group_deltas(group: str) -> dict[str, tuple[str, str]]:
    """Return the differences of a group: name -> (minuend, subtrahend)."""
    if group == GROUP_PLANT:
        return dict(PLANT_DELTAS)
    return {DELTA: (SIDE_INLET, SIDE_OUTLET)}


def _whole(value: Any) -> bool:
    """Return True for a whole number (JSON true and false are not numbers)."""
    return isinstance(value, int) and not isinstance(value, bool)


def read_map(payload: str) -> tuple[int | None, str | None, str | None, int | None]:
    """Read a map payload: (radiator, side, plant, floor), all None when not mapped.

    Three forms; the first key found decides, as in the 7" HMI:
    {"radiator": n, "side": s}, {"plant": key}, {"floor": n, "side": s}.
    Anything else, and an empty payload, is not mapped.
    """
    if not payload:
        return None, None, None, None
    try:
        data = json.loads(payload)
    except ValueError:
        data = None
    if isinstance(data, dict):
        side = data.get("side")
        if not isinstance(side, str) or side not in SIDES:
            side = None
        if "radiator" in data:
            if _whole(data["radiator"]) and data["radiator"] >= 1 and side:
                return data["radiator"], side, None, None
        elif "plant" in data:
            if isinstance(data["plant"], str) and data["plant"] in PLANT_KEYS:
                return None, None, data["plant"], None
        elif "floor" in data:
            if _whole(data["floor"]) and 0 <= data["floor"] <= MAX_FLOOR_LOOP and side:
                return None, side, None, data["floor"]
    return None, None, None, None


def default_radiator_name(number: int) -> str:
    """Return the name a radiator gets before the user names it."""
    return f"Radiator {number}"


class RadiatorHub:
    """Mirror of one site on the broker."""

    def __init__(self, hass: HomeAssistant, entry_id: str, site: str, base: str) -> None:
        """Initialize."""
        self.hass = hass
        self.site = site
        self.base = base
        self.prefix = f"{base}/{site}/"
        self.probes: dict[str, Probe] = {}
        self.radiators: dict[int, Radiator] = {}
        self.lwt: dict[str, bool] = {}
        # Power per board, keyed by its LWT topic like self.lwt. A board is
        # missing here until a state message with a Power object has arrived.
        self.power: dict[str, BoardPower] = {}
        # Interval in seconds per board, keyed like self.lwt. A board is
        # missing here until its state message or a probe's info named one;
        # its probes are then never taken as silent.
        self.interval: dict[str, int] = {}
        # Per probe: when its last temperature came (loop time), and the timer
        # that marks it silent.
        self._heard: dict[str, float] = {}
        self._silence_timers: dict[str, CALLBACK_TYPE] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._lwt_topics: set[str] = set()
        self._stopped = False
        # Dispatcher signals.
        self.signal_radiators = f"{DOMAIN}_{entry_id}_radiators"  # (number, kind)
        self.signal_site = f"{DOMAIN}_{entry_id}_site"
        self._signal_radiator = f"{DOMAIN}_{entry_id}_radiator_"
        # Sent when a heat pump point or a floor loop side got or lost its probe.
        self.signal_places = f"{DOMAIN}_{entry_id}_places"
        self._signal_group = f"{DOMAIN}_{entry_id}_group_"
        # Unique IDs of the heat pump and floor entities made in this run.
        self.place_entities: set[str] = set()

    def signal_radiator(self, number: int) -> str:
        """Return the signal sent when a value of this radiator may have changed."""
        return f"{self._signal_radiator}{number}"

    def signal_group(self, group: str) -> str:
        """Return the signal sent when a value of this group may have changed."""
        return f"{self._signal_group}{group}"

    # ------------------------------------------------------------------ topics

    def probe_topic(self, probe_id: str, leaf: str) -> str:
        """Return a topic of a probe."""
        return f"{self.prefix}probe/{probe_id}/{leaf}"

    def radiator_topic(self, number: int) -> str:
        """Return the config topic of a radiator."""
        return f"{self.prefix}radiator/{number}/config"

    # --------------------------------------------------------------- lifecycle

    async def async_start(self) -> None:
        """Subscribe to the site's topics."""
        self._unsubs.append(
            await mqtt.async_subscribe(
                self.hass, f"{self.prefix}probe/+/+", self._probe_message, qos=1
            )
        )
        self._unsubs.append(
            await mqtt.async_subscribe(
                self.hass,
                f"{self.prefix}radiator/+/config",
                self._radiator_message,
                qos=1,
            )
        )

    @callback
    def async_stop(self) -> None:
        """Unsubscribe."""
        self._stopped = True
        while self._unsubs:
            self._unsubs.pop()()
        while self._silence_timers:
            self._silence_timers.popitem()[1]()

    # ------------------------------------------------------------------- reads

    def probe_for(self, number: int, side: str) -> Probe | None:
        """Return the probe mapped to a side of a radiator."""
        if number not in self.radiators:
            return None
        for probe in self.probes.values():
            if probe.radiator == number and probe.side == side:
                return probe
        return None

    def probe_available(self, probe: Probe) -> bool:
        """Return True when the probe's value can be trusted."""
        if probe.temperature is None or probe.status == "offline":
            return False
        if probe.silent:
            return False
        if probe.lwt_topic and self.lwt.get(probe.lwt_topic) is False:
            return False
        return True

    def side_value(self, number: int, side: str) -> float | None:
        """Return the temperature of a side, or None when not available."""
        probe = self.probe_for(number, side)
        if probe is None or not self.probe_available(probe):
            return None
        return probe.temperature

    def probe_mapped(self, probe: Probe) -> bool:
        """Return True when the probe is mapped.

        To a radiator that exists, to a point of the heat pump or to a side of
        a floor loop or the manifold.
        """
        if probe.group is not None:
            return True
        return probe.radiator is not None and probe.radiator in self.radiators

    @property
    def probes_unmapped(self) -> int:
        """Return the number of probes that are not mapped."""
        return sum(1 for probe in self.probes.values() if not self.probe_mapped(probe))

    @property
    def radiators_complete(self) -> int:
        """Return the number of radiators with both sides mapped."""
        return sum(
            1
            for number in self.radiators
            if all(self.probe_for(number, side) for side in SIDES)
        )

    # ------------------------------------------- heat pump and floor heating

    def place_probe(self, group: str, slot: str) -> Probe | None:
        """Return the probe mapped to a place of a group."""
        for probe in self.probes.values():
            if probe.group == group and probe.slot == slot:
                return probe
        return None

    def place_value(self, group: str, slot: str) -> float | None:
        """Return the temperature of a place, or None when not available."""
        probe = self.place_probe(group, slot)
        if probe is None or not self.probe_available(probe):
            return None
        return probe.temperature

    def delta_value(self, group: str, name: str) -> float | None:
        """Return a difference of a group, or None when a side is not available."""
        first, second = group_deltas(group)[name]
        values = (self.place_value(group, first), self.place_value(group, second))
        if values[0] is None or values[1] is None:
            return None
        return round(values[0] - values[1], 2)

    @property
    def groups(self) -> set[str]:
        """Return the groups that have at least one probe."""
        return {
            group for probe in self.probes.values() if (group := probe.group) is not None
        }

    def place_keys(self) -> set[tuple[str, str]]:
        """Return (group, key) of every sensor that the mapping asks for.

        A temperature per mapped place, and a difference when both of its
        places are mapped.
        """
        keys: set[tuple[str, str]] = {
            (group, probe.slot)
            for probe in self.probes.values()
            if (group := probe.group) is not None and probe.slot is not None
        }
        for group in {group for group, _ in keys}:
            for name, (first, second) in group_deltas(group).items():
                if (group, first) in keys and (group, second) in keys:
                    keys.add((group, name))
        return keys

    def place_unique_id(self, group: str, key: str) -> str:
        """Return the unique ID of an entity of a group."""
        return f"{self.site}_{group}_{key}"

    # ------------------------------------------------------------ board power

    def _boards_of(self, probes: list[Probe | None]) -> list[BoardPower | None]:
        """Return the power of the board behind each of these probes."""
        return [
            self.power.get(probe.lwt_topic) if probe.lwt_topic else None
            for probe in probes
            if probe is not None
        ]

    def _radiator_boards(self, number: int) -> list[BoardPower | None]:
        """Return the power of the board behind each mapped side of a radiator."""
        return self._boards_of([self.probe_for(number, side) for side in SIDES])

    def _group_boards(self, group: str) -> list[BoardPower | None]:
        """Return the power of the board behind each mapped place of a group."""
        return self._boards_of(
            [probe for probe in self.probes.values() if probe.group == group]
        )

    def group_power_known(self, group: str) -> bool:
        """Return True when the power of a board of this group is known."""
        return any(board is not None for board in self._group_boards(group))

    def group_on_battery(self, group: str) -> bool | None:
        """Return True when a board of this group runs on its battery."""
        return _any_bad(
            [None if board is None else board.on_battery for board in self._group_boards(group)]
        )

    def group_battery_low(self, group: str) -> bool | None:
        """Return True when the battery of a board of this group is low."""
        return _any_bad(
            [None if board is None else board.battery_low for board in self._group_boards(group)]
        )

    def radiator_power_known(self, number: int) -> bool:
        """Return True when the power of a board of this radiator is known."""
        return any(board is not None for board in self._radiator_boards(number))

    def radiator_on_battery(self, number: int) -> bool | None:
        """Return True when a board of this radiator runs on its battery.

        False when every board involved has USB power; None when no board
        reports trouble but the power of one of them is unknown.
        """
        return _any_bad(
            [None if board is None else board.on_battery for board in self._radiator_boards(number)]
        )

    def radiator_battery_low(self, number: int) -> bool | None:
        """Return True when the battery of a board of this radiator is low."""
        return _any_bad(
            [None if board is None else board.battery_low for board in self._radiator_boards(number)]
        )

    # Battery state (sensor firmware 1.12.0). A target is a radiator (its
    # number) or a group (its name): the heat pump, the manifold, a floor loop.

    def _boards_behind(self, target: int | str) -> list[BoardPower | None]:
        if isinstance(target, str):
            return self._group_boards(target)
        return self._radiator_boards(target)

    def battery_pct(self, target: int | str) -> int | None:
        """Return the lowest battery percentage of the boards behind a device."""
        known = [
            board.pct
            for board in self._boards_behind(target)
            if board is not None and board.pct is not None
        ]
        return min(known) if known else None

    def battery_level(self, target: int | str) -> str | None:
        """Return the worst battery level of the boards behind a device."""
        known = [
            BATTERY_LEVELS.index(board.level)
            for board in self._boards_behind(target)
            if board is not None and board.level is not None
        ]
        return BATTERY_LEVELS[min(known)] if known else None

    def charge_known(self, target: int | str) -> bool:
        """Return True when a board behind a device reports whether it charges."""
        return any(
            board is not None and board.state is not None
            for board in self._boards_behind(target)
        )

    def charging(self, target: int | str) -> bool | None:
        """Return True when a board behind a device is charging its cell.

        False when every board involved says it is not (full counts as not
        charging); None when none charges but one of them does not say.
        """
        states = [
            None if board is None else board.state
            for board in self._boards_behind(target)
        ]
        if "charging" in states:
            return True
        if not states or None in states:
            return None
        return False

    def battery_targets(self) -> list[int | str]:
        """Return every radiator and group, the devices that can show a battery."""
        return [*sorted(self.radiators), *sorted(self.groups)]

    @property
    def boards_on_battery(self) -> int:
        """Return the number of boards that lost their USB power (clamps have none)."""
        return sum(1 for board in self.power.values() if board.on_battery)

    @property
    def boards_battery_low(self) -> int:
        """Return the number of boards reporting a low battery."""
        return sum(1 for board in self.power.values() if board.battery_low)

    # ----------------------------------------------------------------- notify

    @callback
    def _notify(self, targets: set[int | str | None]) -> None:
        """Tell the entities of these radiators (numbers) and groups (names)."""
        for target in targets:
            if isinstance(target, str):
                async_dispatcher_send(self.hass, self.signal_group(target))
            elif target is not None:
                async_dispatcher_send(self.hass, self.signal_radiator(target))
        async_dispatcher_send(self.hass, self.signal_site)

    # --------------------------------------------------------------- incoming

    @callback
    def _probe_message(self, msg: ReceiveMessage) -> None:
        parts = msg.topic[len(self.prefix) :].split("/")
        if len(parts) != 3 or parts[0] != "probe":
            return
        probe_id, leaf = parts[1], parts[2]
        if not PROBE_ID_RE.match(probe_id):
            return
        payload = msg.payload if isinstance(msg.payload, str) else ""
        self._apply_probe(probe_id, leaf, payload.strip(), msg.retain)

    @callback
    def _apply_probe(
        self, probe_id: str, leaf: str, payload: str, retained: bool = False
    ) -> None:
        probe = self.probes.get(probe_id)
        if probe is None:
            if not payload:
                return
            probe = self.probes[probe_id] = Probe(probe_id)
        affected: set[int | str | None] = {probe.target}

        if leaf == "temperature":
            try:
                probe.temperature = float(payload) if payload else None
            except ValueError:
                _LOGGER.debug("Probe %s: not a temperature: %s", probe_id, payload)
                probe.temperature = None
            if probe.temperature is None:
                self._heard.pop(probe_id, None)
            elif not retained or probe_id not in self._heard:
                # A retained value is as old as the broker's copy: it counts
                # the first time only, not when the broker sends it again.
                self._heard[probe_id] = self.hass.loop.time()
            self._arm_silence(probe)
        elif leaf == "status":
            probe.status = payload.lower() or None
        elif leaf == "info":
            self._apply_info(probe, payload)
            # The info may have named an interval: for every probe of the board.
            for other in self.probes.values():
                if other is probe or (
                    probe.lwt_topic and other.lwt_topic == probe.lwt_topic
                ):
                    if self._arm_silence(other):
                        affected.add(other.target)
        elif leaf == "map":
            affected |= self._apply_map(probe, payload)
        else:
            return

        if probe.empty:
            del self.probes[probe_id]
            self._heard.pop(probe_id, None)
            if (cancel := self._silence_timers.pop(probe_id, None)) is not None:
                cancel()
        if leaf == "map" and any(isinstance(target, str) for target in affected):
            # A place of the heat pump or the floor heating got or lost its
            # probe: entities may have to be made.
            async_dispatcher_send(self.hass, self.signal_places)
        self._notify(affected)

    # ---------------------------------------------------------------- silence

    @callback
    def _arm_silence(self, probe: Probe) -> bool:
        """Set the probe's silence from when it was heard; True when it changed.

        Starts the timer that marks the probe silent when nothing new comes.
        Without a known interval of its board there is no timer: the probe is
        judged by its status and the board's LWT only.
        """
        if (cancel := self._silence_timers.pop(probe.probe_id, None)) is not None:
            cancel()
        heard = self._heard.get(probe.probe_id)
        interval = self.interval.get(probe.lwt_topic) if probe.lwt_topic else None
        silent = False
        if heard is not None and interval is not None:
            left = heard + silence_seconds(interval) - self.hass.loop.time()
            if left <= 0:
                silent = True
            else:
                probe_id = probe.probe_id

                @callback
                def gone_silent(_now: Any) -> None:
                    self._silence_timers.pop(probe_id, None)
                    current = self.probes.get(probe_id)
                    if current is None or current.silent:
                        return
                    current.silent = True
                    self._notify({current.target})

                self._silence_timers[probe_id] = async_call_later(
                    self.hass,
                    left,
                    HassJob(
                        gone_silent,
                        f"{DOMAIN} silence {probe_id}",
                        cancel_on_shutdown=True,
                    ),
                )
        changed = probe.silent != silent
        probe.silent = silent
        return changed

    @callback
    def _set_interval(self, lwt_topic: str, interval: int) -> set[int | str | None]:
        """Take a board's interval; return the radiators whose values this touches."""
        if self.interval.get(lwt_topic) == interval:
            return set()
        self.interval[lwt_topic] = interval
        return {
            probe.target
            for probe in self.probes.values()
            if probe.lwt_topic == lwt_topic and self._arm_silence(probe)
        }

    @callback
    def _apply_info(self, probe: Probe, payload: str) -> None:
        probe.has_info = bool(payload)
        probe.board = None
        probe.lwt_topic = None
        if not payload:
            return
        try:
            info = json.loads(payload)
        except ValueError:
            _LOGGER.debug("Probe %s: info is not JSON", probe.probe_id)
            return
        if not isinstance(info, dict):
            return
        if isinstance(info.get("board"), str):
            probe.board = info["board"]
        lwt_topic = info.get("lwt")
        if isinstance(lwt_topic, str) and lwt_topic:
            try:
                mqtt.valid_publish_topic(lwt_topic)
            except vol.Invalid:
                return
            probe.lwt_topic = lwt_topic
            if lwt_topic not in self._lwt_topics:
                self._lwt_topics.add(lwt_topic)
                self.hass.async_create_task(self._async_subscribe_lwt(lwt_topic))
            # From firmware 1.8.0 the info names the board's interval. Older
            # firmware leaves it out: what the state message said stays.
            interval = _interval(info.get("interval"))
            if interval is not None:
                self.interval[lwt_topic] = interval

    @callback
    def _apply_map(self, probe: Probe, payload: str) -> set[int | str | None]:
        """Set the mapping of a probe; return the radiators and groups this touches."""
        number, side, plant, floor = read_map(payload)
        if payload and number is None and plant is None and floor is None:
            _LOGGER.debug("Probe %s: map not understood: %s", probe.probe_id, payload)
        probe.radiator, probe.side, probe.plant, probe.floor = number, side, plant, floor
        if probe.target is not None:
            # One probe per place: the newest claim wins here. The writer is
            # the one who clears the other probe's map on the broker.
            for other in self.probes.values():
                if (
                    other is not probe
                    and other.target == probe.target
                    and other.side == side
                    and other.plant == plant
                ):
                    other.radiator = other.side = other.plant = other.floor = None
        return {probe.target}

    async def _async_subscribe_lwt(self, topic: str) -> None:
        if self._stopped:
            return
        self._unsubs.append(
            await mqtt.async_subscribe(self.hass, topic, self._lwt_message, qos=1)
        )
        state_topic = state_topic_for(topic)
        if state_topic is None or self._stopped:
            return
        self._unsubs.append(
            await mqtt.async_subscribe(self.hass, state_topic, self._state_message, qos=0)
        )

    @callback
    def _lwt_message(self, msg: ReceiveMessage) -> None:
        payload = msg.payload.strip().lower() if isinstance(msg.payload, str) else ""
        if payload:
            self.lwt[msg.topic] = payload == "online"
        else:
            self.lwt.pop(msg.topic, None)
        if payload != "online":
            # A board that is gone has no known power.
            self.power.pop(msg.topic, None)
        self._notify(self._board_radiators(msg.topic))

    def _board_radiators(self, lwt_topic: str) -> set[int | str | None]:
        return {
            probe.target for probe in self.probes.values() if probe.lwt_topic == lwt_topic
        }

    @callback
    def _state_message(self, msg: ReceiveMessage) -> None:
        """Take the board's interval and power from its state message."""
        if not msg.topic.endswith("/STATE") or not isinstance(msg.payload, str):
            return
        lwt_topic = f"{msg.topic[:-5]}LWT"
        if lwt_topic not in self._lwt_topics:
            return
        try:
            state = json.loads(msg.payload)
        except ValueError:
            return
        if not isinstance(state, dict):
            return
        # The interval and the power are read apart: a board without the cell
        # still reports its interval.
        affected: set[int | str | None] = set()
        interval = _interval(state.get("TelePeriod"))
        if interval is not None:
            affected = self._set_interval(lwt_topic, interval)
        if self._apply_power(lwt_topic, state):
            affected |= self._board_radiators(lwt_topic)
        if affected:
            self._notify(affected)

    @callback
    def _apply_power(self, lwt_topic: str, state: dict[str, Any]) -> bool:
        """Take the board's power from its state message; True when it changed."""
        power = state.get("Power")
        if not isinstance(power, dict):
            return False  # firmware before 1.5.0, or a board without the battery
        usb = _flag(power.get("Usb"))
        battery_low = _flag(power.get("BatteryLow"))
        battery_v = power.get("BatteryV")
        if (
            usb is None
            or battery_low is None
            or isinstance(battery_v, bool)
            or not isinstance(battery_v, (int, float))
        ):
            _LOGGER.debug("Board %s: Power not understood: %s", lwt_topic, power)
            return False
        # "Kind": "clamp" (firmware 1.7.0) comes in the same message; a board
        # that sends no Kind is a fixed board.
        # The battery state (firmware 1.12.0) is read field by field: a board
        # that does not send a field, or sends something else, leaves it unknown.
        new = BoardPower(
            usb,
            float(battery_v),
            battery_low,
            state.get("Kind") == "clamp",
            pct=_percent(power.get("BatteryPct")),
            level=_word(power.get("BatteryLevel"), BATTERY_LEVELS),
            state=_word(power.get("BatteryState"), BATTERY_STATES),
            cell=_word(power.get("Cell"), BATTERY_CELLS),
        )
        if self.power.get(lwt_topic) == new:
            return False
        self.power[lwt_topic] = new
        return True

    @callback
    def _radiator_message(self, msg: ReceiveMessage) -> None:
        parts = msg.topic[len(self.prefix) :].split("/")
        if len(parts) != 3 or parts[0] != "radiator" or parts[2] != "config":
            return
        try:
            number = int(parts[1])
        except ValueError:
            return
        if number < 1:
            return
        payload = msg.payload if isinstance(msg.payload, str) else ""
        self._apply_radiator(number, payload.strip())

    @callback
    def _apply_radiator(self, number: int, payload: str) -> None:
        if not payload:
            if self.radiators.pop(number, None) is not None:
                async_dispatcher_send(self.hass, self.signal_radiators, number, REMOVED)
                self._notify(set())
            return
        try:
            data = json.loads(payload)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            _LOGGER.debug("Radiator %s: config not understood: %s", number, payload)
            return
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            name = default_radiator_name(number)
        floor = data.get("floor")
        if not isinstance(floor, int) or isinstance(floor, bool):
            floor = None
        new = Radiator(number, name.strip(), floor)
        old = self.radiators.get(number)
        if old == new:
            return
        self.radiators[number] = new
        async_dispatcher_send(
            self.hass, self.signal_radiators, number, ADDED if old is None else UPDATED
        )
        self._notify({number})

    # ---------------------------------------------------------------- writing

    async def _async_publish(self, topic: str, payload: str) -> None:
        await mqtt.async_publish(self.hass, topic, payload, qos=1, retain=True)

    async def async_set_radiator(self, number: int, name: str, floor: int | None) -> None:
        """Create or change a radiator."""
        data: dict[str, Any] = {"name": name.strip() or default_radiator_name(number)}
        if floor is not None:
            data["floor"] = floor
        payload = json.dumps(data, ensure_ascii=False)
        await self._async_publish(self.radiator_topic(number), payload)
        self._apply_radiator(number, payload)

    async def async_remove_radiator(self, number: int) -> None:
        """Remove a radiator and the mapping of the probes on it."""
        for probe in list(self.probes.values()):
            if probe.radiator == number:
                await self.async_unmap_probe(probe.probe_id)
        await self._async_publish(self.radiator_topic(number), "")
        self._apply_radiator(number, "")

    async def async_set_count(self, count: int) -> None:
        """Make radiators 1 to count exist and remove the ones above."""
        for number in range(1, count + 1):
            if number not in self.radiators:
                await self.async_set_radiator(number, default_radiator_name(number), None)
        for number in sorted(self.radiators):
            if number > count:
                await self.async_remove_radiator(number)

    async def async_seed(self, count: int) -> None:
        """Create the radiators 1 to count that the broker does not hold yet."""
        for number in range(1, count + 1):
            if number not in self.radiators:
                await self.async_set_radiator(number, default_radiator_name(number), None)

    async def async_unmap_probe(self, probe_id: str) -> None:
        """Clear the mapping of a probe."""
        await self._async_publish(self.probe_topic(probe_id, "map"), "")
        self._apply_probe(probe_id, "map", "")

    async def async_map_probe(self, probe_id: str, number: int, side: str) -> None:
        """Map a probe to a side of a radiator.

        One probe per side: the probe that held the side is cleared first.
        """
        current = self.probe_for(number, side)
        if current is not None and current.probe_id != probe_id:
            await self.async_unmap_probe(current.probe_id)
        payload = json.dumps({"radiator": number, "side": side})
        await self._async_publish(self.probe_topic(probe_id, "map"), payload)
        self._apply_probe(probe_id, "map", payload)

    async def _async_map_place(
        self, probe_id: str, group: str, slot: str, data: dict[str, Any]
    ) -> None:
        """Write the map of a place; the probe that held the place is cleared first."""
        current = self.place_probe(group, slot)
        if current is not None and current.probe_id != probe_id:
            await self.async_unmap_probe(current.probe_id)
        payload = json.dumps(data)
        await self._async_publish(self.probe_topic(probe_id, "map"), payload)
        self._apply_probe(probe_id, "map", payload)

    async def async_map_plant(self, probe_id: str, key: str) -> None:
        """Map a probe to a point of the heat pump drawing."""
        await self._async_map_place(probe_id, GROUP_PLANT, key, {"plant": key})

    async def async_map_floor(self, probe_id: str, loop: int, side: str) -> None:
        """Map a probe to a side of a floor loop; loop 0 is the manifold."""
        await self._async_map_place(
            probe_id, floor_group(loop), side, {"floor": loop, "side": side}
        )

    async def async_set_places(self, group: str, wanted: dict[str, str | None]) -> None:
        """Set, change or clear the probes of places of one group (slot -> probe).

        Clears first, so a probe can move from one place to another without
        being cleared again.
        """
        for slot, probe_id in wanted.items():
            current = self.place_probe(group, slot)
            if current is not None and current.probe_id != probe_id:
                await self.async_unmap_probe(current.probe_id)
        for slot, probe_id in wanted.items():
            if probe_id is None:
                continue
            current = self.place_probe(group, slot)
            if current is not None and current.probe_id == probe_id:
                continue
            if group == GROUP_PLANT:
                await self.async_map_plant(probe_id, slot)
            else:
                loop = floor_loop_of(group)
                assert loop is not None
                await self.async_map_floor(probe_id, loop, slot)

    async def async_set_side(self, number: int, side: str, probe_id: str | None) -> None:
        """Set, change or clear the probe of a side."""
        current = self.probe_for(number, side)
        if probe_id is None:
            if current is not None:
                await self.async_unmap_probe(current.probe_id)
            return
        if current is None or current.probe_id != probe_id:
            await self.async_map_probe(probe_id, number, side)
