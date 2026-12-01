/* SVG topology drawn from config/monitoring.json (copied from the GNS3 project).
   Node positions are the GNS3 canvas coordinates; link colours come from the
   SNMP status of the router-side interfaces (nothing is assumed). */
(function () {
  "use strict";
  const W = 760, H = 470, PAD = 58;
  const SIZE = { router: [122, 54], server: [92, 32], switch: [92, 32], nat: [76, 30], cloud: [84, 30] };
  const STATUS_COLOR = { REACHABLE: "#18864B", UNREACHABLE: "#D0021B", NO_DATA: "#9A9A9A" };
  
  function project(nodes) {
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const sx = (W - 2 * PAD) / Math.max(1, maxX - minX), sy = (H - 2 * PAD) / Math.max(1, maxY - minY);
    const pos = {};
    nodes.forEach((n) => { pos[n.id] = [PAD + (n.x - minX) * sx, PAD + (n.y - minY) * sy]; });
    return pos;
  }

  function endText(e) {
    const status = e.status ? ` · ${e.status}` : "";
    const rate = e.in_mbps !== undefined && e.in_mbps !== null
      ? ` · in ${BD.fmtRate(e.in_mbps)} / out ${BD.fmtRate(e.out_mbps)}` : "";
    return `<strong>${BD.esc(e.node)}</strong> ${BD.esc(e.port)}${BD.esc(status)}${rate}`;
  }

  BD.renderTopology = function (container, topo, devices) {
    if (!topo || !topo.nodes || !topo.nodes.length) {
      container.innerHTML = BD.empty("No topology configured (config/monitoring.json → topology).", "bi-diagram-3");
      return;
    }
    const ips = Object.fromEntries((devices || []).map((d) => [d.device, d.ip]));
    const pos = project(topo.nodes);
    const parts = [`<svg class="topology" viewBox="0 0 ${W} ${H}" role="img" aria-label="Network topology">`];

    topo.links.forEach((l, i) => {
      const [x1, y1] = pos[l.a.node] || [0, 0], [x2, y2] = pos[l.b.node] || [0, 0];
      parts.push(`<line class="link ${l.state}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`);
      parts.push(`<line class="link-hit" data-link="${i}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`);
    });
    topo.nodes.forEach((n) => {
      const [cx, cy] = pos[n.id];
      const [w, h] = SIZE[n.type] || [80, 32];
      const isRouter = n.type === "router";
      const stroke = isRouter ? (STATUS_COLOR[n.status] || "#9A9A9A") : "#CFCFCF";
      const cls = n.monitored ? "node" : "node unmonitored";
      const href = n.monitored ? ` data-href="/devices/${encodeURIComponent(n.id)}"` : "";
      parts.push(`<g class="${cls}" data-node="${BD.esc(n.id)}"${href} tabindex="${n.monitored ? 0 : -1}">`);
      parts.push(`<rect class="node-shape" x="${cx - w / 2}" y="${cy - h / 2}" width="${w}" height="${h}" rx="8"
        fill="${isRouter ? "#fff" : "#FAFAFA"}" stroke="${stroke}" stroke-width="${isRouter ? 2.5 : 1.2}"/>`);
      if (isRouter) {
        parts.push(`<rect x="${cx - w / 2}" y="${cy - h / 2}" width="5" height="${h}" rx="2" fill="${stroke}"/>`);
        parts.push(`<text class="node-label" x="${cx + 3}" y="${cy - 1}" text-anchor="middle">${BD.esc(n.id)}</text>`);
        parts.push(`<text class="node-sub" x="${cx + 3}" y="${cy + 16}" text-anchor="middle">${BD.esc(ips[n.id] || "")}</text>`);
      } else {
        parts.push(`<text class="node-sub" x="${cx}" y="${cy + 4}" text-anchor="middle" style="font-size:12px;fill:#3A3A3A;font-weight:600">${BD.esc(n.id)}</text>`);
      }
      parts.push("</g>");
    });
    parts.push("</svg>");
    container.innerHTML = parts.join("");

    // Tooltips + navigation
    let tip = document.querySelector(".topo-tip");
    if (!tip) { tip = document.createElement("div"); tip.className = "topo-tip d-none"; document.body.appendChild(tip); }
    const svg = container.querySelector("svg");
    const nodeTip = (id) => {
      const n = topo.nodes.find((x) => x.id === id);
      if (!n) return "";
      if (!n.monitored) return `<strong>${BD.esc(id)}</strong> (${BD.esc(n.type)})<br>Not monitored by SNMP`;
      const label = { REACHABLE: "Reachable", UNREACHABLE: "Unreachable", NO_DATA: "No data" }[n.status] || n.status;
      return `<strong>${BD.esc(id)}</strong> · ${BD.esc(ips[id] || "")}<br>SNMP: ${BD.esc(label)} (at last poll)<br><em>Click for details</em>`;
    };
    svg.addEventListener("mousemove", (e) => {
      const link = e.target.closest("[data-link]");
      const node = e.target.closest("[data-node]");
      let html = "";
      if (link) {
        const l = topo.links[+link.dataset.link];
        const state = { up: "Both monitored ends up", down: "At least one end down", unknown: "Status unknown (unreachable / not polled)" }[l.state];
        html = `${endText(l.a)}<br>↔ ${endText(l.b)}<br><em>${state}</em>`;
      } else if (node) {
        html = nodeTip(node.dataset.node);
      }
      if (!html) { tip.classList.add("d-none"); return; }
      tip.innerHTML = html;
      tip.classList.remove("d-none");
      tip.style.left = `${Math.min(e.clientX + 14, window.innerWidth - 290)}px`;
      tip.style.top = `${e.clientY + 14}px`;
    });
    svg.addEventListener("mouseleave", () => tip.classList.add("d-none"));
    svg.addEventListener("click", (e) => {
      const node = e.target.closest("[data-href]");
      if (node) window.location.href = node.dataset.href;
    });
    svg.addEventListener("keydown", (e) => {
      const node = e.target.closest("[data-href]");
      if (node && (e.key === "Enter" || e.key === " ")) window.location.href = node.dataset.href;
    });
  };
})();
