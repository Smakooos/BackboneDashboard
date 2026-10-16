# Backbone Dashboard — IP Network Monitoring

A web-based network monitoring solution designed to collect, analyze, and visualize IP network metrics using SNMP, Python, and Flask.

Developed as part of my internship at **Optimum Telecom Algérie (OTA) — Djezzy**, within the Network Architecture Department.

## Overview

Backbone Dashboard provides a centralized interface for monitoring network devices and their interfaces in a simulated IP network environment. It combines SNMP-based data collection with traffic analysis and web-based visualization to provide a clearer view of network status and interface activity.

The project demonstrates how network engineering and software development can be combined to build a lightweight network monitoring solution.

## Key Features

- **SNMP Monitoring:** Periodically collects device information, interface descriptions, operational status, and traffic counters.
- **Network Traffic Analysis:** Calculates inbound and outbound interface traffic rates from successive SNMP counter measurements.
- **Centralized Dashboard:** Displays network metrics, device information, interface status, and traffic visualizations.
- **Analytics:** Processes collected measurements to provide an overview of network activity.
- **Data Storage:** Records monitoring measurements in CSV format for subsequent processing and analysis.
- **PDF Reporting:** Generates downloadable PDF reports containing network monitoring information.
- **Automatic Refresh:** Refreshes the dashboard periodically to display updated collected data.

## Architecture

The solution follows a modular architecture that separates network monitoring, data processing, and visualization.

```text
Cisco Routers (GNS3)
        |
        | SNMPv2c
        v
Python SNMP Collector
        |
        v
CSV Monitoring Data
        |
        v
Python Data Processing
        |
        v
Flask Web Application
        |
        +---- Dashboard
        +---- Analytics
        +---- PDF Reports
```

## Technologies

| Category | Technologies |
|---|---|
| Network Simulation | GNS3 |
| Network Devices | Cisco Routers |
| Routing | OSPF |
| Monitoring Protocol | SNMPv2c |
| Data Collection | Python, PySNMP |
| Data Processing | Pandas |
| Backend | Flask |
| Frontend | HTML, Bootstrap, JavaScript |
| Reporting | ReportLab |
| Data Storage | CSV |

## Network Environment

The monitoring solution was tested in a simulated network environment built with GNS3.

The laboratory includes four main routers — CORE1, CORE2, EDGE1, and EDGE2 — interconnected through multiple links, along with servers used to test connectivity and generate network traffic.

OSPF was configured in the laboratory, and SNMPv2c was enabled on the routers to expose monitoring information to the collector.

**Note:** This is a simulated laboratory environment and does not represent Djezzy's production network.

## Getting Started

### Prerequisites

- Python 3
- GNS3, if reproducing the network laboratory
- Cisco router images that you are legally authorized to use
- Network connectivity between the collector and the monitored devices
- SNMPv2c configured on the monitored routers

### Installation

Clone the repository:

```bash
git clone <YOUR_REPOSITORY_URL>
cd BackboneDashboard
```

Create and activate a virtual environment:

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the project's dependencies:

```bash
pip install -r requirements.txt
```

> Ensure that `requirements.txt` lists all required Python packages before publishing the repository.

### Configure SNMP

Set the SNMP community string as an environment variable:

**Windows PowerShell**

```powershell
$env:SNMP_COMMUNITY = "YOUR_SNMP_COMMUNITY"
```

Replace the example value with the community configured on your laboratory routers. Avoid committing real credentials or sensitive configuration details to GitHub.

### Run the SNMP Collector

```bash
python collector/snmp_collector.py
```

The collector periodically queries the configured network devices and records monitoring measurements in the CSV data file.

### Run the Web Application

Open another terminal, activate the same virtual environment, and run:

```bash
python app.py
```

Then open the following address in your browser:

```text
http://127.0.0.1:5000
```

The collector should be running and the monitoring data file should be available for the dashboard to display current measurements.

## Project Structure

```text
BackboneDashboard/
├── app.py
├── collector/
│   └── snmp_collector.py
├── data/
│   ├── sample.csv
│   └── network_metrics.csv
├── reports/
│   └── pdf_generator.py
├── static/
│   └── js/
│       └── dashboard.js
├── templates/
│   ├── dashboard.html
│   ├── analytics.html
│   ├── reports.html
│   ├── project.html
│   └── faq.html
├── utils/
│   ├── parser.py
│   └── analyser.py
└── README.md
```

## Traffic Rate Calculation

The collector calculates interface traffic rates by comparing SNMP counter values collected at successive polling intervals.

Let \(C_t\) be the counter value at the current poll and \(C_{t-1}\) the previous value.

\[
\Delta C = C_t - C_{t-1}
\]

The traffic rate in bits per second is calculated as:

\[
\text{Rate (bps)} = \frac{\Delta C \times 8}{\Delta t}
\]

The result is converted to megabits per second (Mbps) for display.

The first measurement establishes a baseline. Counter resets or negative counter differences are handled to avoid reporting invalid traffic rates.

## Testing and Validation

The solution was tested through several stages:

- Network connectivity checks between laboratory devices.
- Routing verification using ping and traceroute.
- SNMP communication and retrieval of device and interface information.
- Validation of periodic data collection and CSV recording.
- Verification of traffic-rate calculations.
- Validation of dashboard visualizations and PDF report generation.

## Limitations and Future Improvements

The current implementation is intended as a lightweight monitoring prototype. Potential improvements include:

- Replacing CSV storage with a database for larger monitoring histories.
- Adding configurable thresholds and automated alerts.
- Implementing live updates without full-page refreshes.
- Expanding monitoring to additional devices and network metrics.
- Introducing historical trend analysis and anomaly detection.

## Author

**Noureddine Bouzid**  
Computer Engineering Student — École Nationale Supérieure d’Informatique (ESI), Algiers

## Acknowledgment

Developed during an internship at **Optimum Telecom Algérie (OTA) — Djezzy**, within the Network Architecture Department.
