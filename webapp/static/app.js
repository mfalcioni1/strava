const DOW_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const monthLabel = document.getElementById("month-label");
const calendarEl = document.getElementById("calendar");
const monthsEl = document.getElementById("months");
const earlierEl = document.getElementById("earlier");
const banner = document.getElementById("banner");
const syncText = document.getElementById("sync-text");
const syncDot = document.getElementById("sync-dot");
const syncButton = document.getElementById("sync-button");
const panel = document.getElementById("panel");
const backdrop = document.getElementById("backdrop");
const panelKicker = document.getElementById("panel-kicker");
const panelTitle = document.getElementById("panel-title");
const panelStats = document.getElementById("panel-stats");
const panelBody = document.getElementById("panel-body");
const panelClose = document.getElementById("panel-close");

const state = {
  months: new Map(),
  order: [],
  earliest: null,
  loadingEarlier: false,
  status: null,
  selectedDate: null,
  unit: "mi",
  detail: "splits",
};

const splitsById = new Map();
const lapsById = new Map();
let seenRevision;
let panelSignature = "";
let authError = new URLSearchParams(location.search).get("auth_error");
let lastFocus = null;

if (authError) {
  history.replaceState({}, "", location.pathname);
}

document.getElementById("this-month").addEventListener("click", goToToday);
window.addEventListener("resize", syncStickyOffset);
document.addEventListener("scroll", updateVisibleMonth, { passive: true });
syncButton.addEventListener("click", onSyncClick);
panelClose.addEventListener("click", closePanel);
backdrop.addEventListener("click", closePanel);
document.getElementById("unit-mi").addEventListener("click", () => setUnit("mi"));
document.getElementById("unit-km").addEventListener("click", () => setUnit("km"));
document.getElementById("view-splits").addEventListener("click", () => setDetail("splits"));
document.getElementById("view-laps").addEventListener("click", () => setDetail("laps"));
panelBody.addEventListener("click", (event) => {
  const button = event.target.closest("[data-fetch-laps]");
  if (!button || button.disabled) return;
  fetchLaps(Number(button.dataset.fetchLaps));
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.selectedDate) {
    closePanel();
    return;
  }
});

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function parseISODate(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function todayISO() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

function weekdayIndex(iso) {
  const jsDay = parseISODate(iso).getDay();
  return jsDay === 0 ? 6 : jsDay - 1;
}

async function getJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || response.statusText || "Request failed");
    error.status = response.status;
    throw error;
  }
  return data;
}

function formatPace(minPerUnit) {
  if (!(minPerUnit > 0) || !Number.isFinite(minPerUnit)) return "—";
  const total = Math.round(minPerUnit * 60);
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

function formatDuration(seconds) {
  if (!(seconds > 0) || !Number.isFinite(seconds)) return "";
  const rounded = Math.round(seconds);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  if (hours) return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

function formatClock(iso) {
  if (!iso) return "";
  const match = String(iso).match(/T(\d{2}):(\d{2})/);
  if (!match) return "";
  let hour = Number(match[1]);
  const minute = match[2];
  const suffix = hour >= 12 ? "PM" : "AM";
  hour = hour % 12 || 12;
  return `${hour}:${minute} ${suffix}`;
}

function sportLabel(sport) {
  if (!sport) return "Activity";
  return String(sport).replace(/([a-z])([A-Z])/g, "$1 $2");
}

function sportClass(sport) {
  const value = String(sport || "").toLowerCase();
  if (value.includes("run")) return "run";
  if (value.includes("ride") || value.includes("bike") || value.includes("cycle")) return "ride";
  if (value.includes("swim")) return "swim";
  if (value.includes("walk") || value.includes("hike")) return "walk";
  return "other";
}

function activityEffort(activity) {
  if (activity.distance_mi >= 0.01) return `${Number(activity.distance_mi).toFixed(2)} mi`;
  const duration = formatDuration(activity.moving_time_s);
  return duration || "";
}

function dayTotalLabel(day) {
  if (day.total_miles >= 0.01) return `${Number(day.total_miles).toFixed(2)} mi`;
  const duration = formatDuration(day.total_moving_time_s);
  return duration || "";
}

function longDate(iso) {
  return parseISODate(iso).toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
}

function monthKey(year, month) {
  return `${year}-${String(month).padStart(2, "0")}`;
}

function loadedArchiveCount() {
  for (const data of state.months.values()) {
    if (typeof data.archive_count === "number") return data.archive_count;
  }
  return null;
}

function rememberSpan(data) {
  if (data.earliest_date && (!state.earliest || data.earliest_date < state.earliest)) {
    state.earliest = data.earliest_date;
  }
}

function isBeforeEarliest(year, month) {
  if (year < 2000) return true;
  if (loadedArchiveCount() === 0) return true;
  if (!state.earliest) return false;
  const [earliestYear, earliestMonth] = state.earliest.split("-").map(Number);
  return year < earliestYear || (year === earliestYear && month < earliestMonth);
}

function findDay(iso) {
  let outside = null;
  for (const data of state.months.values()) {
    for (const week of data.weeks) {
      for (const day of week.days) {
        if (day.date !== iso) continue;
        if (day.in_month) return day;
        outside = day;
      }
    }
  }
  return outside;
}

function showBanner(text, kind) {
  if (!text) {
    banner.hidden = true;
    banner.textContent = "";
    banner.className = "banner";
    return;
  }
  banner.hidden = false;
  banner.textContent = text;
  banner.className = kind ? `banner is-${kind}` : "banner";
}

function refreshBanner() {
  if (state.status?.connected) authError = null;
  if (authError) {
    showBanner(authError, "error");
    return;
  }
  if (loadedArchiveCount() === 0) {
    showBanner(
      state.status?.connected
        ? "No activities saved yet. The calendar fills in as the Strava sync saves them."
        : "No activities saved yet. Connect Strava to pull your training history."
    );
    return;
  }
  if (state.status?.state === "error") {
    showBanner(state.status.message, "error");
    return;
  }
  if (state.status?.state === "limited") {
    showBanner(state.status.message, "warn");
    return;
  }
  showBanner("");
}

function renderStatus(status) {
  syncDot.className = "dot";
  if (!status.connected || status.state === "needs_auth") syncDot.classList.add("auth");
  else if (status.state === "syncing") syncDot.classList.add("syncing");
  else if (status.state === "error") syncDot.classList.add("error");
  else if (status.state === "limited") syncDot.classList.add("limited");
  else syncDot.classList.add("ok");

  let text = status.message || "Up to date";
  if (status.last_sync_at && status.state === "idle") {
    const when = new Date(status.last_sync_at);
    if (!Number.isNaN(when.getTime())) {
      text = `${text} · ${when.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
    }
  }
  syncText.textContent = text;
  syncStatusTitle(status);
  syncButton.textContent = status.connected ? "Sync" : "Connect Strava";
  syncButton.disabled = status.state === "syncing";
}

function syncStatusTitle(status) {
  const minutes = status.interval_minutes || 15;
  document.getElementById("sync-status").title = status.connected
    ? `Checks Strava every ${minutes} minutes`
    : "Connect Strava to keep this log up to date";
}

function monthTotals(data) {
  let miles = 0;
  let count = 0;
  let moving = 0;
  for (const week of data.weeks) {
    for (const day of week.days) {
      if (!day.in_month) continue;
      miles += day.total_miles || 0;
      moving += day.total_moving_time_s || 0;
      count += day.activities.length;
    }
  }
  if (!count) return "No activities this month";
  const sessions = count === 1 ? "1 activity" : `${count} activities`;
  if (miles >= 0.01) return `${miles.toFixed(1)} mi · ${sessions}`;
  const duration = formatDuration(moving);
  return duration ? `${duration} · ${sessions}` : sessions;
}

function renderSession(activity) {
  const block = el("div", "session");
  block.append(el("p", `sport ${sportClass(activity.sport_type)}`, sportLabel(activity.sport_type)));
  block.append(el("p", "session-name", activity.name || sportLabel(activity.sport_type)));
  const effort = activityEffort(activity);
  if (effort) block.append(el("p", "session-effort", effort));
  if (activity.description) block.append(el("p", "session-notes", activity.description));
  return block;
}

function renderDay(day) {
  const hasActivities = day.activities.length > 0;
  const node = document.createElement(hasActivities ? "button" : "div");
  node.className = "day";
  node.dataset.date = day.date;
  node.dataset.dow = DOW_SHORT[weekdayIndex(day.date)];
  if (!day.in_month && !state.months.has(monthKey(parseISODate(day.date).getFullYear(), parseISODate(day.date).getMonth() + 1))) {
    node.classList.add("is-outside");
  }
  if (day.date === todayISO()) node.classList.add("is-today");
  if (day.date === state.selectedDate) node.classList.add("is-selected");
  if (!hasActivities) node.classList.add("is-empty");
  if (hasActivities) {
    node.type = "button";
    node.addEventListener("click", () => openDay(day.date));
    node.setAttribute("aria-label", `${longDate(day.date)}, ${dayTotalLabel(day) || "training"}`);
  }

  const head = el("div", "day-head");
  head.append(el("span", "day-num", String(parseISODate(day.date).getDate())));
  const total = dayTotalLabel(day);
  if (total) head.append(el("span", "day-total", total));
  node.append(head);

  for (const activity of day.activities.slice(0, 2)) node.append(renderSession(activity));
  const extra = day.activities.length - 2;
  if (extra > 0) node.append(el("p", "more", extra === 1 ? "+1 more" : `+${extra} more`));
  return node;
}

function renderWeek(week) {
  const section = el("section", "week");
  const gutter = el("div", "gutter");
  if (week.total_miles >= 0.01) {
    gutter.append(el("span", "gutter-mi", week.total_miles.toFixed(1)));
    gutter.append(el("span", "gutter-label", "mi"));
  } else {
    gutter.append(el("span", "gutter-mi", "–"));
  }
  section.append(gutter);
  for (const day of week.days) section.append(renderDay(day));
  return section;
}

function visibleWeeks(data) {
  const previous = new Date(data.year, data.month - 2, 1);
  if (!state.months.has(monthKey(previous.getFullYear(), previous.getMonth() + 1))) {
    return data.weeks;
  }
  const firstOfMonth = new Date(data.year, data.month - 1, 1);
  return data.weeks.filter((week) => parseISODate(week.week_start) >= firstOfMonth);
}

function renderMonth(data) {
  const section = el("section", "month-block");
  section.dataset.month = monthKey(data.year, data.month);
  const heading = el("div", "month-heading");
  const title = el("h2", null, new Date(data.year, data.month - 1, 1).toLocaleDateString(undefined, {
    month: "long",
    year: "numeric",
  }));
  heading.append(title);
  heading.append(el("p", null, monthTotals(data)));
  section.append(heading);
  for (const week of visibleWeeks(data)) section.append(renderWeek(week));
  return section;
}

function rerenderMonth(key) {
  const data = state.months.get(key);
  const existing = monthsEl.querySelector(`[data-month="${key}"]`);
  if (!data || !existing) return;
  existing.replaceWith(renderMonth(data));
}

function syncStickyOffset() {
  const header = document.querySelector(".top");
  if (!header) return;
  document.documentElement.style.setProperty("--sticky-top", `${header.offsetHeight}px`);
}

function updateVisibleMonth() {
  const line = window.innerHeight * 0.38;
  let current = null;
  for (const block of monthsEl.querySelectorAll(".month-block")) {
    const rect = block.getBoundingClientRect();
    if (rect.top <= line && rect.bottom > line) current = block;
  }
  if (!current) current = monthsEl.querySelector(".month-block");
  if (!current) return;
  const [year, month] = current.dataset.month.split("-").map(Number);
  monthLabel.textContent = new Date(year, month - 1, 1).toLocaleDateString(undefined, {
    month: "long",
    year: "numeric",
  });
}

function captureAnchor() {
  const probeY = (document.querySelector(".top")?.offsetHeight || 0) + (document.getElementById("cal-head")?.offsetHeight || 0) + 28;
  for (const node of document.elementsFromPoint(Math.min(window.innerWidth / 2, 480), probeY)) {
    const day = node.closest?.(".day");
    if (day?.dataset.date) {
      return { date: day.dataset.date, top: day.getBoundingClientRect().top };
    }
  }
  return { scrollY: window.scrollY };
}

function restoreAnchor(anchor) {
  if (!anchor) return;
  if (anchor.date) {
    const day = monthsEl.querySelector(`.day[data-date="${anchor.date}"]`);
    if (day) {
      window.scrollBy(0, day.getBoundingClientRect().top - anchor.top);
      return;
    }
  }
  if (anchor.scrollY != null) window.scrollTo(0, anchor.scrollY);
}

async function fetchMonth(year, month) {
  return getJson(`/api/calendar?year=${year}&month=${month}`);
}

function metaLine(activity) {
  const parts = [];
  const clock = formatClock(activity.start_date_local);
  if (clock) parts.push(clock);
  parts.push(sportLabel(activity.sport_type));
  const effort = activityEffort(activity);
  if (effort) parts.push(effort);
  if (activity.average_pace_min_per_mi > 0 && activity.distance_mi >= 0.01) {
    parts.push(`${formatPace(activity.average_pace_min_per_mi)}/mi`);
  }
  if (activity.average_heartrate) parts.push(`${Math.round(activity.average_heartrate)} bpm`);
  if (activity.total_elevation_gain_ft) {
    parts.push(`${Math.round(activity.total_elevation_gain_ft)} ft`);
  }
  return parts.join(" · ");
}

function renderActivity(activity) {
  const section = el("section", "activity");
  section.dataset.id = String(activity.id);
  section.append(el("h3", null, activity.name || sportLabel(activity.sport_type)));
  section.append(el("p", "activity-meta", metaLine(activity)));
  if (activity.description) {
    const notes = el("div", "notes");
    notes.append(el("p", "notes-label", "Notes"));
    notes.append(el("p", "notes-body", activity.description));
    section.append(notes);
  }
  if (activity.strava_activity_url) {
    const link = el("a", "strava-link", "Open in Strava");
    link.href = activity.strava_activity_url;
    link.target = "_blank";
    link.rel = "noreferrer";
    section.append(link);
  }
  const detail = el("div", "splits");
  section.append(detail);
  return section;
}

function formatElev(split) {
  const value = state.unit === "km" ? split.elevation_difference_m : split.elevation_difference_ft;
  if (value == null || Number.isNaN(Number(value))) return "—";
  const rounded = Math.round(Number(value));
  const suffix = state.unit === "km" ? "m" : "ft";
  if (rounded > 0) return `+${rounded} ${suffix}`;
  return `${rounded} ${suffix}`;
}

function renderSplits(activityId, payload) {
  const host = panelBody.querySelector(`[data-id="${activityId}"] .splits`);
  if (!host) return;
  const rows = state.unit === "km" ? payload.splits_metric || [] : payload.splits_standard || [];
  host.replaceChildren();
  if (!rows.length) {
    host.append(el("p", "splits-empty", "Strava didn't include splits for this activity."));
    return;
  }
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const label of ["Split", state.unit === "km" ? "Km" : "Mi", "Pace", "HR", "Elev", "Time"]) {
    head.append(el("th", null, label));
  }
  const thead = document.createElement("thead");
  thead.append(head);
  table.append(thead);
  const tbody = document.createElement("tbody");
  for (const split of rows) {
    const distance = state.unit === "km" ? split.distance_km : split.distance_mi;
    const pace = state.unit === "km" ? split.pace_min_per_km : split.pace_min_per_mi;
    const row = document.createElement("tr");
    row.append(el("td", null, split.split == null ? "—" : String(split.split)));
    const distanceCell = el("td", null, distance == null ? "—" : Number(distance).toFixed(2));
    if (distance != null && distance < 0.95) distanceCell.append(el("span", "partial", " partial"));
    row.append(distanceCell);
    const paceText = formatPace(pace);
    row.append(el("td", null, paceText === "—" ? paceText : `${paceText}/${state.unit}`));
    row.append(el("td", null, split.average_heartrate == null ? "—" : String(Math.round(split.average_heartrate))));
    row.append(el("td", null, formatElev(split)));
    row.append(el("td", null, formatDuration(split.moving_time_s) || "—"));
    tbody.append(row);
  }
  table.append(tbody);
  host.append(table);
}

function renderSplitsError(activityId, message) {
  const host = panelBody.querySelector(`[data-id="${activityId}"] .splits`);
  if (!host) return;
  host.replaceChildren(el("p", "splits-error", message || "Couldn't load splits."));
}

function looksLikeWorkout(activity) {
  return /\b(intervals?|tempo|fartlek|workout|repeats?|threshold|cruise|track)\b/i.test(
    activity.name || ""
  );
}

function formatGain(lap) {
  const value = state.unit === "km" ? lap.total_elevation_gain_m : lap.total_elevation_gain_ft;
  if (value == null || Number.isNaN(Number(value))) return "—";
  const rounded = Math.round(Number(value));
  const suffix = state.unit === "km" ? "m" : "ft";
  return `${rounded} ${suffix}`;
}

function renderLaps(activity) {
  const host = panelBody.querySelector(`[data-id="${activity.id}"] .splits`);
  if (!host) return;
  const payload = lapsById.get(activity.id);
  host.replaceChildren();
  if (!payload || !Array.isArray(payload.laps)) {
    host.append(el(
      "p",
      "splits-hint",
      looksLikeWorkout(activity)
        ? "This looks like a workout. Fetch its laps when you want them."
        : "Fetch laps for this activity when you want them."
    ));
    const button = el("button", "fetch-laps", "Fetch laps");
    button.type = "button";
    button.dataset.fetchLaps = String(activity.id);
    host.append(button);
    return;
  }
  if (!payload.laps.length) {
    host.append(el("p", "splits-empty", "Strava didn't include laps for this activity."));
    return;
  }
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const label of ["Lap", "Name", state.unit === "km" ? "Km" : "Mi", "Pace", "HR", "Gain", "Time"]) {
    head.append(el("th", null, label));
  }
  const thead = document.createElement("thead");
  thead.append(head);
  table.append(thead);
  const tbody = document.createElement("tbody");
  for (const lap of payload.laps) {
    const distance = state.unit === "km" ? lap.distance_km : lap.distance_mi;
    const pace = state.unit === "km" ? lap.pace_min_per_km : lap.pace_min_per_mi;
    const row = document.createElement("tr");
    row.append(el("td", null, lap.lap_index == null ? "—" : String(lap.lap_index)));
    row.append(el("td", null, lap.name || "—"));
    row.append(el("td", null, distance == null ? "—" : Number(distance).toFixed(2)));
    const paceText = formatPace(pace);
    row.append(el("td", null, paceText === "—" ? paceText : `${paceText}/${state.unit}`));
    row.append(el("td", null, lap.average_heartrate == null ? "—" : String(Math.round(lap.average_heartrate))));
    row.append(el("td", null, formatGain(lap)));
    row.append(el("td", null, formatDuration(lap.moving_time_s) || "—"));
    tbody.append(row);
  }
  table.append(tbody);
  host.append(table);
}

function renderActivityDetail(activity) {
  if (activity.id == null) return;
  if (state.detail === "laps") {
    renderLaps(activity);
    return;
  }
  const payload = splitsById.get(activity.id);
  if (payload) renderSplits(activity.id, payload);
  else {
    const host = panelBody.querySelector(`[data-id="${activity.id}"] .splits`);
    if (host) host.replaceChildren(el("p", "splits-status", "Loading splits…"));
  }
}

function renderOpenDetails() {
  if (!state.selectedDate) return;
  const day = findDay(state.selectedDate);
  if (!day) return;
  for (const activity of day.activities) renderActivityDetail(activity);
}

async function fetchLaps(activityId) {
  const button = panelBody.querySelector(`[data-fetch-laps="${activityId}"]`);
  if (button) {
    button.disabled = true;
    button.textContent = "Fetching laps…";
  }
  try {
    const payload = await getJson(`/api/activities/${activityId}/laps`);
    lapsById.set(activityId, payload);
    const day = state.selectedDate ? findDay(state.selectedDate) : null;
    const activity = day?.activities.find((item) => item.id === activityId);
    if (activity && state.detail === "laps") renderLaps(activity);
  } catch (error) {
    renderSplitsError(activityId, error.message);
  }
}

async function loadSplits(day) {
  await Promise.all(day.activities.map(async (activity) => {
    if (activity.id == null) return;
    let payload = splitsById.get(activity.id);
    if (!payload) {
      try {
        payload = await getJson(`/api/activities/${activity.id}/splits`);
        splitsById.set(activity.id, payload);
      } catch (error) {
        if (state.detail === "splits") renderSplitsError(activity.id, error.message);
        return;
      }
    }
    if (Array.isArray(payload.laps)) lapsById.set(activity.id, payload);
    if (state.selectedDate !== day.date) return;
    if (state.detail === "splits") renderSplits(activity.id, payload);
    else renderLaps(activity);
  }));
}

function renderPanel(day) {
  panel.hidden = false;
  backdrop.hidden = false;
  panelKicker.textContent = day.activities.length === 1 ? "1 activity" : `${day.activities.length} activities`;
  panelTitle.textContent = longDate(day.date);
  panelStats.textContent = dayTotalLabel(day);
  panelBody.replaceChildren();
  for (const activity of day.activities) panelBody.append(renderActivity(activity));
  renderOpenDetails();
  panelSignature = JSON.stringify(day.activities);
  loadSplits(day);
}

function openDay(iso) {
  if (state.selectedDate === iso) {
    closePanel();
    return;
  }
  const day = findDay(iso);
  if (!day || !day.activities.length) return;
  lastFocus = document.activeElement;
  state.selectedDate = iso;
  for (const node of calendarEl.querySelectorAll(".day")) {
    node.classList.toggle("is-selected", node.dataset.date === iso);
  }
  renderPanel(day);
  panelClose.focus();
}

function closePanel() {
  state.selectedDate = null;
  panelSignature = "";
  panel.hidden = true;
  backdrop.hidden = true;
  for (const node of calendarEl.querySelectorAll(".day")) node.classList.remove("is-selected");
  if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
}

function setUnit(unit) {
  state.unit = unit;
  document.getElementById("unit-mi").setAttribute("aria-pressed", unit === "mi" ? "true" : "false");
  document.getElementById("unit-km").setAttribute("aria-pressed", unit === "km" ? "true" : "false");
  renderOpenDetails();
}

function setDetail(detail) {
  state.detail = detail;
  document.getElementById("view-splits").setAttribute("aria-pressed", detail === "splits" ? "true" : "false");
  document.getElementById("view-laps").setAttribute("aria-pressed", detail === "laps" ? "true" : "false");
  renderOpenDetails();
}

function refreshPanel() {
  if (!state.selectedDate) return;
  const day = findDay(state.selectedDate);
  if (!day || !day.activities.length) {
    closePanel();
    return;
  }
  const signature = JSON.stringify(day.activities);
  if (signature === panelSignature) return;
  renderPanel(day);
}

async function loadInitial() {
  const now = new Date();
  const current = await fetchMonth(now.getFullYear(), now.getMonth() + 1);
  rememberSpan(current);
  const prevDate = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  let previous = null;
  if (!isBeforeEarliest(prevDate.getFullYear(), prevDate.getMonth() + 1)) {
    previous = await fetchMonth(prevDate.getFullYear(), prevDate.getMonth() + 1);
    rememberSpan(previous);
  }
  state.months.clear();
  state.order = [];
  monthsEl.replaceChildren();
  if (previous) {
    const key = monthKey(prevDate.getFullYear(), prevDate.getMonth() + 1);
    state.months.set(key, previous);
    state.order.push(key);
  }
  const currentKey = monthKey(now.getFullYear(), now.getMonth() + 1);
  state.months.set(currentKey, current);
  state.order.push(currentKey);
  for (const key of state.order) monthsEl.append(renderMonth(state.months.get(key)));
  syncStickyOffset();
  refreshBanner();
  updateVisibleMonth();
  requestAnimationFrame(() => {
    document.querySelector(".day.is-today")?.scrollIntoView({ block: "center" });
    updateVisibleMonth();
    watchEarlier();
  });
}

function earlierStillVisible() {
  const rect = earlierEl.getBoundingClientRect();
  return rect.bottom > 0 && rect.top < window.innerHeight;
}

async function loadEarlier() {
  if (state.loadingEarlier || !state.order.length) return;
  const [year, month] = state.order[0].split("-").map(Number);
  const prev = new Date(year, month - 2, 1);
  const prevYear = prev.getFullYear();
  const prevMonth = prev.getMonth() + 1;
  if (isBeforeEarliest(prevYear, prevMonth)) return;
  const key = monthKey(prevYear, prevMonth);
  if (state.months.has(key)) return;
  state.loadingEarlier = true;
  const anchor = captureAnchor();
  earlierEl.classList.add("is-loading");
  earlierEl.textContent = "Loading earlier months…";
  try {
    const data = await fetchMonth(prevYear, prevMonth);
    rememberSpan(data);
    state.months.set(key, data);
    state.order.unshift(key);
    monthsEl.prepend(renderMonth(data));
    rerenderMonth(state.order[1]);
    restoreAnchor(anchor);
  } catch (error) {
    showBanner(error.message, "error");
  } finally {
    state.loadingEarlier = false;
    earlierEl.classList.remove("is-loading");
    earlierEl.textContent = "";
    updateVisibleMonth();
    if (earlierStillVisible()) loadEarlier();
  }
}

let earlierObserver = null;
function watchEarlier() {
  if (earlierObserver) earlierObserver.disconnect();
  earlierObserver = new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) loadEarlier();
  }, { rootMargin: "800px 0px 0px 0px" });
  earlierObserver.observe(earlierEl);
}

async function refreshLoadedMonths() {
  const anchor = captureAnchor();
  for (const key of [...state.order]) {
    const [year, month] = key.split("-").map(Number);
    const data = await fetchMonth(year, month);
    rememberSpan(data);
    state.months.set(key, data);
    rerenderMonth(key);
  }
  restoreAnchor(anchor);
  refreshBanner();
  refreshPanel();
  updateVisibleMonth();
}

function goToToday() {
  const today = document.querySelector(".day.is-today");
  if (!today) return;
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  today.scrollIntoView({ behavior: motion, block: "center" });
}

async function onSyncClick() {
  if (!state.status?.connected) {
    if (state.status?.authorize_url) {
      window.location.href = state.status.authorize_url;
      return;
    }
    showBanner(state.status?.auth_message || "Add your Strava client id and secret to .env first.", "error");
    return;
  }
  syncButton.disabled = true;
  try {
    state.status = await getJson("/api/sync", { method: "POST" });
    renderStatus(state.status);
    refreshBanner();
  } catch (error) {
    showBanner(error.message, "error");
    syncButton.disabled = false;
  }
}

async function poll() {
  try {
    const status = await getJson("/api/status");
    state.status = status;
    renderStatus(status);
    refreshBanner();
    if (seenRevision === undefined) {
      await loadInitial();
      seenRevision = status.revision;
    } else if (status.revision !== seenRevision) {
      splitsById.clear();
      lapsById.clear();
      await refreshLoadedMonths();
      seenRevision = status.revision;
    }
  } catch (error) {
    showBanner(error.message || "Couldn't reach the local server.", "error");
  } finally {
    window.setTimeout(poll, 10000);
  }
}

poll();
