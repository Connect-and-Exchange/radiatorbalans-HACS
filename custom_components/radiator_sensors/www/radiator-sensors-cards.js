/*
 * Dashboard cards of the Radiator Sensors integration.
 *
 *   custom:radiator-sensors-heat-pump-card   heat pump, buffer tank and system
 *   custom:radiator-sensors-floor-card       floor heating manifold and its loops
 *   custom:radiator-sensors-radiators-card   the radiators
 *
 * The drawings follow the screens of the 7" display. The cards need no
 * configuration: they find the integration's entities through Home
 * Assistant's entity and device registry (platform "radiator_sensors"; the
 * device identifier says radiator, heat pump or floor loop; the entity's
 * translation key says which value it is).
 *
 * Served by the integration itself and loaded on every dashboard; no build
 * step, no dependencies.
 */

const DOMAIN = "radiator_sensors";
const VERSION = "0.6.0";
const DOCS = "https://github.com/Connect-and-Exchange/radiatorbalans-HACS#dashboard-cards";

const TEXT = {
  en: {
    heat_pump_title: "Heat pump and buffer tank",
    floor_title: "Floor heating",
    radiators_title: "Radiators",
    heat_pump: "Heat pump",
    buffer_tank: "Buffer tank",
    pump: "Pump",
    system: "floor and radiators",
    hp_supply: "HP supply",
    hp_return: "HP return",
    buffer_in: "Buffer in",
    buffer_out: "Buffer out",
    system_supply: "Supply",
    system_return: "Return",
    loop: "Loop",
    manifold: "Manifold",
    supply: "Supply",
    return: "Return",
    floor: "floor",
    no_site: "Radiator Sensors is not set up, or has no devices yet.",
    no_plant: "No probe is mapped to the heat pump yet. Map probes under Settings, Devices & services, Radiator Sensors, Configure.",
    no_floor: "No probe is mapped to the floor heating yet. Map probes under Settings, Devices & services, Radiator Sensors, Configure.",
    no_radiators: "There are no radiators yet.",
    on_battery: "A sensor board runs on its battery",
    battery_low: "Battery of a sensor board is low",
    card_heat_pump: "Radiator Sensors: heat pump",
    card_heat_pump_desc: "Heat pump, buffer tank and system temperatures in one drawing.",
    card_floor: "Radiator Sensors: floor heating",
    card_floor_desc: "The floor heating manifold and its loops, with supply, return and difference.",
    card_radiators: "Radiator Sensors: radiators",
    card_radiators_desc: "Every radiator with inlet, outlet and temperature difference.",
    cfg_title: "Title (leave empty for the standard title)",
    cfg_show_title: "Show the title",
    cfg_site: "Site (only needed with more than one)",
  },
  nl: {
    heat_pump_title: "Warmtepomp en buffervat",
    floor_title: "Vloerverwarming",
    radiators_title: "Radiatoren",
    heat_pump: "Warmtepomp",
    buffer_tank: "Buffervat",
    pump: "Pomp",
    system: "vloer en radiatoren",
    hp_supply: "WP aanvoer",
    hp_return: "WP retour",
    buffer_in: "Buffer in",
    buffer_out: "Buffer uit",
    system_supply: "Aanvoer",
    system_return: "Retour",
    loop: "Groep",
    manifold: "Verdeler",
    supply: "Aanvoer",
    return: "Retour",
    floor: "vloer",
    no_site: "Radiator Sensors is niet ingesteld, of heeft nog geen apparaten.",
    no_plant: "Er is nog geen sensor aan de warmtepomp gekoppeld. Koppel sensoren onder Instellingen, Apparaten & diensten, Radiator Sensors, Configureren.",
    no_floor: "Er is nog geen sensor aan de vloerverwarming gekoppeld. Koppel sensoren onder Instellingen, Apparaten & diensten, Radiator Sensors, Configureren.",
    no_radiators: "Er zijn nog geen radiatoren.",
    on_battery: "Een sensorbord draait op zijn batterij",
    battery_low: "Batterij van een sensorbord is bijna leeg",
    card_heat_pump: "Radiator Sensors: warmtepomp",
    card_heat_pump_desc: "Warmtepomp, buffervat en systeemtemperaturen in één tekening.",
    card_floor: "Radiator Sensors: vloerverwarming",
    card_floor_desc: "De verdeler van de vloerverwarming en zijn groepen, met aanvoer, retour en verschil.",
    card_radiators: "Radiator Sensors: radiatoren",
    card_radiators_desc: "Elke radiator met aanvoer, retour en temperatuurverschil.",
    cfg_title: "Titel (leeg voor de standaardtitel)",
    cfg_show_title: "Titel tonen",
    cfg_site: "Locatie (alleen nodig bij meer dan één)",
  },
};

function languageOf(hass) {
  const code = (hass && ((hass.locale && hass.locale.language) || hass.language)) || navigator.language || "en";
  return String(code).toLowerCase().startsWith("nl") ? "nl" : "en";
}

function esc(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/* ---------------------------------------------------------------- the model */

// What the integration has, read from the registries the frontend holds.
// Kept per registry object: these change only when a device or entity is
// added, renamed or removed, not with every temperature.
let modelCache = { entities: null, devices: null, model: null };

function buildModel(hass) {
  if (!hass || !hass.entities || !hass.devices) return { sites: {} };
  if (modelCache.entities === hass.entities && modelCache.devices === hass.devices) return modelCache.model;
  const sites = {};
  const siteOf = (name) => (sites[name] = sites[name] || { name, radiators: {}, floor: {}, plant: null });
  const kinds = {};
  for (const device of Object.values(hass.devices)) {
    const found = (device.identifiers || []).find((pair) => pair[0] === DOMAIN);
    if (!found) continue;
    const id = String(found[1]);
    const name = device.name_by_user || device.name || "";
    let match;
    if ((match = id.match(/^(.*)_radiator_(\d+)$/))) {
      const number = Number(match[2]);
      kinds[device.id] = siteOf(match[1]).radiators[number] = { number, name, entities: {} };
    } else if ((match = id.match(/^(.*)_floor_(\d+)$/))) {
      const number = Number(match[2]);
      kinds[device.id] = siteOf(match[1]).floor[number] = { number, name, entities: {} };
    } else if ((match = id.match(/^(.*)_plant$/))) {
      kinds[device.id] = siteOf(match[1]).plant = { name, entities: {} };
    } else {
      siteOf(id);
    }
  }
  for (const entry of Object.values(hass.entities)) {
    if (entry.platform !== DOMAIN || !entry.translation_key) continue;
    const owner = kinds[entry.device_id];
    if (owner) owner.entities[entry.translation_key] = entry.entity_id;
  }
  const model = { sites };
  modelCache = { entities: hass.entities, devices: hass.devices, model };
  return model;
}

function pickSite(model, wanted) {
  const names = Object.keys(model.sites).sort();
  if (wanted && model.sites[wanted]) return model.sites[wanted];
  return names.length ? model.sites[names[0]] : null;
}

/* ------------------------------------------------------------------- values */

function reading(hass, entityId) {
  // -> { text: "35.2", unit: "°C", ok: true } ; ok false when there is no value
  const state = entityId ? hass.states[entityId] : null;
  if (!state || state.state === "unavailable" || state.state === "unknown" || state.state === "") {
    return { text: "–", unit: "", ok: false, id: entityId || "" };
  }
  const number = Number(state.state);
  if (!Number.isFinite(number)) return { text: "–", unit: "", ok: false, id: entityId };
  let text;
  try {
    const locale = (hass.locale && hass.locale.language) || hass.language || undefined;
    text = new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(number);
  } catch (err) {
    text = number.toFixed(1);
  }
  return { text, unit: (state.attributes && state.attributes.unit_of_measurement) || "", ok: true, id: entityId };
}

function isOn(hass, entityId) {
  const state = entityId ? hass.states[entityId] : null;
  return !!state && state.state === "on";
}

function unitOf(hass, ids) {
  for (const id of ids) {
    const state = id ? hass.states[id] : null;
    if (state && state.attributes && state.attributes.unit_of_measurement) return state.attributes.unit_of_measurement;
  }
  return hass.config && hass.config.unit_system && hass.config.unit_system.temperature ? hass.config.unit_system.temperature : "°C";
}

/* ----------------------------------------------------------------- the base */

const BASE_STYLE = `
  :host {
    --rs-supply: var(--radiator-sensors-supply-color, #ff8a3d);
    --rs-return: var(--radiator-sensors-return-color, #4db5ff);
    --rs-marker: var(--radiator-sensors-marker-color, #ffd400);
    --rs-manifold: var(--radiator-sensors-manifold-color, #c9a227);
    --rs-text: var(--primary-text-color, #212121);
    --rs-muted: var(--secondary-text-color, #727272);
    --rs-line: var(--divider-color, rgba(127, 127, 127, 0.4));
    --rs-surface: var(--secondary-background-color, rgba(127, 127, 127, 0.12));
    --rs-box: var(--card-background-color, var(--ha-card-background, #fff));
    display: block;
  }
  ha-card { overflow: hidden; }
  .title { font-size: 1.25rem; line-height: 1.3; padding: 14px 16px 0; color: var(--rs-text); }
  .body { padding: 10px 12px 14px; }
  .empty { color: var(--rs-muted); padding: 8px 4px; line-height: 1.4; }
  svg { display: block; width: 100%; height: auto; font-family: inherit; }
  .scroll { overflow-x: auto; }
  [data-entity] { cursor: pointer; }
  [data-entity]:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: 2px; }
  text { fill: var(--rs-text); }
  .muted { fill: var(--rs-muted); }
  .supply { fill: var(--rs-supply); }
  .return { fill: var(--rs-return); }
  .none { fill: var(--rs-muted); }
`;

class RadiatorSensorsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._drawn = null;
    this.shadowRoot.addEventListener("click", (ev) => this._activate(ev));
    this.shadowRoot.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") this._activate(ev);
    });
  }

  setConfig(config) {
    if (config && config.site !== undefined && typeof config.site !== "string") {
      throw new Error("site must be a text");
    }
    this._config = { ...(config || {}) };
    this._drawn = null;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  static getStubConfig() {
    return {};
  }

  static getConfigForm() {
    const labels = (hass) => TEXT[languageOf(hass)];
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        { name: "show_title", default: true, selector: { boolean: {} } },
        { name: "site", selector: { text: {} } },
      ],
      computeLabel: (schema, hass) => labels(hass)[`cfg_${schema.name}`] || schema.name,
    };
  }

  _t(key) {
    return TEXT[languageOf(this._hass)][key] || TEXT.en[key] || key;
  }

  _activate(ev) {
    const target = ev.composedPath().find((node) => node && node.dataset && node.dataset.entity);
    if (!target) return;
    ev.preventDefault();
    this.dispatchEvent(
      new CustomEvent("hass-more-info", { detail: { entityId: target.dataset.entity }, bubbles: true, composed: true })
    );
  }

  _title(key) {
    if (this._config.show_title === false) return "";
    const title = typeof this._config.title === "string" && this._config.title.trim() ? this._config.title.trim() : this._t(key);
    return `<div class="title">${esc(title)}</div>`;
  }

  _render() {
    if (!this._hass) return;
    const site = pickSite(buildModel(this._hass), this._config.site);
    const html = site ? this._draw(site) : `${this._title(this._titleKey)}<div class="body"><div class="empty">${esc(this._t("no_site"))}</div></div>`;
    if (html === this._drawn) return; // nothing a person can see changed
    this._drawn = html;
    this.shadowRoot.innerHTML = `<style>${BASE_STYLE}${this._style || ""}</style><ha-card>${html}</ha-card>`;
  }
}

// An attribute set that makes a drawn value open the entity's dialog.
function link(read) {
  return read.id ? ` data-entity="${esc(read.id)}" tabindex="0" role="button"` : "";
}

/* ------------------------------------------------------------ the heat pump */

class RadiatorSensorsHeatPumpCard extends RadiatorSensorsCard {
  get _titleKey() {
    return "heat_pump_title";
  }

  getCardSize() {
    return 7;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _draw(site) {
    const hass = this._hass;
    const plant = site.plant;
    if (!plant || !Object.keys(plant.entities).length) {
      return `${this._title("heat_pump_title")}<div class="body"><div class="empty">${esc(this._t("no_plant"))}</div></div>`;
    }
    const value = (key) => reading(hass, plant.entities[`plant_${key}`]);
    // name, x, y of the box, colour, marker on the pipe
    const points = [
      ["hp_supply", 140, 8, "supply", 200, 100],
      ["hp_return", 140, 250, "return", 200, 220],
      ["buffer_in", 266, 8, "supply", 326, 100],
      ["buffer_out", 266, 250, "return", 326, 220],
      ["system_supply", 640, 8, "supply", 700, 100],
      ["system_return", 640, 250, "return", 700, 220],
    ];
    let boxes = "";
    let marks = "";
    for (const [key, x, y, colour, mx, my] of points) {
      const read = value(key);
      const top = y < 100;
      marks += `<line x1="${mx}" y1="${top ? y + 62 : my}" x2="${mx}" y2="${top ? my : y}" stroke="var(--rs-line)" stroke-width="2"/>
        <circle cx="${mx}" cy="${my}" r="7" fill="var(--rs-marker)" stroke="#000" stroke-opacity="0.55" stroke-width="1.5"/>`;
      boxes += `<g${link(read)}>
        <rect x="${x}" y="${y}" width="120" height="62" rx="6" fill="var(--rs-box)" stroke="var(--rs-line)" stroke-width="1.5"/>
        <text x="${x + 60}" y="${y + 22}" text-anchor="middle" font-size="18" class="muted">${esc(this._t(key))}</text>
        <text x="${x + 60}" y="${y + 50}" text-anchor="middle" font-size="27" class="${read.ok ? colour : "none"}">${esc(read.text)}${read.ok ? " " + esc(read.unit) : ""}</text>
      </g>`;
    }
    const tank = value("buffer_tank");
    const hpDt = value("hp_delta");
    const sysDt = value("system_delta");
    const dt = (read) => `dT ${esc(read.text)}${read.ok ? " " + esc(read.unit) : ""}`;
    const svg = `<svg viewBox="0 0 800 322" role="img" aria-label="${esc(this._t("heat_pump_title"))}">
      <!-- pipes -->
      <rect x="146" y="97" width="246" height="6" fill="var(--rs-supply)"/>
      <rect x="490" y="97" width="302" height="6" fill="var(--rs-supply)"/>
      <rect x="146" y="217" width="246" height="6" fill="var(--rs-return)"/>
      <rect x="490" y="217" width="302" height="6" fill="var(--rs-return)"/>
      <path d="M262 92 l16 8 l-16 8 z M776 92 l16 8 l-16 8 z" fill="var(--rs-supply)"/>
      <path d="M278 212 l-16 8 l16 8 z M792 212 l-16 8 l16 8 z" fill="var(--rs-return)"/>
      <!-- heat pump -->
      <text x="81" y="28" text-anchor="middle" font-size="19">${esc(this._t("heat_pump"))}</text>
      <rect x="16" y="40" width="130" height="220" rx="4" fill="var(--rs-surface)" stroke="var(--rs-return)" stroke-width="2"/>
      <line x1="119" y1="42" x2="119" y2="258" stroke="var(--rs-return)" stroke-width="2"/>
      <circle cx="68" cy="98" r="42" fill="none" stroke="var(--rs-return)" stroke-width="2"/>
      <circle cx="68" cy="98" r="11" fill="var(--rs-line)" stroke="var(--rs-return)" stroke-width="2"/>
      <circle cx="68" cy="202" r="42" fill="none" stroke="var(--rs-return)" stroke-width="2"/>
      <circle cx="68" cy="202" r="11" fill="var(--rs-line)" stroke="var(--rs-return)" stroke-width="2"/>
      <text x="81" y="286" text-anchor="middle" font-size="21"${link(hpDt)}>${dt(hpDt)}</text>
      <!-- buffer tank -->
      <text x="441" y="22" text-anchor="middle" font-size="19">${esc(this._t("buffer_tank"))}</text>
      <rect x="391" y="34" width="100" height="240" rx="30" fill="var(--rs-surface)" stroke="var(--rs-line)" stroke-width="2"/>
      <line x1="441" y1="112" x2="441" y2="124" stroke="var(--rs-line)" stroke-width="2"/>
      <circle cx="441" cy="109" r="7" fill="var(--rs-marker)" stroke="#000" stroke-opacity="0.55" stroke-width="1.5"/>
      <g${link(tank)}>
        <rect x="395" y="124" width="92" height="60" rx="6" fill="var(--rs-box)" stroke="var(--rs-line)" stroke-width="1.5"/>
        <text x="441" y="145" text-anchor="middle" font-size="15" class="muted">${esc(this._t("buffer_tank"))}</text>
        <text x="441" y="173" text-anchor="middle" font-size="23" class="${tank.ok ? "" : "none"}">${esc(tank.text)}${tank.ok ? " " + esc(tank.unit) : ""}</text>
      </g>
      <!-- pump -->
      <circle cx="590" cy="100" r="22" fill="var(--rs-box)" stroke="var(--rs-text)" stroke-width="2"/>
      <path d="M582 89 l20 11 l-20 11 z" fill="var(--rs-text)"/>
      <text x="590" y="144" text-anchor="middle" font-size="18">${esc(this._t("pump"))}</text>
      <text x="700" y="166" text-anchor="middle" font-size="21"${link(sysDt)}>${dt(sysDt)}</text>
      <text x="700" y="188" text-anchor="middle" font-size="16" class="muted">${esc(this._t("system"))}</text>
      ${marks}
      ${boxes}
    </svg>`;
    return `${this._title("heat_pump_title")}<div class="body">${svg}</div>`;
  }
}

/* -------------------------------------------------------- the floor heating */

class RadiatorSensorsFloorCard extends RadiatorSensorsCard {
  get _titleKey() {
    return "floor_title";
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 6, rows: "auto" };
  }

  _draw(site) {
    const hass = this._hass;
    const numbers = Object.keys(site.floor)
      .map(Number)
      .filter((n) => Object.keys(site.floor[n].entities).length)
      .sort((a, b) => a - b);
    if (!numbers.length) {
      return `${this._title("floor_title")}<div class="body"><div class="empty">${esc(this._t("no_floor"))}</div></div>`;
    }
    const COL = 66;
    const LEFT = 104;
    const width = Math.max(LEFT + numbers.length * COL + 14, 420);
    const ids = [];
    let columns = "";
    numbers.forEach((number, index) => {
      const loop = site.floor[number];
      const feed = number === 0;
      const x = LEFT + index * COL;
      const mid = x + COL / 2;
      const inlet = reading(hass, loop.entities[feed ? "manifold_supply" : "inlet"]);
      const outlet = reading(hass, loop.entities[feed ? "manifold_return" : "outlet"]);
      const delta = reading(hass, loop.entities.delta);
      ids.push(inlet.id, outlet.id);
      const wide = feed ? 8 : 6;
      const inX = mid - 9;
      const outX = mid + 5;
      columns += `
        <text x="${mid}" y="16" text-anchor="middle" font-size="${feed ? 13 : 15}">${feed ? esc(this._t("manifold")) : number}</text>
        <text x="${mid}" y="42" text-anchor="middle" font-size="18" class="${inlet.ok ? "supply" : "none"}"${link(inlet)}>${esc(inlet.text)}</text>
        <line x1="${inX + wide / 2}" y1="48" x2="${inX + wide / 2}" y2="104" stroke="var(--rs-line)" stroke-width="2"/>
        <rect x="${inX}" y="${feed ? 70 : 80}" width="${wide}" height="${feed ? 202 : 192}" fill="var(--rs-supply)"/>
        <rect x="${outX}" y="${feed ? 158 : 168}" width="${wide}" height="${feed ? 114 : 104}" fill="var(--rs-return)"/>
        <line x1="${outX + wide / 2}" y1="250" x2="${outX + wide / 2}" y2="304" stroke="var(--rs-line)" stroke-width="2"/>
        <circle cx="${inX + wide / 2}" cy="102" r="6" fill="var(--rs-marker)" stroke="#000" stroke-opacity="0.55" stroke-width="1.5"/>
        <circle cx="${outX + wide / 2}" cy="246" r="6" fill="var(--rs-marker)" stroke="#000" stroke-opacity="0.55" stroke-width="1.5"/>
        ${
          feed
            ? `<circle cx="${inX + wide / 2}" cy="131" r="13" fill="var(--rs-box)" stroke="var(--rs-text)" stroke-width="2"/>
               <path d="M${inX + wide / 2 - 7} ${136} l7 -12 l7 12 z" fill="var(--rs-text)"/>`
            : ""
        }
        <text x="${mid}" y="322" text-anchor="middle" font-size="18" class="${outlet.ok ? "return" : "none"}"${link(outlet)}>${esc(outlet.text)}</text>
        <text x="${mid}" y="346" text-anchor="middle" font-size="14" class="${delta.ok ? "" : "none"}"${link(delta)}>${esc(delta.text)}</text>`;
    });
    const unit = unitOf(hass, ids);
    const barX = LEFT + 14;
    const svg = `<svg viewBox="0 0 ${width} 354" style="min-width:${Math.round(width * 0.72)}px" role="img" aria-label="${esc(this._t("floor_title"))}">
      <text x="6" y="16" font-size="14" class="muted">${esc(this._t("loop"))}</text>
      <text x="6" y="41" font-size="14" class="supply">${esc(this._t("supply"))} ${esc(unit)}</text>
      <text x="6" y="321" font-size="14" class="return">${esc(this._t("return"))} ${esc(unit)}</text>
      <text x="6" y="346" font-size="14">dT ${esc(unit)}</text>
      <rect x="0" y="272" width="${width}" height="22" fill="var(--rs-surface)"/>
      <text x="6" y="288" font-size="13" class="muted">${esc(this._t("floor"))}</text>
      ${columns}
      <rect x="${barX}" y="62" width="${width - barX - 10}" height="18" rx="3" fill="var(--rs-manifold)"/>
      <rect x="${barX}" y="150" width="${width - barX - 10}" height="18" rx="3" fill="var(--rs-manifold)"/>
    </svg>`;
    return `${this._title("floor_title")}<div class="body"><div class="scroll">${svg}</div></div>`;
  }
}

/* ------------------------------------------------------------ the radiators */

const RADIATORS_STYLE = `
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: 8px; }
  .cell { position: relative; border: 1px solid var(--rs-line); border-radius: 8px; background: var(--rs-surface);
          padding: 8px 4px 8px; text-align: center; min-width: 0; }
  .name { font-size: 0.9rem; color: var(--rs-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 0 4px; }
  .marked .name { padding: 0 18px; }
  .in, .out { font-size: 1.25rem; line-height: 1.5; font-variant-numeric: tabular-nums; }
  .in { color: var(--rs-supply); }
  .out { color: var(--rs-return); }
  .dt { font-size: 0.95rem; color: var(--rs-text); font-variant-numeric: tabular-nums; }
  .off { color: var(--rs-muted); }
  .cell svg { width: 78%; max-width: 110px; margin: 2px auto; }
  .battery { position: absolute; top: 4px; right: 4px; --mdc-icon-size: 16px; color: var(--warning-color, #ffa600); }
  .battery.low { color: var(--error-color, #db4437); }
`;

class RadiatorSensorsRadiatorsCard extends RadiatorSensorsCard {
  constructor() {
    super();
    this._style = RADIATORS_STYLE;
  }

  get _titleKey() {
    return "radiators_title";
  }

  setConfig(config) {
    if (config && config.radiators !== undefined && !Array.isArray(config.radiators)) {
      throw new Error("radiators must be a list of radiator numbers");
    }
    super.setConfig(config);
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 3, rows: "auto" };
  }

  _draw(site) {
    const hass = this._hass;
    const only = Array.isArray(this._config.radiators) ? this._config.radiators.map(Number) : null;
    const numbers = Object.keys(site.radiators)
      .map(Number)
      .filter((n) => !only || only.includes(n))
      .sort((a, b) => a - b);
    if (!numbers.length) {
      return `${this._title("radiators_title")}<div class="body"><div class="empty">${esc(this._t("no_radiators"))}</div></div>`;
    }
    const withUnit = (read) => `${esc(read.text)}${read.ok ? " " + esc(read.unit) : ""}`;
    let cells = "";
    for (const number of numbers) {
      const radiator = site.radiators[number];
      const inlet = reading(hass, radiator.entities.inlet);
      const outlet = reading(hass, radiator.entities.outlet);
      const delta = reading(hass, radiator.entities.delta);
      const low = isOn(hass, radiator.entities.battery_low);
      const onBattery = isOn(hass, radiator.entities.on_battery);
      const gradient = `rs-g-${number}`;
      let battery = "";
      if (low || onBattery) {
        const id = low ? radiator.entities.battery_low : radiator.entities.on_battery;
        battery = `<ha-icon class="battery${low ? " low" : ""}" icon="${low ? "mdi:battery-alert" : "mdi:battery"}" title="${esc(
          this._t(low ? "battery_low" : "on_battery")
        )}" data-entity="${esc(id)}" tabindex="0" role="button"></ha-icon>`;
      }
      cells += `<div class="cell${battery ? " marked" : ""}">
        ${battery}
        <div class="name" title="${esc(radiator.name)}">${esc(radiator.name || number)}</div>
        <div class="in${inlet.ok ? "" : " off"}"${link(inlet)}>${withUnit(inlet)}</div>
        <svg viewBox="0 0 90 150" aria-hidden="true">
          <defs><linearGradient id="${gradient}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="#e53935"/><stop offset="0.55" stop-color="#8e4a9e"/><stop offset="1" stop-color="#1e6fe0"/>
          </linearGradient></defs>
          <rect x="0" y="12" width="8" height="6" fill="var(--rs-supply)"/>
          <rect x="82" y="132" width="8" height="6" fill="var(--rs-return)"/>
          <rect x="6" y="4" width="78" height="142" rx="4" fill="url(#${gradient})" opacity="${inlet.ok || outlet.ok ? 1 : 0.35}"/>
          <path d="M19 5v140M32 5v140M45 5v140M58 5v140M71 5v140" stroke="#000" stroke-opacity="0.28" stroke-width="2"/>
        </svg>
        <div class="out${outlet.ok ? "" : " off"}"${link(outlet)}>${withUnit(outlet)}</div>
        <div class="dt${delta.ok ? "" : " off"}"${link(delta)}>dT ${withUnit(delta)}</div>
      </div>`;
    }
    return `${this._title("radiators_title")}<div class="body"><div class="grid">${cells}</div></div>`;
  }
}

/* ------------------------------------------------------------- registration */

const CARDS = [
  ["radiator-sensors-heat-pump-card", RadiatorSensorsHeatPumpCard, "card_heat_pump"],
  ["radiator-sensors-floor-card", RadiatorSensorsFloorCard, "card_floor"],
  ["radiator-sensors-radiators-card", RadiatorSensorsRadiatorsCard, "card_radiators"],
];

window.customCards = window.customCards || [];
for (const [type, element, key] of CARDS) {
  if (!customElements.get(type)) customElements.define(type, element);
  if (!window.customCards.some((card) => card.type === type)) {
    const text = TEXT[languageOf(null)];
    window.customCards.push({
      type,
      name: text[key],
      description: text[`${key}_desc`],
      preview: true,
      documentationURL: DOCS,
    });
  }
}

console.info(`%c RADIATOR-SENSORS-CARDS %c ${VERSION} `, "color:#fff;background:#ff8a3d;font-weight:700", "color:#ff8a3d;background:#222");
