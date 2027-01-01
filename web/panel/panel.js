/* Step 18a control panel: generated from config/settings_schema.json. */
(() => {
  "use strict";

  const TOKEN = (document.querySelector('meta[name="panel-token"]') || {}).content || "";
  const state = {
    data: null,
    status: null,
    active: "home",
    local: Object.create(null),
    theme: "light",
    busy: false,
  };

  const ICONS = {
    home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M9.5 21v-6h5v6"/></svg>',
    sparkles: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 1.7 4.6L18 9.3l-4.3 1.7L12 15.6l-1.7-4.6L6 9.3l4.3-1.7L12 3Z"/><path d="m18.5 15 .9 2.3 2.1.9-2.1.9-.9 2.3-.9-2.3-2.1-.9 2.1-.9.9-2.3Z"/><path d="m5 15 .6 1.6L7 17.2l-1.4.6L5 19.4l-.6-1.6L3 17.2l1.4-.6L5 15Z"/></svg>',
    smile: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8.5 14.5c1.9 2.2 5.1 2.2 7 0"/><path d="M9 9.3h.01M15 9.3h.01"/></svg>',
    mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0"/><path d="M12 18v3"/><path d="M9 21h6"/></svg>',
    heart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20s-7.5-4.6-7.5-9.6A4.4 4.4 0 0 1 12 7.4a4.4 4.4 0 0 1 7.5 3C19.5 15.4 12 20 12 20Z"/></svg>',
    brain: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 4.5A3 3 0 0 0 6.5 7.5a3 3 0 0 0-2.3 4.8A3 3 0 0 0 6.4 17a3 3 0 0 0 3.1 2.4V4.5Z"/><path d="M14.5 4.5a3 3 0 0 1 3 3 3 3 0 0 1 2.3 4.8A3 3 0 0 1 17.6 17a3 3 0 0 1-3.1 2.4V4.5Z"/><path d="M9.5 9.3h2.2M12.3 14.7h2.2"/></svg>',
    sliders: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.2" fill="currentColor" stroke="none"/><circle cx="15" cy="17" r="2.2" fill="currentColor" stroke="none"/></svg>',
    wrench: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 6a4.5 4.5 0 0 0-6 6L4 16.5V20h3.5l4.5-4.5a4.5 4.5 0 0 0 6-6l-2.7 2.7-2.5-2.5L14.5 6Z"/></svg>',
    layers: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 13 9 5 9-5"/><path d="m3 17 9 5 9-5"/></svg>',
    undo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M9 7 4 12l5 5"/><path d="M4 12h9a6 6 0 0 1 0 12"/></svg>',
    sun: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/></svg>',
    external: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6"/><path d="m20 4-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
    reset: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4v6h6"/><path d="M20 20v-6h-6"/><path d="M5.5 15a7.5 7.5 0 0 0 12.4 2.7L20 15"/><path d="M18.5 9A7.5 7.5 0 0 0 6.1 6.3L4 9"/></svg>',
    folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/></svg>',
    play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13a1 1 0 0 0 1.5.9l10-6.5a1 1 0 0 0 0-1.7l-10-6.5A1 1 0 0 0 8 5.5Z"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4.5 4.5L19 7"/></svg>',
    alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4 3 20h18L12 4Z"/><path d="M12 10v4M12 17h.01"/></svg>',
    camera: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h3l1.5-2h7L17 8h3v11H4V8Z"/><circle cx="12" cy="13.5" r="3.2"/></svg>',
    eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z"/><circle cx="12" cy="12" r="2.6"/></svg>',
    wave: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M3 12h2l2-5 3 10 3-8 2 3h6"/></svg>',
    database: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/><path d="M4 11.5v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/></svg>',
    palette: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a9 9 0 0 0 0 18c1.4 0 2-1 2-2 0-1.4-1-1.8-1-3 0-1 .8-2 2-2h1.5A4.5 4.5 0 0 0 21 9.5C21 5.9 17 3 12 3Z"/><path d="M7.5 9h.01M10 6.5h.01M15 6.5h.01M17.5 9h.01"/></svg>',
    chip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/></svg>',
  };

  const STATUS_LABEL = { ok: "ok", warn: "warning", fail: "problem", skip: "skipped" };
  const STATUS_RANK = { ok: 0, skip: 1, warn: 2, fail: 3 };
  // These are pickers for the buttons next to them, not saved settings.
  const CLIENT_ONLY = new Set([
    "face.mood",
    "avatar.recent_model",
    "calibration.expression",
    "calibration.tag",
  ]);

  function icon(name) {
    return `<span class="icon" aria-hidden="true">${ICONS[name] || ICONS.info}</span>`;
  }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  function settingById(id) {
    return state.data ? state.data.settings.find((s) => s.id === id) : null;
  }

  function groupById(id) {
    return state.data ? state.data.groups.find((g) => g.id === id) : null;
  }

  function valueOf(id) {
    const setting = settingById(id);
    if (!setting) return "";
    const value = Object.prototype.hasOwnProperty.call(state.local, id)
      ? state.local[id]
      : setting.value;
    return setting.type === "select" ? String(value == null ? "" : value) : value;
  }

  function decimals(step) {
    const text = String(step == null ? "" : step);
    return text.includes(".") ? text.split(".")[1].length : 0;
  }

  function displayValue(setting, value) {
    if (setting.type !== "slider") return String(value == null ? "" : value);
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value == null ? "" : value);
    const places = setting.integer ? 0 : decimals(setting.step);
    const unit = setting.unit ? ` ${setting.unit}` : "";
    return `${number.toFixed(places)}${unit}`;
  }

  function statusOf(card) {
    return STATUS_LABEL[card.status] || "unknown";
  }

  function worstStatus(items) {
    let worst = "ok";
    for (const item of items || []) {
      const status = item.status || "skip";
      if ((STATUS_RANK[status] || 0) > (STATUS_RANK[worst] || 0)) worst = status;
    }
    return worst;
  }

  // ── API ────────────────────────────────────────────────────────────────────

  async function api(path, options = {}) {
    const headers = { "X-Panel-Token": TOKEN };
    if (options.body != null) headers["Content-Type"] = "application/json";
    const init = { ...options, headers: { ...headers, ...(options.headers || {}) } };
    const response = await fetch(path, init);
    let payload = {};
    try {
      payload = await response.json();
    } catch (error) {
      payload = {};
    }
    if (!response.ok || payload.ok === false) {
      throw new Error(payload.error || `Request failed (${response.status})`);
    }
    return payload;
  }

  async function refreshState() {
    state.data = await api("/api/state");
  }

  async function refreshAll() {
    const [data, status] = await Promise.all([api("/api/state"), api("/api/status")]);
    state.data = data;
    state.status = status;
  }

  let toastTimer = 0;
  function toast(message, isError = false) {
    const node = document.getElementById("toast");
    if (!node) return;
    node.textContent = String(message || "");
    node.className = `toast show${isError ? " error" : ""}`;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      node.className = "toast";
    }, 3600);
  }

  // ── theme ──────────────────────────────────────────────────────────────────

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    document.querySelectorAll("[data-theme-set]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.themeSet === state.theme));
    });
    try {
      window.localStorage.setItem("evelyn-panel-theme", state.theme);
    } catch (error) {
      /* localStorage is optional */
    }
  }

  function initialTheme() {
    try {
      const saved = window.localStorage.getItem("evelyn-panel-theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch (error) {
      /* ignore */
    }
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  // ── chrome ─────────────────────────────────────────────────────────────────

  function renderNav() {
    const nav = document.getElementById("nav");
    if (!nav || !state.data) return;
    nav.innerHTML = state.data.groups
      .map((group) => `
        <button type="button" data-go="${esc(group.id)}" ${group.id === state.active ? 'aria-current="page"' : ""} title="${esc(group.blurb)}">
          <span class="icon-tile">${icon(group.icon)}</span>
          <span>${esc(group.label)}</span>
        </button>`)
      .join("");
  }

  function renderChrome() {
    const undo = document.getElementById("undo");
    const label = document.getElementById("undo-label");
    const canUndo = Boolean(state.data && state.data.can_undo);
    if (undo) undo.disabled = !canUndo;
    if (label) {
      label.textContent = canUndo && state.data.undo_label
        ? `Undo: ${state.data.undo_label}`
        : "Undo last change";
    }
    const resetTab = document.getElementById("reset-tab");
    if (resetTab && state.data) {
      resetTab.disabled = !state.data.settings.some(
        (setting) =>
          setting.group === state.active &&
          setting.type !== "button" &&
          setting.storage !== "none" &&
          setting.storage !== "action"
      );
    }
    const pill = document.getElementById("status-pill");
    if (pill && state.status) {
      const doctorWarnings = (state.status.doctor || []).filter(
        (row) => row.status === "warn" || row.status === "fail"
      );
      const worst = worstStatus([...(state.status.cards || []), ...doctorWarnings]);
      const messages = {
        ok: "all checks good",
        warn: "a few warnings",
        fail: "needs attention",
        skip: "limited checks",
      };
      pill.className = `status-pill is-${worst}`;
      pill.textContent = messages[worst] || "status ready";
    }
  }

  function renderHeader() {
    const group = groupById(state.active) || groupById("home");
    if (!group) return;
    document.getElementById("page-title").textContent = group.label;
    document.getElementById("page-blurb").textContent = group.blurb || "";
    document.getElementById("page-eyebrow").textContent = `Evelyn · ${group.label}`;
  }

  function render() {
    if (!state.data) return;
    renderNav();
    renderChrome();
    renderHeader();
    const content = document.getElementById("content");
    if (!content) return;
    const group = state.active;
    if (group === "home") content.innerHTML = renderHome();
    else if (group === "avatar") {
      content.innerHTML = renderAvatar();
      bindModelLibrary(content.querySelector("#model-library"));
    }
    else if (group === "lighting") content.innerHTML = renderLighting();
    else if (group === "face") content.innerHTML = renderFace();
    else if (group === "voice") content.innerHTML = renderVoice();
    else if (group === "behaviour") content.innerHTML = renderBehaviour();
    else if (group === "brain") content.innerHTML = renderBrain();
    else if (group === "calibration") content.innerHTML = renderCalibration();
    else if (group === "system") content.innerHTML = renderSystem();
    else if (group === "studio") content.innerHTML = renderStudio();
    else content.innerHTML = renderGeneric(group);
  }

  function go(groupId) {
    if (!groupById(groupId)) return;
    state.active = groupId;
    render();
    const main = document.querySelector(".main");
    if (main) main.scrollTop = 0;
    window.scrollTo(0, 0);
  }

  // ── shared card pieces ─────────────────────────────────────────────────────

  function card(title, sub, body, accent = "mint", extraHead = "") {
    return `
      <section class="card accent-${esc(accent)}">
        <div class="card-head">
          <div>
            <h2 class="card-title">${esc(title)}</h2>
            ${sub ? `<p class="card-sub">${esc(sub)}</p>` : ""}
          </div>
          ${extraHead}
        </div>
        ${body}
      </section>`;
  }

  function settingsCard(title, ids, accent = "mint", sub = "") {
    const rows = ids.map((id) => settingById(id)).filter(Boolean).map(renderSetting).join("");
    if (!rows) return "";
    return card(title, sub, `<div class="settings">${rows}</div>`, accent);
  }

  function renderSetting(setting) {
    const id = setting.id;
    const isButton = setting.type === "button";
    const restartTag = setting.apply === "restart" ? '<span class="tag restart">restart</span>' : "";
    const dirtyTag = setting.needs_restart ? '<span class="tag restart">needs restart</span>' : "";
    const canReset =
      !isButton &&
      setting.storage !== "none" &&
      (setting.type === "secret" ? setting.is_set : !setting.is_default);
    const reset = isButton
      ? ""
      : `<button type="button" class="reset-button" data-reset="${esc(id)}" title="Reset ${esc(setting.label)} to default" ${canReset ? "" : "disabled"}>${ICONS.reset}</button>`;
    return `
      <div class="setting" data-setting="${esc(id)}">
        <div class="setting-main">
          <div class="setting-label">${esc(setting.label)}${restartTag}${dirtyTag}</div>
          <div class="setting-desc" title="${esc(setting.description)}">${esc(setting.description)}</div>
        </div>
        <div class="setting-control">${renderControl(setting)}</div>
        <div class="setting-actions">${reset}</div>
      </div>`;
  }

  function renderControl(setting) {
    const id = setting.id;
    const label = esc(setting.label);
    if (setting.type === "button") {
      return `<button type="button" class="button" data-action="${esc(id)}">${icon(actionIcon(id))}<span>${label}</span></button>`;
    }
    if (setting.type === "toggle") {
      const on = Boolean(valueOf(id));
      return `<button type="button" class="switch" role="switch" aria-checked="${on}" aria-label="${label}" data-toggle="${esc(id)}"></button>`;
    }
    if (setting.type === "slider") {
      const value = Number(valueOf(id));
      return `
        <div class="slider-wrap">
          <input type="range" data-slider="${esc(id)}" aria-label="${label}" min="${esc(setting.min)}" max="${esc(setting.max)}" step="${esc(setting.step)}" value="${esc(value)}">
          <output class="slider-value" data-output="${esc(id)}">${esc(displayValue(setting, value))}</output>
        </div>`;
    }
    if (setting.type === "select") {
      const current = String(valueOf(id));
      const options = setting.options || [];
      const hasCurrent = options.some((option) => String(option.value) === current);
      const choices = options
        .map((option) => `<option value="${esc(option.value)}" ${String(option.value) === current ? "selected" : ""}>${esc(option.label)}</option>`)
        .join("");
      const missing = current && !hasCurrent
        ? `<option value="${esc(current)}" selected>${esc(current)}</option>`
        : "";
      const empty = !options.length && !current
        ? '<option value="" selected>No choices available</option>'
        : "";
      return `<select data-select="${esc(id)}" aria-label="${label}">${empty}${missing}${choices}</select>`;
    }
    if (setting.type === "color") {
      const value = String(valueOf(id) || "#ffffff").toLowerCase();
      return `
        <div class="color-wrap">
          <input type="color" data-color="${esc(id)}" aria-label="${label}" value="${esc(value)}">
          <output class="color-value" data-color-output="${esc(id)}">${esc(value)}</output>
        </div>`;
    }
    if (setting.type === "secret") {
      const note = setting.is_set ? `stored in .env · ${setting.masked}` : "not set in .env";
      return `
        <div class="text-wrap">
          <input type="password" data-secret="${esc(id)}" aria-label="${label}" placeholder="${setting.is_set ? "Type a new value to replace" : "Paste a value"}" autocomplete="off" spellcheck="false">
          <button type="button" class="button secondary" data-secret-save="${esc(id)}">Save</button>
        </div>
        <span class="secret-note">${esc(note)}</span>`;
    }
    const value = valueOf(id);
    return `
      <div class="text-wrap">
        <input type="text" data-text="${esc(id)}" aria-label="${label}" value="${esc(value)}" placeholder="${esc(setting.placeholder || "")}">
      </div>`;
  }

  function actionIcon(id) {
    if (id === "studio.open_studio") return "layers";
    if (id === "studio.open_photo_booth") return "camera";
    if (id.includes("folder") || id.includes("open_")) return "folder";
    if (id.includes("preview") || id.includes("test")) return "play";
    if (id.includes("load")) return "camera";
    if (id.includes("save")) return "check";
    return "sparkles";
  }

  function advancedCard(groupId, usedIds) {
    const used = new Set(usedIds);
    const advanced = state.data.settings.filter(
      (setting) => setting.group === groupId && setting.advanced && !used.has(setting.id)
    );
    if (!advanced.length) return "";
    return `
      <details class="card accent-butter advanced-card">
        <summary class="card-title">Advanced</summary>
        <div class="settings">${advanced.map(renderSetting).join("")}</div>
      </details>`;
  }

  // ── Home ───────────────────────────────────────────────────────────────────

  function renderHome() {
    const status = state.status || { cards: [], doctor: [] };
    const cards = (status.cards || []).map((item) => `
      <div class="status-card">
        <div class="kicker">${esc(item.label)}</div>
        <div class="value">${esc(item.value)}</div>
        <div class="meta"><span class="dot ${esc(item.status)}"></span>${esc(statusOf(item))}</div>
      </div>`).join("");
    const warnings = (status.doctor || []).filter(
      (row) => row.status === "fail" || row.status === "warn"
    ).length;
    const summary = warnings
      ? `${warnings} diagnostic ${warnings === 1 ? "check wants" : "checks want"} attention.`
      : "The fast diagnostic checks are clean.";
    const quick = state.data.home_quick || [];
    return `
      <section class="card accent-peach">
        <div class="card-head">
          <div>
            <h2 class="card-title">Right now</h2>
            <p class="card-sub">Live checks from the same local diagnostics the CLI doctor uses.</p>
          </div>
          <button type="button" class="button secondary" data-go="system">${icon("wrench")}<span>Open doctor</span></button>
        </div>
        <div class="status-grid">${cards}</div>
      </section>
      ${settingsCard("Quick switches", quick, "mint", "The controls you reach for most, in one place.")}
      <section class="card accent-lavender">
        <div class="card-head"><div><h2 class="card-title">A quiet note</h2><p class="card-sub">${esc(summary)}</p></div></div>
        <div class="notice">Everything on this panel writes to your local files only. Secrets go to <strong>.env</strong> and are never sent back to the page.</div>
      </section>`;
  }

  // ── Avatar ─────────────────────────────────────────────────────────────────

  function viewActionButton(id, label) {
    return `<button type="button" class="button secondary" data-action="${esc(id)}">${esc(label)}</button>`;
  }

  function renderViewCard() {
    const activePreset = String(valueOf("avatar.view_preset") || "");
    const presetButton = (preset, label) =>
      `<button type="button" class="button secondary" data-view-preset="${esc(preset)}" aria-pressed="${activePreset === preset}">${esc(label)}</button>`;
    const viewRows = ["avatar.turntable", "avatar.show_performance"]
      .map(settingById)
      .filter(Boolean)
      .map(renderSetting)
      .join("");
    return card(
      "View",
      "Camera angles, framing and view overlays from the tray View menu, all in one place.",
      `<div class="view-block">
        <div class="view-label">Camera angle</div>
        <div class="button-row">
          ${viewActionButton("avatar.view_front", "Front")}
          ${viewActionButton("avatar.view_left", "Left")}
          ${viewActionButton("avatar.view_back", "Back")}
          ${viewActionButton("avatar.view_right", "Right")}
        </div>
      </div>
      <div class="view-block">
        <div class="view-label">Framing preset</div>
        <div class="button-row">
          ${presetButton("full_body", "Full body")}
          ${presetButton("upper_body", "Upper body")}
          ${presetButton("face", "Face")}
          ${presetButton("hands", "Hands")}
          <button type="button" class="button peach" data-action="avatar.reset_view">${icon("reset")}<span>Reset view</span></button>
        </div>
      </div>
      <div class="settings" style="margin-top: 14px">${viewRows}</div>
      <p class="card-sub" style="margin-top: 12px">Alt/Ctrl-drag orbits, Shift-drag pans, and the mouse wheel zooms toward the cursor.</p>`,
      "lavender"
    );
  }

  function inspectModel(model, canLoad, load) {
    const modal = document.createElement("dialog");
    modal.className = "avatar-inspector";
    modal.setAttribute("aria-labelledby", "inspection-title");
    modal.innerHTML = `
      <header><div><h2 id="inspection-title">${esc(model.name)}</h2>
        <p>${esc(model.filename)} · VRM ${esc(model.version)}.x · ${(model.size / 1048576).toFixed(1)} MB</p></div>
        <button class="button secondary" data-reset-view disabled>Reset view</button>
      </header>
      <div class="inspect-body">
        <div class="inspect-stage">
          <canvas aria-label="3D model preview"></canvas>
          <div class="inspect-status" role="status">Reading model…</div>
        </div>
        <aside>
          <h3>Geometry</h3><p data-geometry>Calculating…</p>
          <h3>Humanoid bones</h3><p data-bones>Checking skeleton…</p>
          <details><summary>Bone list</summary><p data-bone-list></p></details>
          <h3>Expressions</h3><p data-expressions>Reading expressions…</p>
        </aside>
      </div>
      <footer>
        <span>Drag to orbit · Wheel to zoom · Right-drag to pan</span>
        <button class="button secondary" data-cancel>Cancel</button>
        <button class="button" data-load disabled>Load this model</button>
      </footer>`;
    const find = selector => modal.querySelector(selector);
    const abort = new AbortController();
    const { signal } = abort;
    const status = find(".inspect-status");
    const accept = find("[data-load]");
    const reset = find("[data-reset-view]");
    function close() {
      abort.abort();
      modal.close();
      modal.remove();
    }
    modal.oncancel = event => { event.preventDefault(); close(); };
    modal.onclose = () => { abort.abort(); modal.remove(); };
    find("[data-cancel]").onclick = close;
    find("canvas").addEventListener("webglcontextlost", () => {
      if (signal.aborted) return;
      accept.disabled = true;
      reset.disabled = true;
      status.hidden = false;
      status.textContent = "3D context lost. Cancel and reopen this model.";
      abort.abort();
    }, { signal });
    window.addEventListener("pagehide", close, { once: true, signal });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) close();
    }, { signal });
    document.body.append(modal);
    modal.showModal();
    accept.onclick = () => {
      close();
      load();
    };

    async function show() {
      try {
        const response = await fetch("/api/library/preview/" + encodeURIComponent(model.id), {
          signal, headers: { "X-Panel-Token": TOKEN },
        });
        if (!response.ok) throw new Error((await response.json()).error || "Could not read this model.");
        const bytes = await response.arrayBuffer();
        signal.throwIfAborted();
        status.textContent = "Preparing 3D view…";
        const { inspect } = await import("/studio/inspect.js");
        const stats = await inspect(find("canvas"), bytes, signal, reset);
        signal.throwIfAborted();
        find("[data-geometry]").textContent = stats.triangles.toLocaleString() + " triangles · " +
          stats.vertices.toLocaleString() + " vertices" +
          (stats.failedResources ? " · Failed resources: " + stats.failedResources : "");
        find("[data-bones]").textContent = stats.bones.length + " mapped" +
          (stats.missing.length ? " · Missing " + stats.missing.join(", ") : "");
        find("[data-bone-list]").textContent = stats.bones.join(", ");
        find("[data-expressions]").textContent = stats.expressions.join(", ") || "None";
        status.hidden = true;
        reset.disabled = false;
        accept.disabled = !canLoad || model.active || model.pending;
        if (model.active) accept.textContent = "Already active";
        if (!canLoad) accept.textContent = "VRM renderer required";
      } catch (error) {
        if (signal.aborted) return;
        status.textContent = "Preview unavailable. " + error.message;
        find("aside").hidden = true;
      }
    }
    show();
  }

  function modelLibraryCard() {
    return card("Model library", "Load a model for this session or choose one for startup.", `
      <div id="model-library">
        <input type="file" accept=".vrm" id="model-file" hidden>
        <div class="model-drop">
          <button type="button" class="button" id="model-add">Add model</button>
          <span>or drop a .vrm here · 200 MB max</span>
        </div>
        <p class="model-status" role="status">Reading library…</p>
        <div class="model-list"></div>
        <dialog class="model-dialog">
          <form method="dialog">
            <h3></h3>
            <div class="model-details"></div>
            <div class="model-actions">
              <button class="button secondary" value="cancel">Cancel</button>
              <button class="button" value="accept"></button>
            </div>
          </form>
        </dialog>
      </div>`);
  }

  function modelRow(model, canLoad) {
    const button = (action, label, disabled = false) =>
      `<button type="button" class="button secondary" data-model-action="${action}" ${disabled ? "disabled" : ""}>${label}</button>`;
    const flags = [model.default && "Default", model.active && "Active", model.missing && "File missing",
      model.pending && "Loading"].filter(Boolean);
    return `<article class="model-row" data-model-id="${esc(model.id)}">
      ${model.portrait ? `<img class="model-portrait" alt="" src="data:image/jpeg;base64,${esc(model.portrait)}">`
        : `<div class="model-format">VRM<br>${esc(model.version)}.x</div>` }
      <div class="model-name">
        <strong>${esc(model.name)}</strong>
        ${flags.map(flag => `<span>${flag}</span>`).join("")}
        <div>${esc(model.filename)} · ${model.size < 1048576 ? Math.ceil(model.size / 1024) + " KB" : (model.size / 1048576).toFixed(1) + " MB"}</div>
      </div>
      <div class="model-actions">
        ${button("inspect", "Inspect", model.missing)}
        ${button("load", "Load", !canLoad || model.missing || model.pending || model.active)}
        ${!model.default ? button("default", "Set default", model.missing) : ""}
        ${model.id !== "builtin" ? button("remove", "Remove", model.active || model.default || model.pending) : ""}
      </div>
    </article>`;
  }

  async function bindModelLibrary(box) {
    const list = box.querySelector(".model-list");
    const status = box.querySelector(".model-status");
    const drop = box.querySelector(".model-drop");
    const input = box.querySelector("#model-file");
    const dialog = box.querySelector("dialog");
    let models = [];
    let canLoad = false;
    let busy = false;

    async function refresh(message = "") {
      const data = await api("/api/library");
      if (!box.isConnected) return;
      models = data.models;
      canLoad = data.canLoad;
      list.innerHTML = models.map(model => modelRow(model, data.canLoad)).join("");
      status.textContent = message || (models.length ? "" : "Choose your first VRM to get started.");
      if (!data.canLoad) status.textContent += " Live loading needs the VRM renderer.";
      if (models.some(model => model.pending)) {
        setTimeout(() => {
          if (box.isConnected && !busy) refresh().catch(error => toast(error.message, true));
        }, 1500);
      }
    }

    async function update(path, options, action = "") {
      if (busy) return;
      busy = true;
      box.setAttribute("aria-busy", "true");
      box.querySelectorAll("button").forEach(button => { button.disabled = true; });
      status.textContent = path.endsWith("upload") ? "Checking and saving model…" : "Updating library…";
      try {
        const result = await api(path, { method: "POST", ...options });
        await refresh(result.message);
        if (action === "default") {
          await refreshState();
          for (const id of ["avatar.model", "avatar.renderer"]) {
            const row = document.querySelector(`[data-setting="${id}"]`);
            if (row && box.isConnected) row.outerHTML = renderSetting(settingById(id));
          }
        }
      } catch (error) {
        status.textContent = error.message;
        toast(error.message, true);
        list.innerHTML = models.map(model => modelRow(model, canLoad)).join("");
      } finally {
        busy = false;
        box.removeAttribute("aria-busy");
        box.querySelector("#model-add").disabled = false;
        dialog.querySelectorAll("button").forEach(button => { button.disabled = false; });
      }
    }

    function add(files) {
      if (files.length !== 1 || !/\.vrm$/i.test(files[0].name)) {
        status.textContent = "Choose one .vrm file at a time.";
        return;
      }
      const file = files[0];
      if (!file.size || file.size > 200 * 1048576) {
        status.textContent = "Choose a nonempty model up to 200 MB.";
        return;
      }
      update("/api/library/upload", {
        body: file,
        headers: { "Content-Type": "application/octet-stream", "X-Model-Name": encodeURIComponent(file.name) },
      });
    }

    input.onchange = () => {
      if (input.files.length) add(input.files);
      input.value = "";
    };
    box.querySelector("#model-add").onclick = () => input.click();
    drop.ondragover = event => {
      event.preventDefault();
      drop.classList.add("dragging");
    };
    drop.ondragleave = () => drop.classList.remove("dragging");
    drop.ondrop = event => {
      event.preventDefault();
      drop.classList.remove("dragging");
      add(event.dataTransfer.files);
    };
    list.onclick = event => {
      const button = event.target.closest("[data-model-action]");
      if (!button || busy) return;
      const id = button.closest("[data-model-id]").dataset.modelId;
      const model = models.find(item => item.id === id);
      const action = button.dataset.modelAction;
      const send = () => update("/api/library", { body: JSON.stringify({ action, id }) }, action);
      if (action === "inspect" || action === "load") {
        return inspectModel(model, canLoad, () =>
          update("/api/library", { body: JSON.stringify({ action: "load", id }) }, "load"));
      }
      if (action === "default") return send();
      dialog.querySelector("h3").textContent = "Remove model?";
      dialog.querySelector(".model-details").textContent =
        `Delete the library copy of ${model.filename}? Your original file stays on disk.`;
      dialog.querySelector('[value="accept"]').textContent = "Remove";
      dialog.returnValue = "";
      dialog.onclose = () => {
        if (dialog.returnValue === "accept") send();
      };
      dialog.showModal();
    };
    try {
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    }
  }

  function renderAvatar() {
    return [
      modelLibraryCard(),
      settingsCard("Renderer and recent models",
        ["avatar.recent_model", "avatar.load_recent", "avatar.model", "avatar.renderer"], "mint"),
      renderViewCard(),
      settingsCard(
        "Size",
        ["avatar.size"],
        "mint",
        "The size of the pet on your desktop."
      ),
      settingsCard(
        "Click-through",
        ["avatar.click_through", "avatar.click_through_margin_px"],
        "peach",
        "Empty space around her should behave like the desktop, not like a window."
      ),
      settingsCard(
        "Motion",
        [
          "avatar.fps",
          "avatar.idle_clips_enabled",
          "avatar.idle_clip_min_s",
          "avatar.idle_clip_max_s",
          "avatar.talking_gestures_enabled",
          "avatar.talking_gesture_gain",
        ],
        "pink",
        "How she moves when idle and speaking."
      ),
      advancedCard("avatar", [
        "avatar.recent_model", "avatar.load_recent", "avatar.model",
        "avatar.renderer", "avatar.view_preset", "avatar.view_front", "avatar.view_left",
        "avatar.view_back", "avatar.view_right", "avatar.reset_view", "avatar.turntable",
        "avatar.show_performance", "avatar.size",
        "avatar.click_through", "avatar.click_through_margin_px",
        "avatar.fps", "avatar.idle_clips_enabled", "avatar.idle_clip_min_s",
        "avatar.idle_clip_max_s", "avatar.talking_gestures_enabled",
        "avatar.talking_gesture_gain",
      ]),
    ].join("");
  }

  // ── Lighting ───────────────────────────────────────────────────────────────

  function renderLighting() {
    return [
      settingsCard(
        "Key light",
        [
          "avatar.lighting.horizontal_angle",
          "avatar.lighting.vertical_angle",
          "avatar.lighting.intensity",
          "avatar.lighting.color",
        ],
        "butter",
        "VRoid Photo Booth-style directional light: move it around her, set its strength, and tint it."
      ),
      settingsCard(
        "Studio balance",
        [
          "avatar.lighting.ambient_intensity",
          "avatar.lighting.fill_intensity",
          "avatar.lighting.rim_intensity",
        ],
        "sky",
        "Low ambient and fill keep pale materials shaded instead of washed out; rim light separates her silhouette."
      ),
    ].join("");
  }

  // ── Face ───────────────────────────────────────────────────────────────────

  function renderFace() {
    const moodSetting = settingById("face.mood");
    const moodChips = (moodSetting && moodSetting.options || []).map((option) => `
      <div class="mood-chip">
        <span>${esc(option.label)}</span>
        <button type="button" class="preview" data-mood-preview="${esc(option.value)}">Preview</button>
      </div>`).join("");
    return [
      card(
        "Moods",
        "Preview applies the face-safe 16i caps from config/vrm_moods.json; eyes and mouth keep a measured amount of range while she speaks.",
        `<div class="settings">${renderSetting(moodSetting)}${renderSetting(settingById("face.preview_mood"))}</div>
         <div class="mood-grid" style="margin-top: 14px">${moodChips}</div>`,
        "pink"
      ),
      settingsCard(
        "Lip sync",
        ["face.lip_sync_enabled", "face.mouth_max", "face.mouth_gain", "face.mouth_floor", "face.lip_sync_offset_ms", "face.test_mouth"],
        "mint",
        "The cap, gain and noise gate apply to the VRM mouth. Test mouth plays a short synthetic envelope."
      ),
      settingsCard(
        "Eyes & gaze",
        ["face.auto_blink", "face.cursor_gaze", "face.gaze_strength"],
        "lavender",
        "Blink is driven by the behavior director; gaze strength scales the cursor response."
      ),
      advancedCard("face", [
        "face.mood", "face.preview_mood", "face.lip_sync_enabled", "face.mouth_max",
        "face.mouth_gain", "face.mouth_floor", "face.lip_sync_offset_ms", "face.test_mouth",
        "face.auto_blink", "face.cursor_gaze", "face.gaze_strength",
      ]),
    ].join("");
  }

  // ── Voice ──────────────────────────────────────────────────────────────────

  function renderVoice() {
    return [
      settingsCard(
        "Voice",
        ["voice.voice_id", "voice.speed", "voice.volume", "voice.mute", "voice.test_voice"],
        "mint",
        "The voice id is write-only: the panel never reads it back. It is stored in .env."
      ),
      settingsCard(
        "Microphone",
        ["voice.mic_device"],
        "peach",
        "Choose the input device used for voice turns and the wake word. Applied on restart."
      ),
      advancedCard("voice", [
        "voice.voice_id", "voice.speed", "voice.volume", "voice.mute",
        "voice.test_voice", "voice.mic_device",
      ]),
    ].join("");
  }

  // ── Behaviour ──────────────────────────────────────────────────────────────

  function renderBehaviour() {
    return [
      settingsCard(
        "Liveliness",
        ["behaviour.liveliness", "behaviour.behavior_director", "behaviour.idle_enabled"],
        "mint",
        "Liveliness feeds the director; turning off idle animation leaves her in a still pose."
      ),
      settingsCard(
        "Proactive messages",
        [
          "behaviour.proactive_enabled",
          "behaviour.proactive_generate",
          "behaviour.proactive_idle_minutes",
          "behaviour.proactive_min_interval_minutes",
          "behaviour.proactive_daily_cap",
          "behaviour.proactive_dnd",
          "behaviour.quiet_start_hour",
          "behaviour.quiet_end_hour",
        ],
        "peach",
        "She can start a gentle conversation after a quiet spell. These limits keep it polite."
      ),
    ].join("");
  }

  // ── Brain ──────────────────────────────────────────────────────────────────

  function formatTiming(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "";
    return Math.abs(n) < 1 ? `${Math.round(n * 1000)} ms` : `${n.toFixed(2)} s`;
  }

  function renderTimingCard(status) {
    const timing = status.turn_timing || {};
    const rows = [
      ["STT", timing.stt_s, ""],
      ["Memory retrieval", timing.memory_s, timing.memory_skipped ? "skipped" : ""],
      ["LLM first token", timing.llm_first_token_s, ""],
      ["LLM total", timing.llm_total_s, ""],
      ["TTS first audio", timing.tts_first_audio_s, ""],
      ["Playback start", timing.playback_start_s, "from turn start"],
      ["Turn total", timing.turn_total_s, ""],
    ]
      .filter(([, value]) => value != null && Number.isFinite(Number(value)))
      .map(([label, value, note]) => `<div class="row"><span class="key">${esc(label)}</span><span class="val">${esc(formatTiming(value))}${note ? ` · ${esc(note)}` : ""}</span></div>`)
      .join("");
    return card(
      "Last turn latency",
      "Per-stage timing for the most recent turn. Durations are measured at their source stage.",
      `<div class="licence">${rows || '<div class="notice">No turn has been measured yet.</div>'}</div>`,
      "mint"
    );
  }

  function providerStatusCard(name, info, fallback) {
    const item = info && typeof info === "object" ? info : {};
    const status = item.status || "skip";
    const detail = item.detail || item.state || fallback || "not checked";
    return `
      <div class="status-card">
        <div class="kicker">${esc(name)}</div>
        <div class="value">${esc(item.model || "configured model unknown")}</div>
        <div class="meta"><span class="dot ${esc(status)}"></span>${esc(detail)}</div>
      </div>`;
  }

  function renderBrain() {
    const status = state.status || {};
    const memory = status.memory || {};
    const brain = status.brain || {};
    const notice = String(brain.notice || brain.last_error || "").trim();
    const noticeBlock = notice
      ? `<div class="notice">${esc(notice)}</div>`
      : "";
    const stats = `
      <div class="stats">
        <div class="stat"><div class="num">${esc(memory.facts || 0)}</div><div class="label">facts</div></div>
        <div class="stat"><div class="num">${esc(memory.summaries || 0)}</div><div class="label">summaries</div></div>
        <div class="stat"><div class="num">${esc(memory.episodes || 0)}</div><div class="label">episode files</div></div>
        <div class="stat"><div class="num">${esc(memory.closeness || 0)}</div><div class="label">${esc(memory.tier || "closeness")}</div></div>
      </div>`;
    return [
      card(
        "Provider",
        "No API keys are shown here. Live status shows both providers and any fallback in use.",
        `<div class="status-grid">
          ${providerStatusCard("Gemini", brain.gemini)}
          ${providerStatusCard("Ollama", brain.ollama)}
          <div class="status-card">
            <div class="kicker">Active</div>
            <div class="value">${esc(brain.provider || brain.active || "unknown")}</div>
            <div class="meta"><span class="dot ${esc(brain.status || "skip")}"></span>${esc(STATUS_LABEL[brain.status] || "not checked")}${brain.fallback_active ? " · fallback in use" : ""}</div>
          </div>
        </div>
        ${noticeBlock}`,
        "lavender"
      ),
      card("Evelyn remembers", "A small, local picture of your conversations.", stats, "mint"),
      renderTimingCard(status),
      settingsCard(
        "Provider & fallback",
        ["brain.primary_provider", "brain.fallback_enabled", "brain.ollama_model"],
        "peach",
        "Gemini can fall back automatically to the local Ollama model before a reply starts. It never switches providers after text has been spoken."
      ),
      settingsCard(
        "Memory",
        ["brain.auto_extract_facts", "brain.max_memory_facts", "brain.summarize_after", "brain.open_memory_folder"],
        "peach",
        "Fact extraction and summarisation use the same provider fallback path. Opening the folder never exposes her API keys."
      ),
    ].join("");
  }

  // ── Calibration ────────────────────────────────────────────────────────────

  function renderCalibration() {
    const status = state.status || {};
    const model = (status.app && status.app.model) || {};
    const calibration = status.calibration || {};
    const tags = status.expression_tags || {};
    const framing = calibration.framing || {};
    const tagRows = Object.keys(tags).length
      ? Object.entries(tags).map(([tag, expression]) => `<div class="row"><span class="key">${esc(tag)}</span><span class="val">${esc(expression)}</span></div>`).join("")
      : '<div class="notice">No tag mappings saved for this model yet. Pick an expression and type a tag above.</div>';
    const calibrationRows = [
      ["head_y", calibration.head_y],
      ["hips_y", calibration.hips_y],
      ["height", calibration.height],
      ["base_distance", framing.base_distance],
      ["bottom", framing.bottom],
      ["top", framing.top],
    ].filter(([, value]) => value != null)
      .map(([key, value]) => `<div class="row"><span class="key">${esc(key)}</span><span class="val">${esc(Number(value).toFixed(3))}</span></div>`)
      .join("");
    return [
      card(
        "Current model",
        model.title ? `${model.title} · the profile stores its framing and tag mappings.` : "No model profile found yet.",
        `<div class="licence">${calibrationRows || '<div class="notice">No auto-calibration data in this profile.</div>'}</div>`,
        "lavender"
      ),
      settingsCard(
        "Expressions",
        ["calibration.expression", "calibration.preview_expression", "calibration.tag", "calibration.save_tag"],
        "peach",
        "Preview the expression on the live model, then save a mood tag to the current model profile."
      ),
      card(
        "Saved tags",
        "These mappings live in the model profile, not in a tracked config file.",
        `<div class="licence">${tagRows}</div>`,
        "mint"
      ),
      card(
        "Guided framing",
        "Step through the three camera distances, then reset if you want to start over. The current framing is stored per model profile.",
        `<div class="button-row">
          <button type="button" class="button secondary" data-view-preset="full_body" aria-pressed="${valueOf("avatar.view_preset") === "full_body"}">Full body</button>
          <button type="button" class="button secondary" data-view-preset="upper_body" aria-pressed="${valueOf("avatar.view_preset") === "upper_body"}">Upper body</button>
          <button type="button" class="button secondary" data-view-preset="face" aria-pressed="${valueOf("avatar.view_preset") === "face"}">Face</button>
          <button type="button" class="button peach" data-action="calibration.reset_framing">${icon("camera")}<span>Reset framing</span></button>
        </div>`,
        "pink"
      ),
    ].join("");
  }

  // ── System ─────────────────────────────────────────────────────────────────

  function renderSystem() {
    const status = state.status || {};
    const rows = status.doctor || [];
    const app = status.app || {};
    const model = app.model || {};
    const licence = status.licence || {};
    const doctorTable = rows.length
      ? `<div class="table-wrap"><table class="doctor">
          <thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>${rows.map((row) => `
            <tr>
              <td>${esc(row.name)}</td>
              <td><span class="badge ${esc(row.status)}">${esc(row.status)}</span></td>
              <td class="detail">${esc(row.detail)}</td>
            </tr>`).join("")}
          </tbody></table></div>`
      : '<div class="notice">Doctor checks are unavailable in this build.</div>';
    const licenceRows = [
      ["Author", licence.author || (licence.authors || []).join(", ")],
      ["Commercial use", licence.commercialUsage],
      ["Redistribution", licence.allowRedistribution === false ? "not allowed" : "allowed"],
      ["Modification", licence.modification],
      ["Credit", licence.creditNotation],
      ["Licence", licence.licenseUrl],
    ].filter(([, value]) => value)
      .map(([key, value]) => `<div class="row"><span class="key">${esc(key)}</span><span class="val">${esc(value)}</span></div>`)
      .join("");
    return [
      card("Doctor", "The same local checks the CLI runs. Network checks are intentionally skipped here.", doctorTable, "mint"),
      card(
        "Versions",
        "What is running right now.",
        `<div class="licence">
          <div class="row"><span class="key">Version</span><span class="val">${esc(app.version || "unknown")}</span></div>
          <div class="row"><span class="key">Renderer</span><span class="val">${esc(app.renderer || "sprite")}</span></div>
          <div class="row"><span class="key">Frame rate</span><span class="val">${esc(app.fps || 30)} fps</span></div>
          <div class="row"><span class="key">Python</span><span class="val">${esc(app.python || "unknown")}</span></div>
          <div class="row"><span class="key">Model</span><span class="val">${esc(model.title || "renderer default")}</span></div>
        </div>`,
        "lavender"
      ),
      card(
        "Folders & panel",
        "Local paths only. These buttons never upload anything.",
        `<div class="button-row">
          <button type="button" class="button secondary" data-action="system.open_logs">${icon("folder")}<span>Logs</span></button>
          <button type="button" class="button secondary" data-action="system.open_config">${icon("folder")}<span>Config</span></button>
          <button type="button" class="button secondary" data-action="system.open_data">${icon("folder")}<span>State</span></button>
          <button type="button" class="button secondary" data-action="system.open_licences">${icon("folder")}<span>Model</span></button>
          <button type="button" class="button" data-action="system.open_in_browser">${icon("external")}<span>Browser</span></button>
        </div>`,
        "butter"
      ),
      card(
        "Licence & credits",
        "The VRM profile carries the licence for the current model. The bundled model credit is shown in the README.",
        `<div class="licence">${licenceRows || '<div class="notice">No licence metadata in this model profile.</div>'}</div>
         <div class="notice" style="margin-top: 12px">MIMI2 by BORI, made in VRoid Studio. The bundled Nunito panel font is used under the SIL Open Font License (see web/panel/fonts/OFL.txt).</div>`,
        "pink"
      ),
    ].join("");
  }

  // ── Studio / fallback ──────────────────────────────────────────────────────

  function renderStudio() {
    const studio = settingById("studio.open_studio");
    const photo = settingById("studio.open_photo_booth");
    return card(
      "Studio & Photo Booth",
      "Both workspaces open in your browser on Evelyn's local 127.0.0.1 server. Nothing is uploaded.",
      `<div class="button-row">
        <button type="button" class="button" data-action="studio.open_studio">${icon("layers")}<span>${esc(studio ? studio.label : "Open Studio")}</span></button>
        <button type="button" class="button peach" data-action="studio.open_photo_booth">${icon("camera")}<span>${esc(photo ? photo.label : "Open Photo Booth")}</span></button>
      </div>
      <div class="grid tight" style="margin-top: 14px">
        <div class="notice"><strong>Body Studio</strong><br>Author and test VRM poses, hands and gesture timelines against the rig.</div>
        <div class="notice"><strong>Photo Booth</strong><br>Pick a gesture, VRMA clip or mood, frame the camera, choose a backdrop, then save photos or short videos.</div>
      </div>`,
      "lavender"
    );
  }

  function renderGeneric(groupId) {
    const rows = state.data.settings.filter((setting) => setting.group === groupId);
    return settingsCard(groupById(groupId)?.label || "Settings", rows.map((row) => row.id), "mint");
  }

  // ── mutations ──────────────────────────────────────────────────────────────

  async function applySetting(id, value) {
    if (state.busy) return;
    state.busy = true;
    const setting = settingById(id);
    if (setting && setting.storage === "none") state.local[id] = value;
    try {
      const result = await api("/api/apply", {
        method: "POST",
        body: JSON.stringify({ id, value }),
      });
      toast(result.message || "Applied.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
      if (setting && setting.type === "secret") return; // keep the typed value
      try {
        await refreshAll();
        render();
      } catch (refreshError) {
        /* keep the current view */
      }
    } finally {
      state.busy = false;
    }
  }

  async function resetSetting(id) {
    if (state.busy) return;
    state.busy = true;
    try {
      const result = await api("/api/reset", {
        method: "POST",
        body: JSON.stringify({ id }),
      });
      toast(result.message || "Reset.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.busy = false;
    }
  }

  async function undo() {
    if (state.busy) return;
    state.busy = true;
    try {
      const result = await api("/api/undo", { method: "POST", body: "{}" });
      toast(result.message || "Undone.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.busy = false;
    }
  }

  async function resetGroup() {
    if (state.busy) return;
    const group = groupById(state.active);
    if (!group) return;
    if (!window.confirm(`Reset every setting in ${group.label} to its default?`)) return;
    state.busy = true;
    try {
      const result = await api("/api/reset_group", {
        method: "POST",
        body: JSON.stringify({ group: state.active }),
      });
      toast(result.message || "Tab reset.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.busy = false;
    }
  }

  function actionPayload(id) {
    if (id === "face.preview_mood") return { mood: valueOf("face.mood") };
    if (id === "avatar.load_recent") return { path: valueOf("avatar.recent_model") };
    if (id === "calibration.preview_expression") return { expression: valueOf("calibration.expression") };
    if (id === "calibration.save_tag") {
      return { tag: valueOf("calibration.tag"), expression: valueOf("calibration.expression") };
    }
    return {};
  }

  async function runAction(id) {
    if (state.busy) return;
    state.busy = true;
    try {
      const result = await api("/api/action", {
        method: "POST",
        body: JSON.stringify({ id, payload: actionPayload(id) }),
      });
      toast(result.message || result.detail || "Done.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
      try {
        await refreshAll();
        render();
      } catch (refreshError) {
        /* keep the current view */
      }
    } finally {
      state.busy = false;
    }
  }

  async function saveSecret(id) {
    const input = document.querySelector(`[data-secret="${id}"]`);
    if (!input) return;
    const value = input.value.trim();
    if (!value) {
      toast("Type the new value first.", true);
      return;
    }
    await applySetting(id, value);
  }

  // ── event wiring ───────────────────────────────────────────────────────────

  function wireEvents() {
    document.getElementById("nav").addEventListener("click", (event) => {
      const button = event.target.closest("[data-go]");
      if (button) go(button.dataset.go);
    });
    document.getElementById("undo").addEventListener("click", undo);
    document.getElementById("reset-tab").addEventListener("click", resetGroup);
    document.querySelectorAll("[data-theme-set]").forEach((button) => {
      button.addEventListener("click", () => applyTheme(button.dataset.themeSet));
    });
    document.getElementById("open-browser").addEventListener("click", () => runAction("system.open_in_browser"));

    const content = document.getElementById("content");
    content.addEventListener("click", (event) => {
      const goButton = event.target.closest("[data-go]");
      if (goButton) {
        go(goButton.dataset.go);
        return;
      }
      const reset = event.target.closest("[data-reset]");
      if (reset && !reset.disabled) {
        resetSetting(reset.dataset.reset);
        return;
      }
      const toggle = event.target.closest("[data-toggle]");
      if (toggle) {
        const next = toggle.getAttribute("aria-checked") !== "true";
        toggle.setAttribute("aria-checked", String(next));
        applySetting(toggle.dataset.toggle, next);
        return;
      }
      const secretSave = event.target.closest("[data-secret-save]");
      if (secretSave) {
        saveSecret(secretSave.dataset.secretSave);
        return;
      }
      const mood = event.target.closest("[data-mood-preview]");
      if (mood) {
        runActionWithPayload("face.preview_mood", { mood: mood.dataset.moodPreview });
        return;
      }
      const preset = event.target.closest("[data-view-preset]");
      if (preset) {
        applySetting("avatar.view_preset", preset.dataset.viewPreset);
        return;
      }
      const action = event.target.closest("[data-action]");
      if (action) runAction(action.dataset.action);
    });

    content.addEventListener("input", (event) => {
      const color = event.target.closest("[data-color]");
      if (color) {
        const output = content.querySelector(`[data-color-output="${color.dataset.color}"]`);
        if (output) output.textContent = String(color.value || "").toLowerCase();
        return;
      }
      const slider = event.target.closest("[data-slider]");
      if (!slider) return;
      const setting = settingById(slider.dataset.slider);
      const output = content.querySelector(`[data-output="${slider.dataset.slider}"]`);
      if (setting && output) output.textContent = displayValue(setting, Number(slider.value));
    });

    content.addEventListener("change", (event) => {
      const color = event.target.closest("[data-color]");
      if (color) {
        applySetting(color.dataset.color, String(color.value || "").toLowerCase());
        return;
      }
      const slider = event.target.closest("[data-slider]");
      if (slider) {
        applySetting(slider.dataset.slider, Number(slider.value));
        return;
      }
      const select = event.target.closest("[data-select]");
      if (select) {
        if (CLIENT_ONLY.has(select.dataset.select)) {
          state.local[select.dataset.select] = select.value;
        } else {
          applySetting(select.dataset.select, select.value);
        }
        return;
      }
      const text = event.target.closest("[data-text]");
      if (text) {
        if (CLIENT_ONLY.has(text.dataset.text)) {
          state.local[text.dataset.text] = text.value;
        } else {
          applySetting(text.dataset.text, text.value);
        }
      }
    });

    content.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      const secret = event.target.closest("[data-secret]");
      if (secret) {
        event.preventDefault();
        saveSecret(secret.dataset.secret);
        return;
      }
      const text = event.target.closest("[data-text]");
      if (text) {
        event.preventDefault();
        if (CLIENT_ONLY.has(text.dataset.text)) {
          state.local[text.dataset.text] = text.value;
        } else {
          applySetting(text.dataset.text, text.value);
        }
      }
    });
  }

  async function runActionWithPayload(id, payload) {
    if (state.busy) return;
    state.busy = true;
    try {
      const result = await api("/api/action", {
        method: "POST",
        body: JSON.stringify({ id, payload }),
      });
      toast(result.message || result.detail || "Done.");
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.busy = false;
    }
  }

  // ── boot ───────────────────────────────────────────────────────────────────

  function hydrateStaticIcons() {
    document.querySelectorAll("[data-icon]").forEach((node) => {
      const name = node.dataset.icon;
      if (name && ICONS[name]) node.innerHTML = ICONS[name];
    });
  }

  async function boot() {
    hydrateStaticIcons();
    applyTheme(initialTheme());
    const brand = document.querySelector(".brand");
    if (brand) {
      brand.addEventListener("click", (event) => {
        event.preventDefault();
        go("home");
      });
    }
    wireEvents();
    try {
      await refreshAll();
      render();
    } catch (error) {
      const content = document.getElementById("content");
      if (content) {
        content.innerHTML = `<div class="card accent-peach"><div class="card-title">The panel could not connect</div><p class="card-sub">${esc(error.message)}</p></div>`;
      }
      toast(error.message, true);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
