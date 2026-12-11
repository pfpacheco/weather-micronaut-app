"use strict";

const $ = (id) => document.getElementById(id);
const query = $("query");
const suggestions = $("suggestions");
let locale = "pt-BR";
try {
  const stored = localStorage.getItem("weather-language");
  if (Object.hasOwn(locales, stored)) locale = stored;
} catch { /* The default remains available when storage is blocked. */ }

const t = (key) => locales[locale][key];
const day = 86400000;
const highlights = [
  ["apparent_temperature", "feels"], ["relative_humidity_2m", "humidity"],
  ["wind_speed_10m", "wind"], ["precipitation", "precipitation"],
  ["pressure_msl", "pressure"], ["cloud_cover", "clouds"],
];
const chartDefinitions = [
  ["temperature", "hourly", [["temperature_2m", "temperature"], ["apparent_temperature", "feels"], ["dew_point_2m", "dew"]]],
  ["probability", "hourly", [["precipitation_probability", "probability"]], [0, 100]],
  ["wind", "hourly", [["wind_speed_10m", "wind"], ["wind_gusts_10m", "gusts"]]],
  ["humidityClouds", "hourly", [["relative_humidity_2m", "humidity"], ["cloud_cover", "clouds"]], [0, 100]],
  ["dailyTemperature", "daily", [["temperature_2m_max", "high"], ["temperature_2m_min", "low"]]],
  ["dailyPrecipitation", "daily", [["precipitation_sum", "precipitation"], ["rain_sum", "rain"], ["showers_sum", "showers"]]],
  ["pressure", "hourly", [["pressure_msl", "seaPressure"], ["surface_pressure", "surfacePressure"]]],
  ["uv", "hourly", [["uv_index", "uv"]]],
  ["visibility", "hourly", [["visibility", "visibility"]]],
];
const colors = ["#08635d", "#a34324", "#5343a0"];

let batch;
let pendingBatch;
let renewal;
function refreshTokens() {
  if (!pendingBatch) {
    const requestedAt = Date.now();
    pendingBatch = fetch("/api/tokens", {method: "POST"}).then(async (response) => {
      if (!response.ok) throw new Error("Tokens unavailable");
      batch = await response.json();
      batch.refreshAt = requestedAt + (batch.expiresIn - 15) * 1000;
      clearTimeout(renewal);
      renewal = setTimeout(() => refreshTokens().catch(() => {}),
        Math.max(0, batch.refreshAt - Date.now()));
      return batch;
    }).finally(() => { pendingBatch = undefined; });
  }
  return pendingBatch;
}

async function request(role, params, signal) {
  let issued = batch && Date.now() < batch.refreshAt ? batch : await refreshTokens();
  const endpoints = {places: "places", address: "address", forecast: "forecast"};
  const send = (token) => fetch(`/api/${endpoints[role]}?${new URLSearchParams(params)}`, {
    signal, headers: {Authorization: `Bearer ${token}`},
  });
  let response = await send(issued.tokens[role]);
  if (response.status === 401 && !signal.aborted) {
    issued = batch === issued || Date.now() >= batch.refreshAt ? await refreshTokens() : batch;
    response = await send(issued.tokens[role]);
  }
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

let places = [];
let active = -1;
let searchTimer;
let searchController;
let selection;
let forecast;
let nearby = [];
let days = 7;
let searchStatus, forecastStatus, addressStatus;
const chartObserver = new ResizeObserver((entries) => {
  for (const entry of entries) entry.target.redraw?.();
});

function renderStatus() {
  $("status").textContent = [forecastStatus, searchStatus, addressStatus].filter(Boolean).map(t).join(" ");
}

function stopSearch() {
  clearTimeout(searchTimer);
  searchController?.abort();
  places = [];
  active = -1;
  suggestions.replaceChildren();
  suggestions.hidden = true;
  query.setAttribute("aria-expanded", "false");
  query.removeAttribute("aria-activedescendant");
  searchStatus = undefined;
  renderStatus();
}

function choosePlace(place) {
  query.value = place.label;
  load(place.lat, place.lon, place.label);
}

function renderSuggestions() {
  suggestions.replaceChildren(...places.map((place, index) => {
    const item = document.createElement("li");
    item.id = `suggestion-${index}`;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", "false");
    item.textContent = place.label;
    item.addEventListener("pointerdown", (event) => event.preventDefault());
    item.addEventListener("click", () => choosePlace(place));
    return item;
  }));
  suggestions.hidden = places.length === 0;
  query.setAttribute("aria-expanded", String(places.length > 0));
}

query.addEventListener("input", () => {
  stopSearch();
  const q = query.value.trim();
  if (Array.from(q).length < 3) return;
  searchTimer = setTimeout(async () => {
    const controller = new AbortController();
    searchController = controller;
    try {
      const matches = await request("places", {q}, controller.signal);
      if (controller.signal.aborted) return;
      places = matches;
      renderSuggestions();
      if (!places.length) searchStatus = "noPlaces";
    } catch {
      if (!controller.signal.aborted) searchStatus = "searchError";
    }
    renderStatus();
  }, 350);
});

query.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    event.preventDefault();
    stopSearch();
  } else if (places.length && ["ArrowUp", "ArrowDown"].includes(event.key)) {
    event.preventDefault();
    const direction = event.key === "ArrowDown" ? 1 : -1;
    active = active === -1 && direction === -1 ? places.length - 1 :
      (active + direction + places.length) % places.length;
    Array.from(suggestions.children).forEach((item, index) => {
      item.setAttribute("aria-selected", String(index === active));
    });
    query.setAttribute("aria-activedescendant", suggestions.children[active].id);
  } else if (event.key === "Enter" && active >= 0) {
    event.preventDefault();
    choosePlace(places[active]);
  }
});
query.addEventListener("blur", stopSearch);
$("coordinates").addEventListener("submit", (event) => {
  event.preventDefault();
  const lat = $("latitude").valueAsNumber, lon = $("longitude").valueAsNumber;
  if (Number.isFinite(lat) && Number.isFinite(lon)) {
    query.value = "";
    load(lat, lon);
  }
});

function load(lat, lon, label) {
  stopSearch();
  selection?.forecast.abort();
  selection?.address.abort();
  const current = {lat, lon, label, forecast: new AbortController(), address: new AbortController()};
  selection = current;
  $("latitude").value = lat;
  $("longitude").value = lon;
  forecast = undefined;
  nearby = [];
  forecastStatus = "loading";
  addressStatus = undefined;
  renderStatus();
  renderForecast();
  renderNearby();

  request("forecast", {lat, lon}, current.forecast.signal).then((data) => {
    if (selection !== current) return;
    forecast = data;
    forecastStatus = forecast.storage === "unavailable" ? "storageError" : undefined;
    renderForecast();
    renderStatus();
  }).catch(() => {
    if (selection !== current) return;
    forecast = undefined;
    forecastStatus = "forecastError";
    renderForecast();
    renderStatus();
  });

  if (!label) {
    request("address", {lat, lon}, current.address.signal).then(([first, ...alternatives]) => {
      if (selection !== current) return;
      current.label = first?.label;
      nearby = alternatives;
      renderLabel();
      renderNearby();
    }).catch(() => {
      if (selection !== current) return;
      addressStatus = "addressError";
      renderStatus();
    });
  }
}

function renderLabel() {
  if (selection) $("place").textContent = selection.label ?? `${selection.lat}, ${selection.lon}`;
}

function renderNearby() {
  $("nearby").hidden = nearby.length === 0;
  $("alternatives").replaceChildren(...nearby.map((place) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = place.label;
    button.addEventListener("click", () => choosePlace(place));
    item.append(button);
    return item;
  }));
}

function weatherCondition(code, isDay) {
  const conditions = [
    [[0], "clear", isDay === 0 ? "☾" : "☀️"], [[1], "mostlyClear", isDay === 0 ? "☾" : "🌤️"],
    [[2], "partlyCloudy", "⛅"], [[3], "cloudy", "☁️"], [[45, 48], "fog", "🌫️"],
    [[51, 53, 55], "drizzle", "🌦️"], [[56, 57], "freezingDrizzle", "🌨️"],
    [[61, 63, 65], "rain", "🌧️"], [[66, 67], "freezingRain", "🌨️"],
    [[71, 73, 75], "snow", "❄️"], [[77], "grains", "❄️"], [[80, 81, 82], "showers", "🌧️"],
    [[85, 86], "snowShowers", "🌨️"], [[95], "thunder", "⛈️"], [[96, 99], "hail", "⛈️"],
  ];
  const [, label, icon] = conditions.find(([codes]) => codes.includes(code)) ?? [[], "unknown", "—"];
  return [t(label), icon];
}

// Open-Meteo sends São Paulo wall times. Use UTC for calendar arithmetic and formatting
// so a browser in another time zone shows the same provider dates and hours.
function wallTime(stamp) {
  if (typeof stamp !== "string") return NaN;
  return Date.parse(stamp.length === 10 ? stamp + "T00:00:00Z" : stamp + "Z");
}

function formatTime(stamp, daily = false) {
  if (!Number.isFinite(stamp)) return "—";
  const options = daily ? {dateStyle: "medium"} : {dateStyle: "medium", timeStyle: "short"};
  return new Intl.DateTimeFormat(locale, {...options, timeZone: "UTC"}).format(stamp);
}

function formatValue(value, unit = "") {
  if (!Number.isFinite(value)) return "—";
  return [new Intl.NumberFormat(locale, {maximumFractionDigits: 2}).format(value), unit].filter(Boolean).join(" ");
}

function renderForecast() {
  $("results").hidden = !forecast;
  if (!forecast) {
    chartObserver.disconnect();
    $("charts").replaceChildren();
    return;
  }
  renderLabel();
  const weather = forecast.weather;
  const current = weather.current ?? {};
  const units = weather.current_units ?? {};
  const [condition, icon] = weatherCondition(current.weather_code, current.is_day);
  $("observed").textContent = current.time ? `${formatTime(wallTime(current.time))} · ${weather.timezone ?? "America/Sao_Paulo"}` : "—";
  $("temperature").textContent = formatValue(current.temperature_2m, units.temperature_2m);
  $("condition").textContent = condition;
  $("sky").textContent = icon;
  $("highlights").replaceChildren(...highlights.map(([field, label]) => {
    const group = document.createElement("div");
    const term = document.createElement("dt");
    const value = document.createElement("dd");
    term.textContent = t(label);
    value.textContent = formatValue(current[field], units[field]);
    group.append(term, value);
    return group;
  }));
  $("dashboard").hidden = forecast.storage !== "saved";
  if (forecast.storage === "saved") $("dashboard").href = forecast.dashboard;
  renderCharts();
}

function renderCharts() {
  chartObserver.disconnect();
  const charts = $("charts");
  charts.replaceChildren();
  for (const definition of chartDefinitions) charts.append(createChart(definition));
}

function createChart([title, period, fields, range]) {
  const weather = forecast.weather;
  const start = wallTime(weather.current?.time);
  const end = start + days * day;
  const data = weather[period] ?? {};
  const units = weather[period + "_units"] ?? {};
  const daily = period === "daily";
  const samples = (Array.isArray(data.time) ? data.time : []).flatMap((stamp, index) => {
    const time = wallTime(stamp);
    const within = daily ? time < end && time + day > start : time >= start && time < end;
    return within ? [{time, plotTime: Math.max(time, start), values: fields.map(([field]) => data[field]?.[index])}] : [];
  });
  const card = document.createElement("article");
  card.className = "chart";
  const heading = document.createElement("h3");
  heading.textContent = t(title);
  card.append(heading);
  const values = samples.flatMap((sample) => sample.values.filter(Number.isFinite));
  if (!values.length) {
    const empty = document.createElement("p");
    empty.className = "readout";
    empty.textContent = t("empty");
    card.append(empty);
    return card;
  }

  const canvas = document.createElement("canvas");
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", t(title));
  const readout = document.createElement("div");
  readout.className = "readout";
  readout.setAttribute("aria-live", "polite");
  readout.setAttribute("aria-atomic", "true");
  const timestamp = document.createElement("time");
  const legend = document.createElement("ul");
  const entries = fields.map(() => document.createElement("li"));
  legend.append(...entries);
  readout.append(timestamp, legend);
  card.append(canvas, readout);

  let selected = 0;
  const [min, max] = range ?? [Math.min(...values), Math.max(...values)];
  const bounds = min === max ? [min - 1, max + 1] : [min, max];
  const pad = {left: 50, right: 12, top: 12, bottom: 14};
  const x = (time, width) => pad.left + (time - start) / (end - start) * Math.max(1, width - pad.left - pad.right);

  function draw() {
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(ratio, ratio);
    const y = (value) => height - pad.bottom - (value - bounds[0]) / (bounds[1] - bounds[0]) *
      (height - pad.top - pad.bottom);
    ctx.font = "11px system-ui";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let tick = 0; tick <= 4; tick++) {
      const value = bounds[0] + (bounds[1] - bounds[0]) * tick / 4;
      const row = y(value);
      ctx.strokeStyle = "#d9e5e8";
      ctx.beginPath();
      ctx.moveTo(pad.left, row);
      ctx.lineTo(width - pad.right, row);
      ctx.stroke();
      ctx.fillStyle = "#43606d";
      ctx.fillText(formatValue(value), pad.left - 5, row, pad.left - 6);
    }
    const cursor = x(samples[selected].plotTime, width);
    ctx.strokeStyle = "#78919b";
    ctx.beginPath();
    ctx.moveTo(cursor, pad.top);
    ctx.lineTo(cursor, height - pad.bottom);
    ctx.stroke();

    ctx.save();
    ctx.beginPath();
    ctx.rect(pad.left - 4, pad.top - 4, width - pad.left - pad.right + 8, height - pad.top - pad.bottom + 8);
    ctx.clip();
    fields.forEach((_, series) => {
      ctx.strokeStyle = ctx.fillStyle = colors[series];
      ctx.lineWidth = 2;
      let previous;
      samples.forEach(({time, plotTime, values: sample}, index) => {
        const value = sample[series];
        if (!Number.isFinite(value)) {
          previous = undefined;
          return;
        }
        const point = [x(plotTime, width), y(value)];
        if (previous && time - previous.time <= (daily ? day : 3600000)) {
          ctx.beginPath();
          ctx.moveTo(...previous.point);
          ctx.lineTo(...point);
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.arc(...point, index === selected ? 4 : 1.8, 0, Math.PI * 2);
        ctx.fill();
        previous = {time, point};
      });
    });
    ctx.restore();
  }

  function read(index) {
    selected = index;
    const sample = samples[selected];
    timestamp.textContent = formatTime(sample.time, daily);
    timestamp.dateTime = new Date(sample.time).toISOString().slice(0, daily ? 10 : 19);
    fields.forEach(([field, label], series) => {
      entries[series].textContent = `${t(label)} · ${formatValue(sample.values[series], units[field])}`;
    });
    draw();
  }

  canvas.addEventListener("pointermove", (event) => {
    const {left, width} = canvas.getBoundingClientRect();
    const distance = (index) => Math.abs(x(samples[index].plotTime, width) - (event.clientX - left));
    const nearest = samples.reduce((best, _, index) => distance(index) < distance(best) ? index : best, 0);
    if (nearest !== selected) read(nearest);
  });
  canvas.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const index = Math.max(0, Math.min(samples.length - 1, selected + (event.key === "ArrowRight" ? 1 : -1)));
    if (index !== selected) read(index);
  });
  canvas.redraw = draw;
  chartObserver.observe(canvas);
  read(0);
  return card;
}

$("periods").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-days]");
  if (!button) return;
  days = Number(button.dataset.days);
  for (const option of $("periods").querySelectorAll("button")) {
    option.setAttribute("aria-pressed", String(option === button));
  }
  if (forecast) renderCharts();
});

function translate() {
  document.documentElement.lang = locale;
  document.title = t("title");
  $("language").value = locale;
  for (const element of document.querySelectorAll("[data-text]")) element.textContent = t(element.dataset.text);
  for (const element of document.querySelectorAll("[data-placeholder]")) element.placeholder = t(element.dataset.placeholder);
  for (const element of document.querySelectorAll("[data-aria]")) element.setAttribute("aria-label", t(element.dataset.aria));
  renderStatus();
  if (forecast) renderForecast();
}

$("language").addEventListener("change", (event) => {
  locale = event.target.value;
  try { localStorage.setItem("weather-language", locale); } catch { /* Preferences still apply for this page. */ }
  translate();
});
translate();
refreshTokens().catch(() => {});
