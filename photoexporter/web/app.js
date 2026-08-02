"use strict";

const TOKEN = window.APP_TOKEN;
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December"];

const state = {
  destination: "",
  year: null,
  month: null,
  monthData: null,
  pollTimer: null,
};

/* ---------- helpers ---------- */

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "X-Auth-Token": TOKEN,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Request failed (${response.status})`);
  }
  return payload;
}

function humanBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return unit === 0 ? `${value} B` : `${value.toFixed(1)} ${units[unit]}`;
}

function plural(count, word) {
  return `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function show(viewId) {
  for (const view of document.querySelectorAll(".view")) {
    view.classList.toggle("hidden", view.id !== viewId);
  }
}

/* ---------- breadcrumbs ---------- */

function renderCrumbs() {
  const crumbs = document.getElementById("crumbs");
  crumbs.replaceChildren();

  const add = (label, handler) => {
    if (handler) {
      const button = el("button", null, label);
      button.addEventListener("click", handler);
      crumbs.append(button);
    } else {
      crumbs.append(el("span", "current", label));
    }
  };
  const sep = () => crumbs.append(el("span", "sep", "›"));

  if (state.year === null) {
    add("All years");
    return;
  }
  add("All years", showYears);
  sep();
  if (state.month === null) {
    add(String(state.year));
    return;
  }
  add(String(state.year), () => showMonths(state.year));
  sep();
  add(MONTH_NAMES[state.month - 1]);
}

/* ---------- years ---------- */

async function showYears() {
  state.year = null;
  state.month = null;
  renderCrumbs();
  show("view-years");

  const grid = document.getElementById("years-grid");
  grid.replaceChildren(el("p", "empty", "Reading your Photos library…"));

  let data;
  try {
    data = await api("/api/years");
  } catch (error) {
    grid.replaceChildren(el("div", "error-box", error.message));
    return;
  }

  if (!data.years.length) {
    grid.replaceChildren(el("p", "empty", "No photos or videos found in this library."));
    return;
  }

  grid.replaceChildren(...data.years.map((year) => {
    const tile = el("button", "tile");
    tile.append(
      el("span", "tile-main", String(year.year)),
      el("span", "tile-sub", `${plural(year.count, "item")} · ${humanBytes(year.bytes)}`),
    );
    if (year.missing) {
      const badges = el("div", "badges");
      badges.append(el("span", "badge warn", `${year.missing} iCloud-only`));
      tile.append(badges);
    }
    tile.addEventListener("click", () => showMonths(year.year));
    return tile;
  }));
}

/* ---------- months ---------- */

async function showMonths(year) {
  state.year = year;
  state.month = null;
  renderCrumbs();
  show("view-months");

  document.getElementById("months-title").textContent = `${year} — choose a month`;
  const grid = document.getElementById("months-grid");
  grid.replaceChildren(el("p", "empty", "Loading…"));

  let data;
  try {
    data = await api(`/api/year/${year}`);
  } catch (error) {
    grid.replaceChildren(el("div", "error-box", error.message));
    return;
  }

  grid.replaceChildren(...data.months.map((month) => {
    const tile = el("button", "tile");
    tile.append(
      el("span", "tile-main", MONTH_NAMES[month.month - 1]),
      el("span", "tile-sub", `${plural(month.count, "item")} · ${humanBytes(month.bytes)}`),
    );

    const badges = el("div", "badges");
    if (month.verified) {
      badges.append(el("span", "badge ok", "Exported"));
    } else if (month.exported > 0) {
      badges.append(el("span", "badge info", `${month.exported}/${month.count} exported`));
    }
    if (month.missing) {
      badges.append(el("span", "badge warn", `${month.missing} iCloud-only`));
    }
    if (badges.childElementCount) tile.append(badges);

    tile.addEventListener("click", () => showMonth(year, month.month));
    return tile;
  }));
}

/* ---------- month detail ---------- */

async function showMonth(year, month) {
  state.year = year;
  state.month = month;
  renderCrumbs();
  show("view-month");

  document.getElementById("month-title").textContent =
    `${MONTH_NAMES[month - 1]} ${year}`;
  document.getElementById("dest-hint").textContent = state.destination;

  let data;
  try {
    data = await api(`/api/month/${year}/${month}`);
  } catch (error) {
    document.getElementById("month-stats").replaceChildren(
      el("div", "error-box", error.message));
    return;
  }
  state.monthData = data;

  renderStats(data);
  renderDays(data);
  updateDeleteButton(data);
}

function renderStats(data) {
  const stats = document.getElementById("month-stats");
  stats.replaceChildren(el("h4", null, "This month"));

  const rows = [
    ["Items", data.count.toLocaleString()],
    ["Photos", data.photos.toLocaleString()],
    ["Videos", data.videos.toLocaleString()],
    ["Live Photos", data.live.toLocaleString()],
    ["Edited", data.edited.toLocaleString()],
    ["RAW+JPEG", data.raw.toLocaleString()],
    ["Total size", humanBytes(data.bytes)],
    ["Already exported", `${data.exported} / ${data.count}`],
  ];
  for (const [label, value] of rows) {
    const row = el("div", "stat-row");
    row.append(el("span", "label", label), el("span", "value", value));
    stats.append(row);
  }

  if (data.missing) {
    const row = el("div", "stat-row alert");
    row.append(
      el("span", "label", "Not on this Mac"),
      el("span", "value", String(data.missing)),
    );
    stats.append(row);
  }
}

function renderDays(data) {
  const container = document.getElementById("month-days");
  container.replaceChildren(el("h4", null, "Items per day"));

  const bars = el("div", "day-bars");
  const max = Math.max(...data.days.map((d) => d.count), 1);

  for (const entry of data.days) {
    const row = el("div", "day-bar");
    const label = String(entry.day).padStart(2, "0");
    const track = el("div", "bar-track");
    const fill = el("div", "bar-fill");
    fill.style.width = `${(entry.count / max) * 100}%`;
    track.append(fill);
    row.append(
      el("span", null, `${data.label}-${label}`.slice(-5)),
      track,
      el("span", "day-count", String(entry.count)),
    );
    bars.append(row);
  }
  container.append(bars);
}

function updateDeleteButton(data) {
  const button = document.getElementById("delete-btn");
  // The only real gate is "everything in this month is exported and verified".
  // An iCloud-only item fails that on its own, so it needs no separate check --
  // and checking it separately used to keep the button stuck after a successful
  // --download-missing export, because the count came from the cached scan.
  button.disabled = window.APP_DEMO || !data.verified;

  const status = document.getElementById("delete-status");
  status.replaceChildren();
  status.className = "delete-status";

  let message = "";
  if (window.APP_DEMO) {
    message = "Disabled in demo mode — nothing can be deleted here.";
  } else if (!data.verified && data.missing > 0) {
    status.classList.add("blocked");
    message = `Blocked: ${data.exported} of ${data.count} items are exported. ` +
      `${data.missing} ${data.missing === 1 ? "item is" : "items are"} not ` +
      "stored on this Mac, so there is nothing to copy. Tick “Download items " +
      "not stored on this Mac” in Step 2, export again, then press Rescan.";
  } else if (!data.verified) {
    status.classList.add("blocked");
    message = `Blocked: ${data.exported} of ${data.count} items are exported. ` +
      "Run Step 2 and Step 3 for this month first.";
  } else {
    status.classList.add("ready");
    message = `All ${data.count} items are exported and verified.`;
  }

  status.textContent = message;
  button.title = message;
}

/* ---------- jobs ---------- */

async function startJob(kind, extra = {}) {
  const body = {
    kind,
    year: state.year,
    month: state.month,
    include_edited: document.getElementById("opt-edited").checked,
    include_raw: document.getElementById("opt-raw").checked,
    download_missing: document.getElementById("opt-download-missing").checked,
    ...extra,
  };

  setButtonsEnabled(false);
  try {
    const job = await api("/api/job", { method: "POST", body: JSON.stringify(body) });
    openJobPanel(job);
    pollJob(job.id);
    return job;
  } catch (error) {
    setButtonsEnabled(true);
    openJobPanel({ status: "failed", kind, lines: [error.message] });
    throw error;
  }
}

function openJobPanel(job) {
  document.getElementById("job-panel").classList.remove("hidden");
  renderJob(job);
}

function renderJob(job) {
  const status = document.getElementById("job-status");
  const labels = {
    dry_run: "Preview", export: "Export", verify: "Verify", delete: "Delete",
  };
  const words = { running: "running…", done: "finished", failed: "failed" };
  status.textContent = `${labels[job.kind] || job.kind} — ${words[job.status] || job.status}`;
  status.className = `job-status ${job.status}`;

  const log = document.getElementById("job-log");
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 24;
  log.textContent = (job.lines || []).join("\n");
  if (atBottom) log.scrollTop = log.scrollHeight;
}

function pollJob(jobId) {
  clearTimeout(state.pollTimer);
  const tick = async () => {
    let job;
    try {
      job = await api(`/api/job/${jobId}`);
    } catch (error) {
      renderJob({ kind: "job", status: "failed", lines: [error.message] });
      setButtonsEnabled(true);
      return;
    }
    renderJob(job);
    if (job.status === "running") {
      state.pollTimer = setTimeout(tick, 700);
    } else {
      setButtonsEnabled(true);
      await refreshAfterJob();
    }
  };
  tick();
}

async function refreshAfterJob() {
  if (state.year === null || state.month === null) return;
  try {
    const data = await api(`/api/month/${state.year}/${state.month}`);
    state.monthData = data;
    renderStats(data);
    updateDeleteButton(data);
  } catch { /* the panel already shows what happened */ }
}

function setButtonsEnabled(enabled) {
  for (const button of document.querySelectorAll(".actions button")) {
    button.disabled = !enabled;
  }
  if (enabled && state.monthData) updateDeleteButton(state.monthData);
}

/* ---------- delete modal ---------- */

function openDeleteModal() {
  const data = state.monthData;
  if (!data) return;

  const phrase = `DELETE ${data.label}`;
  document.getElementById("modal-month").textContent =
    `${MONTH_NAMES[data.month - 1]} ${data.year}`;
  document.getElementById("modal-count").textContent =
    `${plural(data.count, "item")} (${humanBytes(data.bytes)})`;
  document.getElementById("modal-dest").textContent = state.destination;
  document.getElementById("confirm-phrase").textContent = phrase;

  const verify = document.getElementById("modal-verify");
  verify.replaceChildren();
  const line = el("div", "line");
  line.append(el("span", "ok", "✓"),
    el("span", null, `All ${data.count} items are verified as exported.`));
  verify.append(line);
  const recheck = el("div", "line");
  recheck.append(el("span", "ok", "✓"),
    el("span", null, "Verification runs again on the server before anything is deleted."));
  verify.append(recheck);

  const input = document.getElementById("confirm-input");
  input.value = "";
  const confirmButton = document.getElementById("modal-confirm");
  confirmButton.disabled = true;
  input.oninput = () => { confirmButton.disabled = input.value !== phrase; };

  document.getElementById("delete-modal").classList.remove("hidden");
  input.focus();
}

function closeDeleteModal() {
  document.getElementById("delete-modal").classList.add("hidden");
}

/* ---------- wiring ---------- */

async function init() {
  document.getElementById("refresh-btn").addEventListener("click", async (event) => {
    event.target.disabled = true;
    event.target.textContent = "Rescanning…";
    try {
      await api("/api/refresh", { method: "POST" });
      await showYears();
    } finally {
      event.target.disabled = false;
      event.target.textContent = "Rescan";
    }
  });

  document.getElementById("job-close").addEventListener("click", () => {
    document.getElementById("job-panel").classList.add("hidden");
  });

  for (const button of document.querySelectorAll("[data-action]")) {
    button.addEventListener("click", () => {
      const action = button.dataset.action;
      if (action === "delete-open") openDeleteModal();
      else startJob(action);
    });
  }

  document.getElementById("modal-cancel").addEventListener("click", closeDeleteModal);
  document.getElementById("delete-modal").addEventListener("click", (event) => {
    if (event.target.id === "delete-modal") closeDeleteModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDeleteModal();
  });

  document.getElementById("modal-confirm").addEventListener("click", async () => {
    const phrase = document.getElementById("confirm-input").value;
    closeDeleteModal();
    await startJob("delete", { confirm: phrase });
  });

  if (window.APP_DEMO) {
    document.getElementById("demo-banner").classList.remove("hidden");
  }

  try {
    const info = await api("/api/state");
    state.destination = info.destination;
    document.getElementById("library-label").textContent = info.library;
    const totals = info.totals;
    document.getElementById("totals").textContent =
      `${plural(totals.items, "item")} · ${humanBytes(totals.bytes)} · ` +
      `${totals.years} years`;
  } catch (error) {
    document.getElementById("library-label").textContent = error.message;
  }

  await showYears();
}

init();
