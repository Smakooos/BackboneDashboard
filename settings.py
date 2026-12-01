"""Central configuration for the web application and the SNMP collector.

Two sources, by design:

* ``config/monitoring.json`` – non-secret, versioned settings: device inventory,
  topology, polling parameters, thresholds and data-quality exclusions.
* Environment variables – deployment-specific values and secrets
  (SNMP community, Flask secret key, file locations, ports).

The SNMP community is read only by the collector (``snmp_community()``) and is
never part of :class:`Settings`, so it cannot leak into templates, JSON or PDFs.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
log = logging.getLogger(__name__)


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        log.warning("Ignoring invalid integer for %s=%r; using %s", name, raw, default)
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        log.warning("Ignoring invalid number for %s=%r; using %s", name, raw, default)
        return default


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return Path(raw).expanduser().resolve() if raw else default


@dataclass(frozen=True)
class Device:
    name: str
    ip: str
    role: str = ""
    model: str = ""


@dataclass(frozen=True)
class ExcludeRange:
    start: datetime
    end: datetime
    reason: str


@dataclass(frozen=True)
class Thresholds:
    utilization_warning_pct: float = 70.0
    utilization_critical_pct: float = 85.0
    traffic_warning_mbps: float = 50.0
    traffic_critical_mbps: float = 80.0
    spike_sigma: float = 3.0
    spike_min_mbps: float = 1.0
    spike_min_samples: int = 30


@dataclass(frozen=True)
class Settings:
    config_file: Path
    metrics_file: Path
    poll_log_file: Path
    state_file: Path
    log_dir: Path
    devices: tuple[Device, ...]
    poll_interval: int
    snmp_port: int
    snmp_timeout: float
    snmp_retries: int
    stale_after: int
    max_rate_window: int
    gap_factor: float
    thresholds: Thresholds
    virtual_prefixes: tuple[str, ...]
    exclude_ranges: tuple[ExcludeRange, ...]
    topology: dict = field(default_factory=dict, hash=False, compare=False)

    # ------------------------------------------------------------------ helpers
    @property
    def device_names(self) -> list[str]:
        return [d.name for d in self.devices]

    def device(self, name: str) -> Device | None:
        return next((d for d in self.devices if d.name == name), None)

    def is_virtual(self, interface: str) -> bool:
        text = str(interface)
        return any(text.startswith(prefix) for prefix in self.virtual_prefixes)

    @property
    def gap_seconds(self) -> float:
        """A pause between two collection cycles longer than this is a gap."""
        return max(self.poll_interval * self.gap_factor, 30.0)

    def public_dict(self) -> dict:
        """Settings safe to show in the UI (no secrets, no absolute paths)."""

        def rel(path: Path) -> str:
            try:
                return str(path.relative_to(BASE_DIR))
            except ValueError:
                return path.name

        return {
            "devices": [d.__dict__ for d in self.devices],
            "polling": {
                "interval_seconds": self.poll_interval,
                "snmp_port": self.snmp_port,
                "timeout_seconds": self.snmp_timeout,
                "retries": self.snmp_retries,
                "stale_after_seconds": self.stale_after,
                "max_rate_window_seconds": self.max_rate_window,
                "gap_seconds": self.gap_seconds,
            },
            "thresholds": self.thresholds.__dict__,
            "virtual_prefixes": list(self.virtual_prefixes),
            "exclude_ranges": [
                {"start": r.start.isoformat(), "end": r.end.isoformat(), "reason": r.reason}
                for r in self.exclude_ranges
            ],
            "files": {
                "config": rel(self.config_file),
                "metrics": rel(self.metrics_file),
                "poll_log": rel(self.poll_log_file),
                "collector_state": rel(self.state_file),
            },
            "snmp_community_configured": bool(os.getenv("SNMP_COMMUNITY")),
            "topology_source": self.topology.get("source", ""),
        }


def _read_config(path: Path) -> dict:
    if not path.exists():
        log.warning("Configuration file %s not found; using built-in defaults", path)
        return {}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_settings(config_file: Path | None = None) -> Settings:
    config_file = Path(config_file) if config_file else _env_path(
        "BACKBONE_CONFIG", BASE_DIR / "config" / "monitoring.json"
    )
    raw = _read_config(config_file)
    polling = raw.get("polling", {})
    thresholds_raw = {k: v for k, v in raw.get("thresholds", {}).items() if not k.startswith("_")}
    data_dir = _env_path("BACKBONE_DATA_DIR", BASE_DIR / "data")

    devices = tuple(
        Device(name=str(d["name"]), ip=str(d["ip"]), role=d.get("role", ""), model=d.get("model", ""))
        for d in raw.get("devices", [])
    )

    exclude = []
    for item in raw.get("data_quality", {}).get("exclude_ranges", []):
        try:
            exclude.append(ExcludeRange(
                start=datetime.fromisoformat(item["start"]),
                end=datetime.fromisoformat(item["end"]),
                reason=str(item.get("reason", "")),
            ))
        except (KeyError, ValueError) as exc:
            log.warning("Ignoring invalid exclude range %r: %s", item, exc)

    thresholds = Thresholds(**{
        key: type(getattr(Thresholds, key))(value)
        for key, value in thresholds_raw.items()
        if hasattr(Thresholds, key)
    })

    return Settings(
        config_file=config_file,
        # SNMP_DATA_FILE kept for backward compatibility with the original collector.
        metrics_file=_env_path("METRICS_FILE", _env_path("SNMP_DATA_FILE", data_dir / "network_metrics.csv")),
        poll_log_file=_env_path("POLL_LOG_FILE", data_dir / "poll_log.csv"),
        state_file=_env_path("COLLECTOR_STATE_FILE", data_dir / "collector_state.json"),
        log_dir=_env_path("BACKBONE_LOG_DIR", BASE_DIR / "logs"),
        devices=devices,
        poll_interval=_env_int("SNMP_POLL_INTERVAL", int(polling.get("interval_seconds", 10)), minimum=1),
        snmp_port=_env_int("SNMP_PORT", 161, minimum=1),
        snmp_timeout=_env_float("SNMP_TIMEOUT", float(polling.get("timeout_seconds", 2)), minimum=0.1),
        snmp_retries=_env_int("SNMP_RETRIES", int(polling.get("retries", 1))),
        stale_after=_env_int("STALE_AFTER_SECONDS", int(polling.get("stale_after_seconds", 60)), minimum=1),
        max_rate_window=int(polling.get("max_rate_window_seconds", 300)),
        gap_factor=float(polling.get("gap_factor", 3)),
        thresholds=thresholds,
        virtual_prefixes=tuple(raw.get("interfaces", {}).get("virtual_prefixes", ["Vlan", "Loopback", "Null"])),
        exclude_ranges=tuple(exclude),
        topology=raw.get("topology", {}),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def snmp_community() -> str:
    """Read-only community for the collector. Never pass this to the web layer."""
    return os.getenv("SNMP_COMMUNITY", "BackboneRead")


def flask_secret_key() -> str:
    # A random per-process key is a safe default: the app uses no sessions that
    # must survive a restart.
    return os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
