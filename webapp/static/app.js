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
  view: "calendar",
  months: new Map(),
  order: [],
  earliest: null,
  loadingEarlier: false,
  status: null,
  selectedDate: null,
  unit: "mi",
  detail: "splits",
  thresholds: null,
  training: null,
  fetchSelection: new Set(),
  calendarAnchor: null,
  markWorkouts: false,
  expandedWeeks: new Set(),
  zoneModel: localStorage.getItem("zone-model") === "bakken" ? "bakken" : "physiological",
};

const ZONE_MODELS = {
  physiological: ["easy", "golden", "above"],
  bakken: ["easy", "middle", "golden", "above"],
};
const ZONE_SHORT = { easy: "E", middle: "M", golden: "G", above: "A" };
const ZONE_NAME = { easy: "Easy", middle: "Middle", golden: "Golden", above: "Above" };
const ROLE_NAME = {
  used: "Used",
  held: "Held",
  ignored: "Not maximal",
  decayed: "Decayed",
  replaced: "Replaced",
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
document.getElementById("mark-workouts").addEventListener("click", toggleMarkWorkouts);
document.getElementById("nav-calendar").addEventListener("click", () => setView("calendar"));
document.getElementById("nav-training").addEventListener("click", () => setView("training"));
document.getElementById("training-apply").addEventListener("click", () => loadTraining());
document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-zone-model]");
  if (!button || button.getAttribute("aria-pressed") === "true") return;
  setZoneModel(button.dataset.zoneModel);
});
syncZoneModelButtons();
document.getElementById("calendar-fetch-bar").addEventListener("click", (event) => {
  const button = event.target.closest("[data-calendar-fetch]");
  if (!button || button.disabled) return;
  runCalendarDetailFetch();
});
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
  const fetchButton = event.target.closest("[data-fetch-laps]");
  if (fetchButton && !fetchButton.disabled) {
    fetchLaps(Number(fetchButton.dataset.fetchLaps));
    return;
  }
  const workoutButton = event.target.closest("[data-label-workout]");
  if (workoutButton && !workoutButton.disabled) {
    saveLabel(Number(workoutButton.dataset.labelId), null, null, workoutButton.dataset.labelWorkout === "1");
    return;
  }
  const labelButton = event.target.closest("[data-label-kind]");
  if (labelButton && !labelButton.disabled) {
    saveLabel(
      Number(labelButton.dataset.labelId),
      labelButton.dataset.labelKind,
      labelButton.dataset.labelDistance || null
    );
  }
});
document.getElementById("fetch-card").addEventListener("click", (event) => {
  const selectAll = event.target.closest("[data-fetch-select]");
  if (selectAll) {
    const mode = selectAll.dataset.fetchSelect;
    const candidates = state.training?.fetch_candidates || [];
    if (mode === "clear") state.fetchSelection.clear();
    else {
      for (const item of candidates) {
        if (mode === "all" || (mode === "races" && item.race_status) || (mode === "workouts" && item.is_workout)) {
          state.fetchSelection.add(item.id);
        }
      }
    }
    renderFetchCard(state.training);
    return;
  }
  const checkbox = event.target.closest("[data-fetch-id]");
  if (checkbox) {
    const id = Number(checkbox.dataset.fetchId);
    if (checkbox.checked) state.fetchSelection.add(id);
    else state.fetchSelection.delete(id);
    return;
  }
  const fetchButton = event.target.closest("[data-run-fetch]");
  if (fetchButton && !fetchButton.disabled) runDetailFetch();
});
document.getElementById("races-card").addEventListener("click", (event) => {
  const button = event.target.closest("[data-label-kind]");
  if (!button || button.disabled) return;
  saveLabel(Number(button.dataset.labelId), button.dataset.labelKind, button.dataset.labelDistance || null)
    .then(() => loadTraining({ keepSelection: true }));
});
document.getElementById("weeks-card").addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-week-toggle]");
  if (!toggle) return;
  const weekStart = toggle.dataset.weekToggle;
  if (state.expandedWeeks.has(weekStart)) state.expandedWeeks.delete(weekStart);
  else state.expandedWeeks.add(weekStart);
  if (state.training) renderWeeksCard(state.training);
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
  if (activity.is_workout) block.classList.add("is-workout");
  if (activity.race_status === "race" || activity.race_status === "suggested_race") {
    block.classList.add("is-race");
  }
  const title = el("div", "session-title");
  title.append(el("p", `sport ${sportClass(activity.sport_type)}`, sportLabel(activity.sport_type)));
  if (activity.is_workout) {
    const badge = el(
      "span",
      `tag-badge ${activity.workout_status === "suggested_workout" ? "is-suggested" : "is-workout"}`,
      activity.workout_status === "suggested_workout" ? "W?" : "W"
    );
    title.append(badge);
  }
  if (activity.race_status === "race") title.append(el("span", "tag-badge is-race", "R"));
  else if (activity.race_status === "suggested_race") title.append(el("span", "tag-badge is-suggested", "R?"));
  block.append(title);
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
  if (state.markWorkouts && day.activities.some((activity) => activity.is_workout)) {
    node.classList.add("is-workout-day");
  }
  if (hasActivities) {
    node.type = "button";
    node.addEventListener("click", () => {
      if (state.markWorkouts) toggleDayWorkouts(day.date);
      else openDay(day.date);
    });
    const markHint = state.markWorkouts ? ", mark workouts" : "";
    node.setAttribute("aria-label", `${longDate(day.date)}, ${dayTotalLabel(day) || "training"}${markHint}`);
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

function zoneKeys() {
  return ZONE_MODELS[state.zoneModel] || ZONE_MODELS.physiological;
}

function modelZones(source) {
  if (!source) return null;
  const model = source.models?.[state.zoneModel];
  if (model?.zones) return model.zones;
  if (model && (model.easy || model.golden || model.middle)) return model;
  return source.zones || source;
}

function modelLabel(session) {
  return session?.models?.[state.zoneModel]?.label || null;
}

function syncZoneModelButtons() {
  for (const button of document.querySelectorAll("[data-zone-model]")) {
    button.setAttribute("aria-pressed", button.dataset.zoneModel === state.zoneModel ? "true" : "false");
  }
}

function setZoneModel(model) {
  state.zoneModel = model === "bakken" ? "bakken" : "physiological";
  localStorage.setItem("zone-model", state.zoneModel);
  syncZoneModelButtons();
  for (const key of state.order) rerenderMonth(key);
  updateCalendarStrip();
  if (state.view === "training" && state.training) renderTraining(state.training);
}

function zoneModelControl() {
  const group = el("div", "unit-toggle zone-model");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "Zone definition");
  for (const [id, label] of [["physiological", "LT1 to LT2"], ["bakken", "Bakken"]]) {
    const button = el("button", null, label);
    button.type = "button";
    button.dataset.zoneModel = id;
    button.setAttribute("aria-pressed", state.zoneModel === id ? "true" : "false");
    group.append(button);
  }
  return group;
}

function zoneMiles(zoneTotals) {
  const zones = modelZones(zoneTotals);
  const miles = {};
  for (const key of zoneKeys()) miles[key] = zones?.[key]?.distance_mi || 0;
  return miles;
}

function zoneBar(zoneTotals) {
  if (!state.thresholds || !zoneTotals) return null;
  const miles = zoneMiles(zoneTotals);
  const total = zoneKeys().reduce((sum, key) => sum + miles[key], 0);
  if (total < 0.01) return null;
  const bar = el("div", "zone-bar");
  bar.title = zoneKeys().map((key) => `${ZONE_NAME[key]} ${miles[key].toFixed(1)}`).join(" · ");
  for (const key of zoneKeys()) {
    if (miles[key] < 0.01) continue;
    const slice = el("span", `zone-slice zone-${key}`);
    slice.style.flexGrow = String(miles[key]);
    bar.append(slice);
  }
  return bar;
}

function zoneLegend(zoneTotals) {
  if (!state.thresholds || !zoneTotals) return null;
  const miles = zoneMiles(zoneTotals);
  const total = zoneKeys().reduce((sum, key) => sum + miles[key], 0);
  if (total < 0.01) return null;
  const legend = el("div", "zone-legend");
  for (const key of zoneKeys()) {
    legend.append(el("span", `zone-chip zone-${key}`, `${ZONE_SHORT[key]} ${miles[key].toFixed(1)}`));
  }
  return legend;
}

function sumZoneTotals(weeks) {
  const totals = {};
  for (const key of zoneKeys()) totals[key] = 0;
  for (const week of weeks) {
    const miles = zoneMiles(week.zone_totals);
    for (const key of zoneKeys()) totals[key] += miles[key];
  }
  const zones = {};
  for (const key of zoneKeys()) zones[key] = { distance_mi: totals[key] };
  return zones;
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
  const legend = zoneLegend(week.zone_totals);
  if (legend) gutter.append(legend);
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
  const weeks = visibleWeeks(data);
  const monthZones = sumZoneTotals(weeks);
  const legend = zoneLegend(monthZones);
  if (legend) heading.append(legend);
  section.append(heading);
  for (const week of weeks) section.append(renderWeek(week));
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
  const headerHeight = header.offsetHeight;
  document.documentElement.style.setProperty("--sticky-top", `${headerHeight}px`);
  const strip = document.getElementById("calendar-strip");
  const bar = document.getElementById("calendar-fetch-bar");
  const stripHeight = strip && !strip.hidden ? strip.offsetHeight : 0;
  const barHeight = bar && !bar.hidden ? bar.offsetHeight : 0;
  document.documentElement.style.setProperty("--strip-height", `${stripHeight}px`);
  document.documentElement.style.setProperty("--cal-head-top", `${headerHeight + stripHeight + barHeight}px`);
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
  const data = await getJson(`/api/calendar?year=${year}&month=${month}`);
  if (data.thresholds) state.thresholds = data.thresholds;
  return data;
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

function labelButton(text, { id, kind, distance, workout, primary = false }) {
  const button = el("button", primary ? "label-btn is-primary" : "label-btn", text);
  button.type = "button";
  button.dataset.labelId = String(id);
  if (kind) button.dataset.labelKind = kind;
  if (distance) button.dataset.labelDistance = String(distance);
  if (workout != null) button.dataset.labelWorkout = workout ? "1" : "0";
  return button;
}

function raceLabelControls(activity) {
  const wrap = el("div", "race-label");
  const raceRow = el("div", "label-row");
  const workoutRow = el("div", "label-row");
  const status = activity.race_status;
  const raceDistance = activity.race_distance_m || activity.distance_m
    || (activity.distance_mi ? Number(activity.distance_mi) * 1609.344 : null);

  if (status === "race") {
    raceRow.append(el("span", "race-badge is-race", "Race"));
    raceRow.append(labelButton("Not a race", { id: activity.id, kind: "not_race" }));
  } else if (status === "suggested_race") {
    raceRow.append(el("span", "race-badge is-suggested", "Suggested race"));
    raceRow.append(labelButton("Confirm race", {
      id: activity.id,
      kind: "race",
      distance: activity.race_distance_m,
      primary: true,
    }));
    raceRow.append(labelButton("Not a race", { id: activity.id, kind: "not_race" }));
  } else if (status === "not_race") {
    raceRow.append(el("span", "race-badge", "Not a race"));
    raceRow.append(labelButton("Mark as race", { id: activity.id, kind: "race", distance: raceDistance }));
  } else {
    raceRow.append(labelButton("Mark as race", { id: activity.id, kind: "race", distance: raceDistance }));
  }

  if (activity.workout_status === "suggested_workout") {
    workoutRow.append(el("span", "race-badge is-suggested", "Suggested workout"));
    workoutRow.append(labelButton("Confirm workout", { id: activity.id, workout: true, primary: true }));
    workoutRow.append(labelButton("Not a workout", { id: activity.id, workout: false }));
  } else if (activity.is_workout) {
    workoutRow.append(el("span", "race-badge is-workout", "Workout"));
    workoutRow.append(labelButton("Not a workout", { id: activity.id, workout: false }));
  } else {
    workoutRow.append(labelButton("Mark as workout", { id: activity.id, workout: true }));
  }

  wrap.append(raceRow, workoutRow);
  return wrap;
}

function renderActivity(activity) {
  const section = el("section", "activity");
  section.dataset.id = String(activity.id);
  section.append(el("h3", null, activity.name || sportLabel(activity.sport_type)));
  section.append(el("p", "activity-meta", metaLine(activity)));
  section.append(raceLabelControls(activity));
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

function applyLabelPayload(activity, payload) {
  activity.label = payload.label;
  if (payload.race_status !== undefined) activity.race_status = payload.race_status;
  if (payload.race_distance_m !== undefined) activity.race_distance_m = payload.race_distance_m;
  if (payload.is_workout !== undefined) activity.is_workout = payload.is_workout;
  if (payload.workout_status !== undefined) activity.workout_status = payload.workout_status;
}

async function saveLabel(activityId, kind, distance, workout) {
  const body = {};
  if (kind) body.kind = kind;
  if (kind === "race" && distance) body.distance_m = Number(distance);
  if (workout !== undefined && workout !== null) body.workout = Boolean(workout);
  const payload = await getJson(`/api/activities/${activityId}/label`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (payload.thresholds) state.thresholds = payload.thresholds;
  for (const data of state.months.values()) {
    for (const week of data.weeks) {
      for (const day of week.days) {
        for (const activity of day.activities) {
          if (activity.id !== activityId) continue;
          applyLabelPayload(activity, payload);
        }
      }
    }
  }
  if (state.selectedDate) {
    const day = findDay(state.selectedDate);
    if (day) renderPanel(day);
  }
  for (const key of state.order) rerenderMonth(key);
  updateCalendarStrip();
  updateCalendarFetchBar();
  return payload;
}

function toggleMarkWorkouts() {
  state.markWorkouts = !state.markWorkouts;
  const button = document.getElementById("mark-workouts");
  button.setAttribute("aria-pressed", state.markWorkouts ? "true" : "false");
  button.textContent = state.markWorkouts ? "Done marking" : "Mark workouts";
  document.body.classList.toggle("marking-workouts", state.markWorkouts);
  if (state.markWorkouts) closePanel();
  for (const key of state.order) rerenderMonth(key);
  updateCalendarFetchBar();
  showBanner(
    state.markWorkouts
      ? "Click a day to mark its runs as workouts (or unmark them)."
      : "",
    state.markWorkouts ? "ok" : null
  );
  if (!state.markWorkouts) refreshBanner();
}

async function toggleDayWorkouts(iso) {
  const day = findDay(iso);
  if (!day) return;
  const runs = day.activities.filter((activity) => activity.id != null);
  if (!runs.length) return;
  const turnOn = !runs.every((activity) => activity.workout_status === "workout");
  try {
    for (const activity of runs) {
      await saveLabel(activity.id, null, null, turnOn);
    }
  } catch (error) {
    showBanner(error.message, "error");
  }
}

function calendarFetchCandidates() {
  const seen = new Set();
  const candidates = [];
  for (const data of state.months.values()) {
    for (const week of data.weeks) {
      for (const day of week.days) {
        for (const activity of day.activities) {
          if (activity.id == null || seen.has(activity.id)) continue;
          seen.add(activity.id);
          const important = activity.is_workout || activity.race_status === "race" || activity.race_status === "suggested_race";
          if (!important) continue;
          const needs = !activity.has_splits || !activity.has_laps;
          if (!needs) continue;
          candidates.push(activity);
        }
      }
    }
  }
  return candidates;
}

function updateCalendarStrip() {
  const strip = document.getElementById("calendar-strip");
  if (!strip) return;
  if (state.view !== "calendar" || !state.thresholds) {
    strip.hidden = true;
    strip.replaceChildren();
    syncStickyOffset();
    return;
  }
  const t = state.thresholds;
  const unit = state.unit;
  const lt1 = unit === "km" ? t.lt1_pace_min_per_km : t.lt1_pace_min_per_mi;
  const lt2 = unit === "km" ? t.lt2_pace_min_per_km : t.lt2_pace_min_per_mi;
  strip.hidden = false;
  strip.replaceChildren();
  strip.append(el("span", "strip-label", "Zones"));
  for (const key of zoneKeys()) strip.append(el("span", `zone-chip zone-${key}`, ZONE_NAME[key]));
  const meta = state.zoneModel === "bakken" && t.models?.bakken
    ? `Easy > ${formatPace(unit === "km" ? t.models.bakken.bounds.at(-1).pace_min_per_km : t.models.bakken.bounds.at(-1).pace_min_per_mi)}/${unit} · Golden ${formatPace(unit === "km" ? t.models.bakken.bounds[1].pace_min_per_km : t.models.bakken.bounds[1].pace_min_per_mi)}–${formatPace(lt2)} · VDOT ${t.vdot}`
    : `LT1 ${formatPace(lt1)}/${unit} · LT2 ${formatPace(lt2)}/${unit} · VDOT ${t.vdot}`;
  strip.append(el("span", "strip-meta", meta));
  strip.append(zoneModelControl());
  syncStickyOffset();
}

function updateCalendarFetchBar() {
  const bar = document.getElementById("calendar-fetch-bar");
  if (!bar) return;
  if (state.view !== "calendar") {
    bar.hidden = true;
    bar.replaceChildren();
    syncStickyOffset();
    return;
  }
  const candidates = calendarFetchCandidates();
  if (!candidates.length) {
    bar.hidden = true;
    bar.replaceChildren();
    syncStickyOffset();
    return;
  }
  bar.hidden = false;
  bar.replaceChildren();
  bar.append(el(
    "p",
    null,
    `${candidates.length} race/workout ${candidates.length === 1 ? "session" : "sessions"} need splits or laps`
  ));
  const button = el("button", "fetch-laps", "Fetch detail");
  button.type = "button";
  button.dataset.calendarFetch = "1";
  bar.append(button);
  syncStickyOffset();
}

async function runCalendarDetailFetch() {
  const candidates = calendarFetchCandidates();
  const ids = candidates.map((activity) => activity.id);
  if (!ids.length) return;
  const button = document.querySelector("[data-calendar-fetch]");
  if (button) {
    button.disabled = true;
    button.textContent = "Fetching…";
  }
  try {
    const result = await getJson("/api/detail-fetch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ activity_ids: ids, include_laps: true }),
    });
    const fetched = new Set((result.fetched || []).map((item) => item.id));
    for (const data of state.months.values()) {
      for (const week of data.weeks) {
        for (const day of week.days) {
          for (const activity of day.activities) {
            if (!fetched.has(activity.id)) continue;
            activity.has_splits = true;
            activity.has_laps = true;
          }
        }
      }
    }
    for (const key of state.order) {
      const [year, month] = key.split("-").map(Number);
      const fresh = await fetchMonth(year, month);
      state.months.set(key, fresh);
      rerenderMonth(key);
    }
    if (result.stopped_reason) {
      showBanner(
        result.fetched?.length
          ? `Fetched ${result.fetched.length}, then stopped: ${result.stopped_reason}`
          : result.stopped_reason,
        result.completed ? "ok" : "warn"
      );
    } else {
      showBanner(`Fetched detail for ${result.fetched.length} activities.`, "ok");
    }
    updateCalendarStrip();
    updateCalendarFetchBar();
  } catch (error) {
    showBanner(error.message, "error");
    if (button) {
      button.disabled = false;
      button.textContent = "Fetch detail";
    }
  }
}

function pauseEarlierWatch() {
  if (earlierObserver) {
    earlierObserver.disconnect();
    earlierObserver = null;
  }
}

function scrollCalendarToDate(iso) {
  if (!iso) return false;
  const day = monthsEl.querySelector(`.day[data-date="${iso}"]`);
  if (!day) return false;
  day.scrollIntoView({ block: "center" });
  return true;
}

function restoreCalendarView() {
  // Prefer the end of the selected training window, then today / latest loaded day.
  const trainingTo = document.getElementById("training-to")?.value;
  const preferred = trainingTo || todayISO();
  if (!scrollCalendarToDate(preferred)) {
    const days = [...monthsEl.querySelectorAll(".day[data-date]")];
    const latest = days.length ? days[days.length - 1].dataset.date : null;
    if (!scrollCalendarToDate(todayISO()) && !scrollCalendarToDate(latest) && state.calendarAnchor) {
      restoreAnchor(state.calendarAnchor);
    }
  }
  updateVisibleMonth();
  watchEarlier();
}

function setView(view) {
  if (view === state.view) return;
  if (state.view === "calendar" && view === "training") {
    state.calendarAnchor = captureAnchor();
    pauseEarlierWatch();
    closePanel();
  }
  state.view = view;
  document.getElementById("nav-calendar").setAttribute("aria-pressed", view === "calendar" ? "true" : "false");
  document.getElementById("nav-training").setAttribute("aria-pressed", view === "training" ? "true" : "false");
  document.getElementById("calendar").hidden = view !== "calendar";
  document.getElementById("calendar-nav").hidden = view !== "calendar";
  document.getElementById("training").hidden = view !== "training";
  document.getElementById("training-nav").hidden = view !== "training";
  if (view === "training") {
    document.getElementById("calendar-strip").hidden = true;
    document.getElementById("calendar-fetch-bar").hidden = true;
    loadTraining();
    return;
  }
  updateCalendarStrip();
  updateCalendarFetchBar();
  requestAnimationFrame(() => requestAnimationFrame(restoreCalendarView));
}

function formatThresholdPace(minPerUnit) {
  return formatPace(minPerUnit);
}

function renderThresholdCard(data) {
  const host = document.getElementById("threshold-card");
  host.replaceChildren(el("h2", null, "Threshold estimate"));
  if (!data.thresholds) {
    host.append(el("p", "training-empty", "Confirm a race to estimate LT1, LT2, and the Golden Zone."));
    return;
  }
  const t = data.thresholds;
  const unit = state.unit;
  const lt1 = unit === "km" ? t.lt1_pace_min_per_km : t.lt1_pace_min_per_mi;
  const lt2 = unit === "km" ? t.lt2_pace_min_per_km : t.lt2_pace_min_per_mi;
  const stats = el("div", "stat-row");
  for (const [label, value, note] of [
    ["LT1", `${formatThresholdPace(lt1)}/${unit}`, "Aerobic threshold"],
    ["LT2", `${formatThresholdPace(lt2)}/${unit}`, "Lactate threshold"],
    ["VDOT", String(t.vdot), `${Math.round(t.confidence * 100)}% confidence`],
  ]) {
    const card = el("div", "stat");
    card.append(el("span", "stat-label", label));
    card.append(el("strong", null, value));
    card.append(el("span", "stat-note", note));
    stats.append(card);
  }
  host.append(stats);
  const golden = state.zoneModel === "bakken" && t.models?.bakken
    ? `${formatThresholdPace(unit === "km" ? t.models.bakken.bounds[1].pace_min_per_km : t.models.bakken.bounds[1].pace_min_per_mi)}–${formatThresholdPace(lt2)}`
    : `${formatThresholdPace(lt2)}–${formatThresholdPace(lt1)}`;
  host.append(el("p", "training-meta", `Golden Zone ${golden}/${unit}`));
  const races = t.races_used || [];
  if (races.length) {
    const list = el("ul", "race-roles");
    for (const race of races) {
      const item = el("li", `race-role is-${race.role || "used"}`);
      item.append(el("strong", null, race.name || "Race"));
      item.append(el(
        "span",
        null,
        `${race.date || "Undated"} · VDOT ${race.vdot} · ${ROLE_NAME[race.role] || race.role || "Used"}`
      ));
      list.append(item);
    }
    host.append(list);
  }
}

function paceInUnit(minPerMi) {
  if (!Number.isFinite(minPerMi)) return null;
  return state.unit === "km" ? minPerMi * 1000 / 1609.344 : minPerMi;
}

function renderZonePlot(data) {
  const header = data.thresholds;
  const model = header?.models?.[state.zoneModel];
  if (!model?.bounds?.length) return null;
  const bounds = model.bounds.map((bound) => ({
    ...bound,
    pace: state.unit === "km" ? bound.pace_min_per_km : bound.pace_min_per_mi,
  }));
  const lt2 = state.unit === "km" ? header.lt2_pace_min_per_km : header.lt2_pace_min_per_mi;
  const capture = paceInUnit(10 / 60);
  const slowEdge = bounds[bounds.length - 1].pace;
  const minPace = lt2 - paceInUnit(45 / 60);
  const maxPace = slowEdge + paceInUnit(90 / 60);
  const width = 640;
  const height = 176;
  const pad = 18;
  const xOf = (pace) => pad + ((maxPace - pace) / (maxPace - minPace)) * (width - pad * 2);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "zone-plot");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Zone bands and where this period's runs sit");
  const colors = { easy: "#7ea58a", middle: "#6e8eae", golden: "#d4a017", above: "#e3490f" };

  function rect(slowPace, fastPace, fill, extraClass) {
    const left = xOf(slowPace);
    const right = xOf(fastPace);
    const node = document.createElementNS(svg.namespaceURI, "rect");
    node.setAttribute("x", String(Math.min(left, right)));
    node.setAttribute("y", "36");
    node.setAttribute("width", String(Math.max(1, Math.abs(right - left))));
    node.setAttribute("height", "58");
    node.setAttribute("fill", fill);
    if (extraClass) node.setAttribute("class", extraClass);
    svg.append(node);
  }

  const slowToFast = [...bounds].reverse();
  rect(maxPace, slowToFast[0].pace, colors[slowToFast[0].slower]);
  for (let index = 0; index < slowToFast.length; index += 1) {
    const bound = slowToFast[index];
    const next = index + 1 < slowToFast.length ? slowToFast[index + 1].pace : minPace;
    rect(bound.pace, next, colors[bound.faster]);
  }
  slowToFast.forEach((bound, index) => {
    const id = `shoulder-${index}`;
    const gradient = document.createElementNS(svg.namespaceURI, "linearGradient");
    gradient.setAttribute("id", id);
    gradient.setAttribute("x1", "0");
    gradient.setAttribute("x2", "1");
    for (const [offset, zone] of [["0%", bound.slower], ["100%", bound.faster]]) {
      const stop = document.createElementNS(svg.namespaceURI, "stop");
      stop.setAttribute("offset", offset);
      stop.setAttribute("stop-color", colors[zone]);
      gradient.append(stop);
    }
    svg.prepend(gradient);
    const node = document.createElementNS(svg.namespaceURI, "rect");
    const left = xOf(bound.pace + capture);
    const right = xOf(bound.pace - capture);
    node.setAttribute("x", String(Math.min(left, right)));
    node.setAttribute("y", "36");
    node.setAttribute("width", String(Math.max(1, Math.abs(right - left))));
    node.setAttribute("height", "58");
    node.setAttribute("fill", `url(#${id})`);
    svg.append(node);
    const tick = document.createElementNS(svg.namespaceURI, "line");
    tick.setAttribute("x1", String(xOf(bound.pace)));
    tick.setAttribute("x2", String(xOf(bound.pace)));
    tick.setAttribute("y1", "30");
    tick.setAttribute("y2", "100");
    tick.setAttribute("class", "zone-tick");
    svg.append(tick);
    const label = document.createElementNS(svg.namespaceURI, "text");
    label.setAttribute("x", String(xOf(bound.pace)));
    label.setAttribute("y", "22");
    label.setAttribute("text-anchor", "middle");
    label.setAttribute("class", "zone-tick-label");
    label.textContent = `${ZONE_NAME[bound.slower]} ${formatPace(bound.pace)}`;
    svg.append(label);
  });

  const efforts = data.efforts || [];
  for (const effort of efforts) {
    const pace = paceInUnit(effort.pace_min_per_mi);
    if (!Number.isFinite(pace)) continue;
    const zone = effort.models?.[state.zoneModel];
    const mark = document.createElementNS(svg.namespaceURI, "circle");
    mark.setAttribute("cx", String(xOf(pace)));
    mark.setAttribute("cy", "65");
    mark.setAttribute("r", effort.is_workout ? "5.5" : "3.5");
    mark.setAttribute("class", `zone-mark${effort.is_workout ? " is-workout" : ""} zone-${zone || "easy"}`);
    const title = document.createElementNS(svg.namespaceURI, "title");
    title.textContent = `${effort.name || "Run"} · ${formatPace(pace)}/${state.unit}`;
    mark.append(title);
    svg.append(mark);
  }
  const wrap = el("div", "zone-plot-wrap");
  wrap.append(svg);
  const start = data.thresholds_start;
  if (start && Math.abs(start.lt2_pace_min_per_mi - header.lt2_pace_min_per_mi) > 10 / 60) {
    wrap.append(el("p", "training-meta", "Bands are the paces at the end of this window."));
  }
  return wrap;
}

function renderZoneCard(data) {
  const host = document.getElementById("zone-card");
  host.replaceChildren(el("h2", null, "Zone volume"));
  if (!data.zones) {
    host.append(el("p", "training-empty", "No zone summary until a race is confirmed."));
    return;
  }
  const plot = renderZonePlot(data);
  if (plot) host.append(plot);
  const zones = modelZones(data);
  const unit = state.unit === "km" ? "distance_km" : "distance_mi";
  const suffix = state.unit;
  const list = el("div", "zone-stats");
  let total = 0;
  let golden = 0;
  for (const key of zoneKeys()) {
    const bucket = zones[key] || { distance_mi: 0, distance_km: 0, time_s: 0 };
    total += bucket[unit] || 0;
    if (key === "golden") golden = bucket[unit] || 0;
    const row = el("div", "zone-stat");
    row.append(el("span", `zone-chip zone-${key}`, ZONE_NAME[key]));
    row.append(el("strong", null, `${(bucket[unit] || 0).toFixed(1)} ${suffix}`));
    row.append(el("span", "training-meta", formatDuration(bucket.time_s) || "0:00"));
    list.append(row);
  }
  host.append(list);
  if (total > 0) {
    host.append(el("p", "training-meta", `${Math.round((golden / total) * 100)}% of distance in the Golden Zone`));
  }
  const counts = data.resolution_counts || {};
  host.append(el(
    "p",
    "training-meta",
    `${counts.laps || 0} from laps · ${counts.splits || 0} from splits · ${counts.average || 0} from average pace`
  ));
}

function addZoneMiles(target, zones) {
  for (const key of ["easy", "middle", "golden", "above"]) {
    if (!target[key]) target[key] = { distance_mi: 0, distance_km: 0 };
    target[key].distance_mi += zones?.[key]?.distance_mi || 0;
    target[key].distance_km += zones?.[key]?.distance_km || 0;
  }
}

function emptyZoneMiles() {
  const totals = {};
  for (const key of ["easy", "middle", "golden", "above"]) {
    totals[key] = { distance_mi: 0, distance_km: 0 };
  }
  return totals;
}

function sumSessionZones(sessions) {
  const totals = emptyZoneMiles();
  for (const session of sessions) addZoneMiles(totals, modelZones(session));
  return totals;
}

function renderWeekSession(session) {
  const row = el("div", "week-session");
  const title = el("div", "week-session-title");
  title.append(el("strong", null, session.name || "Run"));
  if (session.is_workout) {
    title.append(el(
      "span",
      `tag-badge ${session.workout_status === "suggested_workout" ? "is-suggested" : "is-workout"}`,
      session.workout_status === "suggested_workout" ? "W?" : "W"
    ));
  }
  if (session.race_status === "race") title.append(el("span", "tag-badge is-race", "R"));
  else if (session.race_status === "suggested_race") title.append(el("span", "tag-badge is-suggested", "R?"));
  const zoneName = modelLabel(session);
  if (zoneName) title.append(el("span", `zone-chip zone-${zoneName}`, ZONE_NAME[zoneName]));
  row.append(title);
  const bits = [];
  if (session.distance_mi != null) bits.push(`${Number(session.distance_mi).toFixed(2)} mi`);
  if (session.average_pace_min_per_mi > 0) bits.push(`${formatPace(session.average_pace_min_per_mi)}/mi`);
  if (session.moving_time_s) bits.push(formatDuration(session.moving_time_s));
  if (bits.length) row.append(el("p", "training-meta", bits.join(" · ")));
  const legend = zoneLegend(session);
  if (legend) row.append(legend);
  if (session.description) row.append(el("p", "week-session-notes", session.description));
  return row;
}

function renderWeekDays(sessions) {
  const details = el("div", "week-details");
  const byDay = new Map();
  for (const session of sessions) {
    if (!byDay.has(session.date)) byDay.set(session.date, []);
    byDay.get(session.date).push(session);
  }
  for (const [date, daySessions] of byDay) {
    const day = el("div", "week-day");
    const head = el("div", "week-day-head");
    head.append(el("strong", null, longDate(date)));
    const legend = zoneLegend(sumSessionZones(daySessions));
    if (legend) head.append(legend);
    day.append(head);
    for (const session of daySessions) day.append(renderWeekSession(session));
    details.append(day);
  }
  return details;
}

function weekPaceNote(week, header) {
  const current = week.thresholds;
  if (!current || !header) return null;
  if (Math.abs(current.lt2_pace_min_per_mi - header.lt2_pace_min_per_mi) < 0.01
    && Math.abs(current.lt1_pace_min_per_mi - header.lt1_pace_min_per_mi) < 0.01) {
    return null;
  }
  const bounds = current.models?.[state.zoneModel]?.bounds;
  if (!bounds?.length) return null;
  const unit = state.unit;
  const lt2 = unit === "km" ? current.lt2_pace_min_per_km : current.lt2_pace_min_per_mi;
  const easy = bounds[bounds.length - 1];
  const easyPace = unit === "km" ? easy.pace_min_per_km : easy.pace_min_per_mi;
  return `Paces this week: LT2 ${formatPace(lt2)}/${unit} · easy slower than ${formatPace(easyPace)}/${unit}`;
}

function renderWeeksCard(data) {
  const host = document.getElementById("weeks-card");
  host.replaceChildren(el("h2", null, "By week"));
  if (!data.weeks?.length || !data.thresholds) {
    host.append(el("p", "training-empty", "Week breakdown appears after thresholds are set."));
    return;
  }
  const unit = state.unit === "km" ? "distance_km" : "distance_mi";
  for (const week of data.weeks) {
    const expanded = state.expandedWeeks.has(week.week_start);
    const row = el("div", `week-row${expanded ? " is-expanded" : ""}`);
    const toggle = el("button", "week-toggle");
    toggle.type = "button";
    toggle.dataset.weekToggle = week.week_start;
    toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
    const heading = el("div", "week-toggle-main");
    heading.append(el("strong", null, longDate(week.week_start)));
    const zones = modelZones(week);
    const total = zoneKeys().reduce((sum, key) => sum + (zones?.[key]?.[unit] || 0), 0).toFixed(1);
    const count = week.sessions?.length || week.activity_count || 0;
    heading.append(el(
      "span",
      "training-meta",
      `${total} ${state.unit} · ${count} ${count === 1 ? "run" : "runs"}`
    ));
    const paceNote = weekPaceNote(week, data.thresholds);
    if (paceNote) heading.append(el("span", "training-meta", paceNote));
    toggle.append(heading);
    const legend = zoneLegend(week);
    if (legend) toggle.append(legend);
    toggle.append(el("span", "week-chevron", expanded ? "Hide" : "Show"));
    row.append(toggle);
    if (expanded) {
      const details = el("div", "week-details");
      const sessions = week.sessions || [];
      if (!sessions.length) {
        details.append(el("p", "training-empty", "No runs in this week."));
      } else {
        details.append(renderWeekDays(sessions));
      }
      row.append(details);
    }
    host.append(row);
  }
}

function renderRacesCard(data) {
  const host = document.getElementById("races-card");
  host.replaceChildren(el("h2", null, "Races in range"));
  if (!data.races?.length) {
    host.append(el("p", "training-empty", "No suggested or confirmed races in this range."));
    return;
  }
  for (const race of data.races) {
    const row = el("div", "race-row");
    row.append(el("strong", null, race.name || `Activity ${race.id}`));
    row.append(el("span", "training-meta", `${race.date}${race.race_status === "race" ? " · confirmed" : " · suggested"}`));
    if (race.race_status === "suggested_race") {
      const actions = el("div", "label-row");
      actions.append(labelButton("Confirm race", {
        id: race.id,
        kind: "race",
        distance: race.race_distance_m,
        primary: true,
      }));
      actions.append(labelButton("Not a race", { id: race.id, kind: "not_race" }));
      row.append(actions);
    }
    host.append(row);
  }
}

function renderFetchCard(data) {
  const host = document.getElementById("fetch-card");
  host.replaceChildren(el("h2", null, "Fetch workout detail"));
  host.append(el(
    "p",
    "training-meta",
    data.request_cost_hint || "About 1 request per activity for splits, plus 1 for laps."
  ));
  const actions = el("div", "fetch-actions");
  for (const [mode, label] of [["all", "Select all"], ["races", "Select races"], ["workouts", "Select workouts"], ["clear", "Clear"]]) {
    const button = el("button", "label-btn", label);
    button.type = "button";
    button.dataset.fetchSelect = mode;
    actions.append(button);
  }
  const run = el("button", "fetch-laps", "Fetch selected");
  run.type = "button";
  run.dataset.runFetch = "1";
  run.disabled = state.fetchSelection.size === 0;
  actions.append(run);
  host.append(actions);
  const list = el("div", "fetch-list");
  for (const item of data.fetch_candidates || []) {
    const row = el("label", "fetch-row");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.dataset.fetchId = String(item.id);
    box.checked = state.fetchSelection.has(item.id);
    row.append(box);
    const tags = [];
    if (item.race_status) tags.push(item.race_status.replace("_", " "));
    if (item.is_workout) tags.push("workout");
    if (!item.has_splits) tags.push("needs splits");
    if (!item.has_laps) tags.push("needs laps");
    row.append(el("span", null, `${item.date} · ${item.name || item.id}`));
    row.append(el("span", "training-meta", tags.join(" · ")));
    list.append(row);
  }
  if (!(data.fetch_candidates || []).length) {
    host.append(el("p", "training-empty", "Races and workouts in range already have cached detail."));
  } else {
    host.append(list);
  }
}

function renderTraining(data) {
  state.training = data;
  renderThresholdCard(data);
  renderZoneCard(data);
  renderWeeksCard(data);
  renderRacesCard(data);
  renderFetchCard(data);
}

async function loadTraining({ keepSelection = false } = {}) {
  const fromInput = document.getElementById("training-from");
  const toInput = document.getElementById("training-to");
  const params = new URLSearchParams();
  if (fromInput.value) params.set("from", fromInput.value);
  if (toInput.value) params.set("to", toInput.value);
  const data = await getJson(`/api/training-summary?${params}`);
  if (!fromInput.value) fromInput.value = data.from;
  if (!toInput.value) toInput.value = data.to;
  fromInput.min = data.earliest_date || "";
  fromInput.max = data.latest_date || "";
  toInput.min = data.earliest_date || "";
  toInput.max = data.latest_date || "";
  if (data.thresholds) state.thresholds = data.thresholds;
  if (!keepSelection) state.fetchSelection = new Set((data.fetch_candidates || []).map((item) => item.id));
  renderTraining(data);
  for (const key of state.order) rerenderMonth(key);
}

async function runDetailFetch() {
  const ids = [...state.fetchSelection];
  if (!ids.length) return;
  const button = document.querySelector("[data-run-fetch]");
  if (button) {
    button.disabled = true;
    button.textContent = "Fetching…";
  }
  try {
    const result = await getJson("/api/detail-fetch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ activity_ids: ids, include_laps: true }),
    });
    for (const item of result.fetched || []) state.fetchSelection.delete(item.id);
    if (result.stopped_reason) {
      showBanner(
        result.fetched?.length
          ? `Fetched ${result.fetched.length}, then stopped: ${result.stopped_reason}`
          : result.stopped_reason,
        result.completed ? "ok" : "warn"
      );
    } else {
      showBanner(`Fetched detail for ${result.fetched.length} activities.`, "ok");
    }
    await loadTraining({ keepSelection: true });
  } catch (error) {
    showBanner(error.message, "error");
    if (button) {
      button.disabled = false;
      button.textContent = "Fetch selected";
    }
  }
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
  if (state.view === "training" && state.training) renderTraining(state.training);
  if (state.view === "calendar") updateCalendarStrip();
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
  updateCalendarStrip();
  updateCalendarFetchBar();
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
  if (state.view !== "calendar" || state.loadingEarlier || !state.order.length) return;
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
    updateCalendarFetchBar();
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
  updateCalendarStrip();
  updateCalendarFetchBar();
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
