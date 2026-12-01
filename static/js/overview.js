/* Overview page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);

  function kpi(label, icon, value, hint, cls = "") {
    return `<div class="kpi ${cls}"><div class="label"><i class="bi ${icon}"></i>${label}</div>
      <div class="value">${value}</div><div class="hint">${hint || ""}</div></div>`;
  }
  const rateValue = (mbps) => {
    const s = BD.fmtRate(mbps);
    const [n, u] = s.split(" ");
    return u ? `${n}<small>${u}</small>` : s;
  };

  function renderKpis(data) {
    const k = data.kpis, f = data.freshness;
    const at = f.has_data ? `at last poll ${BD.fmtTime(f.last_poll, false).slice(11)}` : "no data";
    const staleIf = k.interfaces_stale ? `${k.interfaces_stale} on unreachable devices (last known)` : "on reachable devices";
    $("kpis").innerHTML = [
      kpi("Monitored devices", "bi-hdd-network", k.devices_total, "Routers in the inventory"),
      kpi("Devices reachable", "bi-check2-circle", k.devices_reachable, `Answered SNMP ${at}`),
      kpi("Devices unreachable", "bi-x-octagon", k.devices_unreachable + k.devices_no_data,
          k.devices_no_data ? `${k.devices_no_data} never polled` : `No SNMP answer ${at}`,
          k.devices_unreachable + k.devices_no_data ? "alert-crit" : ""),
      kpi("Monitored interfaces", "bi-ethernet", k.interfaces_total, `${k.interfaces_monitored_live} live · ${k.interfaces_stale} last known`),
      kpi("Interfaces up", "bi-arrow-up-circle", k.interfaces_up, staleIf),
      kpi("Interfaces down", "bi-arrow-down-circle", k.interfaces_down,
          k.cabled_ports_down ? `${k.cabled_ports_down} are cabled links` : "None of them is a cabled link",
          k.cabled_ports_down ? "alert-crit" : ""),
      kpi("Avg inbound", "bi-box-arrow-in-down", rateValue(k.avg_in_mbps),
          `Per active physical interface (n=${k.avg_sample_size})`),
      kpi("Avg outbound", "bi-box-arrow-up", rateValue(k.avg_out_mbps),
          `Per active physical interface (n=${k.avg_sample_size})`),
    ].join("");
  }

  function renderAlerts(data) {
    const c = data.alert_counts;
    $("alertSummary").textContent = `${c.critical} critical · ${c.warning} warning · ${c.info} info`;
    if (!data.alerts.length) {
      $("alertsList").innerHTML = BD.empty("No active alerts.", "bi-shield-check");
      return;
    }
    $("alertsList").innerHTML = `<ul class="alert-list">${data.alerts.map((a) => `
      <li class="alert-item ${a.severity}">
        <span class="ico"><i class="bi ${BD.severityIcon(a.severity)}"></i></span>
        <div><div class="title">${BD.esc(a.title)}</div><div class="msg">${BD.esc(a.message)}</div>
        ${a.since ? `<div class="when">Since ${BD.esc(BD.fmtTime(a.since))}</div>` : ""}</div>
      </li>`).join("")}</ul>`;
  }

  function renderDevices(data) {
    $("devicesSub").textContent = `Reachability source: ${data.reachability_source}`;
    $("devicesBody").innerHTML = data.devices.map((d) => {
      const stale = d.values_are_last_known;
      return `<tr class="clickable ${stale ? "is-stale" : ""}" data-href="/devices/${encodeURIComponent(d.device)}">
        <td class="name">${BD.esc(d.device)}<div class="small-note">${BD.esc(d.role)}</div></td>
        <td class="mono">${BD.esc(d.ip)}</td>
        <td>${BD.badge(d.status)}</td>
        <td class="num">${d.interfaces}</td>
        <td class="num">${d.interfaces_up}</td>
        <td class="num">${d.interfaces_down}</td>
        <td class="num">${BD.fmtRate(d.in_mbps)}</td>
        <td class="num">${BD.fmtRate(d.out_mbps)}</td>
        <td>${BD.esc(BD.fmtTime(d.last_seen))}${stale ? ' <span class="tag">values last known</span>' : ""}</td>
      </tr>`;
    }).join("");
  }

  async function loadOverview() {
    try {
      const data = await BD.api("/api/overview");
      BD.showFreshness(data.freshness);
      BD.setAlertCount(data.alert_counts);
      renderKpis(data);
      const o = data.overall;
      $("overallStatus").innerHTML = BD.badge({ ok: "normal", warning: "warning", critical: "critical" }[o.level] || "NO_DATA",
        { label: `Network: ${o.label}${o.is_fresh ? "" : " (last known)"}` });
      BD.renderTopology($("topology"), data.topology, data.devices);
      $("topologySource").textContent = `Links: ${data.topology.source}. Status from SNMP ifOperStatus of the router-side ports; servers, switch and NAT are not polled.`;
      renderAlerts(data);
      renderDevices(data);
    } catch (err) {
      $("kpis").innerHTML = `<div class="panel" style="grid-column:1/-1">${BD.errorBox(err)}</div>`;
    }
  }

  let range;
  async function loadTraffic(params) {
    const box = $("trafficMultiples");
    try {
      const names = Array.from(document.querySelectorAll("[data-device-name]")).map((e) => e.dataset.deviceName);
      const data = await BD.api("/api/traffic", params || range.params());
      $("trafficPeriod").innerHTML = `<span class="period-note"><i class="bi bi-calendar3"></i>${BD.esc(data.period.description)} · ${data.bucket || ""} buckets (averages; peak in tooltip) · gaps = no data collected</span>`;
      if (!data.series.length) { box.innerHTML = BD.empty("No traffic data for this period."); return; }
      const labels = BD.bucketLabels(data.buckets, data.bucket_seconds);
      const max = BD.maxOf(data.series);
      if (box.children.length !== data.series.length || names.join() !== data.series.map((s) => s.key).join()) {
        box.innerHTML = data.series.map((s) => `<div class="multiple" data-device-name="${BD.esc(s.key)}">
          <div class="multiple-head"><strong><a href="/devices/${encodeURIComponent(s.key)}">${BD.esc(s.key)}</a></strong><span class="small-note" data-peak></span></div>
          <div class="chart-box"><canvas aria-label="Traffic for ${BD.esc(s.key)}"></canvas></div></div>`).join("");
      }
      data.series.forEach((s, i) => {
        const cell = box.children[i];
        const peak = Math.max(...[...s.in_max, ...s.out_max].filter((v) => v !== null), -1);
        cell.querySelector("[data-peak]").textContent = peak >= 0 ? `peak ${BD.fmtRate(peak)}` : "no data in period";
        BD.trafficChart(cell.querySelector("canvas"), labels, s, { legend: false, suggestedMax: max, maxTicks: 6 });
      });
    } catch (err) {
      box.innerHTML = BD.errorBox(err);
    }
  }

  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (row && !e.target.closest("a")) window.location.href = row.dataset.href;
  });

  range = BD.rangeControl($("trafficRange"), loadTraffic, { default: "1h" });
  BD.onRefresh(loadOverview);
  BD.onRefresh(() => loadTraffic());
})();
