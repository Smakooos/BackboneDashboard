/* BackboneDashboard — shared front-end helpers (no build step, no framework). */
(function () {
  "use strict";

  const BD = {};
  window.BD = BD;
  BD.POLL_MS = 10000;  // matches the collector's default polling interval

  // ------------------------------------------------------------ escaping
  BD.esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---------------------------------------------------------------- API
  BD.api = async function (path, params) {
    const url = new URL(path, window.location.origin);
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
    });
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    let body = null;
    try { body = await response.json(); } catch (_) { /* non-JSON error */ }
    if (!response.ok) throw new Error((body && body.error) || `Request failed (${response.status})`);
    if (body === null) throw new Error("The server returned an unreadable response.");
    return body;
  };

  // --------------------------------------------------------- formatting
  /** Rate in Mbps → human string. null = unknown (never shown as 0). */
  BD.fmtRate = function (mbps, digits) {
    if (mbps === null || mbps === undefined || Number.isNaN(mbps)) return "—";
    const bps = mbps * 1e6;
    if (bps === 0) return "0 bps";
    if (bps < 1e3) return `${bps.toFixed(0)} bps`;
    if (bps < 1e6) return `${(bps / 1e3).toFixed(digits ?? (bps < 1e4 ? 2 : 1))} kbps`;
    if (bps < 1e9) return `${(bps / 1e6).toFixed(digits ?? 2)} Mbps`;
    return `${(bps / 1e9).toFixed(digits ?? 2)} Gbps`;
  };
  BD.fmtPct = (v, d = 1) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(d)}%`);
  BD.fmtInt = (v) => (v === null || v === undefined ? "—" : Number(v).toLocaleString("en-US"));
  BD.fmtTime = function (iso, withSeconds = true) {
    if (!iso) return "—";
    const [d, t] = iso.split("T");
    return `${d} ${withSeconds ? t : t.slice(0, 5)}`;
  };
  BD.fmtDuration = function (seconds) {
    if (seconds === null || seconds === undefined) return "—";
    seconds = Math.max(0, Math.round(seconds));
    if (seconds < 60) return `${seconds}s`;
    const m = Math.floor(seconds / 60);
    if (m < 60) return `${m}m ${String(seconds % 60).padStart(2, "0")}s`;
    const h = Math.floor(m / 60);
    if (h < 48) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
    return `${Math.floor(h / 24)}d ${h % 24}h`;
  };
  BD.ifUrl = (device, name) => `/interface?device=${encodeURIComponent(device)}&name=${encodeURIComponent(name)}`;

  // -------------------------------------------------------------- badges
  const STATUS = {
    REACHABLE: ["ok", "bi-check-circle-fill", "Reachable"],
    UNREACHABLE: ["crit", "bi-x-octagon-fill", "Unreachable"],
    NO_DATA: ["neutral", "bi-dash-circle", "No data"],
    UP: ["ok", "bi-arrow-up-circle-fill", "Up"],
    DOWN: ["crit", "bi-arrow-down-circle-fill", "Down"],
    LOWER_LAYER_DOWN: ["crit", "bi-arrow-down-circle-fill", "Lower layer down"],
    NOT_PRESENT: ["crit", "bi-x-circle", "Not present"],
    ADMIN_DOWN: ["neutral", "bi-slash-circle", "Admin down"],
    TESTING: ["warn", "bi-exclamation-circle", "Testing"],
    DORMANT: ["warn", "bi-moon", "Dormant"],
    UNKNOWN: ["warn", "bi-question-circle", "Unknown"],
    UNMONITORED: ["neutral", "bi-dash", "Not monitored"],
    critical: ["crit", "bi-x-octagon-fill", "Critical"],
    warning: ["warn", "bi-exclamation-triangle-fill", "Warning"],
    info: ["info", "bi-info-circle-fill", "Info"],
    normal: ["ok", "bi-check-circle", "Normal"],
  };
  BD.badge = function (status, opts = {}) {
    const [cls, icon, label] = STATUS[status] || ["neutral", "bi-question-circle", status || "—"];
    if (opts.stale) {
      return `<span class="badge-status stale" title="Last known value — device not answering"><i class="bi ${icon}"></i>${BD.esc(label)} · last known</span>`;
    }
    return `<span class="badge-status ${cls}"><i class="bi ${icon}"></i>${BD.esc(opts.label || label)}</span>`;
  };
  BD.severityIcon = (s) => (STATUS[s] || STATUS.info)[1];

  BD.empty = (message, icon = "bi-inbox") =>
    `<div class="empty"><i class="bi ${icon}"></i>${BD.esc(message)}</div>`;
  BD.errorBox = (err) => `<div class="error-box"><i class="bi bi-exclamation-triangle"></i> ${BD.esc(err.message || err)}</div>`;

  // ----------------------------------------------------------- freshness
  BD.showFreshness = function (f) {
    const pill = document.getElementById("freshPill");
    const text = document.getElementById("freshText");
    const banner = document.getElementById("staleBanner");
    if (!pill || !f) return;
    pill.classList.remove("live", "stale");
    if (!f.has_data) {
      text.textContent = "No data";
      banner.innerHTML = `<div class="banner warn"><i class="bi bi-database-x"></i><div><strong>No monitoring data.</strong>
        Start the collector (<span class="mono">python -m collector.snmp_collector</span>) to populate the dashboard.</div></div>`;
      return;
    }
    if (f.is_fresh) {
      pill.classList.add("live");
      text.innerHTML = `Live <span class="txt-long">· polled ${BD.fmtDuration(f.age_seconds)} ago</span>`;
      banner.innerHTML = "";
    } else {
      pill.classList.add("stale");
      text.innerHTML = `Stale <span class="txt-long">· last poll ${BD.esc(BD.fmtTime(f.last_poll, false))}</span>`;
      banner.innerHTML = `<div class="banner warn"><i class="bi bi-clock-history"></i><div>
        <strong>Collector offline — showing the last known state.</strong>
        The latest SNMP cycle is from ${BD.esc(BD.fmtTime(f.last_poll))} (${BD.fmtDuration(f.age_seconds)} ago).
        Device and interface states below describe that moment, not the present. Time ranges are measured back from that cycle.</div></div>`;
    }
  };

  BD.setAlertCount = function (counts) {
    const el = document.getElementById("navAlertCount");
    if (!el || !counts) return;
    const n = counts.critical + counts.warning;
    el.textContent = n;
    el.classList.toggle("d-none", n === 0);
    el.classList.toggle("warn", counts.critical === 0);
  };

  // ------------------------------------------------------------- refresh
  const refreshers = [];
  BD.onRefresh = function (fn) { refreshers.push(fn); fn(); };
  BD.refresh = async function () {
    const btn = document.getElementById("refreshBtn");
    btn && btn.classList.add("spinning");
    try { await Promise.all(refreshers.map((fn) => fn())); } finally { btn && btn.classList.remove("spinning"); }
  };

  // ----------------------------------------------------- range control
  /** Segmented time-range control synced with the URL (?range=…&start=…&end=…). */
  BD.rangeControl = function (container, onChange, options = {}) {
    const params = new URLSearchParams(window.location.search);
    const state = { range: params.get("range") || options.default || "24h",
                    start: params.get("start") || "", end: params.get("end") || "" };
    const keys = [["1h", "1 h"], ["24h", "24 h"], ["7d", "7 d"], ["30d", "30 d"], ["all", "All"], ["custom", "Custom"]];
    container.innerHTML = `
      <div class="segmented" role="group" aria-label="Time range">
        ${keys.map(([k, l]) => `<button type="button" data-range="${k}">${l}</button>`).join("")}
      </div>
      <span class="custom-range d-none filters">
        <input type="datetime-local" class="form-control form-control-sm" data-k="start" aria-label="Start">
        <input type="datetime-local" class="form-control form-control-sm" data-k="end" aria-label="End">
        <button type="button" class="btn btn-sm btn-ghost" data-apply>Apply</button>
      </span>`;
    const custom = container.querySelector(".custom-range");
    const [startInput, endInput] = custom.querySelectorAll("input");
    startInput.value = state.start; endInput.value = state.end;

    function sync() {
      container.querySelectorAll("[data-range]").forEach((b) => b.classList.toggle("active", b.dataset.range === state.range));
      custom.classList.toggle("d-none", state.range !== "custom");
      const url = new URL(window.location.href);
      ["range", "start", "end"].forEach((k) => url.searchParams.delete(k));
      url.searchParams.set("range", state.range);
      if (state.range === "custom") { url.searchParams.set("start", state.start); url.searchParams.set("end", state.end); }
      window.history.replaceState(null, "", url);
    }
    container.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-range]");
      if (btn) {
        state.range = btn.dataset.range;
        sync();
        if (state.range !== "custom") onChange(BD.rangeParams(state));
      }
      if (e.target.closest("[data-apply]")) {
        state.start = startInput.value; state.end = endInput.value;
        sync();
        onChange(BD.rangeParams(state));
      }
    });
    sync();
    return { params: () => BD.rangeParams(state) };
  };
  BD.rangeParams = (s) => (s.range === "custom" ? { range: "custom", start: s.start, end: s.end } : { range: s.range });

  // -------------------------------------------------------------- charts
  if (window.Chart) {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 11.5;
    Chart.defaults.color = "#777777";
    Chart.defaults.borderColor = "#EFEFEF";
    Chart.defaults.animation = false;
    Chart.defaults.plugins.tooltip.backgroundColor = "#171717";
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 6;
    Chart.defaults.plugins.legend.labels.boxWidth = 12;
    Chart.defaults.plugins.legend.labels.boxHeight = 3;
  }
  const css = getComputedStyle(document.documentElement);
  BD.colors = {
    in: css.getPropertyValue("--series-in").trim() || "#E30613",
    out: css.getPropertyValue("--series-out").trim() || "#2F6FD6",
    ok: "#18864B", warn: "#B86E00", crit: "#D0021B", neutral: "#BDBDBD",
  };

  BD.bucketLabels = function (buckets, bucketSeconds) {
    if (!buckets.length) return [];
    const multiDay = buckets[0].slice(0, 10) !== buckets[buckets.length - 1].slice(0, 10);
    return buckets.map((b) => {
      const [d, t] = b.split("T");
      if (bucketSeconds >= 86400) return d;
      const time = bucketSeconds < 60 ? t : t.slice(0, 5);
      return multiDay ? `${d.slice(5)} ${time}` : time;
    });
  };

  const rateAxis = (suggestedMax) => ({
    beginAtZero: true, suggestedMax,
    grid: { color: "#F0F0F0" }, border: { display: false },
    ticks: { callback: (v) => BD.fmtRate(v, 1), maxTicksLimit: 5 },
  });

  /**
   * Inbound/outbound line chart. Gaps (null) are drawn as gaps: no data ≠ zero traffic.
   * `serie` = {in_avg,in_max,out_avg,out_max}.
   */
  BD.trafficChart = function (canvas, labels, serie, opts = {}) {
    if (canvas._chart) canvas._chart.destroy();
    const ds = (label, data, peaks, color) => ({
      label, data, _peaks: peaks, borderColor: color, backgroundColor: color,
      borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, pointHoverBorderWidth: 2,
      pointHoverBorderColor: "#fff", tension: 0, spanGaps: false,
    });
    canvas._chart = new Chart(canvas, {
      type: "line",
      data: { labels, datasets: [ds("Inbound", serie.in_avg, serie.in_max, BD.colors.in),
                                 ds("Outbound", serie.out_avg, serie.out_max, BD.colors.out)] },
      options: {
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: opts.maxTicks || 8, maxRotation: 0 } },
                  y: rateAxis(opts.suggestedMax) },
        plugins: {
          legend: { display: opts.legend !== false, position: "top", align: "end" },
          tooltip: { callbacks: {
            label: (c) => `${c.dataset.label}: ${c.raw === null ? "no data" : BD.fmtRate(c.raw)} (avg)`,
            afterLabel: (c) => { const p = c.dataset._peaks && c.dataset._peaks[c.dataIndex];
              return p === null || p === undefined ? "" : `  peak ${BD.fmtRate(p)}`; },
          } },
        },
      },
    });
    return canvas._chart;
  };

  /** Grouped horizontal-free bar chart: categories × (inbound, outbound). */
  BD.barChart = function (canvas, labels, inbound, outbound, opts = {}) {
    if (canvas._chart) canvas._chart.destroy();
    const ds = (label, data, color) => ({ label, data, backgroundColor: color, borderRadius: 4,
      borderSkipped: "start", maxBarThickness: 28, categoryPercentage: 0.7, barPercentage: 0.9 });
    canvas._chart = new Chart(canvas, {
      type: "bar",
      data: { labels, datasets: [ds(opts.inLabel || "Inbound", inbound, BD.colors.in),
                                 ds(opts.outLabel || "Outbound", outbound, BD.colors.out)] },
      options: {
        maintainAspectRatio: false, indexAxis: opts.horizontal ? "y" : "x",
        scales: opts.horizontal
          ? { x: rateAxis(), y: { grid: { display: false } } }
          : { x: { grid: { display: false } }, y: rateAxis() },
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${BD.fmtRate(c.raw)}` } },
        },
      },
    });
    return canvas._chart;
  };

  BD.maxOf = function (series) {
    let m = 0;
    series.forEach((s) => ["in_avg", "out_avg"].forEach((k) => (s[k] || []).forEach((v) => { if (v !== null && v > m) m = v; })));
    return m || undefined;
  };

  // ------------------------------------------------------ sortable table
  /** Makes <th data-sort="key" data-type="num|text"> headers sort `rows` and re-render. */
  BD.sortable = function (table, getRows, render) {
    let key = null, dir = 1;
    table.querySelectorAll("th[data-sort]").forEach((th) => {
      th.classList.add("sortable");
      th.addEventListener("click", () => {
        dir = key === th.dataset.sort ? -dir : 1;
        key = th.dataset.sort;
        table.querySelectorAll("th").forEach((h) => h.classList.remove("sorted-asc", "sorted-desc"));
        th.classList.add(dir > 0 ? "sorted-asc" : "sorted-desc");
        apply();
      });
    });
    function apply() {
      const rows = getRows().slice();
      if (key) {
        rows.sort((a, b) => {
          const x = a[key], y = b[key];
          if (x === y) return 0;
          if (x === null || x === undefined) return 1;
          if (y === null || y === undefined) return -1;
          return (typeof x === "number" ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * dir;
        });
      }
      render(rows);
    }
    return { apply };
  };

  // ---------------------------------------------------------- shell UI
  document.addEventListener("DOMContentLoaded", () => {
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("backdrop");
    const toggle = (open) => { sidebar.classList.toggle("open", open); backdrop.classList.toggle("show", open); };
    document.getElementById("menuToggle")?.addEventListener("click", () => toggle(true));
    backdrop?.addEventListener("click", () => toggle(false));

    document.getElementById("refreshBtn")?.addEventListener("click", () => BD.refresh());

    // AJAX polling: a light /api/status call every 10 s. The page's heavy data
    // is re-fetched and charts redrawn only when the collector wrote new data.
    let version = null, busy = false;
    async function poll(force) {
      if (busy) return;
      busy = true;
      try {
        const s = await BD.api("/api/status");
        BD.showFreshness(s.freshness);
        BD.setAlertCount(s.counts);
        if (version !== null && (force || s.version !== version)) await BD.refresh();
        version = s.version;
      } catch (e) { /* network hiccup: keep the current view, retry next tick */ }
      finally { busy = false; }
    }
    poll(false);  // page loaders already ran once on load

    const auto = document.getElementById("autoRefresh");
    if (auto) {
      auto.checked = localStorage.getItem("bd.autoRefresh") !== "off";
      auto.addEventListener("change", () => {
        localStorage.setItem("bd.autoRefresh", auto.checked ? "on" : "off");
        if (auto.checked) poll(false);
      });
      setInterval(() => { if (auto.checked && !document.hidden) poll(false); }, BD.POLL_MS);
      // Catch up immediately when the user comes back to the tab.
      document.addEventListener("visibilitychange", () => { if (!document.hidden && auto.checked) poll(false); });
    }
  });
})();
