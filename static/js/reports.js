/* Reports page: keeps the CSV link in sync with the form, shows progress. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const form = $("reportForm");

  function params() {
    const p = { range: $("rangeSel").value };
    if ($("device").value) p.device = $("device").value;
    if (p.range === "custom") { p.start = $("start").value; p.end = $("end").value; }
    return p;
  }
  function sync() {
    const custom = $("rangeSel").value === "custom";
    document.querySelectorAll(".custom").forEach((el) => el.classList.toggle("d-none", !custom));
    $("start").disabled = $("end").disabled = !custom;
    $("start").required = $("end").required = custom;
    $("csvBtn").href = `/export/metrics.csv?${new URLSearchParams(params())}`;
  }
  ["rangeSel", "device", "start", "end"].forEach((id) => $(id).addEventListener("input", sync));
  form.addEventListener("submit", (e) => {
    // Drop the empty "device" parameter so the URL stays clean.
    if (!$("device").value) $("device").disabled = true;
    const btn = $("genBtn");
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Generating…';
    setTimeout(() => { btn.innerHTML = '<i class="bi bi-file-earmark-pdf"></i> Generate PDF report'; $("device").disabled = false; }, 4000);
  });
  sync();
})();
