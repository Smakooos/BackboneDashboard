"""BackboneDashboard — Flask web application.

Routes are thin: every number comes from :mod:`utils.analyser` through
:class:`utils.service.MonitoringService`. The web app only *reads* the files
written by the collector (``python -m collector.snmp_collector``), so a slow or
unreachable router can never block a page.
"""

from __future__ import annotations

import csv
import io
import logging
import math
import os
from datetime import datetime
from io import BytesIO

from flask.json.provider import DefaultJSONProvider
from flask import (Flask, Response, abort, jsonify, redirect, render_template, request,
                   send_file, url_for)

from settings import Settings, flask_secret_key, get_settings
from utils.alerts import active_alerts, alert_counts
from utils.analyser import format_duration
from utils.periods import RANGES, PeriodError, resolve_period
from utils.service import MonitoringService

log = logging.getLogger("backbone.web")


def _json_safe(value):
    """Replace NaN/Inf (invalid JSON for browsers) with null, recursively."""
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


class SafeJSONProvider(DefaultJSONProvider):
    sort_keys = False

    def dumps(self, obj, **kwargs):
        kwargs.setdefault("allow_nan", False)
        return super().dumps(_json_safe(obj), **kwargs)


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or get_settings()
    app = Flask(__name__)
    app.json = SafeJSONProvider(app)
    app.config.update(
        SECRET_KEY=flask_secret_key(),
        MAX_CONTENT_LENGTH=64 * 1024,  # the app accepts no uploads
    )
    service = MonitoringService(settings)
    app.extensions["backbone"] = service

    # ----------------------------------------------------------------- helpers
    def analysis():
        return service.analysis()

    def period_from_request(a):
        return resolve_period(request.args.get("range"), a.first_time, a.last_time,
                              request.args.get("start"), request.args.get("end"))

    def device_arg(required=False):
        name = (request.args.get("device") or "").strip()
        if not name:
            if required:
                abort(400, description="Parameter 'device' is required.")
            return None
        if settings.device(name) is None:
            abort(404, description=f"Unknown device '{name}'.")
        return name

    def interface_arg(a, device, required=False):
        name = (request.args.get("interface") or request.args.get("name") or "").strip()
        if not name:
            if required:
                abort(400, description="Parameter 'interface' is required.")
            return None
        known = a.df[(a.df["device"] == device) & (a.df["interface"] == name)] if device else a.df.iloc[0:0]
        if known.empty:
            abort(404, description=f"Unknown interface '{name}' on {device}.")
        return name

    @app.context_processor
    def inject_globals():
        return {"inventory": settings.devices, "ranges": RANGES, "now": datetime.now()}

    @app.template_filter("duration")
    def duration_filter(seconds):
        return format_duration(seconds)

    # ------------------------------------------------------------------- pages
    @app.route("/")
    def overview():
        return render_template("overview.html", active_page="overview", title="Network overview")

    @app.route("/dashboard")
    def dashboard_legacy():
        return redirect(url_for("overview"), code=301)

    @app.route("/devices")
    def devices():
        return render_template("devices.html", active_page="devices", title="Devices")

    @app.route("/devices/<name>")
    def device_detail(name):
        device = settings.device(name)
        if device is None:
            abort(404, description=f"Unknown device '{name}'.")
        return render_template("device.html", active_page="devices", title=device.name, device=device)

    @app.route("/interfaces")
    def interfaces():
        return render_template("interfaces.html", active_page="interfaces", title="Interfaces")

    @app.route("/interface")
    def interface_detail():
        a = analysis()
        device = device_arg(required=True)
        name = interface_arg(a, device, required=True)
        return render_template("interface.html", active_page="interfaces", title=f"{device} · {name}",
                               device=settings.device(device), interface=name)

    @app.route("/analytics")
    def analytics():
        return render_template("analytics.html", active_page="analytics", title="Analytics")

    @app.route("/alerts")
    def alerts():
        return render_template("alerts.html", active_page="alerts", title="Alerts & events")

    @app.route("/reports")
    def reports():
        return render_template("reports.html", active_page="reports", title="Reports")

    @app.route("/settings")
    def settings_page():
        a = analysis()
        return render_template("settings.html", active_page="settings", title="Configuration",
                               config=settings.public_dict(), quality=a.quality,
                               reachability_source=a.reachability_source)

    @app.route("/project")
    def project():
        return render_template("project.html", active_page="project", title="About the project")

    @app.route("/faq")
    def faq():
        return render_template("faq.html", active_page="faq", title="FAQ")

    # --------------------------------------------------------------------- API
    @app.route("/api/health")
    def api_health():
        a = analysis()
        return jsonify({"status": "ok", "data": a.freshness, "quality": a.quality})

    @app.route("/api/status")
    def api_status():
        a = analysis()
        f = a.freshness
        # Changes only when new measurements arrive or the data turns stale/fresh,
        # so clients can skip re-downloading heavy payloads in between.
        version = f"{f.get('last_poll')}|{len(a.df)}|{len(a.poll_log)}|{int(f['is_fresh'])}"
        return jsonify({"freshness": f, "counts": alert_counts(active_alerts(a)), "version": version})

    @app.route("/api/overview")
    def api_overview():
        a = analysis()
        current_alerts = active_alerts(a)
        return jsonify({
            "freshness": a.freshness,
            "overall": a.overall_status(current_alerts),
            "kpis": a.kpis,
            "devices": a.device_summaries(),
            "topology": a.topology_view(),
            "alerts": current_alerts[:8],
            "alert_counts": alert_counts(current_alerts),
            "reachability_source": a.reachability_source,
        })

    @app.route("/api/interfaces")
    def api_interfaces():
        a = analysis()
        return jsonify({"freshness": a.freshness, "interfaces": a.interface_rows(device_arg())})

    @app.route("/api/traffic")
    def api_traffic():
        a = analysis()
        device = device_arg()
        interface = interface_arg(a, device) if device else None
        return jsonify(a.traffic_series(period_from_request(a), device, interface))

    @app.route("/api/analytics")
    def api_analytics():
        a = analysis()
        period = period_from_request(a)
        device = device_arg()
        return jsonify({
            "period": period.as_dict(),
            "coverage": a.coverage(period),
            "devices": [d for d in a.device_period_stats(period) if not device or d["device"] == device],
            "interfaces": a.interface_period_stats(period, device),
            "series": a.traffic_series(period, device),
            "reachability_source": a.reachability_source,
        })

    @app.route("/api/devices/<name>")
    def api_device(name):
        if settings.device(name) is None:
            abort(404, description=f"Unknown device '{name}'.")
        a = analysis()
        period = period_from_request(a)
        summary = next(d for d in a.device_summaries() if d["device"] == name)
        stats = next(d for d in a.device_period_stats(period) if d["device"] == name)
        return jsonify({
            "device": summary, "freshness": a.freshness, "period": period.as_dict(),
            "interfaces": a.interface_rows(name),
            "interface_stats": a.interface_period_stats(period, name),
            "period_stats": stats, "series": a.traffic_series(period, name),
            "alerts": active_alerts(a, name), "events": a.events(period, name, limit=100),
        })

    @app.route("/api/interface")
    def api_interface():
        a = analysis()
        device = device_arg(required=True)
        name = interface_arg(a, device, required=True)
        period = period_from_request(a)
        row = next((r for r in a.interface_rows(device) if r["interface"] == name), None)
        stats = a.interface_period_stats(period, device)
        return jsonify({
            "interface": row, "device": a.device_state(device), "freshness": a.freshness,
            "period": period.as_dict(),
            "stats": next((s for s in stats if s["interface"] == name), None),
            "series": a.traffic_series(period, device, name),
            "events": a.events(period, device, name, limit=100),
            "alerts": [x for x in active_alerts(a, device) if x["interface"] == name],
            "state": a.state.get("devices", {}).get(device, {}).get("interfaces", {}).get(name),
        })

    @app.route("/api/alerts")
    def api_alerts():
        a = analysis()
        period = period_from_request(a)
        current = active_alerts(a)
        return jsonify({"freshness": a.freshness, "period": period.as_dict(), "alerts": current,
                        "counts": alert_counts(current), "events": a.events(period, device_arg())})

    # --------------------------------------------------------------- downloads
    @app.route("/reports/download")
    def download_report():
        from reports.pdf_generator import generate_pdf
        a = analysis()
        period = period_from_request(a)
        device = device_arg()
        buffer = BytesIO()
        generate_pdf(buffer, a, period=period, device=device)
        buffer.seek(0)
        scope = device or "network"
        return send_file(buffer, mimetype="application/pdf", as_attachment=True,
                         download_name=f"backbone-report-{scope}-{datetime.now():%Y%m%d-%H%M%S}.pdf")

    @app.route("/download-report")
    def download_report_legacy():
        return redirect(url_for("download_report", **request.args), code=302)

    @app.route("/export/metrics.csv")
    def export_csv():
        a = analysis()
        period = period_from_request(a)
        device = device_arg()
        interface = interface_arg(a, device) if device else None
        frame = a.frame_in(period, device, interface)

        def generate():
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["timestamp", "device", "ip", "interface", "status", "in_mbps", "out_mbps"])
            for chunk_start in range(0, len(frame), 5000):
                chunk = frame.iloc[chunk_start:chunk_start + 5000]
                for r in chunk.itertuples(index=False):
                    writer.writerow([r.timestamp.isoformat(timespec="seconds"), r.device, r.ip, r.interface,
                                     r.status, "" if r.in_mbps != r.in_mbps else r.in_mbps,
                                     "" if r.out_mbps != r.out_mbps else r.out_mbps])
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
            if len(frame) == 0:
                yield buffer.getvalue()

        name = f"metrics-{device or 'all'}-{period.key}.csv"
        return Response(generate(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # ------------------------------------------------------------ errors/security
    def wants_json():
        return request.path.startswith("/api/") or request.path.startswith("/export/")

    @app.errorhandler(PeriodError)
    def period_error(exc):
        if wants_json() or request.path.startswith("/reports/"):
            return jsonify({"error": str(exc)}), 400
        return render_template("error.html", code=400, message=str(exc), title="Invalid request"), 400

    @app.errorhandler(400)
    @app.errorhandler(404)
    def client_error(exc):
        if wants_json():
            return jsonify({"error": exc.description}), exc.code
        return render_template("error.html", code=exc.code, message=exc.description,
                               title="Not found" if exc.code == 404 else "Invalid request"), exc.code

    @app.errorhandler(500)
    def server_error(exc):
        log.exception("Unhandled error on %s", request.path)
        message = "An internal error occurred. Details were written to the server log."
        if wants_json():
            return jsonify({"error": message}), 500
        return render_template("error.html", code=500, message=message, title="Server error"), 500

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "font-src 'self' https://cdn.jsdelivr.net; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return app


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s level=%(levelname)s component=%(name)s %(message)s")
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(debug=debug, host=os.getenv("FLASK_HOST", "127.0.0.1"), port=int(os.getenv("FLASK_PORT", "5000")))
