/* Interface detail page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const device = document.body.dataset.device, name = document.body.dataset.interface;
  const kpi = (label, value, hint) => `<div class="kpi"><div class="label">${label}</div><div class="value" style="font-size:22px">${value}</div><div class="hint">${hint || ""}</div></div>`;
  const row = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;

  let range;
  async function load(params) {
    params = params || range.params();
    $("csvLink").href = `/export/metrics.csv?${new URLSearchParams({ ...params, device, interface: name })}`;
    try {
      const d = await BD.api("/api/interface", { ...params, device, interface: name });
      const r = d.interface || {}, st = d.state || {}, s = d.stats;
      $("statusBadge").innerHTML = BD.badge(r.status, { stale: r.stale });
      $("info").innerHTML = [
        row("Device", `<a href="/devices/${encodeURIComponent(device)}">${BD.esc(device)}</a> <span class="mono small-note">${BD.esc(d.device?.ip || "")}</span>`),
        row("Interface (ifDescr)", BD.esc(name)),
        row("Type", r.virtual ? "Logical (excluded from throughput sums)" : "Physical"),
        row("Operational status", BD.badge(r.status, { stale: r.stale })),
        row("Connected to", r.peer ? `${BD.esc(r.peer)} <span class="small-note">(GNS3 topology)</span>` : '<span class="muted">Not cabled in the GNS3 topology</span>'),
        row("Inbound / outbound", `${BD.fmtRate(r.in_mbps)} / ${BD.fmtRate(r.out_mbps)}${r.rate_known ? "" : ' <span class="tag">rate unknown</span>'}`),
        row("Interface speed", r.speed_mbps ? `${r.speed_mbps} Mbps (ifHighSpeed)` : '<span class="muted">Not reported — absolute thresholds apply</span>'),
        r.utilization_pct !== null && r.utilization_pct !== undefined ? row("Utilization", BD.fmtPct(r.utilization_pct, 2)) : "",
        st.if_index ? row("ifIndex", BD.esc(st.if_index)) : "",
        st.rate_note && st.rate_note !== "ok" ? row("Rate note", BD.esc(st.rate_note)) : "",
        row("Last update", BD.esc(BD.fmtTime(r.last_update))),
      ].join("");
      $("alerts").innerHTML = d.alerts.length ? `<ul class="alert-list">${d.alerts.map((a) => `
        <li class="alert-item ${a.severity}"><span class="ico"><i class="bi ${BD.severityIcon(a.severity)}"></i></span>
        <div><div class="title">${BD.esc(a.title)}</div><div class="msg">${BD.esc(a.message)}</div></div></li>`).join("")}</ul>`
        : BD.empty("No warning for this interface.", "bi-shield-check");
      $("stats").innerHTML = s ? [
        kpi("Up in period", BD.fmtPct(s.uptime_pct, 2), `${BD.fmtInt(s.samples)} samples`),
        kpi("Average in / out", `${BD.fmtRate(s.in_avg)} <small>/</small> ${BD.fmtRate(s.out_avg)}`, ""),
        kpi("Peak in / out", `${BD.fmtRate(s.in_max)} <small>/</small> ${BD.fmtRate(s.out_max)}`, ""),
        kpi("Known rates", BD.fmtPct(s.known_rate_pct), "Samples with a valid rate"),
      ].join("") : `<div class="kpi" style="grid-column:1/-1">${BD.empty("No sample in this period.")}</div>`;
      $("periodNote").innerHTML = `<span class="period-note"><i class="bi bi-calendar3"></i>${BD.esc(d.period.description)} · lines = bucket averages (peak in tooltip) · gaps = no data</span>`;
      const serie = d.series.series[0];
      if (serie) BD.trafficChart($("chart"), BD.bucketLabels(d.series.buckets, d.series.bucket_seconds), serie);
      $("events").innerHTML = d.events.length ? d.events.map((e) => `<tr><td>${BD.esc(BD.fmtTime(e.time))}</td><td>${BD.badge(e.severity)}</td><td>${BD.esc(e.message)}</td></tr>`).join("")
        : `<tr><td colspan="3">${BD.empty("No status change in this period.")}</td></tr>`;
    } catch (err) { $("info").innerHTML = BD.errorBox(err); }
  }
  range = BD.rangeControl($("range"), load, { default: "24h" });
  BD.onRefresh(() => load());
})();
