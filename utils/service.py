"""Wires the data stores to the analysis engine, with per-data-version caching.

Flask routes and the PDF generator obtain a :class:`NetworkAnalysis` from here,
so every view of the application is computed from the same objects.
"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from settings import Settings
from utils.analyser import NetworkAnalysis
from utils.datastore import MetricsStore, PollLogStore, read_collector_state


class MonitoringService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.metrics = MetricsStore(settings)
        self.polls = PollLogStore(settings)
        self._lock = threading.Lock()
        self._cached: tuple | None = None

    def _state_signature(self):
        try:
            stat = Path(self.settings.state_file).stat()
            return stat.st_size, stat.st_mtime_ns
        except FileNotFoundError:
            return None

    def analysis(self, now: datetime | None = None) -> NetworkAnalysis:
        df = self.metrics.frame()
        polls = self.polls.frame()
        key = (id(df), len(df), id(polls), len(polls), self._state_signature())
        with self._lock:
            if self._cached and self._cached[0] == key:
                analysis = self._cached[1]
                analysis.now = now or datetime.now()
                analysis.__dict__.pop("freshness", None)  # depends on "now"
                return analysis
            analysis = NetworkAnalysis(df, self.settings, poll_log=polls,
                                       state=read_collector_state(self.settings),
                                       quality=self.metrics.quality().as_dict(), now=now)
            self._cached = (key, analysis)
            return analysis
