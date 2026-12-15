/* Exit 109 timetable. Day selection matches scripts/refresh.py choose_version. */

const WEEKDAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const STOP_LABEL = {
  monmouth: "Monmouth",
  exit109: "Exit 109",
  pnc: "PNC",
  jbj: "Jon Bon Jovi",
  portAuthority: "Port Authority",
};

const state = {
  data: null,
  view: "today",
  direction: null,
  status: "",
  install: null,
};

const app = document.querySelector("#app");
const clock = document.querySelector("#clock");

init();

async function init() {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    state.install = event;
    render();
  });
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }
  try {
    state.data = await loadSchedule(false);
  } catch (error) {
    app.innerHTML = `<p class="banner bad">Couldn’t load the timetable. ${escapeHtml(error.message)}</p>`;
    return;
  }
  render();
  setInterval(() => {
    paintClock();
    const next = document.querySelector("#next-root");
    if (next && state.data) next.innerHTML = nextMarkup();
  }, 15000);
}

async function loadSchedule(fresh) {
  const url = new URL("data/schedule.json", document.baseURI);
  if (fresh) url.searchParams.set("fresh", String(Date.now()));
  const response = await fetch(url, { cache: fresh ? "no-store" : "no-cache" });
  if (!response.ok) throw new Error("The schedule file returned " + response.status);
  return response.json();
}

function render() {
  const data = state.data;
  if (!data) return;
  const now = nyNow();
  if (!state.direction) state.direction = now.minutes >= 12 * 60 ? "fromNyc" : "toNyc";
  paintClock(now);
  const todayPick = chooseVersion(data, now.iso, now.weekday);
  app.innerHTML = `
    <div id="banners">${banners(data, now)}</div>
    <section id="next-root" aria-label="Next buses">${nextMarkup()}</section>
    <h2 class="section-label">Full timetable</h2>
    <div class="scroller" id="days">${dayChips(data, todayPick.version)}</div>
    <div class="dir" role="group" aria-label="Direction">
      <button type="button" data-dir="toNyc" aria-pressed="${state.direction === "toNyc"}">To NYC</button>
      <button type="button" data-dir="fromNyc" aria-pressed="${state.direction === "fromNyc"}">Home</button>
    </div>
    <p class="fine" id="view-note">${viewNote(now, todayPick.version)}</p>
    <div id="trips">${listMarkup()}</div>
    ${footerMarkup()}
  `;
  bind();
}

function bind() {
  app.querySelectorAll("[data-view]").forEach((button) => {
    button.addEventListener("click", () => {
      state.view = button.dataset.view;
      render();
    });
  });
  app.querySelectorAll("[data-dir]").forEach((button) => {
    button.addEventListener("click", () => {
      state.direction = button.dataset.dir;
      render();
    });
  });
  const check = app.querySelector("#check");
  if (check) check.addEventListener("click", onCheck);
  const install = app.querySelector("#install");
  if (install) install.addEventListener("click", onInstall);
}

async function onCheck() {
  const button = app.querySelector("#check");
  const status = app.querySelector("#status");
  button.disabled = true;
  status.textContent = "Checking Academy’s published file…";
  try {
    const fresh = await loadSchedule(true);
    const changed = JSON.stringify(fresh.versions) !== JSON.stringify(state.data.versions);
    state.data = fresh;
    state.status = changed ? "Loaded a newer timetable." : "Already the latest published timetable.";
    render();
  } catch (error) {
    state.status = "Couldn’t refresh. Still showing the saved timetable. " + error.message;
    render();
  }
}

async function onInstall() {
  if (!state.install) return;
  state.install.prompt();
  await state.install.userChoice;
  state.install = null;
  render();
}

function paintClock(now = nyNow()) {
  const pretty = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "long",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(now.date);
  clock.textContent = pretty + " ET";
}

function banners(data, now) {
  const parts = [];
  if (data.pendingUpdate) {
    const link = data.pendingUpdate.pdfUrl
      ? ` <a href="${escapeAttr(data.pendingUpdate.pdfUrl)}">Open the new PDF</a>`
      : "";
    parts.push(`<p class="banner bad">${escapeHtml(data.pendingUpdate.summary || "A newer schedule could not be imported.")}${link}</p>`);
  }
  const checked = data.lastChecked ? new Date(data.lastChecked).getTime() : 0;
  if (checked && Date.now() - checked > 3 * 86400000) {
    parts.push(`<p class="banner">This copy was last checked ${escapeHtml(formatStamp(data.lastChecked))}. Use Check for updates.</p>`);
  }
  return parts.join("");
}

function nextMarkup() {
  const data = state.data;
  const now = nyNow();
  const today = chooseVersion(data, now.iso, now.weekday);
  const primary = now.minutes >= 12 * 60 ? "fromNyc" : "toNyc";
  const secondary = primary === "toNyc" ? "fromNyc" : "toNyc";
  let html = `<h2 class="section-label">Next buses</h2>`;
  if (!today.version) {
    html += `<p class="card">${escapeHtml(today.reason)}</p>`;
  } else {
    html += `<p class="fine">${escapeHtml(dayTitle(now.iso, now.weekday))} · ${escapeHtml(versionTitle(today.version))}</p>`;
    html += directionBlock(today.version, primary, now, "Today");
    html += directionBlock(today.version, secondary, now, "Today");
  }
  const tomorrow = addDays(now.iso, 1);
  const tomorrowWeekday = weekdayOf(tomorrow);
  const nextDay = chooseVersion(data, tomorrow, tomorrowWeekday);
  if (nextDay.version) {
    const morning = upcoming(nextDay.version.toNyc, "toNyc", 0).slice(0, 2);
    const home = upcoming(nextDay.version.fromNyc, "fromNyc", 0).slice(0, 1);
    if ((!today.version || remaining(today.version, primary, now.minutes).length === 0) && morning.length) {
      html += `<h2 class="section-label">Tomorrow · ${escapeHtml(versionTitle(nextDay.version))}</h2>`;
      html += morning.map((trip) => card(trip, "toNyc", null)).join("");
      html += home.map((trip) => card(trip, "fromNyc", null)).join("");
    }
  } else if (!today.version && nextDay.reason) {
    html += `<p class="fine">Tomorrow: ${escapeHtml(nextDay.reason)}</p>`;
  }
  return html;
}

function directionBlock(version, direction, now, label) {
  const trips = remaining(version, direction, now.minutes).slice(0, direction === (now.minutes >= 12 * 60 ? "fromNyc" : "toNyc") ? 3 : 2);
  const heading = direction === "toNyc" ? "To NYC from Exit 109" : "Home from Port Authority";
  if (!trips.length) {
    return `<h2 class="section-label">${heading}</h2><p class="empty">No more ${label.toLowerCase()} departures.</p>`;
  }
  return `<h2 class="section-label">${heading}</h2>` + trips.map((trip) => card(trip, direction, now.minutes)).join("");
}

function card(trip, direction, nowMinutes) {
  const leave = direction === "toNyc" ? trip.exit109 : trip.portAuthority;
  const arrive = direction === "toNyc" ? trip.portAuthority : trip.exit109;
  const leaveName = direction === "toNyc" ? "Leaves Exit 109" : "Leaves Port Authority";
  const arriveName = direction === "toNyc" ? "Port Authority" : "Exit 109";
  const when = nowMinutes == null ? "" : `<p class="when">${escapeHtml(until(leave, nowMinutes))}</p>`;
  return `<article class="card">
    <div class="card-top"><p class="place">${leaveName}</p>${when}</div>
    <p class="time">${timeHtml(leave)}</p>
    <p class="arrive">${arriveName} ${escapeHtml(formatTime(arrive))}</p>
    ${flagRow(trip, direction)}
  </article>`;
}

function listMarkup() {
  const version = viewedVersion();
  if (!version) {
    const now = nyNow();
    const pick = state.view === "today"
      ? chooseVersion(state.data, now.iso, now.weekday)
      : state.view === "weekend"
        ? { reason: "No weekend service is listed for Parkway to Port Authority." }
        : { reason: "That day has no buses." };
    return `<p class="empty">${escapeHtml(pick.reason || "No buses on this timetable.")}</p>`;
  }
  const trips = version[state.direction] || [];
  if (!trips.length) return `<p class="empty">No Exit 109 trips in this direction.</p>`;
  return trips
    .map((trip) => {
      const leave = state.direction === "toNyc" ? trip.exit109 : trip.portAuthority;
      const other = state.direction === "toNyc" ? trip.portAuthority : trip.exit109;
      const otherName = state.direction === "toNyc" ? "Port Authority" : "Exit 109";
      return `<article class="trip">
        <p class="time">${timeHtml(leave)}</p>
        <div>
          <p>${otherName} ${escapeHtml(formatTime(other))}</p>
          ${flagRow(trip, state.direction)}
        </div>
      </article>`;
    })
    .join("");
}

function flagRow(trip, direction) {
  const flags = [];
  if (trip.express) flags.push("Express");
  for (const label of trip.labels || []) {
    const glossary = viewedGlossary();
    flags.push(label === "CL" && glossary.CL ? titleCase(glossary.CL) : label);
  }
  if (trip.gate) flags.push("Gate " + trip.gate + (trip.gateAsterisk ? "*" : ""));
  if (trip.gateChange) flags.push("Gate change");
  const skips = (trip.stops || [])
    .filter((stop) => stop.id !== "exit109" && stop.id !== "portAuthority" && !stop.time)
    .map((stop) => STOP_LABEL[stop.id] || stop.name);
  if (skips.length) flags.push("Skips " + skips.join(" & "));
  if (!flags.length) return "";
  return `<p class="flags">${flags.map((flag) => `<span class="flag">${escapeHtml(flag)}</span>`).join("")}</p>`;
}

function viewedGlossary() {
  const version = viewedVersion();
  if (version && version.glossary && Object.keys(version.glossary).length) return version.glossary;
  const merged = {};
  for (const item of state.data.versions || []) Object.assign(merged, item.glossary || {});
  return merged;
}

function footerMarkup() {
  const version = viewedVersion() || chooseVersion(state.data, nyNow().iso, nyNow().weekday).version;
  const pdf = version
    ? `<a class="action" href="${escapeAttr(version.pdfUrl)}">Schedule PDF</a>`
    : "";
  const checked = state.data.lastChecked ? formatStamp(state.data.lastChecked) : "unknown";
  const printed = version && version.printedDate ? formatDate(version.printedDate) : "the PDF";
  const file = version ? version.pdfFilename : "";
  const notes = []
    .concat((version && version.notes) || [])
    .concat(state.data.uncertainties || []);
  const install = state.install ? `<button type="button" id="install">Install app</button>` : "";
  return `<footer>
    <p class="fine">Showing ${escapeHtml(version ? versionTitle(version) : "no timetable")}. Printed ${escapeHtml(printed)}${file ? " · " + escapeHtml(file) : ""}. Last checked ${escapeHtml(checked)}.</p>
    <div class="actions">
      ${pdf}
      <a class="action secondary" href="${escapeAttr(state.data.sourcePage || "https://academybus.com/commuter")}">Academy schedules</a>
      <button type="button" class="action secondary" id="check">Check for updates</button>
      ${install}
    </div>
    <p class="status" id="status">${escapeHtml(state.status)}</p>
    <p class="fine"><a href="tel:7322911300">732-291-1300</a></p>
    <details>
      <summary>Notes from the PDF</summary>
      <ul>${notes.map((note) => `<li>${escapeHtml(note)}</li>`).join("") || "<li>None on this sheet.</li>"}</ul>
      <p>Express buses that do not stop at Exit 109 are omitted. Times are approximate. Bold type on the PDF is PM. Add this page to your home screen to use it offline after the first load. On iPhone: Share, then Add to Home Screen.</p>
    </details>
  </footer>`;
}

function dayChips(data, todayVersion) {
  const chips = [`<button type="button" class="chip" data-view="today" aria-pressed="${state.view === "today"}">Today</button>`];
  for (const version of data.versions || []) {
    chips.push(
      `<button type="button" class="chip" data-view="${escapeAttr(version.id)}" aria-pressed="${state.view === version.id}">${escapeHtml(chipLabel(version))}</button>`
    );
  }
  chips.push(`<button type="button" class="chip" data-view="weekend" aria-pressed="${state.view === "weekend"}">Weekend</button>`);
  return chips.join("");
}

function chipLabel(version) {
  if (version.kind === "holiday") {
    const dates = version.specificDates || [];
    if (!dates.length) return version.label;
    return "Holiday " + dates.map(shortDate).join(", ");
  }
  const when = version.validFrom ? shortDate(version.validFrom) : "";
  return version.label + (when ? " · " + when : "");
}

function versionTitle(version) {
  if (version.kind === "holiday") return version.label || version.linkText;
  const when = version.validFrom ? formatDate(version.validFrom) : "";
  return version.label + (when ? " from " + when : "");
}

function viewedVersion() {
  if (state.view === "weekend") return null;
  if (state.view === "today") {
    const now = nyNow();
    return chooseVersion(state.data, now.iso, now.weekday).version;
  }
  return (state.data.versions || []).find((version) => version.id === state.view) || null;
}

function viewNote(now, todayVersion) {
  if (state.view === "today") return "Today’s timetable is selected.";
  if (state.view === "weekend") return "Academy does not publish a weekend Parkway to Port Authority sheet.";
  return "This list is another day. Next buses above still follow today.";
}

function remaining(version, direction, nowMinutes) {
  return upcoming(version[direction] || [], direction, nowMinutes);
}

function upcoming(trips, direction, nowMinutes) {
  return trips.filter((trip) => minutes(direction === "toNyc" ? trip.exit109 : trip.portAuthority) >= nowMinutes);
}

function until(hhmm, nowMinutes) {
  const delta = minutes(hhmm) - nowMinutes;
  if (delta <= 0) return "now";
  if (delta < 60) return "in " + delta + " min";
  const hours = Math.floor(delta / 60);
  const mins = delta % 60;
  return mins ? `in ${hours} hr ${mins} min` : `in ${hours} hr`;
}

function minutes(hhmm) {
  if (!hhmm) return 99 * 60;
  const [hour, minute] = hhmm.split(":").map(Number);
  return hour * 60 + minute;
}

function formatTime(hhmm) {
  if (!hhmm) return "—";
  const [hour, minute] = hhmm.split(":").map(Number);
  const suffix = hour >= 12 ? "PM" : "AM";
  const clock = hour % 12 || 12;
  return clock + ":" + String(minute).padStart(2, "0") + " " + suffix;
}

function timeHtml(hhmm) {
  if (!hhmm) return "—";
  const [hour, minute] = hhmm.split(":").map(Number);
  const suffix = hour >= 12 ? "PM" : "AM";
  const clock = hour % 12 || 12;
  return `${clock}:${String(minute).padStart(2, "0")} <span>${suffix}</span>`;
}

function formatDate(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(year, month - 1, day))
  );
}

function shortDate(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(year, month - 1, day))
  );
}

function formatStamp(iso) {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(new Date(iso));
}

function dayTitle(iso, weekday) {
  const names = { mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" };
  return names[weekday] + ", " + formatDate(iso);
}

function nyNow() {
  const date = new Date();
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", {
      timeZone: "America/New_York",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(date)
      .map((part) => [part.type, part.value])
  );
  const weekday = { Sun: "sun", Mon: "mon", Tue: "tue", Wed: "wed", Thu: "thu", Fri: "fri", Sat: "sat" }[parts.weekday];
  let hour = Number(parts.hour);
  if (hour === 24) hour = 0;
  return {
    date,
    iso: `${parts.year}-${parts.month}-${parts.day}`,
    weekday,
    minutes: hour * 60 + Number(parts.minute),
  };
}

function addDays(iso, count) {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

function weekdayOf(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return WEEKDAYS[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
}

function chooseVersion(document, isoDate, weekday) {
  const closed = (document.noService || []).find((entry) => entry.date === isoDate);
  if (closed) return { version: null, reason: closed.reason || "No service" };
  const specific = (document.versions || []).filter((version) => (version.specificDates || []).includes(isoDate));
  if (specific.length) return { version: specific[0], reason: null };
  if (weekday === "sat" || weekday === "sun") {
    return { version: null, reason: "No weekend service is listed for Parkway to Port Authority." };
  }
  const candidates = (document.versions || []).filter((version) => {
    if (!(version.days || []).includes(weekday)) return false;
    if ((version.specificDates || []).length) return false;
    if (version.validFrom && isoDate < version.validFrom) return false;
    if (version.validThrough && isoDate > version.validThrough) return false;
    return true;
  });
  if (!candidates.length) return { version: null, reason: "No schedule is on file for this day." };
  candidates.sort((a, b) => (a.validFrom || "").localeCompare(b.validFrom || ""));
  return { version: candidates[candidates.length - 1], reason: null };
}

function titleCase(value) {
  const word = String(value || "").toLowerCase();
  return word ? word.charAt(0).toUpperCase() + word.slice(1) : word;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escapeAttr(value) {
  return escapeHtml(value).replace(/'/g, "&#39;");
}
