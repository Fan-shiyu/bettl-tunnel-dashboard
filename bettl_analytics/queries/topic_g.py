"""Topic G: data health.

How trustworthy are the tunnel's data and monitoring? Four lenses: signal health (measurement signals that are
healthy, degraded or effectively dead), logbook consistency (event messages that do not pair up, repeat or flap),
configuration (detectors with fault reporting switched off and settings that changed between setpoint snapshots)
and monitoring coverage (equipment the monitoring sees only partly or not at all). Delivery notes record gaps caused
by the data export rather than by the tunnel. The issue register collects the findings for ProRail; the watchlist
shows signals that recently got worse.

Rule thresholds are never used here. Every analysis cut-off is a data-driven proposal with its basis and a
sensitivity table. Concepts owned by other topics (warnings, outages, failures, pumps, system-wide events) are
referred to by name only.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import math
import os
import pickle
from typing import Literal

import numpy as np
import pandas as pd

from ..cache import DATABASE, disk_cached
from ..db import DATA_ROOT, LOCK, get_connection, query
from ..filters import Filters
from ..format import fmt_duration, fmt_number, infer_format
from ..labels import display_name
from ..paths import OUT_DIR
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe
from ..style import unit_display
from . import shared_events as se
from . import topic_b as b

# ---------------------------------------------------------------- constants

FIRST_DATE = date(2026, 6, 1)
OP_START_DATE = date(2026, 6, 8)
LAST_DATE = date(2026, 10, 27)
DEFAULT_AS_OF = date(2026, 10, 27)
SECOND_AS_OF = date(2026, 9, 30)
DEFAULT_SIGNAL = 412  # UPS A battery runtime remaining
WIND_SIGNAL = 194     # Tube 1 weather sensor 1, wind speed
DEAD_FALLBACK = 0.5
DEGRADED_Q = 0.05
ORDINAL = {0.01: "1st", 0.05: "5th", 0.10: "10th"}
DEGRADED_FLOOR = 0.999    # practical floor (proposal): a signal losing less than 0.1% of its minutes is never called degraded
WATCH_K = 3.5
WATCH_FLOOR = 0.005       # 0.5 percentage points: the smallest drop that can be flagged (MAD of 0 otherwise flags any dip)
WATCH_WINDOW = 7
WATCH_MIN_BASELINE = 14
UNIT_FACTOR = 10.0
UNIT_MIN_VALUES = 100
COPY_MATCH_S = 3600
FLAT_LEVELS = {"p95": 0.95, "p99": 0.99, "p999": 0.999}
DEFAULT_FLAT = "p99"
SOURCE = "Source: BETTL measurement values and control-system logbook (cleaned)"
SOURCE_MEASURE = "Source: BETTL measurement values (cleaned, one value per minute)"
SOURCE_LOG = "Source: BETTL control-system logbook (cleaned)"
SOURCE_SETPOINT = "Source: BETTL setpoint snapshots (uncleaned, read-only), 5 August, 20 August and 1 November 2026"
EMPTY = "No measurement signals in this selection. Try a wider date range, another location or more systems."
GROUP_CODE = {"electrical": "stroom", "non-electrical": "niet-stroom"}
GROUP_LABEL = {"stroom": "Electrical", "niet-stroom": "Non-electrical"}
STATUS_ORDER = ("healthy", "degraded", "dead")
PROBLEMS = ("empty", "placeholder", "suspect", "out_of_range", "flatline", "backup_mismatch")
PROBLEM_LABELS = {"empty": "Empty value", "placeholder": "Placeholder value", "suspect": "Suspect value", "out_of_range": "Out of range",
                  "flatline": "Flatline", "backup_mismatch": "Backup mismatch"}

SignalGroup = Literal["all", "electrical", "non-electrical"]
FlatLevel = Literal["p95", "p99", "p999"]

# Continuous quantities checked for flatlines (5.2). Motor currents are excluded: 0 A on an idle fan or pump is normal.
CONTINUOUS = ("Spanning fase L1", "Spanning fase L2", "Spanning fase L3", "Frequentie (Hz)", "Temperatuur", "Windrichting",
              "Windsnelheid", "Batterij capaciteit %", "Meetwaarde")

# 5.3 typical range table (proposal). Per quantity: unit the values should be in, typical range, the band in which the
# median of the non-zero values normally lies, valid unit labels, alternative units (factor to the expected unit) and basis.
TYPICAL = {
    "Spanning fase L1": ("Voltage", "V", 0, 440, 100, 440, ("V",), {"kV": 1000, "mV": 0.001}, "Low-voltage grid: 230 V phase to neutral, 400 V phase to phase (EN 50160)."),
    "Spanning fase L2": ("Voltage", "V", 0, 440, 100, 440, ("V",), {"kV": 1000, "mV": 0.001}, "Low-voltage grid: 230 V phase to neutral, 400 V phase to phase (EN 50160)."),
    "Spanning fase L3": ("Voltage", "V", 0, 440, 100, 440, ("V",), {"kV": 1000, "mV": 0.001}, "Low-voltage grid: 230 V phase to neutral, 400 V phase to phase (EN 50160)."),
    "Frequentie (Hz)": ("Frequency", "Hz", 45, 55, 45, 55, ("Hz",), {"kHz": 1000, "mHz": 0.001}, "European grid frequency is 50 Hz, kept within 1% in normal operation."),
    "Stroom fase L1": ("Current", "A", 0, 2000, 0.1, 1000, ("A",), {"mA": 0.001, "kA": 1000}, "Currents are not negative; tunnel feeders draw up to a few hundred A."),
    "Stroom fase L2": ("Current", "A", 0, 2000, 0.1, 1000, ("A",), {"mA": 0.001, "kA": 1000}, "Currents are not negative; tunnel feeders draw up to a few hundred A."),
    "Stroom fase L3": ("Current", "A", 0, 2000, 0.1, 1000, ("A",), {"mA": 0.001, "kA": 1000}, "Currents are not negative; tunnel feeders draw up to a few hundred A."),
    "Motorstroom": ("Motor current", "A", 0, 1000, 0.1, 500, ("A",), {"mA": 0.001, "kA": 1000}, "Motor currents are not negative; 0 A on an idle fan or pump is normal."),
    "Vermogen": ("Active power", "kW", -500, 1000, 0.1, 1000, ("kW",), {"W": 0.001, "MW": 1000}, "Installations of this size draw up to a few hundred kW."),
    "Blind vermogen (kVAR)": ("Reactive power", "kvar", -500, 500, 0.1, 500, ("kvar",), {"var": 0.001, "Mvar": 1000}, "Reactive power is of the same order as active power."),
    "Schijnbaar verm. (kVA)": ("Apparent power", "kVA", 0, 1000, 0.1, 1000, ("kVA",), {"VA": 0.001, "MVA": 1000}, "Apparent power is of the same order as active power."),
    "Cosinus Phi": ("Power factor (cos phi)", "", -1, 1, 0.1, 1, ("", "[-]"), {}, "A power factor is a cosine: a number without unit between -1 and 1."),
    "Temperatuur": ("Temperature", "degrees Celsius", -40, 80, 0.5, 45, ("grd C",), {"Kelvin": None}, "Outdoor and tunnel air range from about -20 to 40 degrees Celsius; heat detectors read up to about 80."),
    "Windsnelheid": ("Wind speed", "m/s", 0, 40, 0.3, 20, ("m/s",), {"mm/s": 0.001, "km/h": 1 / 3.6, "m/s": 1}, "Wind speed in a tunnel portal is a few m/s; storms reach about 30 m/s."),
    "Windrichting": ("Wind direction", "degrees", 0, 360, 1, 359, ("Grd",), {}, "A compass direction lies between 0 and 360 degrees."),
    "Meetwaarde": ("Pressure", "bar", 0, 25, 0.5, 16, ("bar",), {"mbar": 0.001, "kPa": 0.01}, "A fire main runs at a few bar up to about 16 bar."),
    "Batterij capaciteit %": ("Battery charge", "percent", 0, 100, 1, 100, ("%",), {}, "A state of charge lies between 0 and 100%."),
    "Batterij capaciteit": ("Battery runtime remaining", "minutes", 0, 1440, 1, 1440, ("min",), {"s": 1 / 60, "h": 60}, "A UPS battery bridges minutes to hours, so up to one day."),
    "Snelheid": ("Fire pump speed", "Hz", 0, 60, 1, 60, ("Hz",), {"rpm": 1 / 60}, "Pump drives run at up to the grid frequency of 50 Hz; ProRail confirmed this speed is in Hz."),
    "Inschakelduur per start": ("Run time per start", "minutes", 0, 1440, 0.1, 60, ("min",), {"s": 1 / 60, "h": 60}, "A run of a fire pump lasts minutes."),
    "TSD sectie bezettijd": ("Track section occupancy time", "seconds", 0, 86400, 1, 3600, ("sec",), {"min": 60, "ms": 0.001}, "A train occupies a track section for seconds to minutes."),
    "Timer (min)": ("Timer, minutes part", "minutes", 0, 59, 1, 59, ("min",), {}, "A minutes part runs from 0 to 59."),
    "Timer (sec)": ("Timer, seconds part", "seconds", 0, 59, 1, 59, ("sec",), {}, "A seconds part runs from 0 to 59."),
    "Timer (uren)": ("Timer, hours part", "hours", 0, 8760, 1, 8760, ("h",), {}, "An hours part counts up to one year."),
    "Verificatie Timer": ("Verification timer", "seconds", 0, 3600, 1, 3600, ("sec",), {"min": 60}, "Operator verification timers run for seconds to minutes."),
    "Aantal foutieve detectie": ("False detections (count)", "", 0, 100, 1, 100, ("[-]",), {}, "A count of false detections is a whole number without unit."),
    "Geen detectie": ("Missed detections (count)", "", 0, 100, 1, 100, ("[-]",), {}, "A count of missed detections is a whole number without unit."),
    "Luchtvochtigheid": ("Relative humidity", "percent", 0, 100, 10, 100, ("%",), {}, "Relative humidity lies between 0 and 100%."),
}
MEASURE_GROUP = {"Motorstroom": "current", "Stroom fase L1": "current", "Stroom fase L2": "current", "Stroom fase L3": "current",
                 "Spanning fase L1": "voltage", "Spanning fase L2": "voltage", "Spanning fase L3": "voltage", "Meetwaarde": "pressure",
                 "Temperatuur": "temperature", "Snelheid": "speed", "Batterij capaciteit": "battery", "Batterij capaciteit %": "battery"}
CLASS_LABELS = {"drainage_pump": "Drainage pump", "drainage_cellar": "Drainage pump cellar", "fire_pump": "Fire pump"}
MEASURE_ORDER = ("current", "voltage", "pressure", "temperature", "speed", "battery", "other")
CAPABILITIES = ("status_messages", "unavailable_state", "current", "voltage", "pressure", "temperature", "speed", "battery", "other",
                "automatic_tests", "run_hour_counter", "start_counter", "energy_counter", "vibration")
CAPABILITY_LABELS = {"status_messages": "Status messages", "unavailable_state": "Unavailable state", "current": "Current", "voltage": "Voltage",
                     "pressure": "Pressure", "temperature": "Temperature", "speed": "Speed", "battery": "Battery", "other": "Other measurement",
                     "automatic_tests": "Automatic tests", "run_hour_counter": "Run-hour counter", "start_counter": "Start counter",
                     "energy_counter": "Energy counter", "vibration": "Vibration"}
COUNTER_PARAMS = {"Uren ingeschakeld": "run_hour_counter", "Aantal inschakelingen": "start_counter", "Verbruik (kWh)": "energy_counter",
                  "Geleverd (kWh)": "energy_counter", "Verbruik station (kWH)": "energy_counter", "Verbruik complex (kWH)": "energy_counter",
                  "Geleverd complex (kWH)": "energy_counter", "Geleverd station (kWH)": "energy_counter"}
SETTING_EN = {"Vertragingstijd detectie": "Detection delay", "Foutieve det. storing": "False detection fault limit",
              "Geen detectie storing": "Missed detection fault limit", "Tijd ongewenst open": "Unwanted open time", "Testtijd": "Test duration",
              "Motorstroom nominaal": "Nominal motor current", "Uitdraaitijd": "Run-down time", "Motorstroom te laag": "Low motor current limit",
              "Looptijdfout dicht": "Travel time fault, closing", "Looptijdfout open": "Travel time fault, opening",
              "Volgend testmoment (mnd)": "Next test moment, month", "Volgend testmoment (min)": "Next test moment, minute",
              "Test interval (weken)": "Test interval (weeks)", "Volgend testmoment (jr)": "Next test moment, year",
              "Volgend testmoment (uur)": "Next test moment, hour", "Volgend testmoment (dag)": "Next test moment, day",
              "Vertragingstijd sluiten": "Closing delay", "": "Unnamed timer", "Onderdrukkingstijd": "Suppression time",
              "Maximale inschakelduur": "Maximum run time", "Terugmeldfout": "Feedback fault time", "Escalatietijd": "Escalation time",
              "Vergrend ingeschakeld": "Interlock switched on", "Totaal open": "Total open", "Hysteresis": "Hysteresis",
              "Staffeltijd uitschakelen": "Stagger time, switching off", "Temp. openen rookluik": "Smoke hatch opening temperature",
              "Aantal stand Laag": "Fans at low setting", "Aantal ventilatoren NB": "Fans not available", "Hysterese rookluiken": "Smoke hatch hysteresis",
              "Aantal stand Hoog": "Fans at high setting", "Staffeltijd inschakelen": "Stagger time, switching on", "Aantal stand Maximaal": "Fans at maximum setting",
              "Sluitingstijd uur": "Closing time, hour", "Sluitingstijd minuut": "Closing time, minute", "Openingstijd uur": "Opening time, hour",
              "Openingstijd minuut": "Opening time, minute", "Vert. verlichting IN": "Lighting delay, on", "Vert. verlichting UIT": "Lighting delay, off",
              "Omschakeltijd A+B uur": "Switch-over time A and B, hour", "Omschakeltijd A+B min": "Switch-over time A and B, minute",
              "Uren ingeschakeld": "Run-hour counter", "Aantal inschakelingen": "Start counter", "Verbruik (kWh)": "Energy used (kWh)",
              "Geleverd (kWh)": "Energy delivered (kWh)", "Verbruik station (kWH)": "Energy used, station (kWh)",
              "Verbruik complex (kWH)": "Energy used, complex (kWh)", "Geleverd complex (kWH)": "Energy delivered, complex (kWh)",
              "Geleverd station (kWH)": "Energy delivered, station (kWh)"}
SETPOINT_DIR = ("data", "Data Challenge - Spoortunnel Best", "niet opgeschoonde data", "Setpoints")
TEST_DIR = ("data", "Data Challenge - Spoortunnel Best", "niet opgeschoonde data", "Testhistorie")
DATA_DIR = ("data", "Data Challenge - Spoortunnel Best")

# ---------------------------------------------------------------- derived tables (built once, read-only inputs)


def _fingerprint(sql):
    from ..cache import _fingerprint as database_fingerprint
    return hashlib.sha256(f"{database_fingerprint()}|{sql}".encode()).hexdigest()[:20]


def _frame(sql, params=None):
    with LOCK:
        return get_connection().execute(sql, params or []).df()


def _derived(name, sql):
    """A heavy aggregate of the foundation tables, stored under eda_output/<round>/derived/ and keyed by the database and the SQL text."""
    path = OUT_DIR / "derived" / f"{name}-{_fingerprint(sql)}.pkl"
    if os.environ.get("BETTL_DISK_CACHE", "1") != "0" and path.exists():
        try:
            with path.open("rb") as handle:
                return pickle.load(handle)
        except (OSError, pickle.UnpicklingError, EOFError):
            pass
    frame = _frame(sql)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with temporary.open("wb") as handle:
            pickle.dump(frame, handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(temporary, path)
    except OSError:
        pass
    return frame


OK_MASK = "(null_mask | placeholder_mask | suspect_mask | out_of_range_mask) = 0"
DAILY_SQL = f"""
WITH m AS (
    SELECT signal_id, local_date, count(*) AS delivered,
           count(*) FILTER (WHERE NOT ({OK_MASK})) AS problem,
           count(*) FILTER (WHERE null_mask > 0) AS empty,
           count(*) FILTER (WHERE placeholder_mask > 0) AS placeholder,
           count(*) FILTER (WHERE suspect_mask > 0) AS suspect,
           count(*) FILTER (WHERE out_of_range_mask > 0) AS out_of_range,
           sum(bit_count(null_mask)) AS empty_values
    FROM fact_measurement GROUP BY ALL)
SELECT c.signal_id, c.local_date, c.observed_minutes, c.system_wide_missing_minutes AS gap_system,
       CASE WHEN c.reason LIKE 'not delivered%' THEN CASE WHEN c.local_date = DATE '2026-10-25' THEN 1500 ELSE 1440 END ELSE 0 END AS gap_not_delivered,
       coalesce(m.delivered, 0) AS delivered, coalesce(m.problem, 0) AS problem, coalesce(m.empty, 0) AS empty,
       coalesce(m.placeholder, 0) AS placeholder, coalesce(m.suspect, 0) AS suspect, coalesce(m.out_of_range, 0) AS out_of_range,
       coalesce(m.empty_values, 0) AS empty_values
FROM measurement_coverage c LEFT JOIN m USING (signal_id, local_date)
ORDER BY 1, 2"""

_QUANTITIES = ", ".join(f"'{q}'" for q in CONTINUOUS)
RUNS_CTE = f"""
WITH m AS (
    SELECT f.signal_id, f.ts_utc, f.local_date, f.v_value, s.quantity,
           ({OK_MASK.replace('null_mask', 'f.null_mask').replace('placeholder_mask', 'f.placeholder_mask').replace('suspect_mask', 'f.suspect_mask').replace('out_of_range_mask', 'f.out_of_range_mask')}) AND f.v_value IS NOT NULL AS ok
    FROM fact_measurement f JOIN dim_signal s USING (signal_id)
    WHERE s.quantity IN ({_QUANTITIES})
), c AS (
    SELECT *, CASE WHEN NOT ok THEN 1
                   WHEN lag(ok) OVER w IS DISTINCT FROM true THEN 1
                   WHEN lag(v_value) OVER w <> v_value THEN 1
                   WHEN ts_utc - lag(ts_utc) OVER w > INTERVAL 121 SECOND THEN 1 ELSE 0 END AS brk
    FROM m WINDOW w AS (PARTITION BY signal_id ORDER BY ts_utc)
), r AS (
    SELECT *, sum(brk) OVER (PARTITION BY signal_id ORDER BY ts_utc ROWS UNBOUNDED PRECEDING) AS run_id FROM c
)"""
# A run may bridge one missing minute: the export drops 8 minutes per day (every 3 hours), which would otherwise cut every run at 179 minutes.
RUN_HIST_SQL = RUNS_CTE + """
SELECT quantity, len, count(*) AS runs FROM (SELECT quantity, signal_id, run_id, count(*) AS len FROM r WHERE ok GROUP BY ALL) GROUP BY ALL ORDER BY 1, 2"""
# Minutes per signal, local date and full run length (runs of at least 3 minutes; shorter runs are never flatlines).
RUN_DAY_SQL = RUNS_CTE + """, l AS (SELECT signal_id, local_date, ok, count(*) OVER (PARTITION BY signal_id, run_id) AS len FROM r)
SELECT signal_id, local_date, len, count(*) AS minutes FROM l WHERE ok AND len >= 3 GROUP BY ALL ORDER BY 1, 2, 3"""


UNIT_SQL = f"""
SELECT signal_id, count(*) AS valid_values, count(*) FILTER (WHERE v_value <> 0) AS nonzero_values,
       quantile_cont(abs(v_value), 0.5) FILTER (WHERE v_value <> 0) AS median_nonzero,
       quantile_cont(v_value, 0.05) AS p05, quantile_cont(v_value, 0.95) AS p95, min(v_value) AS min_value, max(v_value) AS max_value
FROM fact_measurement WHERE {OK_MASK} AND v_value IS NOT NULL GROUP BY 1 ORDER BY 1"""

BACKUP_SQL = f"""
SELECT s.signal_id, s.primary_signal_id, k.local_date, count(*) AS both_valid,
       count(*) FILTER (WHERE abs(k.v_value - p.v_value) <= 1e-9) AS equal
FROM dim_signal s
JOIN fact_measurement k ON k.signal_id = s.signal_id
JOIN fact_measurement p ON p.signal_id = s.primary_signal_id AND p.ts_utc = k.ts_utc
WHERE s.is_backup AND (k.null_mask | k.placeholder_mask | k.suspect_mask | k.out_of_range_mask) = 0
  AND (p.null_mask | p.placeholder_mask | p.suspect_mask | p.out_of_range_mask) = 0
  AND k.v_value IS NOT NULL AND p.v_value IS NOT NULL
GROUP BY ALL ORDER BY 1, 3"""

COPY_SQL = """
WITH k AS (SELECT object_key, message_hash, edge, ts_utc, coalesce(system_code, 'Unattributed') AS system_code, local_date
           FROM fact_event WHERE stream = 'logbook' AND tag_dubbel),
p AS (SELECT object_key, message_hash, edge, ts_utc, coalesce(system_code, 'Unattributed') AS system_code, local_date
      FROM fact_event WHERE stream = 'logbook' AND NOT tag_dubbel AND object_key IN (SELECT DISTINCT object_key FROM k)),
kb AS (SELECT k.*, epoch(k.ts_utc) - epoch(a.ts_utc) AS before_s FROM k ASOF LEFT JOIN p a
       ON k.object_key = a.object_key AND k.message_hash = a.message_hash AND k.edge = a.edge AND k.ts_utc >= a.ts_utc),
kf AS (SELECT kb.*, epoch(f.ts_utc) - epoch(kb.ts_utc) AS after_s FROM kb ASOF LEFT JOIN p f
       ON kb.object_key = f.object_key AND kb.message_hash = f.message_hash AND kb.edge = f.edge AND kb.ts_utc <= f.ts_utc),
pb AS (SELECT p.*, epoch(p.ts_utc) - epoch(a.ts_utc) AS before_s FROM p ASOF LEFT JOIN k a
       ON p.object_key = a.object_key AND p.message_hash = a.message_hash AND p.edge = a.edge AND p.ts_utc >= a.ts_utc),
pf AS (SELECT pb.*, epoch(f.ts_utc) - epoch(pb.ts_utc) AS after_s FROM pb ASOF LEFT JOIN k f
       ON pb.object_key = f.object_key AND pb.message_hash = f.message_hash AND pb.edge = f.edge AND pb.ts_utc <= f.ts_utc)
SELECT 'copy' AS side, system_code, local_date, least(coalesce(before_s, 1e12), coalesce(after_s, 1e12)) AS lag_s FROM kf
UNION ALL
SELECT 'original' AS side, system_code, local_date, least(coalesce(before_s, 1e12), coalesce(after_s, 1e12)) AS lag_s FROM pf"""


@lru_cache(maxsize=1)
@disk_cached
def _signals():
    frame = _frame("""SELECT s.signal_id, s.signal_name, s.object_key, s.is_backup, s.primary_signal_id, s.system_code, s.quantity, s.unit,
            s.signal_group, s.plausible_low, s.plausible_high, s.display_name_en, o.tube, o.object_class,
            coalesce(lq.label_en, s.quantity) AS quantity_en, coalesce(ls.label_en, s.system_code) AS system_source
        FROM dim_signal s JOIN dim_object o USING (object_key)
        LEFT JOIN dim_label lq ON lq.label_type = 'quantity' AND lq.raw_value = s.quantity
        LEFT JOIN dim_label ls ON ls.label_type = 'system_code' AND ls.raw_value = s.system_code
        ORDER BY s.signal_id""")
    frame["location_code"] = frame["tube"].map(b.LOCATION_OF_TUBE).fillna("other")
    frame["system"] = [b._system_label(code, source) for code, source in zip(frame["system_code"], frame["system_source"])]
    names = [display_name(value) for value in frame["display_name_en"]]
    counts = Counter(names)
    seen = Counter()
    unique = []
    for name in names:
        if counts[name] > 1:
            seen[name] += 1
            unique.append(f"{name}, unit {seen[name]}")
        else:
            unique.append(name)
    frame["signal"] = unique
    frame["unit_shown"] = [unit_display(unit, name) for unit, name in zip(frame["unit"], frame["display_name_en"])]
    frame["group_label"] = frame["signal_group"].map(GROUP_LABEL)
    frame["continuous"] = frame["quantity"].isin(CONTINUOUS)
    return frame.set_index("signal_id", drop=False)


@lru_cache(maxsize=1)
def _daily():
    return _derived("g_daily", DAILY_SQL)


@lru_cache(maxsize=1)
def run_length_histogram():
    return _derived("g_run_hist", RUN_HIST_SQL)


@lru_cache(maxsize=1)
def _run_days():
    return _derived("g_run_days", RUN_DAY_SQL)


def _weighted_percentiles(lengths, weights, levels):
    order = np.argsort(lengths)
    lengths, weights = np.asarray(lengths)[order], np.asarray(weights, dtype=float)[order]
    cumulative = np.cumsum(weights) / weights.sum()
    return {level: int(lengths[min(np.searchsorted(cumulative, q), len(lengths) - 1)]) for level, q in levels.items()}


@lru_cache(maxsize=1)
@disk_cached
def flat_thresholds():
    """Per continuous quantity (G-S2): run-length cut-offs at the 95th, 99th and 99.9th percentile of each signal's longest
    identical-value run per day (signal-days, clipped to the day), plus the literal percentiles over all runs for the sensitivity table."""
    signals = _signals()
    runs = _run_days().copy()
    # The longest run of a signal-day is clipped to the minutes of that run inside the day, so a sensor that is stuck for weeks
    # counts as at most one day per day and cannot itself push the cut-off beyond one day.
    runs["len"] = np.minimum(runs["len"], runs["minutes"])
    longest = runs.groupby(["signal_id", "local_date"])["len"].max().reset_index()
    longest["quantity"] = longest["signal_id"].map(signals["quantity"])
    daily = _daily()
    days = daily[(daily["delivered"] > 0) & daily["signal_id"].isin(signals.index[signals["continuous"]])][["signal_id", "local_date"]].copy()
    days["local_date"] = pd.to_datetime(days["local_date"]).dt.date
    longest["local_date"] = pd.to_datetime(longest["local_date"]).dt.date
    days = days.merge(longest[["signal_id", "local_date", "len"]], on=["signal_id", "local_date"], how="left")
    days["len"] = days["len"].fillna(1).astype("int64")  # no run of 3 minutes or more on that day
    days["quantity"] = days["signal_id"].map(signals["quantity"])
    hist = run_length_histogram()
    out = {}
    for quantity, part in days.groupby("quantity"):
        out[quantity] = {level: int(np.quantile(part["len"].to_numpy(), q, method="inverted_cdf")) for level, q in FLAT_LEVELS.items()}
        out[quantity]["signal_days"] = int(len(part))
        raw = hist[hist["quantity"] == quantity]
        out[quantity]["runs"] = int(raw["runs"].sum())
        out[quantity]["max"] = int(raw["len"].max())
        out[quantity]["all_runs"] = _weighted_percentiles(raw["len"].to_numpy(), raw["runs"].to_numpy(), FLAT_LEVELS)
    return out


@lru_cache(maxsize=1)
def _flat_daily():
    """Flatline minutes per signal and day at each cut-off level, and at the literal all-runs 99th percentile (sensitivity)."""
    signals = _signals()
    runs = _run_days().copy()
    runs["quantity"] = runs["signal_id"].map(signals["quantity"])
    thresholds = flat_thresholds()
    out = runs[["signal_id", "local_date"]].drop_duplicates().copy()
    for level in FLAT_LEVELS:
        cut = runs["quantity"].map({q: t[level] for q, t in thresholds.items()})
        flagged = runs[runs["len"] > cut].groupby(["signal_id", "local_date"])["minutes"].sum().rename(f"flat_{level}")
        out = out.merge(flagged.reset_index(), on=["signal_id", "local_date"], how="left")
    cut = runs["quantity"].map({q: t["all_runs"]["p99"] for q, t in thresholds.items()})
    flagged = runs[runs["len"] > cut].groupby(["signal_id", "local_date"])["minutes"].sum().rename("flat_allruns")
    out = out.merge(flagged.reset_index(), on=["signal_id", "local_date"], how="left")
    longest = runs.groupby(["signal_id", "local_date"])["len"].max().rename("longest_run").reset_index()
    out = out.merge(longest, on=["signal_id", "local_date"], how="left")
    for column in ("flat_p95", "flat_p99", "flat_p999", "flat_allruns"):
        out[column] = out[column].fillna(0).astype("int64")
    return out


@lru_cache(maxsize=1)
def _unit_stats():
    return _derived("g_unit_stats", UNIT_SQL).set_index("signal_id", drop=False)


@lru_cache(maxsize=1)
def _backup_daily():
    return _derived("g_backup_daily", BACKUP_SQL)


@lru_cache(maxsize=1)
def _copy_lags():
    frame = _derived("g_copy_lags", COPY_SQL).copy()
    frame["local_date"] = pd.to_datetime(frame["local_date"]).dt.date
    return frame


@lru_cache(maxsize=1)
@disk_cached
def _base_daily():
    """One row per signal and local date with delivered, gap and problem minutes, flatline minutes and backup mismatch minutes."""
    daily = _daily().copy()
    flat = _flat_daily()
    daily = daily.merge(flat, on=["signal_id", "local_date"], how="left")
    for column in ("flat_p95", "flat_p99", "flat_p999", "flat_allruns", "longest_run"):
        daily[column] = daily[column].fillna(0).astype("int64")
    backup = _backup_daily()
    backup = backup.assign(backup_mismatch=backup["both_valid"] - backup["equal"])[["signal_id", "local_date", "backup_mismatch", "both_valid"]]
    daily = daily.merge(backup, on=["signal_id", "local_date"], how="left")
    daily["backup_mismatch"] = daily["backup_mismatch"].fillna(0).astype("int64")
    daily["both_valid"] = daily["both_valid"].fillna(0).astype("int64")
    daily["local_date"] = pd.to_datetime(daily["local_date"]).dt.date
    return daily


# ---------------------------------------------------------------- selection helpers


def _dates(filters):
    start = filters.date_from if filters.include_commissioning else max(filters.date_from, OP_START_DATE)
    return max(start, FIRST_DATE), min(filters.date_to, LAST_DATE)


def _signal_scope(filters, systems=None, group="all"):
    signals = _signals()
    mask = pd.Series(True, index=signals.index)
    if filters.location != "all":
        mask &= signals["location_code"] == filters.location
    if systems:
        mask &= signals["system_code"].isin(systems)
    if group != "all":
        mask &= signals["signal_group"] == GROUP_CODE[group]
    return signals[mask]


def _selection(filters, systems=None, group="all", include_delivery_gaps=False, flat=DEFAULT_FLAT):
    """Daily rows in scope with the usable and denominator minutes for the chosen delivery-gap setting."""
    start, end = _dates(filters)
    scope = _signal_scope(filters, systems, group)
    daily = _base_daily()
    rows = daily[(daily["local_date"] >= start) & (daily["local_date"] <= end) & daily["signal_id"].isin(scope.index)].copy()
    rows["flatline"] = rows[f"flat_{flat}"]
    rows["gap_all"] = rows["gap_system"] + rows["gap_not_delivered"]
    rows["gap"] = rows["gap_all"] if include_delivery_gaps else 0
    rows["denominator"] = rows["delivered"] + rows["gap"]
    rows["unusable"] = rows["problem"] + rows["flatline"] + rows["gap"]
    rows["usable"] = rows["denominator"] - rows["unusable"]
    return rows, scope


def _per_signal(rows, scope):
    sums = rows.groupby("signal_id")[["delivered", "denominator", "usable", "problem", "empty", "placeholder", "suspect", "out_of_range",
                                      "flatline", "gap", "gap_all", "backup_mismatch", "both_valid", "empty_values"]].sum()
    sums = sums[sums["denominator"] > 0]
    sums["validity"] = sums["usable"] / sums["denominator"]
    joined = scope.join(sums, how="inner")
    return joined


def _kde_valley(values, low_max=0.3, high_min=0.5, fallback=DEAD_FALLBACK):
    """Valley of a Gaussian kernel density of validity between the near-zero group and the main group (G-S1)."""
    x = np.asarray(values, dtype=float)
    out = {"n": int(len(x)), "fallback": fallback}
    if len(x) < 20:
        out.update(cutoff=fallback, clear=False, basis=f"Too few signals (n = {len(x)}); the fallback of {fallback * 100:.0f}% is used.")
        return out
    bandwidth = max(float(np.std(x, ddof=1) * len(x) ** (-1 / 5)), 0.03)
    grid = np.linspace(0, 1, 501)
    density = np.exp(-0.5 * ((grid[:, None] - x[None, :]) / bandwidth) ** 2).sum(axis=1) / (len(x) * bandwidth * math.sqrt(2 * math.pi))
    maxima = [i for i in range(1, len(grid) - 1) if density[i - 1] < density[i] >= density[i + 1]]
    if density[0] > density[1]:
        maxima.insert(0, 0)
    low = [i for i in maxima if grid[i] <= low_max]
    high = [i for i in maxima if grid[i] >= high_min]
    out.update(bandwidth=bandwidth, curve=[{"validity": float(g), "density": float(d)} for g, d in zip(grid[::10], density[::10])])
    if low and high:
        peak_low, peak_high = max(low, key=lambda i: density[i]), max(high, key=lambda i: density[i])
        between = range(peak_low + 1, peak_high)
        if between:
            valley = min(between, key=lambda i: density[i])
            ratio = float(density[valley] / min(density[peak_low], density[peak_high]))
            cutoff = round(float(grid[valley]) * 20) / 20  # rounded to 5 percentage points
            if ratio < 0.5 and 0 < cutoff < 1:
                out.update(cutoff=cutoff, clear=True, valley=float(grid[valley]), ratio=ratio,
                           basis=(f"Valley of the validity density at {grid[valley] * 100:.1f}% between the near-zero group (peak at "
                                  f"{grid[peak_low] * 100:.1f}%) and the main group (peak at {grid[peak_high] * 100:.1f}%), rounded to "
                                  f"{cutoff * 100:.0f}%; n = {len(x)} signals."))
                return out
    out.update(cutoff=fallback, clear=False,
               basis=f"No clear valley between a near-zero group and the main group of validity scores; the fallback of {fallback * 100:.0f}% is used (n = {len(x)} signals).")
    return out


def _cutoffs(validity):
    dead = _kde_valley(validity)
    alive = [v for v in validity if v >= dead["cutoff"]]
    degraded = min(float(np.quantile(alive, DEGRADED_Q)), DEGRADED_FLOOR) if alive else 0.0
    return dead, degraded


def _status(validity, dead_cut, degraded_cut):
    if validity < dead_cut:
        return "dead"
    if validity < degraded_cut:
        return "degraded"
    return "healthy"


def _health(filters, systems=None, group="all", include_delivery_gaps=False, flat=DEFAULT_FLAT):
    return _health_memo(filters, tuple(systems) if systems else None, group, include_delivery_gaps, flat)


@lru_cache(maxsize=16)
def _reference_cutoffs(filters, include_delivery_gaps, flat):
    """Status cut-offs from every signal in the period (all systems, groups and locations), so a signal keeps its status when the
    selection narrows to a few systems; only the date range and the delivery-gap and flatline settings change them."""
    reference = filters.model_copy(update={"location": "all"})
    rows, scope = _selection(reference, None, "all", include_delivery_gaps, flat)
    per = _per_signal(rows, scope)
    if per.empty:
        return None, 0.0, []
    dead, degraded = _cutoffs(per["validity"].tolist())
    return dead, degraded, per["validity"].tolist()


@lru_cache(maxsize=64)
def _health_memo(filters, systems, group, include_delivery_gaps, flat):
    rows, scope = _selection(filters, list(systems) if systems else None, group, include_delivery_gaps, flat)
    per = _per_signal(rows, scope)
    if per.empty:
        return per, None, 0.0, rows
    dead, degraded, _ = _reference_cutoffs(filters, include_delivery_gaps, flat)
    per["status"] = [_status(v, dead["cutoff"], degraded) for v in per["validity"]]
    return per, dead, degraded, rows


# ---------------------------------------------------------------- result helper

LABELS = {"signal": "Signal", "system": "System", "quantity_en": "Quantity", "unit": "Unit (source label)", "unit_shown": "Unit shown",
          "coverage_pct": "Coverage", "empty_pct": "Empty", "placeholder_pct": "Placeholder", "suspect_pct": "Suspect",
          "out_of_range_pct": "Out of range", "flatline_pct": "Flatline", "backup_mismatch_pct": "Backup mismatch", "validity_pct": "Validity",
          "status": "Status", "healthy": "Healthy", "degraded": "Degraded", "dead": "Dead", "signals": "Signals", "date": "Date",
          "group": "Signal group", "usable_pct": "Usable share", "problem": "Problem type", "share_pct": "Share of minutes", "minutes": "Minutes",
          "delivered": "Delivered minutes", "messages": "Messages", "orphan_ends": "Orphan ends", "duplicate_starts": "Duplicate starts",
          "no_end": "Outages without a logged end", "no_end_inferred": "Of which end inferred", "flapping": "Flapping segments",
          "orphan_per_1000": "Orphan ends per 1,000 messages (whole delivery)", "messages_whole": "Messages (whole delivery)", "duplicate_per_1000": "Duplicate starts per 1,000 messages",
          "no_end_per_1000": "Outages without end per 1,000 messages", "flapping_per_1000": "Flapping segments per 1,000 messages",
          "copy_lag_median_s": "Backup copy lag, median", "copy_lag_p95_s": "Backup copy lag, 95th percentile",
          "copy_unmatched_pct": "Backup copies without a match", "plc_pct": "PLC format", "system_format_pct": "System format", "other_format_pct": "Other format",
          "priority_switch": "Priority switch date", "priority_0": "Priority 0 messages", "priority_5": "Priority 5 messages", "priority_8": "Priority 8 messages",
          "component_type": "Component type", "components": "Components", "capability": "Capability", "value": "Value", "blind_spot": "Blind spot",
          "issue_id": "Issue", "type": "Type", "description": "Description", "evidence": "Evidence", "action": "Suggested action",
          "source": "Source", "parameter": "Parameter", "component": "Component", "old_value": "Old value", "new_value": "New value",
          "snapshot": "Snapshot", "from_snapshot": "From snapshot", "kind": "Kind", "note": "Delivery note", "detail": "Detail",
          "validity_7d_pct": "Validity, last 7 days", "baseline_pct": "Earlier median", "drop_pct": "Drop", "flagged_since": "Flagged since",
          "hour_local": "Hour", "mean_valid": "Mean of usable values", "min_valid": "Lowest usable value", "max_valid": "Highest usable value",
          "n_observed": "Minutes delivered", "n_empty": "Empty minutes", "n_placeholder": "Placeholder minutes", "n_suspect": "Suspect minutes",
          "n_out_of_range": "Out-of-range minutes", "placeholder_value": "Placeholder value", "ts_local": "Time", "event": "Event",
          "state": "Message", "flapping_segment": "In a flapping segment", "backup_copy": "Backup copy", "observed_range": "Observed range",
          "typical_range": "Typical range", "median_nonzero": "Median of non-zero values", "fits_unit": "Unit that fits", "flag": "Flag",
          "basis": "Basis", "equal_pct": "Equal minutes", "both_valid": "Minutes with both values usable", "primary": "Primary signal",
          "cutoff": "Cut-off", "variant": "Variant", "threshold_min": "Run length cut-off", "runs": "Runs", "quantity": "Quantity",
          "longest_run_min": "Longest run", "flat_signals": "Signals with flatlines", "measure": "Measure", "count": "Count",
          "snapshots": "Snapshots", "detectors": "Detectors", "flagged": "Flagged signals", "assessed": "Signals assessed", "burden_pct": "Alert burden",
          "month": "Month", "rate": "Rate", "lag_kind": "Measure"}
FORMATS = {"value": "number", "old_value": "number", "new_value": "number", "median_nonzero": "number", "mean_valid": "number",
           "min_valid": "number", "max_valid": "number", "placeholder_value": "number", "date": "timestamp", "flagged_since": "timestamp",
           "threshold_min": "number", "longest_run_min": "number", "cutoff": "number", "copy_lag_median_s": "duration_s", "copy_lag_p95_s": "duration_s"}


def _period_text(filters):
    start, end = _dates(filters)
    return f"{start:%d %b} to {end:%d %b %Y}"


def _scope(filters, extra=None):
    location = {"all": "All locations", "T.00": "Station platform", "T.10": "Tube 1 (west)", "T.20": "Tube 2 (east)",
                "T.81": "North pump cellar", "T.95": "South pump cellar"}[filters.location]
    parts = [_period_text(filters), location]
    if extra:
        parts.extend(extra if isinstance(extra, list) else [extra])
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


def _health_scope(filters, systems, group, gaps, extra=None):
    items = [(f"{len(systems)} system" + ("s" if len(systems) > 1 else "")) if systems else "All systems",
             {"all": "All signals", "electrical": "Electrical signals", "non-electrical": "Non-electrical signals"}[group],
             "Delivery gaps counted as unusable" if gaps else "Delivery gaps excluded"]
    if extra:
        items.extend(extra if isinstance(extra, list) else [extra])
    return _scope(filters, items)


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, tables=None, source=SOURCE_MEASURE, empty=EMPTY):
    records = json_safe(data or [])
    names = list(dict.fromkeys(name for record in records for name in record))
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    start, end = _dates(filters)
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or ["fact_measurement", "measurement_coverage", "dim_signal", "dim_object"],
                                      "labels": "Foundation dictionary display names; source codes only in hover."},
                          chart_hint={"scope_caption": scope, "empty_message": empty,
                                      "source_note": f"{source}, {start:%d %B} to {end:%d %B %Y}", **json_safe(hint or {})})


def _pct(part, whole):
    return float(part) / float(whole) * 100 if whole else None


HEALTH_DOC = ("A signal is one measured quantity of one piece of equipment, delivered as one value per minute. A minute is usable when its value "
              "is present, is not a placeholder (a fixed code that stands for 'no value'), is not suspect (an 'unknown' code), is within the "
              "plausible range and is not part of a flatline (the same value repeated for unusually long). The validity score is the share of "
              "delivered minutes that are usable. Minutes missing because of the data export (delivery gaps) are left out by default.")

# ---------------------------------------------------------------- signal health


@register(id="signal_health_kpis", question="How many measurement signals are healthy, degraded or dead, and how much of the measurement data is usable?",
          when_to_use="Use for the headline numbers of the data health page: signals assessed, status counts, the usable share of measurement minutes, data errors found, detectors with fault reporting switched off and monitoring blind spots.",
          how_to_read=HEALTH_DOC + " A dead signal has a validity below the valley of the validity distribution; a degraded signal is below the 5th percentile of the signals that are not dead. Both cut-offs are data-driven proposals.",
          outputs="Headline metrics G-K1 to G-K6; one row per status with the signal count.")
def signal_health_kpis(filters: Filters, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                       include_delivery_gaps: bool = False):
    per, dead, degraded, rows = _health(filters, systems, signal_group, include_delivery_gaps)
    counts = Counter(per["status"]) if not per.empty else Counter()
    usable = _pct(per["usable"].sum(), per["denominator"].sum()) if not per.empty else None
    electrical = int((per["signal_group"] == "stroom").sum()) if not per.empty else 0
    register_rows = _issue_rows()
    errors = sum(1 for r in register_rows if r["type"] == "Unit or label error")
    config = configuration_data()
    latest = config["snapshots"][-1] if config["snapshots"] else None
    suppressed = len({r["object_key"] for r in config["suppressed"] if r["snapshot"] == latest})
    coverage = _coverage_rows()
    blind = [r for r in coverage if r["blind_spot"]]
    data = [{"status": status.capitalize(), "signals": counts.get(status, 0)} for status in STATUS_ORDER]
    headline = [dict(id="G-K1", label="Signals assessed", value=len(per), unit="signals"),
                dict(id="G-K1-electrical", label="Electrical signals assessed", value=electrical, unit="signals"),
                dict(id="G-K1-non-electrical", label="Non-electrical signals assessed", value=len(per) - electrical, unit="signals"),
                dict(id="G-K2-healthy", label="Healthy signals", value=counts.get("healthy", 0), unit="signals"),
                dict(id="G-K2-degraded", label="Degraded signals", value=counts.get("degraded", 0), unit="signals"),
                dict(id="G-K2-dead", label="Dead signals", value=counts.get("dead", 0), unit="signals"),
                dict(id="G-K3", label="Usable measurement minutes", value=usable, unit="percent"),
                dict(id="G-K4", label="Data errors found (unit or label; whole delivery, all systems)", value=errors, unit="issues"),
                dict(id="G-K5", label="Detectors with fault reporting switched off (latest snapshot, all systems)", value=suppressed, unit="detectors"),
                dict(id="G-K6", label="Monitoring blind spots (component types; whole delivery, all systems)", value=len(blind), unit="types")]
    return _result("signal_health_kpis", f"{len(per):,} signals assessed: {counts.get('healthy', 0):,} healthy, {counts.get('degraded', 0):,} degraded, "
                   f"{counts.get('dead', 0):,} dead" if not per.empty else "No signals in this selection", filters, data,
                   scope=_health_scope(filters, systems, signal_group, include_delivery_gaps), headline=headline, n=len(per),
                   hint={"dead_cutoff": dead["cutoff"] if dead else None, "degraded_cutoff": degraded, "dead_basis": dead["basis"] if dead else None,
                         "usable_minutes": int(per["usable"].sum()) if not per.empty else 0,
                         "denominator_minutes": int(per["denominator"].sum()) if not per.empty else 0,
                         "blind_spot_types": [r["component_type"] for r in blind]},
                   caveats=["Status cut-offs are data-driven proposals; they move with the selection."])


@register(id="signal_status_by_system", question="Which systems have degraded or dead measurement signals?",
          when_to_use="Use to see, per system, how many of its measurement signals are healthy, degraded or dead.",
          how_to_read=HEALTH_DOC + " Bars are stacked per system; the totals add up to the number of signals assessed.",
          outputs="One row per system and status with the signal count.")
def signal_status_by_system(filters: Filters, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                            include_delivery_gaps: bool = False):
    per, dead, degraded, _ = _health(filters, systems, signal_group, include_delivery_gaps)
    data = []
    if not per.empty:
        for (code, system), part in per.groupby(["system_code", "system"]):
            counts = Counter(part["status"])
            for status in STATUS_ORDER:
                data.append({"system": system, "status": status.capitalize(), "signals": counts.get(status, 0), "system_code": code})
    total_dead = int((per["status"] == "dead").sum()) if not per.empty else 0
    healthy = int((per["status"] == "healthy").sum()) if not per.empty else 0
    dead_text = f"{total_dead} {'is' if total_dead == 1 else 'are'} effectively dead" if total_dead else "none is effectively dead"
    if per.empty:
        title = "No signals in this selection"
    elif healthy * 2 > len(per):
        title = f"Most signals are healthy; {dead_text}"
    else:
        title = f"{healthy} of {len(per)} signals are healthy; {dead_text}"
    return _result("signal_status_by_system", title, filters, data, scope=_health_scope(filters, systems, signal_group, include_delivery_gaps),
                   n=len(per), hint={"dead_cutoff": dead["cutoff"] if dead else None, "degraded_cutoff": degraded})


@register(id="signal_quality_daily", question="How did the usable share of measurement minutes change from day to day?",
          when_to_use="Use to see days with data problems for electrical and non-electrical signals, such as the empty values in early June and the October delivery change.",
          how_to_read=HEALTH_DOC + " Each line is the daily usable share of one signal group. The October delivery contains only electrical signals, so the non-electrical line ends on 30 September.",
          outputs="One row per day and signal group with usable and delivered minutes; monthly totals per signal in the hint.")
def signal_quality_daily(filters: Filters, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                         include_delivery_gaps: bool = False):
    rows, scope = _selection(filters, systems, signal_group, include_delivery_gaps)
    rows = rows.merge(scope[["signal_id", "signal_group"]].reset_index(drop=True), on="signal_id")
    data = []
    for (day, code), part in rows.groupby(["local_date", "signal_group"]):
        denominator = int(part["denominator"].sum())
        if denominator == 0:
            continue
        data.append({"date": day.isoformat(), "group": GROUP_LABEL[code], "usable_pct": _pct(part["usable"].sum(), denominator),
                     "delivered": int(part["delivered"].sum()), "minutes": denominator, "empty_values": int(part["empty_values"].sum()),
                     "signals": int((part["denominator"] > 0).sum())})
    monthly = []
    rows["month"] = [d.strftime("%Y-%m") for d in rows["local_date"]]
    for (month, code), part in rows.groupby(["month", "signal_group"]):
        if part["denominator"].sum():
            monthly.append({"month": month, "group": GROUP_LABEL[code], "usable_pct": _pct(part["usable"].sum(), part["denominator"].sum()),
                            "signals": int(part.loc[part["denominator"] > 0, "signal_id"].nunique())})
    low = min(data, key=lambda r: r["usable_pct"]) if data else None
    start, end = _dates(filters)
    notes = []
    if start <= date(2026, 6, 6):
        notes.append({"date": "2026-06-01", "text": "Empty values on 1 to 6 June"})
    elif start <= date(2026, 6, 30):
        notes.append({"date": start.isoformat(), "text": "All empty values fall on 1 to 6 June, before this start; include commissioning to see the dip"})
    if end >= date(2026, 10, 1) and start <= date(2026, 10, 1):
        notes.append({"date": "2026-10-01", "text": "October delivery: electrical signals only"})
    if include_delivery_gaps and start <= date(2026, 8, 31):
        notes.append({"date": max(start, date(2026, 6, 1)).isoformat(), "text": "8 missing minutes per day in June to August"})
    title = (f"Measurement quality over time: lowest day {low['date']} at {low['usable_pct']:.1f}% usable" if low else "No measurement days in this selection")
    return _result("signal_quality_daily", title, filters, data, scope=_health_scope(filters, systems, signal_group, include_delivery_gaps),
                   n=len(data), hint={"annotations": notes, "monthly": monthly,
                                      "empty_before_selection": start > date(2026, 6, 6)},
                   caveats=["All empty source values are on 1 to 6 June, before the operational period; include commissioning to see them."]
                   if start > date(2026, 6, 6) else [])


def _catalogue(filters, systems=None, signal_group="all", include_delivery_gaps=False, flat=DEFAULT_FLAT):
    per, dead, degraded, rows = _health(filters, systems, signal_group, include_delivery_gaps, flat)
    out = []
    if per.empty:
        return out, dead, degraded, per
    for sid, row in per.iterrows():
        d = row["denominator"]
        expected = row["delivered"] + row["gap_all"]
        out.append({"signal": row["signal"], "system": row["system"], "quantity_en": row["quantity_en"], "unit": row["unit"],
                    "unit_shown": row["unit_shown"], "coverage_pct": _pct(row["delivered"], expected),
                    "empty_pct": _pct(row["empty"], d), "placeholder_pct": _pct(row["placeholder"], d), "suspect_pct": _pct(row["suspect"], d),
                    "out_of_range_pct": _pct(row["out_of_range"], d), "flatline_pct": _pct(row["flatline"], d) if row["continuous"] else None,
                    "backup_mismatch_pct": _pct(row["backup_mismatch"], row["both_valid"]) if row["is_backup"] else None,
                    "validity_pct": row["validity"] * 100, "status": row["status"].capitalize(),
                    "delivered": int(row["delivered"]), "denominator": int(d), "usable": int(row["usable"]),
                    "empty": int(row["empty"]), "placeholder": int(row["placeholder"]), "suspect": int(row["suspect"]),
                    "out_of_range": int(row["out_of_range"]), "flatline": int(row["flatline"]), "backup_mismatch": int(row["backup_mismatch"]),
                    "signal_group": row["signal_group"], "system_code": row["system_code"], "signal_id": int(sid), "object_key": row["object_key"]})
    out.sort(key=lambda r: (STATUS_ORDER.index(r["status"].lower()) * -1, r["validity_pct"], r["signal"]))
    return out, dead, degraded, per


@register(id="signal_health_catalogue", question="Which signals are dead or degraded, and what kind of problems do they have?",
          when_to_use="Use for the signal health catalogue: every signal with its coverage, the share of empty, placeholder, suspect, out-of-range and flatline minutes, its validity and status. The hint holds the status cut-offs (with sensitivity) and the flatline cut-offs.",
          how_to_read=HEALTH_DOC + " Status cut-offs (proposal): dead below the valley of a kernel density estimate (a smoothed histogram) of validity between the near-zero group and the rest (fallback 50%); degraded below the 5th percentile of the other signals, capped at 99.9% so that a loss under 0.1% of minutes is never called degraded. A flatline is a run of identical values longer than the 99th percentile of the longest run per signal and day for its quantity (proposal), checked only for continuous quantities; motor currents are excluded because 0 A on an idle fan or pump is normal. A run may bridge one missing minute.",
          outputs="One row per signal (dead and degraded first); cut-offs, sensitivity tables and flatline thresholds in the hint.")
def signal_health_catalogue(filters: Filters, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                            include_delivery_gaps: bool = False, flatline_level: FlatLevel = DEFAULT_FLAT):
    out, dead, degraded, per = _catalogue(filters, systems, signal_group, include_delivery_gaps, flatline_level)
    sensitivity, flat_sens = [], []
    if not per.empty:
        values = np.asarray(_reference_cutoffs(filters, include_delivery_gaps, flatline_level)[2])
        for label, cut in (("10%", 0.10), ("25%", 0.25), (f"proposal {dead['cutoff'] * 100:.0f}%", dead["cutoff"]), ("50%", 0.50), ("75%", 0.75)):
            alive = values[values >= cut]
            for q in (0.01, DEGRADED_Q, 0.10):
                deg = min(float(np.quantile(alive, q)), DEGRADED_FLOOR) if len(alive) else 0.0
                sensitivity.append({"variant": f"dead below {label}, degraded below the {ORDINAL[q]} percentile",
                                    "dead": int((values < cut).sum()), "degraded": int(((values >= cut) & (values < deg)).sum()),
                                    "healthy": int((values >= max(cut, deg)).sum()), "cutoff": deg * 100})
        for level in (*FLAT_LEVELS, "allruns"):
            rows, scope = _selection(filters, systems, signal_group, include_delivery_gaps, level)
            cont = rows[rows["signal_id"].isin(scope.index[scope["continuous"]])]
            sums = cont.groupby("signal_id")[["flatline", "denominator"]].sum()
            flat_sens.append({"variant": {"p95": "95th percentile of daily longest runs", "p99": "99th percentile of daily longest runs (proposal)",
                                          "p999": "99.9th percentile of daily longest runs",
                                          "allruns": "99th percentile of all runs (literal reading, not used)"}[level],
                              "minutes": int(sums["flatline"].sum()), "share_pct": _pct(sums["flatline"].sum(), sums["denominator"].sum()),
                              "flat_signals": int((sums["flatline"] > 0).sum())})
    thresholds = [{"quantity": TYPICAL[q][0] + (f" ({q[-2:]})" if q.startswith("Spanning") else "") if q in TYPICAL else q,
                   "threshold_min": t[flatline_level], "p95": t["p95"], "p99": t["p99"], "p999": t["p999"], "signal_days": t["signal_days"],
                   "all_runs_p99": t["all_runs"]["p99"], "runs": t["runs"], "longest_run_min": t["max"]} for q, t in sorted(flat_thresholds().items())]
    counts = Counter(r["status"] for r in out)
    return _result("signal_health_catalogue", f"{counts.get('Dead', 0)} dead and {counts.get('Degraded', 0)} degraded signals out of {len(out):,}" if out else "No signals in this selection",
                   filters, out, scope=_health_scope(filters, systems, signal_group, include_delivery_gaps), n=len(out),
                   hint={"dead_cutoff": dead["cutoff"] if dead else None, "degraded_cutoff": degraded, "dead_basis": dead["basis"] if dead else None,
                         "degraded_basis": (f"5th percentile of the validity of the {int((values >= dead['cutoff']).sum())} signals in the period that are not dead "
                                            f"({float(np.quantile(values[values >= dead['cutoff']], DEGRADED_Q)) * 100:.2f}%), capped at "
                                            f"{DEGRADED_FLOOR * 100:.1f}% so that a signal losing less than 0.1% of its minutes is not called degraded; "
                                            f"cut-off used: {degraded * 100:.2f}%. Cut-offs come from all signals in the period, so a signal keeps its "
                                            f"status when fewer systems are selected.") if dead and (values >= dead['cutoff']).any() else None,
                         "density": dead.get("curve", []) if dead else [], "sensitivity": sensitivity, "flat_thresholds": thresholds,
                         "flat_sensitivity": flat_sens, "flatline_level": flatline_level},
                   caveats=["Cut-offs are proposals; see the sensitivity tables.", "Flatline minutes are counted only for continuous quantities."])


@register(id="problem_type_matrix", question="What kind of data problems occur, and in which systems?",
          when_to_use="Use to compare systems by problem type: empty, placeholder, suspect, out-of-range, flatline and backup mismatch minutes.",
          how_to_read=HEALTH_DOC + " Each cell is the share of the system's delivered minutes with that problem; a minute can have more than one problem type, so the cells of a row can add up to more than the unusable share. Backup mismatch is the share of minutes in which a backup copy signal differs from its primary signal, counted on the backup signal.",
          outputs="One row per system and problem type with minutes and share; the totals per system match the signal health catalogue.")
def problem_type_matrix(filters: Filters, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                        include_delivery_gaps: bool = False):
    out, _, _, per = _catalogue(filters, systems, signal_group, include_delivery_gaps)
    data = []
    if not per.empty:
        for (code, system), part in per.groupby(["system_code", "system"]):
            denominator = part["denominator"].sum()
            for problem in PROBLEMS:
                minutes = int(part[problem].sum())
                data.append({"system": system, "problem": PROBLEM_LABELS[problem], "minutes": minutes, "share_pct": _pct(minutes, denominator),
                             "denominator": int(denominator), "system_code": code})
    worst = max(data, key=lambda r: r["share_pct"] or 0) if data else None
    title = (f"What kind of problems, where: most is {worst['problem'].lower()} in {worst['system']} ({worst['share_pct']:.1f}%)"
             if worst and worst["share_pct"] else "What kind of problems, where: no problem minutes in this selection")
    return _result("problem_type_matrix", title, filters, data, scope=_health_scope(filters, systems, signal_group, include_delivery_gaps), n=len(per))


# ---------------------------------------------------------------- unit plausibility and backup agreement


def _unit_rows():
    signals, stats = _signals(), _unit_stats()
    out = []
    for sid, sig in signals.iterrows():
        typical = TYPICAL.get(sig["quantity"])
        if typical is None:
            continue
        name, unit_expected, low, high, mlow, mhigh, valid_units, alternatives, basis = typical
        st = stats.loc[sid] if sid in stats.index else None
        median_nz = float(st["median_nonzero"]) if st is not None and pd.notna(st["median_nonzero"]) else None
        nonzero = int(st["nonzero_values"]) if st is not None else 0
        flags, fits = [], None
        label_ok = sig["unit"] in valid_units
        if not label_ok:
            if sig["unit"] in alternatives:
                factor = alternatives[sig["unit"]]
                converted = median_nz * factor if (median_nz is not None and factor) else None
                if converted is not None and nonzero >= UNIT_MIN_VALUES and (converted < mlow / UNIT_FACTOR or converted > mhigh * UNIT_FACTOR):
                    ratio = (mlow / converted) if converted < mlow else (converted / mhigh)
                    flags.append(f"Values are about {fmt_number(ratio, 0)} times outside the typical range when read in {sig['unit']}")
            elif sig["unit"] in ("[-]", "", None):
                flags.append("No unit in the source label")
            else:
                flags.append(f"Unit label '{sig['unit']}' does not fit a {name.lower()}")
        if median_nz is not None and nonzero >= UNIT_MIN_VALUES and (flags or not label_ok):
            candidates = {unit_expected: 1, **{u: f for u, f in alternatives.items() if f}}
            for unit, factor in candidates.items():
                converted = median_nz * factor
                if mlow <= converted <= mhigh:
                    fits = unit or "no unit"
                    break
        elif median_nz is not None and nonzero >= UNIT_MIN_VALUES and not (mlow / UNIT_FACTOR <= median_nz <= mhigh * UNIT_FACTOR):
            ratio = (mlow / median_nz) if median_nz < mlow else (median_nz / mhigh)
            flags.append(f"Median of non-zero values is about {fmt_number(ratio, 0)} times outside the typical range")
        enough = nonzero >= UNIT_MIN_VALUES
        out.append({"signal": sig["signal"], "system": sig["system"], "quantity_en": name, "unit": sig["unit"] or "none",
                    "typical_range": f"{fmt_number(low)} to {fmt_number(high)} {unit_expected}".strip(),
                    "observed_range": (f"{fmt_number(st['p05'])} to {fmt_number(st['p95'])}" if st is not None else "Not available"),
                    "median_nonzero": median_nz, "nonzero_values": nonzero,
                    "flag": "; ".join(flags) if flags else ("Plausible" if enough else "Too few non-zero values to judge"),
                    "flagged": bool(flags), "fits_unit": fits, "basis": basis, "signal_id": int(sid), "system_code": sig["system_code"],
                    "quantity_code": sig["quantity"]})
    return out


@lru_cache(maxsize=1)
@disk_cached
def _unit_cache():
    return _unit_rows()


@register(id="unit_plausibility", question="Do the observed values fit the unit in the signal's label?",
          when_to_use="Use to find unit or label errors, such as a wind speed labelled mm/s whose values are typical for m/s.",
          how_to_read="Each quantity has a documented typical range and a band in which the median of its non-zero values normally lies (the typical range table, a proposal). A signal is flagged when its unit label does not fit the quantity, or when its median non-zero value is outside that band by a factor of 10 or more; the check then names the unit that would fit. Signals with fewer than 100 non-zero usable values are not judged. Values come from usable minutes over the whole delivery.",
          outputs="One row per signal with typical range, observed 5th to 95th percentile, median of non-zero values, flag and the unit that fits; the typical range table in the hint.")
def unit_plausibility(filters: Filters, systems: list[str] | None = None, flagged_only: bool = False):
    rows = [dict(r) for r in _unit_cache()]
    scope = _signal_scope(filters, systems)
    rows = [r for r in rows if r["signal_id"] in scope.index and (r["flagged"] or not flagged_only)]
    rows.sort(key=lambda r: (not r["flagged"], r["system"], r["signal"]))
    table = [{"quantity": v[0], "unit": v[1] or "no unit", "typical_range": f"{fmt_number(v[2])} to {fmt_number(v[3])}",
              "median_band": f"{fmt_number(v[4])} to {fmt_number(v[5])}", "basis": v[8]} for v in TYPICAL.values()]
    seen, typical = set(), []
    for row in table:
        if row["quantity"] not in seen:
            seen.add(row["quantity"])
            typical.append(row)
    flagged = [r for r in rows if r["flagged"]]
    by_quantity = Counter(r["quantity_en"] for r in flagged)
    return _result("unit_plausibility", f"{len(flagged)} signals have a unit or label that does not fit their values" if flagged else "No unit mismatches found",
                   filters, rows, scope=_scope(filters, "Whole delivery, usable minutes"), n=len(rows),
                   headline=[dict(id="G-S3-flagged", label="Signals with a unit or label flag", value=len(flagged), unit="signals")],
                   hint={"typical_table": typical, "flagged_by_quantity": dict(by_quantity), "factor": UNIT_FACTOR, "min_values": UNIT_MIN_VALUES},
                   caveats=["The typical range table is a proposal based on general engineering knowledge; it is not a ProRail rule."])


@register(id="backup_agreement", question="Do backup copies agree with their primary signals and logbook messages?",
          when_to_use="Use to check the backup copies: the second delivery of the same measurement or logbook message by a backup control computer (PLC).",
          how_to_read="Measurements: the share of minutes in which a backup signal shows exactly the same usable value as its primary signal. Logbook: a backup copy matches an original message of the same component, text and direction within 1 hour (proposal); the lag is the time between them. Copies without a match, and originals of components with backups that have no copy, are counted as disagreement.",
          outputs="One row per backup signal pair (measurement) and per system (logbook copy lag); summary numbers in the headline.")
def backup_agreement(filters: Filters):
    start, end = _dates(filters)
    signals = _signals()
    backup = _backup_daily()
    backup = backup[(pd.to_datetime(backup["local_date"]).dt.date >= start) & (pd.to_datetime(backup["local_date"]).dt.date <= end)]
    rows = []
    for sid, part in backup.groupby("signal_id"):
        sig = signals.loc[sid]
        both, equal = int(part["both_valid"].sum()), int(part["equal"].sum())
        rows.append({"kind": "measurement", "signal": sig["signal"], "primary": signals.loc[int(sig["primary_signal_id"])]["signal"],
                     "system": sig["system"], "both_valid": both, "equal_pct": _pct(equal, both), "system_code": sig["system_code"], "signal_id": int(sid)})
    lags = _copy_lags()
    lags = lags[(lags["local_date"] >= start) & (lags["local_date"] <= end)]
    names = dict(zip(signals["system_code"], signals["system"]))
    copy_rows = []
    for code, part in lags.groupby("system_code"):
        copies = part[part["side"] == "copy"]
        originals = part[part["side"] == "original"]
        matched = copies[copies["lag_s"] <= COPY_MATCH_S]["lag_s"]
        copy_rows.append({"kind": "logbook", "system": names.get(code) or b._system_label(code, None), "copies": int(len(copies)),
                          "copy_lag_median_s": float(matched.median()) if len(matched) else None,
                          "copy_lag_p95_s": float(matched.quantile(0.95)) if len(matched) else None,
                          "copy_unmatched_pct": _pct((copies["lag_s"] > COPY_MATCH_S).sum(), len(copies)),
                          "originals_without_copy_pct": _pct((originals["lag_s"] > COPY_MATCH_S).sum(), len(originals)), "system_code": code})
    copies = lags[lags["side"] == "copy"]
    matched = copies[copies["lag_s"] <= COPY_MATCH_S]["lag_s"]
    originals = lags[lags["side"] == "original"]
    total_both = sum(r["both_valid"] for r in rows)
    equal_share = _pct(sum(r["both_valid"] * (r["equal_pct"] or 0) / 100 for r in rows), total_both)
    headline = [dict(id="G-S4-equal", label="Backup measurement minutes equal to the primary", value=equal_share, unit="percent"),
                dict(id="G-S4-lag-median", label="Logbook backup copy lag, median", value=float(matched.median()) if len(matched) else None, unit="seconds"),
                dict(id="G-S4-lag-p95", label="Logbook backup copy lag, 95th percentile", value=float(matched.quantile(0.95)) if len(matched) else None, unit="seconds"),
                dict(id="G-S4-unmatched", label="Logbook backup copies without a matching original", value=_pct((copies["lag_s"] > COPY_MATCH_S).sum(), len(copies)), unit="percent"),
                dict(id="G-S4-no-copy", label="Originals of backed-up components without a copy", value=_pct((originals["lag_s"] > COPY_MATCH_S).sum(), len(originals)), unit="percent"),
                dict(id="G-S4-copies", label="Logbook backup copies", value=int(len(copies)), unit="messages")]
    return _result("backup_agreement", (f"Backup measurement copies agree in {equal_share:.1f}% of minutes; logbook copies follow after a median of "
                                        f"{fmt_duration(float(matched.median()))}" if (rows and len(matched)) else "Backup agreement"),
                   filters, rows + copy_rows, scope=_scope(filters), headline=headline, n=len(rows) + len(copy_rows),
                   tables=["fact_measurement", "fact_event", "dim_signal"], source=SOURCE,
                   hint={"match_window_s": COPY_MATCH_S},
                   caveats=["The 1-hour match window for logbook copies is a proposal."])


# ---------------------------------------------------------------- logbook consistency


@lru_cache(maxsize=1)
@disk_cached
def _flapping_segments():
    """Operational-period flapping outage segments (shared pattern classes, round 4) with component and system."""
    classes = se.pattern_classes()["classes"]
    return [r for r in b._core(False) if r["availability"] == "unavailable" and classes.get(r["episode_id"]) == "flapping"]


@lru_cache(maxsize=1)
@disk_cached
def _orphans_by_system():
    return {r["system_code"] or "Unattributed": int(r["orphan_ends"]) for r in query(
        """SELECT o.system_code, sum(c.orphan_ends) AS orphan_ends FROM fact_orphan_end_counts c LEFT JOIN dim_object o USING (object_key) GROUP BY 1""")}


@lru_cache(maxsize=1)
@disk_cached
def _messages_whole():
    """Logbook messages per system over the whole delivery: the denominator for orphan ends, which have no time stamp."""
    return {r["system_code"] or "Unattributed": int(r["messages"]) for r in query(
        """SELECT coalesce(o.system_code, e.system_code) AS system_code, count(*) AS messages
           FROM fact_event e LEFT JOIN dim_object o USING (object_key) WHERE e.stream = 'logbook' GROUP BY 1""")}


def _logbook(filters, systems=None):
    return [dict(r) for r in _logbook_memo(filters, tuple(systems) if systems else None)]


@lru_cache(maxsize=32)
@disk_cached
def _logbook_memo(filters, systems):
    start, end = _dates(filters)
    lo, hi = b._midnight(start), b._midnight(end + timedelta(days=1))
    params = [start, end]
    location = ""
    if filters.location != "all":
        tube = {v: k for k, v in b.LOCATION_OF_TUBE.items()}.get(filters.location)
        location = f" AND o.tube = '{tube}'" if tube else " AND false"
    messages = {r["system_code"] or "Unattributed": r for r in query(f"""
        SELECT coalesce(o.system_code, e.system_code) AS system_code, count(*) AS messages,
               count(*) FILTER (WHERE e.message_format = 'plc') AS plc, count(*) FILTER (WHERE e.message_format = 'system') AS system_format,
               count(*) FILTER (WHERE e.message_format = 'other') AS other_format,
               count(*) FILTER (WHERE e.prioklasse = 0) AS priority_0, count(*) FILTER (WHERE e.prioklasse = 5) AS priority_5,
               count(*) FILTER (WHERE e.prioklasse = 8) AS priority_8
        FROM fact_event e LEFT JOIN dim_object o USING (object_key)
        WHERE e.stream = 'logbook' AND e.local_date BETWEEN ? AND ?{location} GROUP BY 1""", params)}
    duplicates = {r["system_code"] or "Unattributed": int(r["duplicate_starts"] or 0) for r in query(f"""
        SELECT o.system_code, sum(e.duplicate_starts) AS duplicate_starts FROM fact_episode e LEFT JOIN dim_object o USING (object_key)
        WHERE e.start_utc >= to_timestamp(?) AND e.start_utc < to_timestamp(?){location} GROUP BY 1""", [lo, hi])}
    no_end, inferred = Counter(), Counter()
    for r in b._core(False):
        if r["availability"] != "unavailable" or not (lo <= r["start"] < hi) or r["start_window"] != "operational" and not filters.include_commissioning:
            continue
        if filters.location != "all" and r["location_code"] != filters.location:
            continue
        if r["ongoing"] or r["end_inferred"]:
            no_end[r["system_code"] or "Unattributed"] += 1
            if r["end_inferred"]:
                inferred[r["system_code"] or "Unattributed"] += 1
    flapping = Counter()
    for r in _flapping_segments():
        if lo <= r["start"] < hi and (filters.location == "all" or r["location_code"] == filters.location):
            flapping[r["system_code"] or "Unattributed"] += 1
    orphans = _orphans_by_system() if filters.location == "all" else {}
    whole = _messages_whole()
    regimes = {r["system_code"]: r["switch_date_5pct"] for r in query("SELECT system_code, switch_date_5pct FROM dim_priority_regime")}
    lags = _copy_lags()
    lags = lags[(lags["local_date"] >= start) & (lags["local_date"] <= end)]
    labels = {r["raw_value"]: r["label_en"] for r in query("SELECT raw_value, label_en FROM dim_label WHERE label_type = 'system_code'")}
    rows = []
    for code in sorted(set(messages) | set(duplicates) | set(no_end) | set(flapping)):
        if systems and code not in systems:
            continue
        m = messages.get(code, {})
        count = int(m.get("messages", 0) or 0)
        copies = lags[(lags["system_code"] == code) & (lags["side"] == "copy")]
        matched = copies[copies["lag_s"] <= COPY_MATCH_S]["lag_s"]
        per = (lambda value: value / count * 1000 if count else None)
        row = {"system": b._system_label(code, labels.get(code)), "messages": count, "orphan_ends": orphans.get(code, 0),
               "duplicate_starts": duplicates.get(code, 0), "no_end": no_end.get(code, 0), "no_end_inferred": inferred.get(code, 0),
               "flapping": flapping.get(code, 0)}
        row["messages_whole"] = whole.get(code, 0)
        row.update({"orphan_per_1000": row["orphan_ends"] / row["messages_whole"] * 1000 if row["messages_whole"] else None,
                    "duplicate_per_1000": per(row["duplicate_starts"]),
                    "no_end_per_1000": per(row["no_end"]), "flapping_per_1000": per(row["flapping"]),
                    "copy_lag_median_s": float(matched.median()) if len(matched) else None,
                    "copy_lag_p95_s": float(matched.quantile(0.95)) if len(matched) else None,
                    "copy_unmatched_pct": _pct((copies["lag_s"] > COPY_MATCH_S).sum(), len(copies)) if len(copies) else None,
                    "plc_pct": _pct(m.get("plc", 0), count), "system_format_pct": _pct(m.get("system_format", 0), count),
                    "other_format_pct": _pct(m.get("other_format", 0), count),
                    "priority_switch": regimes[code].isoformat() if regimes.get(code) else None,
                    "priority_0": int(m.get("priority_0", 0) or 0), "priority_5": int(m.get("priority_5", 0) or 0),
                    "priority_8": int(m.get("priority_8", 0) or 0), "system_code": code})
        if row["messages"] or row["duplicate_starts"] or row["no_end"] or row["flapping"]:
            rows.append(row)
    rows.sort(key=lambda r: -r["messages"])
    return rows


@register(id="logbook_consistency", question="Where do logbook messages not pair up, repeat or flap?",
          when_to_use="Use to compare systems by logbook consistency: orphan ends, duplicate starts, outages without a logged end, flapping segments, backup copy lag, message formats and undocumented priorities.",
          how_to_read=("Each logbook state normally has a 'comes' message (start) and a 'goes' message (end). An orphan end is a 'goes' without an open start; "
                       "a duplicate start is a second 'comes' while the state is already open; an outage without a logged end never received its 'goes' "
                       "(its end is inferred when a later outage of the same component follows). A flapping segment is one of at least 4 outages of a component "
                       "within 24 hours with gaps under 1 hour (round 4 pattern classes); it usually points to a sensor switching on and off. Rates are per 1,000 "
                       "logbook messages of the system in the selected period; orphan ends have no time stamp, so they are counted over the whole delivery and divided by the whole-delivery messages. Each message counts for the system of its component. The priority labelling switched on 3 September for most systems; priorities 0, 5 and 8 are not in the "
                       "documented list. Orphan ends are counted over the whole delivery (the source table has no time stamp)."),
          outputs="One row per system with counts, rates per 1,000 messages, backup copy lag, message format shares, priority switch date and undocumented priority counts; totals in the headline.")
def logbook_consistency(filters: Filters, systems: list[str] | None = None):
    rows = _logbook(filters, systems)
    audit = query("SELECT duplicate_starts, r2_starts, r1_starts, scope_note FROM state_sequence_audit")[0]
    totals = {k: sum(r[k] for r in rows) for k in ("messages", "orphan_ends", "duplicate_starts", "no_end", "no_end_inferred", "flapping",
                                                    "priority_0", "priority_5", "priority_8")}
    switch = Counter(r["priority_switch"] for r in rows if r["priority_switch"])
    headline = [dict(id="G-S5-messages", label="Logbook messages", value=totals["messages"], unit="messages"),
                dict(id="G-S5-orphan", label="Orphan ends (whole delivery)", value=totals["orphan_ends"], unit="messages"),
                dict(id="G-S5-duplicates", label="Duplicate starts in state episodes", value=totals["duplicate_starts"], unit="messages"),
                dict(id="G-S5-duplicates-all", label="Duplicate starts over all logbook state keys (whole delivery)", value=int(audit["duplicate_starts"]), unit="messages"),
                dict(id="G-S5-no-end", label="Outages without a logged end", value=totals["no_end"], unit="outages"),
                dict(id="G-S5-no-end-inferred", label="Of which end inferred", value=totals["no_end_inferred"], unit="outages"),
                dict(id="G-S5-flapping", label="Flapping outage segments", value=totals["flapping"], unit="segments"),
                dict(id="G-S5-p0", label="Priority 0 messages (undocumented)", value=totals["priority_0"], unit="messages"),
                dict(id="G-S5-p5", label="Priority 5 messages (undocumented)", value=totals["priority_5"], unit="messages"),
                dict(id="G-S5-p8", label="Priority 8 messages (undocumented)", value=totals["priority_8"], unit="messages")]
    # The takeaway names the system with the highest combined rate among systems with at least 1,000 messages (small systems give unstable rates).
    def combined(r):
        return sum((r[k] or 0) for k in ("orphan_per_1000", "duplicate_per_1000", "no_end_per_1000", "flapping_per_1000"))
    large = [r for r in rows if r["messages"] >= 1000]
    worst = max(large, key=combined) if large else None
    title = (f"Logbook consistency: most issues per message in {worst['system']} ({combined(worst):.1f} per 1,000)"
             if worst and combined(worst) else "Logbook consistency per system")
    return _result("logbook_consistency", title, filters, rows, scope=_scope(filters, "Logbook messages, all streams of the control system"),
                   headline=headline, n=totals["messages"], tables=["fact_event", "fact_episode", "fact_orphan_end_counts", "dim_priority_regime", "state_sequence_audit"],
                   source=SOURCE_LOG, empty="No logbook messages in this selection.",
                   hint={"priority_switch_counts": dict(switch), "audit_scope": audit["scope_note"],
                         "audit": {"duplicate_starts": int(audit["duplicate_starts"]), "r2_starts": int(audit["r2_starts"]), "r1_starts": int(audit["r1_starts"])}},
                   caveats=["Orphan ends are counted over the whole delivery and for all locations.",
                            "Duplicate starts per system come from the state episodes; the total over all logbook state keys (including routine traffic) is in the headline."])


@register(id="component_message_sequence", question="What does the message sequence of one component look like, and where do messages not pair up?",
          when_to_use="Use to inspect one component's logbook messages: starts, ends, orphan ends, duplicate starts and flapping segments.",
          how_to_read="Each marker is one logbook message of the component (backup copies left out). A start opens a state episode and an end closes it; an orphan end closes nothing; a duplicate start arrives while the state is already open. Starts of outage segments classed as flapping are marked.",
          outputs="One row per message with time, event type and message label; counts per event type in the headline.")
def component_message_sequence(filters: Filters, component: str | None = None):
    key = component or default_component()
    start, end = _dates(filters)
    events, episodes = _component_events(key, start, end)
    starts = {r["start_event_id"]: r["episode_id"] for r in episodes}
    ends = {r["end_event_id"] for r in episodes if r["end_event_id"]}
    flapping = {r["episode_id"] for r in _flapping_segments() if r["object_key"] == key}
    rows = []
    for e in events:
        if e["event_id"] in starts:
            kind = "Start (flapping)" if starts[e["event_id"]] in flapping else "Start"
        elif e["event_id"] in ends:
            kind = "End"
        elif e["edge"] == -1:
            kind = "Orphan end"
        elif e["edge"] == 1:
            kind = "Duplicate start"
        else:
            kind = "Other message"
        rows.append({"ts_local": b._local(e["ts_utc"].timestamp()).isoformat(), "event": kind, "state": e["state"]})
    counts = Counter(r["event"] for r in rows)
    name = _component_names().get(key, "Component")
    return _result("component_message_sequence", f"{name}: message sequence ({counts.get('Orphan end', 0)} orphan ends, "
                   f"{counts.get('Duplicate start', 0)} duplicate starts, {counts.get('Start (flapping)', 0)} flapping starts)" if rows else f"{name}: no messages in this selection",
                   filters, rows, scope=_scope(filters, name), n=len(rows), tables=["fact_event", "fact_episode", "dim_label"], source=SOURCE_LOG,
                   empty="No logbook messages for this component in the selected period.",
                   headline=[dict(id=f"G-C7-{k.lower().replace(' ', '-').replace('(', '').replace(')', '')}", label=k, value=v, unit="messages") for k, v in sorted(counts.items())],
                   hint={"component": name, "object_key": key})


@lru_cache(maxsize=32)
@disk_cached
def _component_events(key, start, end):
    """Logbook messages (backup copies left out) and episode boundaries of one component; disk-cached per component and period."""
    events = query("""SELECT e.event_id, e.ts_utc, e.edge, coalesce(l.label_en, 'Other message') AS state
        FROM fact_event e LEFT JOIN dim_label l ON l.label_type = 'melding' AND l.raw_value = e.melding
        WHERE e.stream = 'logbook' AND e.object_key = ? AND NOT e.tag_dubbel AND e.local_date BETWEEN ? AND ? ORDER BY e.ts_utc, e.event_id""",
                   [key, start, end])
    episodes = query("""SELECT episode_id, start_event_id, end_event_id FROM fact_episode WHERE object_key = ? AND NOT tag_dubbel""", [key])
    return events, episodes


@lru_cache(maxsize=1)
@disk_cached
def _component_names():
    rows = query("SELECT object_key, display_name_en FROM dim_object")
    names = [display_name(r["display_name_en"]) for r in rows]
    counts = Counter(names)
    seen = Counter()
    out = {}
    for r, name in zip(rows, names):
        if counts[name] > 1:
            seen[name] += 1
            name = f"{name}, unit {seen[name]}"
        out[r["object_key"]] = name
    return out


@lru_cache(maxsize=1)
def flapping_components():
    """(object_key, name, system, flapping segments) sorted by segments, operational period."""
    counts = Counter(r["object_key"] for r in _flapping_segments() if r["start"] >= b.OP_START)
    info = {r["object_key"]: r for r in _flapping_segments()}
    names = _component_names()
    return [(key, names.get(key, info[key]["component"]), info[key]["system"], n) for key, n in counts.most_common()]


def default_component():
    ranked = flapping_components()
    return ranked[0][0] if ranked else "*T.81=JPA600-CL002"


# ---------------------------------------------------------------- configuration


@lru_cache(maxsize=1)
def _setpoints():
    import duckdb
    folder = DATA_ROOT.joinpath(*SETPOINT_DIR)
    if not folder.exists():
        return []
    connection = duckdb.connect()
    try:
        sql = r"""SELECT regexp_extract(filename, '(\d{4}_\d{2}_\d{2})', 1) AS snapshot,
                regexp_extract(Naam, '(\*T\.\d+=[A-Z0-9-]+)', 1) AS object_key,
                regexp_extract(Naam, '\*T\.\d+=[A-Z0-9-]+\*? ?(.*)$', 1) AS parameter, Eenheid AS unit, try_cast(Meting AS DOUBLE) AS value,
                regexp_matches(Naam, '\*T\.\d+=[A-Z0-9-]+\*') AS backup_copy, Naam AS name
            FROM read_parquet('{pattern}', filename = true)""".replace("{pattern}", str(folder / "*.parquet").replace("\\", "/"))
        cursor = connection.execute(sql)
        return [dict(zip(("snapshot", "object_key", "parameter", "unit", "value", "backup_copy", "name"), row)) for row in cursor.fetchall()]
    finally:
        connection.close()


def _parameter_en(parameter):
    return SETTING_EN.get(parameter or "", "Setting (name not translated)")


@lru_cache(maxsize=1)
@disk_cached
def configuration_data():
    rows = _setpoints()
    snapshots = sorted({r["snapshot"].replace("_", "-") for r in rows})
    names = _component_names()
    by_name = defaultdict(dict)
    meta = {}
    for r in rows:
        by_name[r["name"]][r["snapshot"].replace("_", "-")] = r["value"]
        meta[r["name"]] = r
    changes, counters = [], Counter()
    for name, values in by_name.items():
        r = meta[name]
        kind = "counter" if r["parameter"] in COUNTER_PARAMS else "schedule" if (r["parameter"] or "").startswith("Volgend testmoment") else "setting"
        ordered = [(s, values.get(s)) for s in snapshots]
        for (s0, v0), (s1, v1) in zip(ordered, ordered[1:]):
            if v0 is None or v1 is None or v0 == v1:
                continue
            if kind == "counter":
                counters[COUNTER_PARAMS[r["parameter"]]] += 1
                continue
            changes.append({"parameter": _parameter_en(r["parameter"]), "component": names.get(r["object_key"], "Component") + (" (backup copy)" if r["backup_copy"] else ""),
                            "old_value": v0, "new_value": v1, "from_snapshot": s0, "snapshot": s1, "kind": kind.capitalize(),
                            "unit": r["unit"], "object_key": r["object_key"]})
    changes.sort(key=lambda c: (c["kind"] != "Setting", c["snapshot"], c["component"], c["parameter"]))
    suppressed = [{"snapshot": r["snapshot"].replace("_", "-"), "component": names.get(r["object_key"], "Component"),
                   "parameter": "False detection fault limit" if "Foutieve" in (r["parameter"] or "") else "Missed detection fault limit",
                   "value": r["value"], "object_key": r["object_key"]} for r in se.setpoint_detectors() if r["value"] == se.SUPPRESSED_VALUE]
    suppressed.sort(key=lambda r: (r["snapshot"], r["component"]))
    counter_objects = defaultdict(set)
    for r in rows:
        if r["parameter"] in COUNTER_PARAMS and r["object_key"]:
            counter_objects[COUNTER_PARAMS[r["parameter"]]].add(r["object_key"])
    return {"snapshots": snapshots, "changes": changes, "counter_changes": dict(counters), "suppressed": suppressed,
            "detectors": len({r["object_key"] for r in se.setpoint_detectors()}), "parameters": len(by_name),
            "counter_objects": {k: sorted(v) for k, v in counter_objects.items()}}


@register(id="configuration_findings", question="Which detectors have fault reporting switched off, and which settings changed between the setpoint snapshots?",
          when_to_use="Use for the configuration lens: train detectors whose fault limit is 99 (fault reporting effectively switched off) and settings whose value changed between the snapshots of 5 August, 20 August and 1 November.",
          how_to_read=("A setpoint is a configured value in the control system, such as a fault limit or a test interval. The six raw setpoint files (two per snapshot) "
                       "are read read-only. A train detector (an ultrasonic sensor above the track) normally reports a fault after more than 3 false or 10 missed "
                       "detections; a limit of 99 means it practically never reports a fault. Settings and test schedule entries that changed are listed; "
                       "counters (run hours, starts, energy) that grew are summarised, because a counter is expected to grow."),
          outputs="Rows of kind 'Counter 99' (detector per snapshot) and 'Setting' or 'Schedule' changes (parameter, component, old value, new value, snapshot); counts in the headline.")
def configuration_findings(filters: Filters):
    config = configuration_data()
    rows = [{"kind": "Counter 99", "parameter": r["parameter"], "component": r["component"], "old_value": None, "new_value": r["value"],
             "from_snapshot": None, "snapshot": r["snapshot"], "object_key": r["object_key"]} for r in config["suppressed"]]
    rows += [{k: c[k] for k in ("kind", "parameter", "component", "old_value", "new_value", "from_snapshot", "snapshot", "object_key")} for c in config["changes"]]
    per_snapshot = Counter(r["snapshot"] for r in config["suppressed"])
    settings = [c for c in config["changes"] if c["kind"] == "Setting"]
    schedule = [c for c in config["changes"] if c["kind"] == "Schedule"]
    headline = [dict(id=f"G-K5-{s}", label=f"Detectors with a fault limit of 99 on {s}", value=len({r['object_key'] for r in config['suppressed'] if r['snapshot'] == s}), unit="detectors")
                for s in config["snapshots"]]
    headline += [dict(id="G-T5-settings", label="Setting changes between snapshots", value=len(settings), unit="changes"),
                 dict(id="G-T5-schedule", label="Test schedule entries that moved", value=len(schedule), unit="changes"),
                 dict(id="G-T5-counters", label="Counter readings that changed", value=sum(config["counter_changes"].values()), unit="readings"),
                 dict(id="G-T5-parameters", label="Setpoint parameters per snapshot", value=config["parameters"], unit="parameters")]
    detectors = sorted({r["component"] for r in config["suppressed"]})
    return _result("configuration_findings", f"{len(detectors)} detectors have fault reporting switched off; {len(settings)} settings changed between snapshots",
                   filters, rows, scope="Setpoint snapshots of 5 August, 20 August and 1 November 2026 | All locations", n=len(rows),
                   headline=headline, tables=["raw setpoint files (read-only)", "dim_object"], source=SOURCE_SETPOINT,
                   hint={"snapshots": config["snapshots"], "detectors": detectors, "per_snapshot": dict(per_snapshot),
                         "counter_changes": config["counter_changes"], "source_note": SOURCE_SETPOINT},
                   caveats=["Snapshots show the setting on three dates only; a value may have changed and changed back in between."])


# ---------------------------------------------------------------- monitoring coverage


def _level(share):
    if share is None:
        return "no"
    return "yes" if share >= 0.999 else "no" if share <= 0 else "partly"


@lru_cache(maxsize=1)
@disk_cached
def _coverage_rows():
    objects = query("""SELECT o.object_key, o.object_class, coalesce(l.label_en, replace(o.object_class, '_', ' ')) AS class_label
        FROM dim_object o LEFT JOIN dim_label l ON l.label_type = 'object_class' AND l.raw_value = o.object_class""")
    with_messages = {r["object_key"] for r in query("SELECT DISTINCT object_key FROM fact_event WHERE stream = 'logbook'")}
    with_unavailable = {r["object_key"] for r in query("SELECT DISTINCT object_key FROM fact_episode WHERE family_group = 'component_unavailable'")}
    with_tests = {r["object_key"] for r in query("SELECT DISTINCT object_key FROM fact_test_run")}
    signals = _signals()
    measures = defaultdict(set)
    for key, quantity in zip(signals["object_key"], signals["quantity"]):
        measures[key].add(MEASURE_GROUP.get(quantity, "other"))
    counters = configuration_data()["counter_objects"]
    by_class = defaultdict(list)
    labels = {}
    for o in objects:
        by_class[o["object_class"]].append(o["object_key"])
        label = CLASS_LABELS.get(o["object_class"], str(o["class_label"]))
        labels[o["object_class"]] = label[:1].upper() + label[1:]
    rows = []
    for cls, keys in sorted(by_class.items()):
        n = len(keys)
        share = lambda subset: sum(1 for k in keys if k in subset) / n
        cells = {"status_messages": _level(share(with_messages)), "unavailable_state": _level(share(with_unavailable))}
        for group in MEASURE_ORDER:
            cells[group] = _level(sum(1 for k in keys if group in measures.get(k, ())) / n)
        cells["automatic_tests"] = _level(share(with_tests))
        for counter in ("run_hour_counter", "start_counter", "energy_counter"):
            # No counter is delivered as a time series; a reading in the setpoint snapshots counts as 'partly' at most.
            cells[counter] = "partly" if share(set(counters.get(counter, []))) > 0 else "no"
        cells["vibration"] = "no"
        measured = any(cells[g] != "no" for g in MEASURE_ORDER)
        blind = cells["status_messages"] != "no" and not measured
        rows.append({"component_type": labels[cls], "components": n, **cells, "blind_spot": blind, "object_class": cls})
    return rows


@register(id="monitoring_coverage", question="Which equipment can the monitoring see only partly or not at all?",
          when_to_use="Use to find monitoring blind spots: component types that report only status messages and have no measurement, and capabilities (tests, run-hour, start, energy and vibration counters) that are missing.",
          how_to_read=("Per component type, each capability is 'yes' when every component of that type has it, 'partly' when some have it (or, for counters, when a reading "
                       "exists only in the three setpoint snapshots, not as a continuous series) and 'no' when none has it. A blind spot is a component type with "
                       "status messages but no measurement signal at all. Status messages and unavailable states are those observed in the logbook during the delivery."),
          outputs="One row per component type with each capability; the long form (type, capability, value) in the hint for the heatmap.")
def monitoring_coverage(filters: Filters, blind_spots_only: bool = False):
    rows = [dict(r) for r in _coverage_rows() if r["blind_spot"] or not blind_spots_only]
    long = [{"component_type": r["component_type"], "capability": CAPABILITY_LABELS[c], "value": r[c]} for r in rows for c in CAPABILITIES]
    blind = [r for r in rows if r["blind_spot"]]
    drainage = next((r for r in rows if r["object_class"] == "drainage_pump"), None)
    return _result("monitoring_coverage", f"What the monitoring can and cannot see: {len(blind)} component types report status only", filters, rows,
                   scope="Whole delivery | All locations | Component types from the object list", n=len(rows),
                   headline=[dict(id="G-K6", label="Monitoring blind spots (component types)", value=len(blind), unit="types"),
                             dict(id="G-T4-components", label="Components in blind-spot types", value=sum(r["components"] for r in blind), unit="components")],
                   tables=["dim_object", "fact_event", "fact_episode", "fact_test_run", "dim_signal", "raw setpoint files (read-only)"], source=SOURCE,
                   hint={"long": long, "capabilities": [CAPABILITY_LABELS[c] for c in CAPABILITIES], "drainage_pump": drainage,
                         "source_note": "Source: BETTL object list, logbook, test history, measurement values and setpoint snapshots, 1 June to 27 October 2026"})


# ---------------------------------------------------------------- delivery notes


@lru_cache(maxsize=1)
@disk_cached
def _delivery_facts():
    import duckdb
    daily = _base_daily()
    system_wide = daily.groupby("local_date")["gap_system"].max()
    system_days = system_wide[system_wide > 0]
    one_signal = daily[daily["signal_id"] == daily["signal_id"].min()]
    october = daily[daily["gap_not_delivered"] > 0]
    empty = daily[daily["empty_values"] > 0]
    tests_raw = None
    folder = DATA_ROOT.joinpath(*TEST_DIR)
    if folder.exists():
        connection = duckdb.connect()
        try:
            tests_raw = int(connection.execute(f"SELECT count(*) FROM read_parquet('{str(folder / '*.parquet').replace(chr(92), '/')}')").fetchone()[0])
        finally:
            connection.close()
    tests_clean = int(query("SELECT count(*) AS n FROM fact_event WHERE stream = 'testhistorie'")[0]["n"])
    data_dir = DATA_ROOT.joinpath(*DATA_DIR)
    listing = sorted(p.name for p in data_dir.rglob("*")) if data_dir.exists() else []
    connection_loss = [name for name in listing if "verbinding" in name.lower() or "connection" in name.lower()]
    return {"system_wide_minutes_per_signal": int(one_signal["gap_system"].sum()), "system_wide_days": int(len(system_days)),
            "system_wide_first": min(system_days.index).isoformat() if len(system_days) else None,
            "system_wide_last": max(system_days.index).isoformat() if len(system_days) else None,
            "system_wide_signal_minutes": int(daily["gap_system"].sum()),
            "october_signals": int(october["signal_id"].nunique()), "october_days": int(october["local_date"].nunique()),
            "october_minutes": int(october["gap_not_delivered"].sum()),
            "october_delivered_signals": int(daily[(daily["local_date"] >= date(2026, 10, 1)) & (daily["delivered"] > 0)]["signal_id"].nunique()),
            "empty_values": int(daily["empty_values"].sum()), "empty_minutes": int(daily["empty"].sum()),
            "empty_first": min(empty["local_date"]).isoformat() if len(empty) else None,
            "empty_last": max(empty["local_date"]).isoformat() if len(empty) else None,
            "tests_raw": tests_raw, "tests_clean": tests_clean, "connection_loss_files": connection_loss}


@register(id="delivery_notes", question="Which data gaps come from the data export rather than from the tunnel?",
          when_to_use="Use to list delivery notes: gaps and losses caused by how the data was exported and cleaned, which must not be read as equipment problems.",
          how_to_read="A delivery note is a gap caused by the data export, not by the tunnel's monitoring. These minutes are left out of the health scores by default; switching on 'include delivery gaps' counts them as unusable.",
          outputs="One row per delivery note with evidence numbers.")
def delivery_notes(filters: Filters):
    f = _delivery_facts()
    loss = (f["tests_raw"] - f["tests_clean"]) / f["tests_raw"] * 100 if f["tests_raw"] else None
    rows = [
        {"note": "System-wide missing minutes", "detail": f"{f['system_wide_minutes_per_signal']:,} minutes missing for every signal on {f['system_wide_days']} days "
         f"({f['system_wide_first']} to {f['system_wide_last']}), about 8 per day; {f['system_wide_signal_minutes']:,} signal-minutes in total.",
         "evidence": f"measurement_coverage.system_wide_missing_minutes = {f['system_wide_minutes_per_signal']:,} per signal"},
        {"note": "October: non-electrical signals not delivered", "detail": f"The cleaned October file holds only electrical signals: {f['october_delivered_signals']} signals delivered in October; "
         f"{f['october_signals']} non-electrical signals missing on {f['october_days']} days ({f['october_minutes']:,} signal-minutes).",
         "evidence": "measurement_coverage.reason 'not delivered'"},
        {"note": "Empty source values in early June", "detail": f"{f['empty_values']:,} empty values ({f['empty_minutes']:,} signal-minutes), all between {f['empty_first']} and {f['empty_last']}.",
         "evidence": "fact_measurement.null_mask"},
        {"note": "Test history cleaning loss", "detail": (f"{f['tests_raw']:,} raw test history rows against {f['tests_clean']:,} cleaned rows: "
                                                          f"{loss:.1f}% removed in cleaning." if loss is not None else "Raw test history files not found."),
         "evidence": "raw Testhistorie files (read-only) and fact_event stream testhistorie"},
        {"note": "Connection-loss file not provided", "detail": ("No file about lost connections between the control system and the equipment is in the delivery, so "
                                                                 "gaps caused by lost connections cannot be told apart from quiet equipment." if not f["connection_loss_files"]
                                                                 else f"Files found: {', '.join(f['connection_loss_files'])}."),
         "evidence": "listing of the delivered data folder"},
    ]
    return _result("delivery_notes", f"{len(rows)} delivery notes: gaps caused by the data export, not by the tunnel", filters, rows,
                   scope="Whole delivery, 1 June to 27 October 2026", n=len(rows), source=SOURCE,
                   headline=[dict(id="G-T6-system-wide", label="System-wide missing minutes per signal", value=f["system_wide_minutes_per_signal"], unit="minutes"),
                             dict(id="G-T6-empty", label="Empty source values", value=f["empty_values"], unit="values"),
                             dict(id="G-T6-tests-raw", label="Raw test history rows", value=f["tests_raw"], unit="rows"),
                             dict(id="G-T6-tests-clean", label="Cleaned test history rows", value=f["tests_clean"], unit="rows"),
                             dict(id="G-T6-tests-loss", label="Test history cleaning loss", value=loss, unit="percent")],
                   hint={"facts": f})


# ---------------------------------------------------------------- watchlist


def _watch_matrix(filters, systems, group, include_delivery_gaps):
    rows, scope = _selection(filters, systems, group, include_delivery_gaps)
    days = sorted(rows["local_date"].unique())
    ids = sorted(rows["signal_id"].unique())
    index_day = {d: i for i, d in enumerate(days)}
    index_id = {s: i for i, s in enumerate(ids)}
    usable = np.zeros((len(ids), len(days)))
    denominator = np.zeros((len(ids), len(days)))
    si = rows["signal_id"].map(index_id).to_numpy()
    di = rows["local_date"].map(index_day).to_numpy()
    usable[si, di] = rows["usable"].to_numpy()
    denominator[si, di] = rows["denominator"].to_numpy()
    return days, ids, usable, denominator, scope


def _watch_series(days, usable, denominator):
    """Per signal and day: rolling 7-day validity, earlier median, robust deviation and flag (G-S6)."""
    with np.errstate(invalid="ignore", divide="ignore"):
        daily = np.where(denominator > 0, usable / denominator, np.nan)
    cu = np.cumsum(np.pad(usable, ((0, 0), (1, 0))), axis=1)
    cd = np.cumsum(np.pad(denominator, ((0, 0), (1, 0))), axis=1)
    n_s, n_d = usable.shape
    rolling = np.full((n_s, n_d), np.nan)
    base_median = np.full((n_s, n_d), np.nan)
    base_scale = np.full((n_s, n_d), np.nan)
    flags = np.zeros((n_s, n_d), dtype=bool)
    for j in range(n_d):
        lo = max(0, j - WATCH_WINDOW + 1)
        u, d = cu[:, j + 1] - cu[:, lo], cd[:, j + 1] - cd[:, lo]
        with np.errstate(invalid="ignore", divide="ignore"):
            rolling[:, j] = np.where(d > 0, u / d, np.nan)
        if lo < WATCH_MIN_BASELINE:
            continue
        history = daily[:, :lo]
        counts = np.sum(~np.isnan(history), axis=1)
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                med = np.nanmedian(history, axis=1)
                mad = np.nanmedian(np.abs(history - med[:, None]), axis=1)
        scale = np.maximum(WATCH_K * 1.4826 * mad, WATCH_FLOOR)
        ok = (counts >= WATCH_MIN_BASELINE) & ~np.isnan(rolling[:, j])
        base_median[:, j] = np.where(ok, med, np.nan)
        base_scale[:, j] = np.where(ok, scale, np.nan)
        flags[:, j] = ok & ((med - rolling[:, j]) > scale)
    return rolling, base_median, base_scale, flags, daily


@register(id="signal_watchlist", question="Which signals got worse recently?",
          when_to_use="Use as an early warning for data quality: signals whose usable share over the last 7 days dropped well below their own earlier level.",
          how_to_read=("For each signal and day, the validity of the last 7 days is compared with the median of the signal's daily validity before that window. "
                       "The signal is flagged when the drop is larger than 3.5 robust deviations (the median absolute deviation, MAD, times 1.4826, a spread "
                       "measure that ignores outliers), and at least 0.5 percentage points; at least 14 earlier days are needed. These are proposals. "
                       "Signals without delivered minutes in the window (for example non-electrical signals in October) are not assessed."),
          outputs="One row per flagged signal as of the date: validity in the last 7 days, earlier median, drop and the date the flag started; alert burden and follow-up in the headline and hint.")
def signal_watchlist(filters: Filters, as_of: date = DEFAULT_AS_OF, systems: list[str] | None = None, signal_group: SignalGroup = "all",
                     include_delivery_gaps: bool = False):
    days, ids, usable, denominator, scope = _watch_matrix(filters, systems, signal_group, include_delivery_gaps)
    if not days:
        return _result("signal_watchlist", "No measurement days in this selection", filters, [], scope=_health_scope(filters, systems, signal_group, include_delivery_gaps),
                       empty="No measurement days in this selection.")
    rolling, base_median, _, flags, daily = _watch_series(days, usable, denominator)
    target = max((i for i, d in enumerate(days) if d <= as_of), default=None)
    rows = []
    assessed = 0
    if target is not None:
        assessed = int(np.sum(~np.isnan(base_median[:, target])))
        for i in np.where(flags[:, target])[0]:
            since = target
            while since - 1 >= 0 and flags[i, since - 1]:
                since -= 1
            sig = scope.loc[ids[i]]
            rows.append({"signal": sig["signal"], "system": sig["system"], "validity_7d_pct": rolling[i, target] * 100,
                         "baseline_pct": base_median[i, target] * 100, "drop_pct": (base_median[i, target] - rolling[i, target]) * 100,
                         "flagged_since": days[since].isoformat(), "system_code": sig["system_code"], "signal_id": int(ids[i])})
    rows.sort(key=lambda r: -r["drop_pct"])
    assessed_per_day = np.sum(~np.isnan(base_median), axis=0)
    burden = [float(flags[:, j].sum() / assessed_per_day[j] * 100) if assessed_per_day[j] else None for j in range(len(days))]
    burden_values = [v for v in burden if v is not None]
    # Follow-up: a signal's first flag, and whether its validity after that day stayed below the degraded cut-off of the selection.
    per, dead, degraded, _ = _health(filters, systems, signal_group, include_delivery_gaps)
    stayed = first_flags = 0
    ever = []
    for i in range(len(ids)):
        flagged_days = np.where(flags[i])[0]
        if not len(flagged_days):
            continue
        first = flagged_days[0]
        after_u, after_d = usable[i, first + 1:].sum(), denominator[i, first + 1:].sum()
        first_flags += 1
        kept = bool(after_d > 0 and after_u / after_d < degraded)
        stayed += kept
        sig = scope.loc[ids[i]]
        ever.append({"signal": sig["signal"], "system": sig["system"], "first_flag": days[first].isoformat(), "flag_days": int(len(flagged_days)),
                     "stayed_degraded_or_dead": kept})
    as_text = f"{as_of:%d %B %Y}".lstrip("0")
    title = (f"Signals that recently got worse (as of {as_text}): {len(rows)} flagged out of {assessed}" if rows
             else f"Signals that recently got worse (as of {as_text}): none flagged out of {assessed}")
    return _result("signal_watchlist", title, filters, rows, scope=_health_scope(filters, systems, signal_group, include_delivery_gaps, f"As of {as_of.isoformat()}"),
                   n=assessed, empty=f"No signal is flagged as of {as_of.isoformat()}; {assessed} signals were assessed.",
                   headline=[dict(id="G-S6-flagged", label="Flagged signals", value=len(rows), unit="signals"),
                             dict(id="G-S6-assessed", label="Signals assessed", value=assessed, unit="signals"),
                             dict(id="G-S6-burden-median", label="Alert burden, median share of signals flagged per day", value=float(np.median(burden_values)) if burden_values else None, unit="percent"),
                             dict(id="G-S6-burden-max", label="Alert burden, highest daily share", value=max(burden_values) if burden_values else None, unit="percent"),
                             dict(id="G-S6-first-flags", label="Signals flagged at least once", value=first_flags, unit="signals"),
                             dict(id="G-S6-stayed", label="Of which stayed degraded or dead afterwards", value=stayed, unit="signals")],
                   hint={"as_of": as_of.isoformat(), "burden": [{"date": d.isoformat(), "burden_pct": v} for d, v in zip(days, burden)],
                         "ever_flagged": ever, "k": WATCH_K, "floor_pct": WATCH_FLOOR * 100, "window_days": WATCH_WINDOW, "min_baseline_days": WATCH_MIN_BASELINE},
                   caveats=["The 3.5 robust deviations, the 0.5 percentage point floor and the 14-day minimum history are proposals."])


# ---------------------------------------------------------------- signal drill-down


@lru_cache(maxsize=1)
@disk_cached
def _placeholders():
    out = defaultdict(list)
    for r in query("SELECT signal_id, value, rows, label FROM dim_placeholder WHERE label IN ('placeholder', 'unknown') ORDER BY rows DESC"):
        out[int(r["signal_id"])].append({"value": r["value"], "rows": int(r["rows"]), "label": r["label"]})
    return out


def system_options():
    """System code -> plain system name, for the systems with measurement signals (sorted by name)."""
    signals = _signals()
    return dict(sorted(dict(zip(signals["system_code"], signals["system"])).items(), key=lambda item: item[1]))


def signal_options():
    signals = _signals()
    return {int(sid): f"{row['signal']} ({row['system']})" for sid, row in signals.sort_values(["system", "signal"]).iterrows()}


@register(id="signal_detail", question="What do one signal's values look like, and where are its problem minutes?",
          when_to_use="Use to inspect one signal hour by hour: usable values against the typical range, and the hours with placeholder, empty, suspect or out-of-range minutes.",
          how_to_read="The line shows the hourly mean of usable values, with the lowest and highest usable value as a band. The shaded band is the typical range for the quantity (proposal). Markers show hours with placeholder values, at the placeholder value; the lower panel counts problem minutes per hour.",
          outputs="One row per hour with usable statistics and problem minute counts; the typical range, placeholder values and the unit check in the hint.")
def signal_detail(filters: Filters, signal: int = DEFAULT_SIGNAL):
    signals = _signals()
    if signal not in signals.index:
        signal = DEFAULT_SIGNAL
    sig = signals.loc[signal]
    start, end = _dates(filters)
    rows = query(f"""SELECT date_trunc('hour', timezone('Europe/Amsterdam', interval_start_utc)) AS hour_local, count(*) AS n_observed,
            avg(v_value) FILTER (WHERE {OK_MASK}) AS mean_valid, min(v_value) FILTER (WHERE {OK_MASK}) AS min_valid,
            max(v_value) FILTER (WHERE {OK_MASK}) AS max_valid,
            count(*) FILTER (WHERE null_mask > 0) AS n_empty, count(*) FILTER (WHERE placeholder_mask > 0) AS n_placeholder,
            count(*) FILTER (WHERE suspect_mask > 0) AS n_suspect, count(*) FILTER (WHERE out_of_range_mask > 0) AS n_out_of_range,
            mode(v_value) FILTER (WHERE placeholder_mask > 0) AS placeholder_value
        FROM fact_measurement WHERE signal_id = ? AND local_date BETWEEN ? AND ? GROUP BY 1 ORDER BY 1""", [int(signal), start, end])
    for r in rows:
        r["hour_local"] = r["hour_local"].isoformat()
    unit = next((u for u in _unit_cache() if u["signal_id"] == signal), None)
    typical = TYPICAL.get(sig["quantity"])
    placeholders = _placeholders().get(int(signal), [])
    total = sum(r["n_observed"] for r in rows)
    ph = sum(r["n_placeholder"] for r in rows)
    flat = flat_thresholds().get(sig["quantity"])
    name = sig["signal"]
    title = f"{name}: values and flags"
    return _result("signal_detail", title, filters, rows, scope=_scope(filters, [sig["system"], f"Unit {sig['unit_shown'] or 'none'}"]), n=total,
                   empty="No minutes delivered for this signal in the selected period.",
                   headline=[dict(id="G-C6-minutes", label="Minutes delivered", value=total, unit="minutes"),
                             dict(id="G-C6-placeholder", label="Placeholder minutes", value=ph, unit="minutes")],
                   hint={"signal": name, "signal_id": int(signal), "system": sig["system"], "system_code": sig["system_code"], "quantity": sig["quantity_en"],
                         "unit": sig["unit"], "unit_shown": sig["unit_shown"], "typical_low": typical[2] if typical else None,
                         "typical_high": typical[3] if typical else None, "typical_unit": typical[1] if typical else None,
                         "placeholders": placeholders, "unit_flag": unit["flag"] if unit and unit["flagged"] else None,
                         "fits_unit": unit["fits_unit"] if unit else None, "flat_threshold_min": flat[DEFAULT_FLAT] if flat else None,
                         "object_key": sig["object_key"]})


# ---------------------------------------------------------------- issue register


def _issue_rows():
    return [dict(r) for r in _issue_cache()]


@lru_cache(maxsize=1)
@disk_cached
def _issue_cache():
    full = Filters(date_from=FIRST_DATE, date_to=LAST_DATE, include_commissioning=True)
    default = Filters()
    units = _unit_cache()
    signals = _signals()
    out = []

    def add(type_, description, evidence, action, status, source):
        out.append({"issue_id": f"G-I{len(out) + 1:02d}", "type": type_, "description": description, "evidence": evidence,
                    "action": action, "status": status, "source": source})

    wind = [u for u in units if u["quantity_code"] == "Windsnelheid"]
    wind_flagged = [u for u in wind if u["flagged"]]
    add("Unit or label error", "Wind speed is labelled mm/s, but the values fit m/s.",
        f"{len(wind_flagged)} of {len(wind)} wind speed signals flagged by the unit check (median non-zero values "
        + ", ".join(fmt_number(u["median_nonzero"]) for u in wind_flagged) + " in the label unit); the unit that fits is m/s.",
        "Correct the unit label to m/s in the signal dictionary and in SCADA.", "Confirmed by ProRail", "unit_plausibility; ProRail Q&A, 26 November 2026")
    speed = [u for u in units if u["quantity_code"] == "Snelheid"]
    add("Unit or label error", "Fire pump speed has no unit in the source label.",
        f"{len(speed)} fire pump speed signals (including backup copies) carry the unit '[-]'; values lie between "
        + ", ".join(u["observed_range"] for u in speed[:1]) + ".", "Add Hz as the unit in the signal dictionary.", "Confirmed by ProRail",
        "unit_plausibility; ProRail Q&A (fire pump speed is in Hz)")
    cosphi = [u for u in units if u["quantity_code"] == "Cosinus Phi" and u["flagged"]]
    if cosphi:
        add("Unit or label error", "Power factor (cos phi) is labelled in degrees, but the values are a cosine without unit.",
            f"{len(cosphi)} power factor signals carry the unit 'Grd' (degrees); their median non-zero values lie between "
            f"{fmt_number(min(u['median_nonzero'] for u in cosphi))} and {fmt_number(max(u['median_nonzero'] for u in cosphi))}, which fits a cosine between -1 and 1.",
            "Remove the degree unit from the power factor signals.", "Open", "unit_plausibility")
    other_units = [u for u in units if u["flagged"] and u["quantity_code"] not in ("Windsnelheid", "Snelheid", "Cosinus Phi")]
    for u in other_units[:5]:
        add("Unit or label error", f"{u['signal']}: the values do not fit the unit label.", f"{u['flag']}; median non-zero value {fmt_number(u['median_nonzero'])}.",
            "Check the unit label of this signal.", "Open", "unit_plausibility")
    ups = [int(s) for s in signals.index if signals.loc[s, "quantity"] == "Batterij capaciteit"]
    ph = _placeholders()
    ups_values = [(signals.loc[s, "signal"], next((p for p in ph.get(s, []) if p["value"] == 327680.0), None)) for s in ups]
    ups_text = "; ".join(f"{name}: 327,680 in {p['rows']:,} of {4 * int(_daily().query('signal_id == @s')['delivered'].sum()):,} values"
                         for (name, p), s in zip(ups_values, ups) if p)
    add("Placeholder or dead signal", "Both UPS battery runtime signals are effectively dead: almost every value is the placeholder 327,680.",
        ups_text + ". Both are 'dead' in the signal health catalogue.", "Repair or reconfigure the runtime reading of both UPS units, or remove the signals.",
        "Open", "signal_health_catalogue; dim_placeholder")
    wd = [(signals.loc[s, "signal"], p) for s in signals.index if signals.loc[s, "quantity"] == "Windrichting" for p in ph.get(int(s), [])]
    add("Placeholder or dead signal", "Wind direction uses the placeholder values -1 and -2 for 'no direction'.",
        "; ".join(f"{name}: {fmt_number(p['value'])} in {p['rows']:,} values" for name, p in wd) + ".",
        "Document the placeholder codes or deliver them as empty values.", "Open", "dim_placeholder")
    cat, dead, degraded, per = _catalogue(default)
    dead_rows = [r for r in cat if r["status"] == "Dead" and "battery runtime" not in r["signal"].lower()]
    for r in dead_rows[:5]:
        add("Placeholder or dead signal", f"{r['signal']} is effectively dead.", f"Validity {r['validity_pct']:.1f}% (placeholder {r['placeholder_pct']:.1f}%, empty {r['empty_pct']:.1f}%).",
            "Check the sensor and its configuration.", "Open", "signal_health_catalogue")
    flat_rows = sorted([r for r in cat if (r["flatline_pct"] or 0) > 0], key=lambda r: -(r["flatline_pct"] or 0))[:5]
    if flat_rows:
        add("Placeholder or dead signal", "Some continuous signals repeat the same value for unusually long (flatline).",
            "; ".join(f"{r['signal']}: {r['flatline_pct']:.1f}% of minutes" for r in flat_rows) + f" (cut-off: 99th percentile run length of the quantity).",
            "Check whether these sensors still respond.", "Open", "signal_health_catalogue (flatline)")
    config = configuration_data()
    detectors = sorted({r["component"] for r in config["suppressed"]})
    per_snap = Counter(r["snapshot"] for r in config["suppressed"])
    add("Configuration", "Train detectors with fault reporting switched off (fault limit 99).",
        f"{len(detectors)} detectors ({', '.join(detectors)}); detector-parameter pairs per snapshot: "
        + ", ".join(f"{s}: {n}" for s, n in sorted(per_snap.items())) + ".",
        "Repair or replace these detectors and restore the standard fault limits (3 false, 10 missed detections).",
        "Confirmed practice", "configuration_findings; ProRail Q&A (such detectors usually do not work properly)")
    settings = [c for c in config["changes"] if c["kind"] == "Setting"]
    if settings:
        add("Configuration", "Settings changed between the setpoint snapshots.",
            "; ".join(f"{c['component']}, {c['parameter'].lower()}: {fmt_number(c['old_value'])} to {fmt_number(c['new_value'])} ({c['from_snapshot']} to {c['snapshot']})" for c in settings[:6])
            + (f"; {len(settings) - 6} more" if len(settings) > 6 else "") + ".",
            "Confirm that these changes were intended and record them in a change log.", "Open", "configuration_findings")
    log = logbook_consistency(full)
    h = {m.id: m.value for m in log.headline}
    regimes = Counter(r["priority_switch"] for r in log.data if r["priority_switch"])
    common = regimes.most_common(1)[0] if regimes else (None, 0)
    add("Logging consistency", "Priority labelling switched on 3 September for most systems, and priorities 0, 5 and 8 are not documented.",
        f"Switch date {common[0]} for {common[1]} systems; priority 0 in {h['G-S5-p0']:,} logbook messages, 5 in {h['G-S5-p5']:,}, 8 in {h['G-S5-p8']:,}.",
        "Document the priority values and the change of 3 September.", "Open (ProRail is investigating)", "logbook_consistency; ProRail Q&A")
    add("Logging consistency", "Logbook messages do not always pair up: duplicate starts, orphan ends and outages without a logged end.",
        f"{h['G-S5-duplicates-all']:,} duplicate starts over all logbook state keys ({h['G-S5-duplicates']:,} in state episodes); {h['G-S5-orphan']:,} orphan ends; "
        f"{h['G-S5-no-end']} outages without a logged end, {h['G-S5-no-end-inferred']} of them with an inferred end (whole delivery).",
        "Check the PLC message logic for the components with the most unpaired messages.", "Open", "logbook_consistency")
    flappers = flapping_components()[:10]
    add("Logging consistency", "Flapping sensors: components that switch between available and unavailable many times in a short period.",
        f"{sum(n for *_, n in flapping_components())} flapping segments in the operational period; top 10: "
        + "; ".join(f"{name} ({n})" for _, name, _, n in flappers) + ".",
        "Inspect the sensors and wiring of these components; consider a debounce delay.", "Open", "logbook_consistency; pattern_classes (round 4)")
    coverage = _coverage_rows()
    blind = [r for r in coverage if r["blind_spot"]]
    drainage = next((r for r in coverage if r["object_class"] == "drainage_pump"), None)
    add("Monitoring blind spot", "Equipment with status messages only: no measurement shows whether it still works, for example the drainage pumps.",
        f"{len(blind)} component types with {sum(r['components'] for r in blind)} components report status only"
        + (f", including the drainage pumps ({drainage['components']} pumps)" if drainage and drainage["blind_spot"] else "") + ".",
        "Add run-hour or current measurements for the critical equipment, starting with the drainage pumps.", "Confirmed by ProRail",
        "monitoring_coverage; ProRail Q&A (checking that such assets still run is manual work today)")
    add("Monitoring blind spot", "No run-hour, start, vibration or energy counter is delivered as a time series.",
        "No measurement signal has a run-hour, start, vibration or energy quantity; run-hour, start and energy counters appear only as single readings in the three setpoint snapshots "
        f"({', '.join(f'{k.replace('_', ' ')}: {len(v)} components' for k, v in sorted(config['counter_objects'].items()))}); vibration appears nowhere.",
        "Deliver these counters as time series so that wear and use can be tracked.", "Confirmed by ProRail", "monitoring_coverage; configuration_findings")
    facts = _delivery_facts()
    loss = (facts["tests_raw"] - facts["tests_clean"]) / facts["tests_raw"] * 100 if facts["tests_raw"] else 0
    add("Delivery note", "8 minutes are missing per day for every signal in June to August.",
        f"{facts['system_wide_minutes_per_signal']:,} minutes per signal on {facts['system_wide_days']} days.", "Fix the export window in the next delivery.", "Delivery note", "delivery_notes")
    add("Delivery note", "The October delivery has no non-electrical signals.",
        f"{facts['october_delivered_signals']} signals delivered in October; {facts['october_signals']} non-electrical signals missing.", "Deliver the October non-electrical file.", "Delivery note", "delivery_notes")
    add("Delivery note", "Test history lost rows in cleaning.", f"{facts['tests_raw']:,} raw rows against {facts['tests_clean']:,} cleaned rows ({loss:.1f}% loss).",
        "Document which rows the cleaning removed.", "Delivery note", "delivery_notes")
    add("Delivery note", "The connection-loss file was not provided.", "No such file in the delivered data folder.", "Deliver the connection-loss file.", "Delivery note", "delivery_notes")
    return out


@register(id="issue_register", question="Which data and monitoring issues should ProRail fix or watch?",
          when_to_use="Use for the issue register: one list of findings, each with evidence numbers, a plain description, a suggested action and a status.",
          how_to_read=("Each row is one finding. Type: unit or label error, placeholder or dead signal, configuration, logging consistency, monitoring blind spot "
                       "or delivery note. Status: confirmed by ProRail, confirmed practice, open, or delivery note (a gap caused by the data export). Evidence "
                       "numbers come from the other data health functions over the whole delivery (signal health at the default period)."),
          outputs="One row per issue: issue id, type, description, evidence, suggested action, status and source.")
def issue_register(filters: Filters, issue_type: str | None = None):
    rows = [r for r in _issue_rows() if issue_type is None or r["type"] == issue_type]
    by_type = Counter(r["type"] for r in rows)
    confirmed = sum(1 for r in rows if r["status"].startswith("Confirmed"))
    return _result("issue_register", f"{len(rows)} issues for ProRail, {confirmed} confirmed by ProRail", filters, rows,
                   scope="Whole delivery, 1 June to 27 October 2026 | All locations", n=len(rows), source=SOURCE,
                   headline=[dict(id=f"G-T2-{t.lower().replace(' ', '-')}", label=t, value=n, unit="issues") for t, n in sorted(by_type.items())],
                   hint={"source_note": "Source: BETTL measurement values, logbook, test history, setpoint snapshots and the ProRail Q&A sessions"})


WARM_CALLS = [("signal_health_kpis", {}), ("signal_status_by_system", {}), ("signal_quality_daily", {}), ("signal_health_catalogue", {}),
              ("issue_register", {}), ("delivery_notes", {}), ("problem_type_matrix", {}), ("logbook_consistency", {}), ("monitoring_coverage", {}),
              ("configuration_findings", {}), ("unit_plausibility", {}), ("backup_agreement", {}), ("signal_detail", {}),
              ("component_message_sequence", {}), ("signal_watchlist", {}), ("signal_watchlist", {"as_of": SECOND_AS_OF})]
