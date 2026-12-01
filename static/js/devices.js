/* Devices page */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);

  function splitBar(d) {
    const total = d.interfaces || 1;
    const seg = (n, cls) => (n ? `<span class="${cls}" style="width:${(100 * n) / total}%"></span>` : "");
    return `<div class="bar-split" title="${d.interfaces_up} up · ${d.interfaces_down} down · ${d.interfaces_admin_down} admin down · ${d.interfaces_other} other">
      ${seg(d.interfaces_up, "up")}${seg(d.interfaces_down, "down")}${seg(d.interfaces_admin_down, "admin")}${seg(d.interfaces_other, "other")}</div>`;
  }

  async function loadCards() {
    try {
      const data = await BD.api("/api/overview");
      $("deviceCards").innerHTML = data.devices.map((d) => `
        <a class="panel device-card" href="/devices/${encodeURIComponent(d.device)}">
          <div class="top"><div><h3>${BD.esc(d.device)}</h3><div class="meta"><span class="mono">${BD.esc(d.ip)}</span> · ${BD.esc(d.role)}</div></div>
          ${BD.badge(d.status)}</div>
          <div class="stats">
            <div class="stat"><div class="k">Interfaces</div><div class="v">${d.interfaces}</div></div>
            <div class="stat"><div class="k">Up</div><div class="v">${d.interfaces_up}</div></div>
            <div class="stat"><div class="k">Down</div><div class="v">${d.interfaces_down}</div></div>
            <div class="stat"><div class="k">Inbound</div><div class="v">${BD.fmtRate(d.in_mbps)}</div></div>
            <div class="stat"><div class="k">Outbound</div><div class="v">${BD.fmtRate(d.out_mbps)}</div></div>
            <div class="stat"><div class="k">Cabled down</div><div class="v">${d.cabled_ports_down}</div></div>
          </div>
          ${splitBar(d)}
          <div class="small-note mt-2">Last successful poll ${BD.esc(BD.fmtTime(d.last_seen))}${d.values_are_last_known ? " · values last known" : ""}</div>
        </a>`).join("");
    } catch (err) { $("deviceCards").innerHTML = `<div class="panel">${BD.errorBox(err)}</div>`; }
  }

  let rows = [];
  const table = BD.sortable($("availTable"), () => rows, (list) => {
    $("availBody").innerHTML = list.length ? list.map((d) => `<tr class="clickable" data-href="/devices/${encodeURIComponent(d.device)}">
      <td class="name">${BD.esc(d.device)}</td>
      <td class="num">${BD.fmtPct(d.availability_pct, 2)}</td>
      <td class="num">${BD.fmtInt(d.reachable_cycles)} / ${BD.fmtInt(d.cycles)}</td>
      <td class="num">${BD.fmtRate(d.in_avg)}</td><td class="num">${BD.fmtRate(d.in_max)}</td>
      <td class="num">${BD.fmtRate(d.out_avg)}</td><td class="num">${BD.fmtRate(d.out_max)}</td>
      <td class="num">${BD.fmtRate(d.in_p95)}</td><td class="num">${BD.fmtRate(d.out_p95)}</td></tr>`).join("")
      : `<tr><td colspan="9">${BD.empty("No data in this period.")}</td></tr>`;
  });

  let range;
  async function loadStats(params) {
    try {
      const data = await BD.api("/api/analytics", params || range.params());
      rows = data.devices;
      const c = data.coverage;
      $("periodNote").innerHTML = `<span class="period-note"><i class="bi bi-calendar3"></i>${BD.esc(data.period.description)}</span>`;
      $("availSub").textContent = `${BD.fmtInt(c.cycles)} cycles · coverage ${BD.fmtPct(c.coverage_pct)} · source: ${data.reachability_source}`;
      table.apply();
    } catch (err) { $("availBody").innerHTML = `<tr><td colspan="9">${BD.errorBox(err)}</td></tr>`; }
  }

  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (row) window.location.href = row.dataset.href;
  });
  range = BD.rangeControl($("range"), loadStats, { default: "24h" });
  BD.onRefresh(loadCards);
  BD.onRefresh(() => loadStats());
})();
