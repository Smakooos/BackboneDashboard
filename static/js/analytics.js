/* Analytics page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const kpi = (label, value, hint) => `<div class="kpi"><div class="label">${label}</div><div class="value">${value}</div><div class="hint">${hint || ""}</div></div>`;
  let devices = [], interfaces = [];

  const devTable = BD.sortable($("devTable"), () => devices, (list) => {
    $("devBody").innerHTML = list.map((d) => `<tr class="clickable" data-href="/devices/${encodeURIComponent(d.device)}">
      <td class="name">${BD.esc(d.device)}</td><td class="num">${BD.fmtPct(d.availability_pct, 2)}</td>
      <td class="num">${BD.fmtRate(d.in_avg)}</td><td class="num">${BD.fmtRate(d.in_min)}</td><td class="num">${BD.fmtRate(d.in_max)}</td><td class="num">${BD.fmtRate(d.in_p95)}</td>
      <td class="num">${BD.fmtRate(d.out_avg)}</td><td class="num">${BD.fmtRate(d.out_min)}</td><td class="num">${BD.fmtRate(d.out_max)}</td><td class="num">${BD.fmtRate(d.out_p95)}</td>
      <td>${BD.esc(BD.fmtTime(d.in_peak_at))}</td></tr>`).join("") || `<tr><td colspan="11">${BD.empty("No data.")}</td></tr>`;
  });
  const ifTable = BD.sortable($("ifTable"), () => {
    const q = $("ifSearch").value.toLowerCase();
    return interfaces.filter((r) => !q || `${r.device} ${r.interface}`.toLowerCase().includes(q));
  }, (list) => {
    $("ifBody").innerHTML = list.map((r) => `<tr class="clickable" data-href="${BD.ifUrl(r.device, r.interface)}">
      <td class="name">${BD.esc(r.device)}</td><td class="name">${BD.esc(r.interface)} ${r.virtual ? '<span class="tag">logical</span>' : ""}${r.cabled ? ' <span class="tag red">cabled</span>' : ""}</td>
      <td class="num">${BD.fmtPct(r.uptime_pct)}</td><td class="num">${BD.fmtInt(r.samples)}</td><td class="num">${BD.fmtPct(r.known_rate_pct)}</td>
      <td class="num">${BD.fmtRate(r.in_avg)}</td><td class="num">${BD.fmtRate(r.in_max)}</td>
      <td class="num">${BD.fmtRate(r.out_avg)}</td><td class="num">${BD.fmtRate(r.out_max)}</td></tr>`).join("")
      || `<tr><td colspan="9">${BD.empty("No interface data in this period.")}</td></tr>`;
  });
  $("ifSearch").addEventListener("input", () => ifTable.apply());

  function renderEvolution(series) {
    const box = $("evolution");
    const labels = BD.bucketLabels(series.buckets, series.bucket_seconds);
    $("evoSub").textContent = `${series.measure || ""} · ${series.bucket || ""} buckets (avg; tooltip shows peak) · gaps = no data`;
    if (!series.series.length) { box.innerHTML = BD.empty("No data in this period."); return; }
    const max = BD.maxOf(series.series);
    if (series.series.length === 1) {
      box.innerHTML = `<div class="panel-body"><div class="chart-box tall"><canvas></canvas></div></div>`;
      BD.trafficChart(box.querySelector("canvas"), labels, series.series[0], { legend: false });
      return;
    }
    box.innerHTML = `<div class="multiples">${series.series.map((s) => `<div class="multiple">
      <div class="multiple-head"><strong>${BD.esc(s.key)}</strong></div><div class="chart-box"><canvas></canvas></div></div>`).join("")}</div>`;
    box.querySelectorAll("canvas").forEach((c, i) => BD.trafficChart(c, labels, series.series[i], { legend: false, suggestedMax: max, maxTicks: 6 }));
  }

  let range;
  async function load(params) {
    params = { ...(params || range.params()), device: $("device").value };
    $("csvLink").href = `/export/metrics.csv?${new URLSearchParams(params)}`;
    try {
      const d = await BD.api("/api/analytics", params);
      const c = d.coverage;
      $("periodNote").innerHTML = `<i class="bi bi-calendar3"></i>${BD.esc(d.period.description)}`;
      $("coverage").innerHTML = [
        kpi("Collection cycles", BD.fmtInt(c.cycles), c.median_interval_s ? `Median interval ${c.median_interval_s}s` : "No cycle in period"),
        kpi("Data coverage", BD.fmtPct(c.coverage_pct), c.expected_cycles ? `of ~${BD.fmtInt(c.expected_cycles)} expected cycles` : ""),
        kpi("Collection gaps", BD.fmtInt(c.gaps.length), `${BD.fmtDuration(c.gap_seconds_total)} without data`),
        kpi("Data span", c.first ? BD.fmtTime(c.first, false).slice(5) : "—", c.last ? `to ${BD.fmtTime(c.last, false).slice(5)}` : ""),
      ].join("");
      devices = d.devices;
      $("devSub").textContent = `Availability source: ${d.reachability_source}`;
      devTable.apply();
      const names = devices.map((x) => x.device);
      BD.barChart($("compareAvg"), names, devices.map((x) => x.in_avg), devices.map((x) => x.out_avg));
      BD.barChart($("comparePeak"), names, devices.map((x) => x.in_max), devices.map((x) => x.out_max));
      interfaces = d.interfaces;
      ifTable.apply();
      const top = interfaces.filter((r) => !r.virtual && (r.in_max || r.out_max))
        .sort((a, b) => Math.max(b.in_max || 0, b.out_max || 0) - Math.max(a.in_max || 0, a.out_max || 0)).slice(0, 10);
      BD.barChart($("topIf"), top.map((r) => `${r.device} ${r.interface.replace("FastEthernet", "Fa")}`),
        top.map((r) => r.in_max), top.map((r) => r.out_max), { horizontal: true, inLabel: "Peak in", outLabel: "Peak out" });
      $("gapSub").textContent = `Pauses longer than ${BD.fmtDuration(c.gap_threshold_s)} between cycles`;
      $("gaps").innerHTML = c.gaps.length ? c.gaps.map((g) => `<tr><td>${BD.esc(BD.fmtTime(g.start))}</td><td>${BD.esc(BD.fmtTime(g.end))}</td><td class="num">${BD.fmtDuration(g.seconds)}</td></tr>`).join("")
        : `<tr><td colspan="3">${BD.empty("No collection gap in this period.", "bi-check2")}</td></tr>`;
      renderEvolution(d.series);
    } catch (err) {
      $("coverage").innerHTML = `<div class="panel" style="grid-column:1/-1">${BD.errorBox(err)}</div>`;
    }
  }

  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (row) window.location.href = row.dataset.href;
  });
  const p = new URLSearchParams(window.location.search);
  if (p.get("device")) $("device").value = p.get("device");
  $("device").addEventListener("change", () => {
    const url = new URL(window.location.href);
    $("device").value ? url.searchParams.set("device", $("device").value) : url.searchParams.delete("device");
    window.history.replaceState(null, "", url);
    load();
  });
  range = BD.rangeControl($("range"), load, { default: "24h" });
  BD.onRefresh(() => load());
})();
