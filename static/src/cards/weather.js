// Current weather card for the home location (Open-Meteo, served by
// /api/weather and cached 10 min server-side). Not tied to a device, so
// it's appended directly in render.js next to the climate card.
//
// render.js rebuilds every card from scratch on each 5 s poll, so the last
// fetched snapshot is kept at module scope (survives the DOM rebuild) and
// painted immediately on (re)mount — same pattern as climate.js.
let weatherCache = null;

// WMO weather code -> [label, day emoji, night emoji]
const WMO = {
  0: ["Clear sky", "☀️", "🌙"],
  1: ["Mainly clear", "🌤️", "🌙"],
  2: ["Partly cloudy", "⛅", "⛅"],
  3: ["Overcast", "☁️", "☁️"],
  45: ["Fog", "🌫️", "🌫️"],
  48: ["Rime fog", "🌫️", "🌫️"],
  51: ["Light drizzle", "🌦️", "🌧️"],
  53: ["Drizzle", "🌦️", "🌧️"],
  55: ["Heavy drizzle", "🌧️", "🌧️"],
  56: ["Freezing drizzle", "🌧️", "🌧️"],
  57: ["Freezing drizzle", "🌧️", "🌧️"],
  61: ["Light rain", "🌦️", "🌧️"],
  63: ["Rain", "🌧️", "🌧️"],
  65: ["Heavy rain", "🌧️", "🌧️"],
  66: ["Freezing rain", "🌧️", "🌧️"],
  67: ["Freezing rain", "🌧️", "🌧️"],
  71: ["Light snow", "🌨️", "🌨️"],
  73: ["Snow", "❄️", "❄️"],
  75: ["Heavy snow", "❄️", "❄️"],
  77: ["Snow grains", "❄️", "❄️"],
  80: ["Light showers", "🌦️", "🌧️"],
  81: ["Showers", "🌧️", "🌧️"],
  82: ["Heavy showers", "⛈️", "⛈️"],
  85: ["Snow showers", "🌨️", "🌨️"],
  86: ["Heavy snow showers", "🌨️", "🌨️"],
  95: ["Thunderstorm", "⛈️", "⛈️"],
  96: ["Thunderstorm + hail", "⛈️", "⛈️"],
  99: ["Thunderstorm + hail", "⛈️", "⛈️"],
};

const COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
                 "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];

function condition(code, localTimeIso) {
  const entry = WMO[code] || [`WMO ${code}`, "❔", "❔"];
  // 07:00–19:59 local counts as day (good enough for sun vs moon icons)
  const hour = localTimeIso ? parseInt(localTimeIso.slice(11, 13), 10) : 12;
  const night = hour < 7 || hour >= 20;
  return [entry[0], night ? entry[2] : entry[1]];
}

function agoText(updatedEpoch, stale) {
  const min = Math.max(0, Math.round((Date.now() / 1000 - updatedEpoch) / 60));
  const s = min < 1 ? "just now" : `${min} min ago`;
  return stale ? `offline — last update ${s}` : `updated ${s}`;
}

export function weatherCard() {
  const card = document.createElement("div");
  card.className = "device-card weather";

  const header = document.createElement("div");
  header.className = "advanced-header";
  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = "Weather";
  header.appendChild(name);
  card.appendChild(header);

  // Main row: emoji + big temperature + condition label
  const main = document.createElement("div");
  main.className = "weather-main";
  const icon = document.createElement("span");
  icon.className = "weather-icon";
  const temp = document.createElement("span");
  temp.className = "weather-temp";
  const cond = document.createElement("span");
  cond.className = "weather-cond";
  main.appendChild(icon);
  main.appendChild(temp);
  main.appendChild(cond);
  card.appendChild(main);

  // Detail rows (feels-like / humidity / wind, then today's range)
  const detail = document.createElement("div");
  detail.className = "sensors";
  card.appendChild(detail);

  const daily = document.createElement("div");
  daily.className = "sensors muted";
  card.appendChild(daily);

  const footer = document.createElement("div");
  footer.className = "weather-footer";
  card.appendChild(footer);

  paint(card, weatherCache);
  loadWeather(card);
  return card;
}

async function loadWeather(card) {
  let data;
  try {
    const res = await fetch("/api/weather");
    if (!res.ok) return;
    data = await res.json();
  } catch (e) {
    return;
  }
  weatherCache = data;
  // The card may have been torn down by a rebuild while the fetch was in
  // flight — never touch a disconnected node.
  if (card.isConnected) paint(card, data);
}

function paint(card, data) {
  const icon = card.querySelector(".weather-icon");
  const temp = card.querySelector(".weather-temp");
  const cond = card.querySelector(".weather-cond");
  const detail = card.children[2];
  const daily = card.children[3];
  const footer = card.children[4];
  const nameEl = card.querySelector(".device-name");

  if (!data || !data.ok) {
    temp.textContent = "–";
    icon.textContent = "";
    cond.textContent = data && data.error ? data.error : "loading…";
    detail.textContent = "";
    daily.textContent = "";
    footer.textContent = "";
    return;
  }

  nameEl.textContent = "Weather" + (data.location ? ` · ${data.location}` : "");

  const c = data.current || {};
  const [label, emoji] = condition(c.weather_code, data.time);
  icon.textContent = emoji;
  temp.textContent = c.temperature_2m != null ? `${Math.round(c.temperature_2m)}°` : "–";
  cond.textContent = label;

  const bits = [];
  if (c.apparent_temperature != null) bits.push(`feels ${Math.round(c.apparent_temperature)}°`);
  if (c.relative_humidity_2m != null) bits.push(`RH ${Math.round(c.relative_humidity_2m)}%`);
  if (c.wind_speed_10m != null) {
    const dir = c.wind_direction_10m != null ? ` ${COMPASS[Math.round(c.wind_direction_10m / 22.5) % 16]}` : "";
    bits.push(`wind ${Math.round(c.wind_speed_10m)} km/h${dir}`);
  }
  detail.textContent = bits.join("  •  ");

  const d = (data.daily && data.daily.time && data.daily.time[0]) || null;
  const dParts = [];
  if (data.daily) {
    const lo = data.daily.temperature_2m_min && data.daily.temperature_2m_min[0];
    const hi = data.daily.temperature_2m_max && data.daily.temperature_2m_max[0];
    if (lo != null && hi != null) dParts.push(`today ${Math.round(lo)}° … ${Math.round(hi)}°`);
    const prob = data.daily.precipitation_probability_max && data.daily.precipitation_probability_max[0];
    if (prob != null) dParts.push(`precip ${Math.round(prob)}%`);
  }
  daily.textContent = dParts.join("  •  ");

  footer.textContent = agoText(data.updated, data.stale);
}
