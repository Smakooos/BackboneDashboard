/* Interfaces page: searchable, filterable, sortable table */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let rows = [];
  const params = new URLSearchParams(window.location.search);
  ["device", "status", "kind", "search"].forEach((k) => { if (params.get(k)) $(k).value = params.get(k); });

  function matches(r) {
    const q = $("search").value.trim().toLowerCase();
    const dev = $("device").value, st = $("status").value, kind = $("kind").value;
    if (q && ![r.device, r.interface, r.peer || "", r.status].some((v) => v.toLowerCase().includes(q))) return false;
    if (dev && r.device !== dev) return false;
    if (st === "stale" ? !r.stale : st && (r.category !== st || r.stale)) return false;
    if (kind === "cabled" && !r.cabled) return false;
    if (kind === "physical" && r.virtual) return false;
    if (kind === "logical" && !r.virtual) return false;
    if (kind === "traffic" && !((r.in_mbps || 0) > 0 || (r.out_mbps || 0) > 0)) return false;
    if (kind === "unknown" && r.rate_known) return false;
    return true;
  }

  const level = (r) => (r.traffic_level === "n/a" ? '<span class="muted">—</span>'
    : r.traffic_level === "unknown" ? BD.badge("UNKNOWN", { label: "Unknown" })
    : BD.badge(r.traffic_level, { label: `${r.traffic_level[0].toUpperCase()}${r.traffic_level.slice(1)}${r.utilization_pct !== null ? ` · ${r.utilization_pct.toFixed(1)}%` : ""}` }));

  const table = BD.sortable($("table"), () => rows.filter(matches), (list) => {
    $("countNote").textContent = `${list.length} of ${rows.length} interfaces`;
    $("body").innerHTML = list.length ? list.map((r) => `
      <tr class="clickable ${r.stale ? "is-stale" : ""}" data-href="${BD.ifUrl(r.device, r.interface)}">
        <td class="name"><a href="/devices/${encodeURIComponent(r.device)}">${BD.esc(r.device)}</a></td>
        <td class="name">${BD.esc(r.interface)} ${r.virtual ? '<span class="tag">logical</span>' : ""}</td>
        <td>${BD.badge(r.status, { stale: r.stale })}</td>
        <td>${r.peer ? BD.esc(r.peer) : '<span class="muted">—</span>'}</td>
        <td class="num">${BD.fmtRate(r.in_mbps)}</td><td class="num">${BD.fmtRate(r.out_mbps)}</td>
        <td>${level(r)}</td><td>${BD.esc(BD.fmtTime(r.last_update))}</td></tr>`).join("")
      : `<tr><td colspan="8">${BD.empty("No interface matches these filters.", "bi-funnel")}</td></tr>`;
  });

  ["search", "device", "status", "kind"].forEach((id) => $(id).addEventListener("input", () => {
    const url = new URL(window.location.href);
    ["search", "device", "status", "kind"].forEach((k) => ($(k).value ? url.searchParams.set(k, $(k).value) : url.searchParams.delete(k)));
    window.history.replaceState(null, "", url);
    table.apply();
  }));
  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (row && !e.target.closest("a")) window.location.href = row.dataset.href;
  });

  BD.onRefresh(async () => {
    try {
      const data = await BD.api("/api/interfaces");
      rows = data.interfaces;
      table.apply();
    } catch (err) { $("body").innerHTML = `<tr><td colspan="8">${BD.errorBox(err)}</td></tr>`; }
  });
})();
