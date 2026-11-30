// Small, dependency-free formatting helpers.

export function formatDuration(sec) {
  if (sec === undefined || sec === null) return "--";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

// Rounds to the nearest 0.5 and strips floating point noise (e.g. 24.49999999).
export function roundHalf(value) {
  return Math.round(value * 2) / 2;
}

export function formatProgramTime(startIso, durationSec) {
  if (!startIso) return null;
  const start = new Date(startIso);
  const end = durationSec ? new Date(start.getTime() + durationSec * 1000) : null;
  const fmt = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return end ? `${fmt(start)} - ${fmt(end)}` : fmt(start);
}
