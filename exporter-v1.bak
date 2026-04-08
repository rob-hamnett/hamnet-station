#!/usr/bin/env python3
# -*- coding: utf-8 -*-

###
# Weather-sensor exporter with automatic series removal after consecutive read failures.

# * Database location:  ~/hamnet/weather.db
# * Staleness threshold: 30 seconds (no new row → metrics are set to NaN)
# * Failure threshold:   3 consecutive read errors → metric series is removed
###

import sqlite3
import time
import math                # <-- needed for NaN
from pathlib import Path
import logging
import time
from prometheus_client import start_http_server, Gauge, Counter

# ----------------------------------------------------------------------
# Configuration constants
# ----------------------------------------------------------------------
STALE_SECONDS      = 30               # age at which a sample is considered stale
FAILURE_THRESHOLD  = 3                # how many consecutive failures before we drop the series
EXPORTER_PORT      = 8001
EXPORTER_HOST      = "0.0.0.0"

# ----------------------------------------------------------------------
# Prometheus metric objects
# ----------------------------------------------------------------------
sensor_temperature = Gauge(
    "sensor_temperature",
    "Temperature from weather sensors",
    ["sensor_id"]
)

sensor_humidity = Gauge(
    "sensor_humidity",
    "Humidity from weather sensors",
    ["sensor_id"]
)

# Optional counters that let you see how many good / bad reads each sensor had
read_success = Counter(
    "sensor_read_success_total",
    "Number of successful reads per sensor",
    ["sensor_id"]
)

read_failure = Counter(
    "sensor_read_failure_total",
    "Number of failed reads per sensor",
    ["sensor_id"]
)

# ----------------------------------------------------------------------
# Helper class – keeps a per‑sensor failure counter
# ----------------------------------------------------------------------
class FailureTracker:
    """Counts consecutive read/parse failures per sensor."""
    def __init__(self):
        self.counters: dict[str, int] = {}

    def note_success(self, sensor_id: str) -> None:
        """A good sample resets the counter for this sensor."""
        self.counters[sensor_id] = 0

    def note_failure(self, sensor_id: str) -> bool:
        """
        Increment the failure counter.
        Returns True when the counter has reached FAILURE_THRESHOLD.
        """
        self.counters.setdefault(sensor_id, 0)
        self.counters[sensor_id] += 1
        return self.counters[sensor_id] >= FAILURE_THRESHOLD

    def reset(self, sensor_id: str) -> None:
        """Clear the counter (used after we have removed the series)."""
        self.counters.pop(sensor_id, None)


failure_tracker = FailureTracker()

# ----------------------------------------------------------------------
# Core export function – runs every scrape interval
# ----------------------------------------------------------------------
def export_sensor_metrics() -> None:
    """
    1️⃣  Open the SQLite DB (path expands `~` automatically)
    2️⃣  Pull the newest row for each sensor
    3️⃣  If the row is fresh → set real values
    4️⃣  If the row is older than STALE_SECONDS → set **NaN**
    5️⃣  If we cannot read/parse the row → count a failure; after
        FAILURE_THRESHOLD consecutive failures the series is removed.
    """
    db_path = Path("~/hamnet/weather.db").expanduser()
    now = time.time()

    main()