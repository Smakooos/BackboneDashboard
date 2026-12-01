# BackboneDashboard

Network monitoring platform for the GNS3 backbone lab of the Network Architecture Department,
Optimum Telecom Algérie (Djezzy). An SNMPv2c collector polls the four Cisco c2691 routers
(CORE1, CORE2, EDGE1, EDGE2). A Flask application then presents availability, interface status,
traffic analytics, rule-based alerts, CSV exports and PDF reports.

## Quick start (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. Web application (works without GNS3: it reads the stored measurements)
python app.py                                   # http://127.0.0.1:5000

# 2. Collector, in a second terminal, while the GNS3 project is running
$env:SNMP_COMMUNITY = "your-read-only-community"
python -m collector.snmp_collector              # polls every 10 s, Ctrl+C to stop
python -m collector.snmp_collector --once       # two cycles (baseline + one rate), then exit

# Diagnostics and tests
python -m tools.data_quality                    # read-only data audit
python -B -m unittest discover -s tests -t .    # 76 tests, no network needed
```

On Linux/macOS use `source .venv/bin/activate` and `export SNMP_COMMUNITY=...`.

## Architecture

```
collector/snmp_collector.py   standalone process: SNMP polling → appends CSV files (never runs inside Flask)
collector/rates.py            pure counter → rate logic (resets, wraps, reboots, gaps)
config/monitoring.json        inventory, GNS3 topology, polling, thresholds, data exclusions (no secrets)
settings.py                   loads config/monitoring.json + environment variables
utils/parser.py               CSV parsing and normalization
utils/datastore.py            cached, incremental, read-only access to the data files
utils/analyser.py             single analysis engine: KPIs, availability, series, statistics, events
utils/alerts.py               explicit alert rules
utils/service.py              wires stores → analysis (cached per data version)
app.py                        Flask pages + JSON API + CSV/PDF downloads
reports/pdf_generator.py      ReportLab report; reports/charts.py vector charts
templates/, static/           Djezzy-themed UI (Bootstrap 5, Chart.js 4, no build step)
tools/data_quality.py         read-only diagnostics
tests/                        unit + integration tests (synthetic data, mocked SNMP)
```

The dashboard, API and PDF all read from the same `NetworkAnalysis` object, so they always
show the same numbers.

## Data files

| File | Written by | Content |
|---|---|---|
| `data/network_metrics.csv` | collector (append-only) | `timestamp, device, ip, interface, status, in_mbps, out_mbps`, one row per interface per cycle. Header optional. **An empty rate means "unknown"**, not zero. |
| `data/poll_log.csv` | collector | One row per device per cycle: reachable 0/1, sysName, sysUpTime, duration, error. Used for exact availability. |
| `data/collector_state.json` | collector | Latest sysName, sysUpTime, ifIndex, admin/oper status and speed per interface. |

The web application never writes to these files. Existing data is preserved. Rows that must not
be analysed are excluded through `data_quality.exclude_ranges` in `config/monitoring.json`, and the
exclusion is reported in the UI and the PDF. Rows are never deleted.

### Measurement semantics

* **Rate** = (counter now − counter before) × 8 ÷ real elapsed seconds, using 64-bit `ifHCIn/OutOctets`
  (with a 32-bit fallback that handles wraps). The rate is *unknown* on the first poll, after a reboot
  (sysUpTime went backwards), after a counter reset, after a gap longer than 300 s, or when the result
  is impossible for the reported interface speed.
* **Status** combines `ifAdminStatus` and `ifOperStatus`: `UP`, `DOWN`, `ADMIN_DOWN`,
  `LOWER_LAYER_DOWN`, `TESTING`, `DORMANT`, `NOT_PRESENT`, `UNKNOWN`.
* **Device reachability**: comes from the poll log when present. Otherwise it is inferred: a device
  with no rows in a cycle where other devices have rows did not answer. The UI always says which
  source was used.
* **Stale data**: if the latest cycle is older than `stale_after_seconds`, every page and the PDF say
  so and present values as the last known state.
* **Throughput** sums physical interfaces only. Vlan/Loopback interfaces are excluded because an SVI
  carries traffic that is already counted on its switchports.
* **Time ranges** (1 h / 24 h / 7 d / 30 d / all / custom) are measured back from the latest
  measurement, and every view prints the exact period it used.
* **Utilization %** is computed only when the router reports `ifHighSpeed`. Capacity is never
  assumed. Otherwise the absolute Mbps thresholds apply.

## Configuration

`config/monitoring.json` holds the device inventory, topology (copied from `ResISP.gns3`),
polling parameters, thresholds, logical-interface prefixes and data exclusions.

Environment variables (all optional):

| Variable | Default | Used by |
|---|---|---|
| `SNMP_COMMUNITY` | lab default `BackboneRead` | collector only (never shown in the UI, logs or reports) |
| `SNMP_PORT` | `161` | collector |
| `SNMP_TIMEOUT` | `polling.timeout_seconds` (2) | collector |
| `SNMP_RETRIES` | `polling.retries` (1) | collector |
| `SNMP_POLL_INTERVAL` | `polling.interval_seconds` (10) | collector, analysis |
| `STALE_AFTER_SECONDS` | `polling.stale_after_seconds` (60) | analysis |
| `BACKBONE_CONFIG` | `config/monitoring.json` | both |
| `BACKBONE_DATA_DIR` | `data/` | both |
| `METRICS_FILE` (alias `SNMP_DATA_FILE`) | `data/network_metrics.csv` | both |
| `POLL_LOG_FILE` | `data/poll_log.csv` | both |
| `COLLECTOR_STATE_FILE` | `data/collector_state.json` | both |
| `BACKBONE_LOG_DIR` | `logs/` | collector (rotating `collector.log`) |
| `LOG_LEVEL` | `INFO` | both |
| `FLASK_SECRET_KEY` | random per process | web |
| `FLASK_DEBUG` | `false` | web (never enable outside development) |
| `FLASK_HOST` / `FLASK_PORT` | `127.0.0.1` / `5000` | web |

## Pages and API

Pages: Overview, Devices (+ device details), Interfaces (+ interface details), Analytics,
Alerts & events, Reports, Configuration (read-only), About, FAQ.

JSON API (read-only, validated parameters): `/api/status`, `/api/health`, `/api/overview`,
`/api/interfaces`, `/api/traffic`, `/api/analytics`, `/api/devices/<name>`, `/api/interface`,
`/api/alerts`. Common parameters: `range=1h|24h|7d|30d|all|custom`, `start`, `end`, `device`,
`interface`.

Downloads: `/reports/download?range=…&device=…` (PDF) and `/export/metrics.csv?range=…&device=…&interface=…`.

## Dependencies

No new runtime dependency: Flask, pandas, PySNMP and ReportLab, as before. Bootstrap, Bootstrap Icons
and Chart.js load from the jsDelivr CDN. The PDF embeds Segoe UI (Windows) or DejaVu Sans (Linux)
when available and falls back to Helvetica otherwise.

## Known limitations

* Live SNMP polling could not be verified against running routers during this refactoring. The
  collector's success path is covered by mocked-SNMP tests, and its timeout path was exercised
  against the (stopped) lab.
* The stored history pre-dates the poll log, so availability for it is *inferred*. Interface speed,
  sysName and sysUpTime only appear once the updated collector runs.
* The CSV store re-parses only appended bytes, but keeps all history in memory. That is fine for
  weeks of lab data. For months of continuous polling, migrating to SQLite (indexed time queries,
  retention) is the recommended next step.
* There is no authentication: run the web app on localhost or a trusted lab network only.
  Configuration is therefore read-only in the UI.
