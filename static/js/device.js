/* Device detail page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const device = document.body.dataset.device;
  let rows = [];

  const kpi = (label, value, hint) => `<div class="kpi"><div class="label">${label}</div><div class="value" style="font-size:22px">${value}</div><div class="hint">${hint || ""}</div></div>`;

  function infoRow(k, v) { return `<dt>${k}</dt><dd>${v}</dd>`; }

  const table = BD.sortable($("ifTable"), () => {
    const f = $("ifFilter").value;
    return rows.filter((r) => !f || (f === "up" && r.category === "up") || (f === "down" && r.category === "down")
      || (f === "cabled" && r.cabled) || (f === "physical" && !r.virtual));
  }, (list) => {
    $("ifBody").innerHTML = list.length ? list.map((r) => `
      <tr class="clickable ${r.stale ? "is-stale" : ""}" data-href="${BD.ifUrl(r.device, r.interface)}">
        <td class="name">${BD.esc(r.interface)} ${r.virtual ? '<span class="tag">logical</span>' : ""}</td>
        <td>${BD.badge(r.status, { stale: r.stale })}</td>
        <td>${r.peer ? BD.esc(r.peer) : '<span class="muted">Not cabled</span>'}</td>
        <td class="num">${BD.fmtRate(r.in_mbps)}</td><td class="num">${BD.fmtRate(r.out_mbps)}</td>
        <td class="num">${BD.fmtPct(r.uptime_pct)}</td>
        <td class="num">${BD.fmtRate(r.in_max)}</td><td class="num">${BD.fmtRate(r.out_max)}</td>
        <td>${BD.esc(BD.fmtTime(r.last_update))}</td></tr>`).join("")
      : `<tr><td colspan="9">${BD.empty("No interface matches the filter.")}</td></tr>`;
  });
  $("ifFilter").addEventListener("change", () => table.apply());

  let range;
  async function load(params) {
    params = params || range.params();
    $("pdfLink").href = `/reports/download?${new URLSearchParams({ ...params, device })}`;
    $("csvLink").href = `/export/metrics.csv?${new URLSearchParams({ ...params, device })}`;
    try {
      const d = await BD.api(`/api/devices/${encodeURIComponent(device)}`, params);
      const s = d.device, p = d.period_stats;
      $("statusBadge").innerHTML = BD.badge(s.status);
      $("info").innerHTML = [
        infoRow("Name", BD.esc(s.device)), infoRow("Management IP", `<span class="mono">${BD.esc(s.ip)}</span>`),
        infoRow("Role", BD.esc(s.role || "—")), infoRow("Platform", BD.esc(s.model || "—")),
        infoRow("SNMP availability", `${BD.badge(s.status)} <span class="small-note">at last cycle</span>`),
        infoRow("Last successful poll", BD.esc(BD.fmtTime(s.last_seen))),
        s.unreachable_since ? infoRow("Unreachable since", BD.esc(BD.fmtTime(s.unreachable_since))) : "",
        infoRow("sysName", s.sys_name ? BD.esc(s.sys_name) : '<span class="muted">not collected yet (new collector field)</span>'),
        infoRow("sysUpTime", s.sys_uptime_s ? BD.fmtDuration(s.sys_uptime_s) : '<span class="muted">not collected yet</span>'),
        s.last_error ? infoRow("Last SNMP error", BD.esc(s.last_error)) : "",
        infoRow("Interfaces", `${s.interfaces} (${s.interfaces_up} up, ${s.interfaces_down} down, ${s.interfaces_admin_down} admin down)`),
      ].join("");

      $("alerts").innerHTML = d.alerts.length ? `<ul class="alert-list">${d.alerts.map((a) => `
        <li class="alert-item ${a.severity}"><span class="ico"><i class="bi ${BD.severityIcon(a.severity)}"></i></span>
        <div><div class="title">${BD.esc(a.title)}</div><div class="msg">${BD.esc(a.message)}</div></div></li>`).join("")}</ul>`
        : BD.empty("No active alert for this device.", "bi-shield-check");

      $("periodKpis").innerHTML = [
        kpi("SNMP availability", BD.fmtPct(p.availability_pct, 2), `${BD.fmtInt(p.reachable_cycles)} / ${BD.fmtInt(p.cycles)} cycles`),
        kpi("Average in / out", `${BD.fmtRate(p.in_avg)} <small>/</small> ${BD.fmtRate(p.out_avg)}`, `${BD.fmtInt(p.in_samples)} samples`),
        kpi("Peak inbound", BD.fmtRate(p.in_max), p.in_peak_at ? `at ${BD.fmtTime(p.in_peak_at)}` : ""),
        kpi("Peak outbound", BD.fmtRate(p.out_max), p.out_peak_at ? `at ${BD.fmtTime(p.out_peak_at)}` : ""),
      ].join("");
      $("periodNote").innerHTML = `<span class="period-note"><i class="bi bi-calendar3"></i>${BD.esc(d.period.description)} · lines = bucket averages (peak in tooltip) · gaps = no data</span>`;

      const serie = d.series.series[0];
      if (serie) BD.trafficChart($("trafficChart"), BD.bucketLabels(d.series.buckets, d.series.bucket_seconds), serie);

      const stats = Object.fromEntries(d.interface_stats.map((x) => [x.interface, x]));
      rows = d.interfaces.map((r) => ({ ...r, uptime_pct: stats[r.interface]?.uptime_pct ?? null,
        in_max: stats[r.interface]?.in_max ?? null, out_max: stats[r.interface]?.out_max ?? null }));
      $("ifSub").textContent = `${rows.length} interfaces · "Up in period" = share of samples with ifOperStatus up`;
      table.apply();

      $("events").innerHTML = d.events.length ? d.events.map((e) => `<tr><td>${BD.esc(BD.fmtTime(e.time))}</td>
        <td>${BD.badge(e.severity)}</td><td>${BD.esc(e.interface || "—")}</td><td>${BD.esc(e.message)}</td></tr>`).join("")
        : `<tr><td colspan="4">${BD.empty("No status change in this period.")}</td></tr>`;
    } catch (err) {
      $("info").innerHTML = BD.errorBox(err);
    }
  }

  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (row) window.location.href = row.dataset.href;
  });
  range = BD.rangeControl($("range"), load, { default: "24h" });
  BD.onRefresh(() => load());
})();
