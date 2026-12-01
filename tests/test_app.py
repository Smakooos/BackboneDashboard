"""Flask routes, API contracts, validation, security and downloads (synthetic data files)."""

import json
import tempfile
import unittest
from datetime import timedelta
from io import BytesIO
from pathlib import Path

from app import create_app
from reports.pdf_generator import generate_pdf
from tests.helpers import T0, cycle_rows, make_settings, write_csv
from utils.analyser import NetworkAnalysis
from utils.periods import resolve_period

PAGES = ["/", "/devices", "/devices/CORE1", "/interfaces", "/interface?device=CORE1&name=FastEthernet0/0",
         "/analytics", "/alerts", "/reports", "/settings", "/project", "/faq"]
APIS = ["/api/status", "/api/health", "/api/overview", "/api/interfaces", "/api/traffic?range=1h",
        "/api/analytics?range=all", "/api/analytics?range=24h&device=EDGE1", "/api/devices/CORE2?range=all",
        "/api/interface?device=CORE1&interface=FastEthernet0/0&range=all", "/api/alerts?range=7d",
        "/api/traffic?range=all&device=CORE1&interface=FastEthernet0/1"]


def strict_json(data: bytes):
    def reject(constant):
        raise ValueError(f"Invalid JSON constant {constant}")  # NaN/Infinity break browsers
    return json.loads(data, parse_constant=reject)


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        settings = make_settings(cls.tmp.name)
        rows = []
        for k in range(30):
            devices = ("CORE1", "EDGE1", "EDGE2", "CORE2") if k < 29 else ("CORE1", "EDGE1", "EDGE2")
            rows += cycle_rows(T0 + timedelta(seconds=10 * k), devices,
                               {("CORE1", "FastEthernet0/1"): ("UP", None, None)} if k == 0 else None)
        write_csv(settings.metrics_file, rows)
        cls.settings = settings
        cls.app = create_app(settings)
        cls.app.config.update(TESTING=True)
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_pages_render(self):
        for url in PAGES:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"BackboneDashboard", response.data)

    def test_all_api_endpoints_return_strict_json(self):
        for url in APIS:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, response.data[:200])
                strict_json(response.data)

    def test_overview_contract(self):
        data = strict_json(self.client.get("/api/overview").data)
        self.assertEqual(data["kpis"]["devices_total"], 4)
        self.assertEqual(data["kpis"]["devices_unreachable"], 1)
        self.assertEqual({d["device"] for d in data["devices"]}, {"CORE1", "EDGE1", "EDGE2", "CORE2"})
        self.assertEqual(len(data["topology"]["links"]), 18)
        self.assertTrue(any(a["rule"] == "device_unreachable" for a in data["alerts"]))

    def test_validation_errors(self):
        self.assertEqual(self.client.get("/api/traffic?range=bogus").status_code, 400)
        self.assertEqual(self.client.get("/api/analytics?range=custom&start=x&end=y").status_code, 400)
        self.assertEqual(self.client.get("/api/devices/NOPE").status_code, 404)
        self.assertEqual(self.client.get("/api/interfaces?device=NOPE").status_code, 404)
        self.assertEqual(self.client.get("/api/interface?device=CORE1&interface=Nope0/9").status_code, 404)
        self.assertEqual(self.client.get("/api/interface").status_code, 400)
        self.assertEqual(self.client.get("/devices/../../etc").status_code, 404)
        page = self.client.get("/analytics?range=bogus")  # pages load data via API → page itself still renders
        self.assertEqual(page.status_code, 200)
        missing = self.client.get("/does-not-exist")
        self.assertEqual(missing.status_code, 404)
        self.assertNotIn(b"Traceback", missing.data)

    def test_security_headers_and_no_secrets(self):
        response = self.client.get("/")
        for header in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options"):
            self.assertIn(header, response.headers)
        for url in PAGES + APIS:
            self.assertNotIn(b"BackboneRead", self.client.get(url).data, url)

    def test_csv_export(self):
        response = self.client.get("/export/metrics.csv?range=all&device=CORE1")
        self.assertEqual(response.status_code, 200)
        lines = response.data.decode().strip().splitlines()
        self.assertEqual(lines[0], "timestamp,device,ip,interface,status,in_mbps,out_mbps")
        self.assertEqual(len(lines), 1 + 30 * 4)
        self.assertTrue(all(",CORE1," in l for l in lines[1:]))
        self.assertIn(",UP,,", response.data.decode())  # unknown rate exported as empty, not 0

    def test_pdf_download_and_legacy_route(self):
        response = self.client.get("/reports/download?range=all")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF"))
        device = self.client.get("/reports/download?range=24h&device=CORE2")
        self.assertTrue(device.data.startswith(b"%PDF"))
        self.assertEqual(self.client.get("/download-report").status_code, 302)
        self.assertEqual(self.client.get("/reports/download?range=bogus").status_code, 400)

    def test_legacy_dashboard_redirect(self):
        self.assertEqual(self.client.get("/dashboard").status_code, 301)


class StatusVersionTests(unittest.TestCase):
    def test_version_changes_only_when_new_data_arrives(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(tmp)
            write_csv(settings.metrics_file, cycle_rows(T0))
            client = create_app(settings).test_client()
            first = strict_json(client.get("/api/status").data)["version"]
            self.assertEqual(strict_json(client.get("/api/status").data)["version"], first)
            with settings.metrics_file.open("a", encoding="utf-8") as handle:
                for r in cycle_rows(T0 + timedelta(seconds=10)):
                    handle.write(",".join(str(v) for v in [r[0].isoformat(), *r[1:]]) + "\n")
            self.assertNotEqual(strict_json(client.get("/api/status").data)["version"], first)


class EmptyDataAppTests(unittest.TestCase):
    def test_app_works_without_any_data_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = create_app(make_settings(tmp)).test_client()
            for url in PAGES[:4] + ["/analytics", "/alerts", "/settings"]:
                self.assertEqual(client.get(url).status_code, 200, url)
            for url in ["/api/overview", "/api/analytics?range=24h", "/api/alerts", "/api/traffic"]:
                response = client.get(url)
                self.assertEqual(response.status_code, 200, url)
                strict_json(response.data)
            self.assertTrue(client.get("/reports/download").data.startswith(b"%PDF"))


class PdfTests(unittest.TestCase):
    def build(self, rows, device=None, range_key="all"):
        with tempfile.TemporaryDirectory() as tmp:
            import pandas as pd
            from tests.helpers import frame
            a = NetworkAnalysis(frame(rows) if rows else frame([]), make_settings(tmp), now=T0 + timedelta(days=1))
            output = BytesIO()
            generate_pdf(output, a, resolve_period(range_key, a.first_time, a.last_time), device=device)
            return output.getvalue()

    def test_network_report(self):
        rows = []
        for k in range(20):
            rows += cycle_rows(T0 + timedelta(seconds=10 * k))
        pdf = self.build(rows)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreaterEqual(pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page "), 8)

    def test_device_report_and_empty_report(self):
        self.assertTrue(self.build(cycle_rows(T0), device="EDGE1", range_key="24h").startswith(b"%PDF"))
        self.assertTrue(self.build([]).startswith(b"%PDF"))

    def test_unknown_device_rejected(self):
        with self.assertRaises(ValueError):
            self.build(cycle_rows(T0), device="NOPE")


if __name__ == "__main__":
    unittest.main()
