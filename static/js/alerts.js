/* Alerts & events page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let alerts = [], events = [];

  function renderActive() {
    const sev = $("sev").value;
    const list = alerts.filter((a) => !sev || a.severity === sev);
    $("active").innerHTML = list.length ? `<ul class="alert-list">${list.map((a) => {
      const link = a.interface ? BD.ifUrl(a.device, a.interface) : a.device ? `/devices/${encodeURIComponent(a.device)}` : null;
      return `<li class="alert-item ${a.severity}"><span class="ico"><i class="bi ${BD.severityIcon(a.severity)}"></i></span>
        <div class="flex-grow-1"><div class="title">${link ? `<a href="${link}">${BD.esc(a.title)}</a>` : BD.esc(a.title)}</div>
        <div class="msg">${BD.esc(a.message)}</div>
        ${a.since ? `<div class="when">Since ${BD.esc(BD.fmtTime(a.since))} · rule ${BD.esc(a.rule)}</div>` : `<div class="when">rule ${BD.esc(a.rule)}</div>`}</div>
        <div>${BD.badge(a.severity)}</div></li>`;
    }).join("")}</ul>` : BD.empty("No active alert.", "bi-shield-check");
  }
  function renderEvents() {
    const type = $("type").value;
    const list = events.filter((e) => !type || e.type === type);
    $("events").innerHTML = list.length ? list.map((e) => `<tr>
      <td>${BD.esc(BD.fmtTime(e.time))}</td><td>${BD.badge(e.severity)}</td>
      <td>${e.device ? `<a href="/devices/${encodeURIComponent(e.device)}">${BD.esc(e.device)}</a>` : "—"}</td>
      <td>${e.interface ? `<a href="${BD.ifUrl(e.device, e.interface)}">${BD.esc(e.interface)}</a>` : "—"}</td>
      <td>${BD.esc(e.message)}</td></tr>`).join("")
      : `<tr><td colspan="5">${BD.empty("No event in this period.")}</td></tr>`;
  }

  let range;
  async function load(params) {
    try {
      const d = await BD.api("/api/alerts", { ...(params || range.params()), device: $("device").value });
      BD.showFreshness(d.freshness);
      BD.setAlertCount(d.counts);
      const c = d.counts;
      const card = (sev, label, n) => `<div class="kpi ${n && sev !== "info" ? (sev === "critical" ? "alert-crit" : "alert-warn") : ""}">
        <div class="label"><i class="bi ${BD.severityIcon(sev)}"></i>${label}</div><div class="value">${n}</div><div class="hint">active now</div></div>`;
      $("counts").innerHTML = card("critical", "Critical", c.critical) + card("warning", "Warning", c.warning) + card("info", "Info", c.info);
      alerts = d.alerts; events = d.events;
      $("evSub").textContent = `${d.period.description} · ${events.length} events (max 500 shown)`;
      renderActive(); renderEvents();
    } catch (err) { $("active").innerHTML = BD.errorBox(err); }
  }
  $("sev").addEventListener("change", renderActive);
  $("type").addEventListener("change", renderEvents);
  $("device").addEventListener("change", () => load());
  range = BD.rangeControl($("range"), load, { default: "7d" });
  BD.onRefresh(() => load());
})();
