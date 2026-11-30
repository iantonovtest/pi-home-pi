// Small inline-SVG state icons + the three-dot "applying" indicator.
// Icons are state-representative: a fan spins while the fan is actually running,
// a heat icon pulses while the heater is firing. Pass `animated=true` to apply
// the CSS animation class; the base class `.icon-state` sizes/aligns them.

// Three-dot "change is being applied to this device" indicator. Shown in a card
// header while a background mutation for that device is still in flight.
export function applyingDots() {
  const el = document.createElement("span");
  el.className = "applying-dots";
  el.title = "Applying change…";
  el.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i++) el.appendChild(document.createElement("span"));
  return el;
}

function svgMarkup(className, inner, title) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "20");
  svg.setAttribute("height", "20");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.innerHTML = inner;
  svg.classList.add("icon-state");
  if (title) svg.classList.add(title);
  return svg;
}

// Fan: a hub plus three blades; spins while the fan is running.
export function fanIcon(animated = true) {
  const blade =
    '<path d="M12 12 C 11.4 8 12.6 5 14.6 4.4 C 16.8 3.8 17.8 6 16.7 8 C 15.6 10 13.6 11.4 12 12 Z"/>';
  return svgMarkup(
    animated ? "spinning" : "",
    '<circle cx="12" cy="12" r="1.7" fill="currentColor"/>' +
      '<g fill="currentColor">' +
      blade +
      `<g transform="rotate(120 12 12)">${blade}</g>` +
      `<g transform="rotate(240 12 12)">${blade}</g>` +
      "</g>",
    animated ? "spinning" : ""
  );
}

// Heat: a flame; pulses while the heater is firing.
export function heatIcon(animated = true) {
  return svgMarkup(
    animated ? "heat" : "",
    '<path d="M12 2 C 12.6 6 16 7.6 16 12 A 4.4 4.4 0 0 1 7.2 12 C 7.2 9.6 9 8.6 9.6 6.2 C 10.6 7.6 11.5 6.6 12 2 Z" fill="currentColor"/>',
    animated ? "heat" : ""
  );
}

// Power symbol: green when on, muted when off.
export function powerIcon(on = true) {
  const svg = svgMarkup(
    "",
    '<path d="M12 3v9" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" fill="none"/>' +
      '<path d="M7.2 6.6a7.5 7.5 0 1 0 9.6 0" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" fill="none"/>',
    "power"
  );
  svg.classList.add(on ? "is-on" : "is-off");
  return svg;
}

// Snowflake for cooling mode; shimmers while cooling.
export function coolIcon(animated = true) {
  return svgMarkup(
    animated ? "shimmer" : "",
    '<g stroke="currentColor" stroke-width="1.7" stroke-linecap="round" fill="none">' +
      '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9"/>' +
      '<path d="M12 3l-2.1 2.1M12 3l2.1 2.1M12 21l-2.1-2.1M12 21l2.1-2.1"/>' +
      "</g>",
    animated ? "cool" : ""
  );
}

// Sound: a speaker; the waves pulse while audio is playing.
export function soundIcon(animated = true) {
  return svgMarkup(
    animated ? "playing" : "",
    '<path d="M4 9.5v5h3.6L13 18.6V5.4L7.6 9.5H4z" fill="currentColor"/>' +
      (animated
        ? '<g class="sound-waves" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" fill="none">' +
            '<path d="M16 9.2a4.4 4.4 0 0 1 0 5.6"/>' +
            '<path d="M18.6 6.8a8 8 0 0 1 0 10.4"/>' +
            "</g>"
        : ""),
    animated ? "playing" : ""
  );
}


// ---- Media transport icons (CD / player controls), static currentColor ----
export function playIcon() {
  return svgMarkup("", '<path d="M8 5 L19 12 L8 19 Z" fill="currentColor"/>');
}
export function pauseIcon() {
  return svgMarkup("", '<path d="M7 5h3.4v14H7z M13.6 5H17v14h-3.4z" fill="currentColor"/>');
}
export function stopIcon() {
  return svgMarkup("", '<rect x="6.2" y="6.2" width="11.6" height="11.6" rx="1.6" fill="currentColor"/>');
}
export function nextIcon() {
  return svgMarkup("", '<path d="M6 5 L15 12 L6 19 Z" fill="currentColor"/><path d="M16.4 5h2.4v14h-2.4z" fill="currentColor"/>');
}
export function prevIcon() {
  return svgMarkup("", '<path d="M18 5 L9 12 L18 19 Z" fill="currentColor"/><path d="M5.2 5h2.4v14H5.2z" fill="currentColor"/>');
}
