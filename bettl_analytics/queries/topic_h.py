"""Topic H: train detection reliability.

How reliably does each train detector see the trains passing it? A train detector is an ultrasonic sensor on the tunnel
wall; when a train passes, the detectors along its track fire one after the other. Without train numbers, reliability is
judged by a sandwich check: when the two neighbours of a detector both fired in order (a train passed), the detector in
between should have fired too. Hits divided by checks is the detection rate.

The topic also asks whether fast trains are missed more often, compares the misses found here with the control system's
own missed-detection counter, and tests whether a falling detection rate warns before a failure or outage.

Fault messages (Failure landscape), outages (Silent outages) and configuration such as counter-99 detectors (Data health)
are owned by other topics; they appear here only as reference flags or grey bands. Rule thresholds are never used; every
analysis cut-off is a data-driven proposal with its basis and a sensitivity table.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import math
import os
from pathlib import Path
import pickle
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ..cache import DATABASE
from ..db import LOCK, get_connection
from ..filters import Filters
from ..format import infer_format
from ..paths import OUT_DIR
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe
from ..stats import chi2_sf, mad_band, spearman

# ---------------------------------------------------------------- constants

LOCAL = ZoneInfo("Europe/Amsterdam")
FIRST_DATE = date(2026, 6, 1)
OP_START_DATE = date(2026, 6, 8)
LAST_DATE = date(2026, 10, 27)
DEFAULT_AS_OF = date(2026, 10, 27)
SECOND_AS_OF = date(2026, 9, 30)
STRIKE_DATE = date(2026, 9, 9)
BACKTEST_FROM = date(2026, 6, 22)
BACKTEST_TO = date(2026, 10, 13)
COUNTER_FROM = date(2026, 6, 1)
COUNTER_TO = date(2026, 9, 30)
HOLD_S = 5.0                 # Given: a short detection is held high for at least 5 seconds
MIN_CHECKS = 50              # proposal: minimum checks for a reliability flag
FLAG_K = 3.5                 # proposal: robust deviations below the track median
FLAG_GAP = 1.0               # proposal: and at least 1 percentage point below the track median (a track at 100% has no spread)
WATCH_K = 3.5                # proposal: robust deviations below the detector's own earlier median
WATCH_WINDOW = 7
WATCH_MIN_BASELINE = 14
WATCH_MIN_CHECKS = 50
WATCH_FLOOR = 0.005          # proposal: a drop must be at least 0.5 percentage points (as in the Data health watchlist)
HORIZON_DAYS = 14
WINDOW_MINUTES = 30
TRACKS = ("AB", "BB", "CB", "DB")
TRACK_GROUP = {"CSA110": "AB", "CSA120": "BB", "CSA210": "CB", "CSA220": "DB"}
TRACK_TUBE = {"AB": "1", "BB": "1", "CB": "2", "DB": "2"}
TRACK_LOCATION = {"AB": "T.10", "BB": "T.10", "CB": "T.20", "DB": "T.20"}
TRACK_LABEL = {t: f"Tube {TRACK_TUBE[t]} track {t}" for t in TRACKS}
# Fixed track colours from the colour-blind-safe Okabe-Ito palette (style.py); the four tracks are never drawn in another colour.
TRACK_COLORS = {"AB": "#0072B2", "BB": "#E69F00", "CB": "#009E73", "DB": "#CC79A7"}
BANDS = ("slow", "medium", "fast")
BAND_LABEL = {"slow": "Slow", "medium": "Medium", "fast": "Fast"}
SOURCE = "Source: BETTL control-system logbook (cleaned), train detector messages"
SOURCE_COUNTER = "Source: BETTL control-system logbook (cleaned) and measurement values (missed-detection counters)"
EMPTY = "No train detector checks in this selection. Try a wider date range, another location or all tracks."

Track = Literal["all", "AB", "BB", "CB", "DB"]
SpeedBand = Literal["all", "slow", "medium", "fast"]

# Glossary used in registry descriptions (one sentence per railway term or method, plain English).
CHECK_SHORT = ("A check is a train passage seen by both neighbours of a detector; it is a hit when the detector fired too. The detection "
               "rate is hits divided by checks, with a 95% Wilson interval (a confidence range that stays sensible near 100%).")
CHECK_DOC = ("A train detector is an ultrasonic sensor on the tunnel wall, about one every 38 metres; when a train passes, the detectors along "
             "its track fire one after the other. A check is one moment where both neighbours of a detector fired in order, so a train must "
             "have passed it; the check is a hit when the detector itself fired in that interval (widened by a tolerance) and a miss otherwise. "
             "The detection rate is hits divided by checks, shown with a 95% Wilson interval (a confidence range that stays sensible near 100% "
             "and for few checks). Checks while the detector was logged unavailable, during system-wide events or in maintenance mode are "
             "left out by default.")


# ---------------------------------------------------------------- derived base (built once, read-only inputs)

def _frame(sql, params=None):
    with LOCK:
        return get_connection().execute(sql, params or []).df()


def _source_hash():
    here = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ("topic_h.py", "shared_events.py", "topic_b.py", "topic_c.py"):
        digest.update((here / name).read_bytes())
    from ..cache import _fingerprint as database_fingerprint
    digest.update(database_fingerprint().encode())
    return digest.hexdigest()[:20]


def _cached(name, builder):
    """Heavy derived table stored under eda_output/<round>/derived/, keyed by the database and the source of the topics it uses."""
    path = OUT_DIR / "derived" / f"{name}-{_source_hash()}.pkl"
    if os.environ.get("BETTL_DISK_CACHE", "1") != "0" and path.exists():
        try:
            with path.open("rb") as handle:
                return pickle.load(handle)
        except (OSError, pickle.UnpicklingError, EOFError):
            pass
    value = builder()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with temporary.open("wb") as handle:
            pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(temporary, path)
    except OSError:
        pass
    return value


DETECTOR_SQL = """
SELECT object_key, tag_code, tube, building_part, display_name_en, CAST(kilometre AS DOUBLE) AS km,
       CAST(right(tag_code, 3) AS INTEGER) AS num, substr(tag_code, 1, 6) AS grp
FROM dim_object WHERE object_class = 'train_detector' AND regexp_matches(tag_code, '-CS[0-9]{3}$')
ORDER BY tag_code"""

ALL_DETECTOR_OBJECTS_SQL = """
SELECT object_key, tag_code, description, display_name_en, kilometre, logbook_rows_primary
FROM dim_object WHERE object_class = 'train_detector' ORDER BY tag_code"""

VOCABULARY_SQL = """
SELECT e.melding AS message, e.klasse AS message_class, e.richting AS direction, e.message_format, e.message_family,
       count(*) AS events, count(DISTINCT e.object_key) AS detectors
FROM fact_event e JOIN dim_object o USING (object_key)
WHERE o.object_class = 'train_detector' AND e.stream = 'logbook' AND e.is_primary_for_analysis
GROUP BY ALL ORDER BY events DESC"""

# Activations: each 'Trein gedetecteerd' comes (actief) paired with the next goes of the same detector (primary logbook rows).
ACTIVATION_SQL = """
WITH d AS ({detectors}),
ev AS (SELECT e.object_key, epoch(e.ts_utc) AS ts, e.edge, e.prioklasse
       FROM fact_event e JOIN d USING (object_key)
       WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND e.melding = 'Trein gedetecteerd' AND e.klasse = 'actief'),
s AS (SELECT *, lead(edge) OVER w AS next_edge, lead(ts) OVER w AS next_ts
      FROM ev WINDOW w AS (PARTITION BY object_key ORDER BY ts, edge DESC))
SELECT object_key, ts AS start_s, CASE WHEN next_edge = -1 THEN next_ts END AS end_s, prioklasse
FROM s WHERE edge = 1 ORDER BY object_key, start_s"""

# Track section occupancy: 'Sectie bezet' comes until the next 'Sectie bezet' goes (primary logbook rows).
SECTION_SQL = """
WITH o AS (SELECT object_key, tag_code, substr(tag_code, 1, 6) AS grp, CAST(kilometre AS DOUBLE) AS km
           FROM dim_object WHERE object_class = 'track_section'),
ev AS (SELECT e.object_key, epoch(e.ts_utc) AS ts, e.edge FROM fact_event e JOIN o USING (object_key)
       WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND e.melding = 'Sectie bezet' AND e.klasse = 'actief'),
s AS (SELECT *, lead(edge) OVER w AS next_edge, lead(ts) OVER w AS next_ts
      FROM ev WINDOW w AS (PARTITION BY object_key ORDER BY ts, edge DESC))
SELECT o.grp, o.km, o.tag_code, s.ts AS start_s, CASE WHEN s.next_edge = -1 THEN s.next_ts END AS end_s
FROM s JOIN o USING (object_key) WHERE s.edge = 1"""

COUNTER_SQL = """
WITH m AS (
    SELECT s.object_key, s.quantity, f.ts_utc, f.local_date, f.v_value AS v
    FROM fact_measurement f JOIN dim_signal s USING (signal_id)
    WHERE s.quantity IN ('Geen detectie', 'Aantal foutieve detectie') AND NOT s.is_backup
      AND f.v_value IS NOT NULL AND f.v_value >= 0 AND (f.null_mask | f.placeholder_mask) = 0),
d AS (SELECT *, lag(v) OVER (PARTITION BY object_key, quantity ORDER BY ts_utc) AS prev FROM m)
SELECT object_key, quantity, local_date,
       sum(CASE WHEN prev IS NULL THEN 0 WHEN v > prev THEN v - prev WHEN v < prev THEN v ELSE 0 END) AS increase,
       sum(CASE WHEN prev IS NOT NULL AND v < prev THEN 1 ELSE 0 END) AS resets, count(*) AS minutes
FROM d GROUP BY ALL ORDER BY 1, 2, 3"""


def _detectors_frame():
    det = _frame(DETECTOR_SQL)
    det["track"] = det["grp"].map(TRACK_GROUP)
    det = det.sort_values(["track", "num"]).reset_index(drop=True)
    det["idx"] = np.arange(len(det), dtype=np.int16)
    det["location_code"] = det["track"].map(TRACK_LOCATION)
    det["name"] = det["display_name_en"]
    det["short"] = det["track"] + " " + det["num"].astype(str)
    return det


def _log_valley(values, split, bins=120):
    """Valley of the log10 histogram (lightly smoothed) between the lower peak and the main peak above `split`."""
    x = np.log10(np.clip(np.asarray(values, dtype=float), 0.05, None))
    hist, edges = np.histogram(x, bins=bins)
    kernel = np.exp(-0.5 * (np.arange(-3, 4) / 1.5) ** 2)
    smooth = np.convolve(hist, kernel / kernel.sum(), mode="same")
    centres = (edges[:-1] + edges[1:]) / 2
    low = [i for i in range(1, bins - 1) if centres[i] < math.log10(split) and smooth[i - 1] <= smooth[i] >= smooth[i + 1]]
    high = [i for i in range(1, bins - 1) if centres[i] >= math.log10(split) and smooth[i - 1] <= smooth[i] >= smooth[i + 1]]
    if not low or not high:
        return None
    a = max(low, key=lambda i: smooth[i])
    b = max(high, key=lambda i: smooth[i])
    v = a + int(np.argmin(smooth[a:b + 1]))
    return {"valley_s": float(10 ** centres[v]), "lower_peak_s": float(10 ** centres[a]), "upper_peak_s": float(10 ** centres[b]),
            "valley_ratio": float(smooth[v] / min(smooth[a], smooth[b]))}


def _neighbours(det):
    """Per detector the two neighbours used for its sandwich check (edge detectors use the two neighbours on one side)."""
    rows = []
    for track, part in det.groupby("track"):
        part = part.sort_values("num")
        idx, km = part["idx"].tolist(), part["km"].tolist()
        n = len(idx)
        for i in range(n):
            if i == 0:
                a, b = 1, 2
            elif i == n - 1:
                a, b = n - 3, n - 2
            else:
                a, b = i - 1, i + 1
            rows.append({"k": idx[i], "lo": idx[a], "hi": idx[b], "xk": km[i], "xlo": km[a], "xhi": km[b],
                         "edge": i in (0, n - 1), "dist_km": km[b] - km[a]})
    return pd.DataFrame(rows)


CHECK_SQL = """
WITH f AS (SELECT n.k, n.dir, n.fi, n.si, n.xk, n.xf, n.xs, n.lag_lo, n.lag_hi, a.start_s AS tf
           FROM nb n JOIN act a ON a.idx = n.fi),
m AS (SELECT f.*, s.start_s AS ts FROM f ASOF JOIN act s ON s.idx = f.si AND s.start_s >= f.tf),
w AS (SELECT *, ts - tf AS lag FROM m WHERE ts - tf BETWEEN lag_lo AND lag_hi),
u AS (SELECT * FROM w QUALIFY row_number() OVER (PARTITION BY k, dir, ts ORDER BY tf DESC) = 1),
e AS (SELECT *, tf + (xk - xf) / (xs - xf) * (ts - tf) AS tk FROM u),
iv AS (SELECT *, least(tf, tk) - {tol} AS win_lo, greatest(ts, tk) + {tol} AS win_hi FROM e)
SELECT iv.k, iv.dir, iv.tf, iv.ts, iv.lag, abs(iv.xs - iv.xf) AS dist_km, iv.win_lo, iv.win_hi,
       (h.start_s IS NOT NULL AND coalesce(h.end_s, h.start_s + {fill}) >= iv.win_lo) AS hit
FROM iv ASOF LEFT JOIN act h ON h.idx = iv.k AND h.start_s <= iv.win_hi"""

LAG_SQL = """
WITH f AS (SELECT n.dir, n.fi, n.si, a.start_s AS tf FROM nb n JOIN act a ON a.idx = n.fi WHERE NOT n.edge)
SELECT s.start_s - f.tf AS lag FROM f ASOF JOIN act s ON s.idx = f.si AND s.start_s >= f.tf"""


def _union(intervals):
    out = []
    for start, end in sorted(intervals):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [tuple(x) for x in out]


def _inside(times, intervals):
    """Boolean array: time inside any of the (sorted, merged) intervals."""
    if not intervals:
        return np.zeros(len(times), dtype=bool)
    starts = np.array([a for a, _ in intervals])
    ends = np.array([b for _, b in intervals])
    pos = np.searchsorted(starts, times, side="right") - 1
    ok = pos >= 0
    out = np.zeros(len(times), dtype=bool)
    out[ok] = times[ok] < ends[pos[ok]]
    return out


EPOCH = date(1970, 1, 1)


def _days(seconds):
    """Local (Europe/Amsterdam) calendar day as days since 1970-01-01 (int32), for fast date filtering."""
    local = pd.to_datetime(seconds, unit="s", utc=True).tz_convert(LOCAL).tz_localize(None).normalize()
    return ((local - pd.Timestamp("1970-01-01")) // pd.Timedelta(days=1)).to_numpy().astype(np.int32)


def _day_no(d):
    return (d - EPOCH).days


def _day_date(n):
    return EPOCH + timedelta(days=int(n))


def _build_checks(con, nb, lag_lo, lag_hi, tol, fill):
    con.register("nb", nb)
    try:
        return con.execute(CHECK_SQL.format(tol=float(tol), fill=float(fill))).df()
    finally:
        con.unregister("nb")


def _check_neighbours(neigh, lag_lo, lag_hi, interior_km):
    rows = []
    for r in neigh.itertuples():
        scale = r.dist_km / interior_km
        for direction in (1, -1):
            first, second, xf, xs = (r.lo, r.hi, r.xlo, r.xhi) if direction == 1 else (r.hi, r.lo, r.xhi, r.xlo)
            rows.append({"k": r.k, "dir": direction, "fi": first, "si": second, "xk": r.xk, "xf": xf, "xs": xs,
                         "lag_lo": lag_lo * scale, "lag_hi": lag_hi * scale, "edge": r.edge})
    return pd.DataFrame(rows)


def _speed_bands(speed):
    """Data-driven speed bands: the two deepest valleys of the smoothed speed histogram (5 km/h bins), else tertiles."""
    speed = speed[np.isfinite(speed)]
    edges = np.arange(0, 305, 5.0)
    hist, _ = np.histogram(np.clip(speed, 0, 299.9), bins=edges)
    kernel = np.exp(-0.5 * (np.arange(-4, 5) / 2.0) ** 2)
    smooth = np.convolve(hist, kernel / kernel.sum(), mode="same")
    centres = (edges[:-1] + edges[1:]) / 2
    peak = smooth.max()
    valleys = []
    for i in range(1, len(smooth) - 1):
        if smooth[i - 1] > smooth[i] <= smooth[i + 1] and 30 <= centres[i] <= 250:
            left, right = smooth[:i].max(), smooth[i + 1:].max()
            ratio = smooth[i] / min(left, right) if min(left, right) > 0 else 1.0
            if ratio < 0.7 and min(left, right) > 0.02 * peak:
                valleys.append((ratio, float(centres[i])))
    valleys.sort()
    if len(valleys) >= 2:
        cuts = sorted(v for _, v in valleys[:2])
        basis = (f"Valleys of the smoothed passage-speed distribution (5 km/h bins) at {cuts[0]:.0f} and {cuts[1]:.0f} km/h "
                 f"(valley depth ratios {', '.join(f'{r:.2f}' for r, _ in sorted(valleys[:2], key=lambda x: x[1]))}).")
        method = "valleys"
    else:
        cuts = [float(np.quantile(speed, 1 / 3)), float(np.quantile(speed, 2 / 3))]
        basis = (f"Fewer than two clear valleys in the passage-speed distribution, so the tertiles are used: "
                 f"{cuts[0]:.0f} and {cuts[1]:.0f} km/h.")
        method = "tertiles"
    return {"cuts": cuts, "basis": basis, "method": method, "valleys": [{"speed_kmh": v, "ratio": r} for r, v in valleys],
            "histogram": [{"speed_kmh": float(c), "checks": int(h)} for c, h in zip(centres, hist)]}


def _band_of(speed, cuts):
    out = np.full(len(speed), 1, dtype=np.int8)
    out[speed < cuts[0]] = 0
    out[speed >= cuts[1]] = 2
    out[~np.isfinite(speed)] = -1
    return out


def _build():
    from . import shared_events as se
    from . import topic_b as b
    from . import topic_c as c
    det = _detectors_frame()
    key_to_idx = dict(zip(det["object_key"], det["idx"]))
    con = get_connection()
    with LOCK:
        con.execute("SET enable_progress_bar = false")
        act = con.execute(ACTIVATION_SQL.format(detectors=DETECTOR_SQL)).df()
        act["idx"] = act["object_key"].map(key_to_idx).astype(np.int16)
        act = act.drop(columns=["object_key"]).sort_values(["idx", "start_s"]).reset_index(drop=True)
        durations = (act["end_s"] - act["start_s"]).to_numpy()
        valid_dur = durations[np.isfinite(durations)]
        fill = float(np.median(valid_dur))
        neigh = _neighbours(det)
        interior_km = float(neigh.loc[~neigh["edge"], "dist_km"].median())
        con.register("act", act)
        try:
            nb_all = _check_neighbours(neigh, 0.0, 1e12, interior_km)
            con.register("nb", nb_all)
            lags = con.execute(LAG_SQL).df()["lag"].to_numpy()
            con.unregister("nb")
            valley = _log_valley(lags, split=30.0)
            cut = valley["valley_s"] if valley and valley["valley_ratio"] < 0.5 else 60.0
            passage = lags[(lags > 0) & (lags < cut)]
            lag_lo, lag_hi = float(np.quantile(passage, 0.01)), float(np.quantile(passage, 0.99))
            p95_dur = float(np.quantile(valid_dur, 0.95))
            tol = HOLD_S + p95_dur
            nb = _check_neighbours(neigh, lag_lo, lag_hi, interior_km)
            checks = _build_checks(con, nb, lag_lo, lag_hi, tol, fill)
            # H-S1 sensitivity: narrower and wider neighbour windows and tolerances (rate over all clean checks computed below).
            variants = {
                "narrower window (5th to 95th percentile)": (float(np.quantile(passage, 0.05)), float(np.quantile(passage, 0.95)), tol),
                "wider window (0.1th to 99.9th percentile)": (float(np.quantile(passage, 0.001)), float(np.quantile(passage, 0.999)), tol),
                "tolerance 5 seconds only (hold time)": (lag_lo, lag_hi, HOLD_S),
                "tolerance 5 seconds plus 99th percentile of duration": (lag_lo, lag_hi, HOLD_S + float(np.quantile(valid_dur, 0.99))),
            }
            variant_checks = {}
            for name, (lo, hi, t) in variants.items():
                vc = _build_checks(con, _check_neighbours(neigh, lo, hi, interior_km), lo, hi, t, fill)
                variant_checks[name] = {"lo": lo, "hi": hi, "tol": t, "frame": vc[["k", "tf", "hit"]]}
            sections = con.execute(SECTION_SQL).df()
            counters = con.execute(COUNTER_SQL).df()
            vocabulary = con.execute(VOCABULARY_SQL).df()
            all_objects = con.execute(ALL_DETECTOR_OBJECTS_SQL).df()
        finally:
            con.unregister("act")

    # Reference intervals per detector: Topic B outage segments (real segments, unavailable only), shared mass events and maintenance.
    outages = {}
    for row in b._core(False):
        idx = key_to_idx.get(row["object_key"])
        if idx is not None and row["end"] is not None and row["end"] > row["start"]:
            outages.setdefault(int(idx), []).append((float(row["start"]), float(row["end"])))
    outages = {k: _union(v) for k, v in outages.items()}
    mass = _union([(float(a), float(e)) for a, e in se.mass_event_windows()["intervals"]])
    maint_raw = se.maintenance_intervals()
    maintenance = {loc: _union(list(maint_raw.get(loc, [])) + list(maint_raw.get("T.00", []))) for loc in ("T.10", "T.20")}
    failures = [{"idx": int(key_to_idx[r["object_key"]]), "start": float(r["start"]), "kind": "failure"}
                for r in c._failures("strict") if r["object_key"] in key_to_idx and c._counted(r, False, True, False)]
    outage_starts = [{"idx": int(key_to_idx[r["object_key"]]), "start": float(r["start"]), "kind": "outage"}
                     for r in b._core(False) if r["object_key"] in key_to_idx and not se.in_mass_event(r["start"])]
    suppressed = {key_to_idx[k]: v for k, v in se.suppressed_map().items() if k in key_to_idx}

    def flags(frame, time_col, idx_col):
        t = frame[time_col].to_numpy(dtype=float)
        k = frame[idx_col].to_numpy()
        unavailable = np.zeros(len(frame), dtype=bool)
        maint = np.zeros(len(frame), dtype=bool)
        for i in np.unique(k):
            sel = k == i
            unavailable[sel] = _inside(t[sel], outages.get(int(i), []))
            loc = TRACK_LOCATION[det.loc[int(i), "track"]]
            maint[sel] = _inside(t[sel], maintenance.get(loc, []))
        return unavailable, _inside(t, mass), maint

    checks["k"] = checks["k"].astype(np.int16)
    checks["dir"] = checks["dir"].astype(np.int8)
    checks["speed_kmh"] = np.where(checks["lag"] > 0, checks["dist_km"] / (checks["lag"] / 3600.0), np.nan)
    checks["unavailable"], checks["mass"], checks["maintenance"] = flags(checks, "tf", "k")
    checks["day"] = _days(checks["tf"].to_numpy())
    clean = ~(checks["unavailable"] | checks["mass"] | checks["maintenance"])
    bands = _speed_bands(checks.loc[clean, "speed_kmh"].to_numpy())
    checks["band"] = _band_of(checks["speed_kmh"].to_numpy(), bands["cuts"])
    checks = checks.sort_values(["tf", "k"]).reset_index(drop=True)
    checks["excluded"] = (checks["unavailable"] | checks["mass"] | checks["maintenance"]).to_numpy()
    clean = ~checks["excluded"].to_numpy()
    sensitivity = [{"variant": "default (1st to 99th percentile, 5 seconds plus 95th percentile of duration)", "window_lo_s": lag_lo,
                    "window_hi_s": lag_hi, "tolerance_s": tol, "checks": int(clean.sum()),
                    "rate_pct": float(checks.loc[clean, "hit"].mean() * 100)}]
    for name, v in variant_checks.items():
        vc = v["frame"].copy()
        vc["k"] = vc["k"].astype(np.int16)
        un, ma, mt = flags(vc, "tf", "k")
        ok = ~(un | ma | mt)
        sensitivity.append({"variant": name, "window_lo_s": v["lo"], "window_hi_s": v["hi"], "tolerance_s": v["tol"],
                            "checks": int(ok.sum()), "rate_pct": float(vc.loc[ok, "hit"].mean() * 100) if ok.any() else None})

    # False activations: no neighbour activation within the neighbour window and no occupancy of the bracketing track sections.
    starts = {int(i): g["start_s"].to_numpy() for i, g in act.groupby("idx")}
    sec_by_grp = {}
    for grp, part in sections.groupby("grp"):
        sec_by_grp[grp] = {km: _union([(s, e if np.isfinite(e) else s + fill) for s, e in zip(g["start_s"], g["end_s"])])
                           for km, g in part.groupby("km")}
    false_rows = []
    neighbour_map = {}
    for track, part in det.groupby("track"):
        part = part.sort_values("num")
        ids = part["idx"].tolist()
        for pos, i in enumerate(ids):
            neighbour_map[i] = [ids[j] for j in (pos - 1, pos + 1) if 0 <= j < len(ids)]
    for i in det["idx"]:
        i = int(i)
        own = starts.get(i)
        if own is None or not len(own):
            continue
        near = np.zeros(len(own), dtype=bool)
        for j in neighbour_map[i]:
            other = starts.get(j)
            if other is None or not len(other):
                continue
            pos = np.searchsorted(other, own)
            before = np.where(pos > 0, own - other[np.clip(pos - 1, 0, len(other) - 1)], np.inf)
            after = np.where(pos < len(other), other[np.clip(pos, 0, len(other) - 1)] - own, np.inf)
            near |= np.minimum(before, after) <= lag_hi
        grp = det.loc[i, "grp"]
        kms = sorted(sec_by_grp.get(grp, {}))
        xk = det.loc[i, "km"]
        below = [k for k in kms if k <= xk]
        above = [k for k in kms if k > xk]
        bracket = ([below[-1]] if below else []) + ([above[0]] if above else [])
        occupied = np.zeros(len(own), dtype=bool)
        for km in bracket:
            occupied |= _inside(own, sec_by_grp[grp][km])
        false = ~near & ~occupied
        for t in own[false]:
            false_rows.append((i, float(t)))
    false = pd.DataFrame(false_rows, columns=["k", "t"])
    false["k"] = false["k"].astype(np.int16)
    false["unavailable"], false["mass"], false["maintenance"] = flags(false, "t", "k")
    false["day"] = _days(false["t"].to_numpy())
    false["excluded"] = (false["unavailable"] | false["mass"] | false["maintenance"]).to_numpy()
    false["hour"] = pd.to_datetime(false["t"], unit="s", utc=True).dt.tz_convert(LOCAL).dt.hour.astype(np.int8)

    act["duration_s"] = act["end_s"] - act["start_s"]
    act["day"] = _days(act["start_s"].to_numpy())
    counters["idx"] = counters["object_key"].map(key_to_idx)
    counters = counters.dropna(subset=["idx"])
    counters["idx"] = counters["idx"].astype(np.int16)
    dq = np.quantile(valid_dur, [0, 0.001, 0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99, 0.999, 1])
    watch = {flag: _watch_matrix(det, checks, flag) for flag in (False, True)}
    # Aggregates per detector, local day, speed band and exclusion flag: the rate functions read these (about 90k rows)
    # instead of the million raw checks, which keeps them fast when the machine is busy.
    agg = (checks.assign(h=checks["hit"].astype(np.int32)).groupby(["k", "day", "band", "excluded"], observed=True)
           .agg(n=("h", "size"), h=("h", "sum")).reset_index())
    false_agg = false.groupby(["k", "day", "hour", "excluded"], observed=True).size().rename("n").reset_index()
    return {
        "watch": watch, "agg": agg, "false_agg": false_agg, "det": det, "act": act, "checks": checks, "false": false, "neighbours": neigh, "outages": outages, "mass": mass,
        "maintenance": maintenance, "events": failures + outage_starts, "suppressed": suppressed, "counters": counters,
        "vocabulary": vocabulary, "all_objects": all_objects, "bands": bands, "sensitivity": sensitivity,
        "window": {"lag_lo_s": lag_lo, "lag_hi_s": lag_hi, "tolerance_s": tol, "p95_duration_s": p95_dur, "fill_s": fill,
                   "interior_km": interior_km, "valley": valley, "cut_s": cut, "passage_lags": int(len(passage)), "all_lags": int(len(lags)),
                   "lag_quantiles": {str(q): float(np.quantile(passage, q)) for q in (0.001, 0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99, 0.999)}},
        "durations": {"n": int(len(valid_dur)), "unpaired": int(np.isnan(durations).sum()),
                      "quantiles": {str(q): float(v) for q, v in zip((0, 0.001, 0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99, 0.999, 1), dq)},
                      "below_hold": int((valid_dur < HOLD_S - 0.5).sum())},
    }


@lru_cache(maxsize=1)
def base():
    return _cached("h_base", _build)


def warm():
    """Build or load the derived tables (used by the runner and the warm-up)."""
    return base()


# ---------------------------------------------------------------- selection helpers

def _dates(filters):
    start = filters.date_from if filters.include_commissioning else max(filters.date_from, OP_START_DATE)
    return max(start, FIRST_DATE), min(filters.date_to, LAST_DATE)


def _period_text(filters):
    start, end = _dates(filters)
    return f"{start:%d %b} to {end:%d %b %Y}"


def _tracks(filters, track):
    if filters.location == "T.10":
        allowed = {"AB", "BB"}
    elif filters.location == "T.20":
        allowed = {"CB", "DB"}
    elif filters.location == "all":
        allowed = set(TRACKS)
    else:
        allowed = set()
    if track != "all":
        allowed &= {track}
    return [t for t in TRACKS if t in allowed]


def _scope(filters, track="all", speed="all", include_unavailable=False, extra=None):
    location = {"all": "All locations", "T.00": "Station platform", "T.10": "Tube 1 (west)", "T.20": "Tube 2 (east)",
                "T.81": "North pump cellar", "T.95": "South pump cellar"}[filters.location]
    parts = [_period_text(filters), location, "All tracks" if track == "all" else TRACK_LABEL[track],
             "All speeds" if speed == "all" else f"{BAND_LABEL[speed]} trains"]
    parts.append("Unavailable periods, system-wide events and maintenance included" if include_unavailable
                 else "Unavailable periods, system-wide events and maintenance excluded")
    if extra:
        parts.extend(extra if isinstance(extra, list) else [extra])
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


def _det_ids(filters, track):
    det = base()["det"]
    return det.loc[det["track"].isin(_tracks(filters, track)), "idx"].to_numpy()


def _check_mask(frame, filters, track, include_unavailable, speed="all", ids=None, dates=None):
    start, end = dates or _dates(filters)
    ids = _det_ids(filters, track) if ids is None else ids
    days = frame["day"].to_numpy()
    mask = (days >= _day_no(start)) & (days <= _day_no(end)) & np.isin(frame["k"].to_numpy(), ids)
    if not include_unavailable:
        mask &= ~frame["excluded"].to_numpy()
    if speed != "all" and "band" in frame:
        mask &= frame["band"].to_numpy() == BANDS.index(speed)
    return mask


CHECK_COLUMNS = ("k", "hit", "band", "day", "speed_kmh")


def _checks(filters, track="all", include_unavailable=False, speed="all", ids=None, dates=None, cols=CHECK_COLUMNS):
    """The selected checks, with only the columns needed (copying every column of about a million rows is slow)."""
    c = base()["checks"]
    mask = _check_mask(c, filters, track, include_unavailable, speed, ids, dates)
    return pd.DataFrame({name: c[name].to_numpy()[mask] for name in cols})


def _agg(filters, track="all", include_unavailable=False, speed="all", ids=None, dates=None):
    """Aggregated checks (k, day, band, n checks, h hits) of the selection."""
    a = base()["agg"]
    mask = _check_mask(a, filters, track, include_unavailable, speed, ids, dates)
    return pd.DataFrame({name: a[name].to_numpy()[mask] for name in ("k", "day", "band", "n", "h")})


def _false_agg(filters, track="all", include_unavailable=False, ids=None, dates=None):
    """Aggregated false activations (k, day, hour, n) of the selection."""
    f = base()["false_agg"]
    mask = _check_mask(f, filters, track, include_unavailable, "all", ids, dates)
    return pd.DataFrame({name: f[name].to_numpy()[mask] for name in ("k", "day", "hour", "n")})


def _false(filters, track="all", include_unavailable=False, ids=None, dates=None):
    f = base()["false"]
    mask = _check_mask(f, filters, track, include_unavailable, "all", ids, dates)
    return pd.DataFrame({name: f[name].to_numpy()[mask] for name in ("k", "hour", "t")})


def wilson(hits, n, z=1.959963984540054):
    """95% Wilson score interval for a proportion (returns low, high as fractions; None for n = 0)."""
    if not n:
        return None, None
    p = hits / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def _pct(x):
    return None if x is None else x * 100


def _per_detector(filters, track="all", include_unavailable=False, speed="all"):
    """Per detector: checks, hits, rate, Wilson interval, false activations and the track-relative flag (all detectors of the selection)."""
    b = base()
    det = b["det"]
    ids = _det_ids(filters, track)
    ag = _agg(filters, track, include_unavailable, "all", ids=ids)
    k_all, band_all = ag["k"].to_numpy().astype(np.int64), ag["band"].to_numpy().astype(np.int64)
    n_all, h_all = ag["n"].to_numpy().astype(float), ag["h"].to_numpy().astype(float)
    sel = band_all == BANDS.index(speed) if speed != "all" else np.ones(len(k_all), dtype=bool)
    counts = np.bincount(k_all[sel], weights=n_all[sel], minlength=len(det)).astype(np.int64)
    hits = np.bincount(k_all[sel], weights=h_all[sel], minlength=len(det))
    fa = _false_agg(filters, track, include_unavailable, ids=ids)
    fcount = np.bincount(fa["k"].to_numpy().astype(np.int64), weights=fa["n"].to_numpy().astype(float), minlength=len(det)).astype(np.int64)
    # fast minus slow rate per detector (all speeds, whatever the speed filter)
    cell = k_all * 4 + (band_all + 1)
    cell_n = np.bincount(cell, weights=n_all, minlength=len(det) * 4).reshape(len(det), 4)
    cell_h = np.bincount(cell, weights=h_all, minlength=len(det) * 4).reshape(len(det), 4)
    band_n = {bnd: cell_n[:, i + 1] for i, bnd in enumerate(BANDS)}
    band_all_n = cell_n.sum(axis=1)
    band_h = {bnd: cell_h[:, i + 1] for i, bnd in enumerate(BANDS)}
    rows = []
    for i in ids:
        r = det.loc[int(i)]
        n, h = int(counts[i]), int(hits[i])
        lo, hi = wilson(h, n)
        fast = band_h["fast"][i] / band_n["fast"][i] if band_n["fast"][i] else None
        slow = band_h["slow"][i] / band_n["slow"][i] if band_n["slow"][i] else None
        rows.append({"detector": r["name"], "track": r["track"], "position": int(r["num"]), "kilometre": float(r["km"]),
                     "checks": n, "hits": h, "misses": n - h, "rate_pct": _pct(h / n) if n else None,
                     "ci_low_pct": _pct(lo), "ci_high_pct": _pct(hi),
                     "false_activations": int(fcount[i]),
                     # False activations have no passage speed, so the rate always uses the checks of all speeds.
                     "checks_all_speeds": int(band_all_n[i]),
                     "false_per_1000": float(fcount[i] / band_all_n[i] * 1000) if band_all_n[i] else None,
                     "fast_minus_slow_pct": (fast - slow) * 100 if fast is not None and slow is not None else None,
                     "fault_reporting_off": int(i) in b["suppressed"],
                     "tag_code": r["tag_code"], "object_key": r["object_key"], "idx": int(i)})
    frame = pd.DataFrame(rows)
    flags = _flag(frame)
    if not frame.empty:
        frame["status"] = flags["status"]
        frame["track_median_pct"] = flags["median"]
        frame["track_lower_pct"] = flags["lower"]
    return frame


def _flag(frame, k=FLAG_K, min_checks=MIN_CHECKS, gap=FLAG_GAP):
    """Unreliable: rate below the track's robust lower band (median minus k robust deviations of the detectors with enough checks)
    and at least `gap` percentage points below the track median."""
    status, med_col, low_col = [], [], []
    bands = {}
    if frame.empty:
        return {"status": status, "median": med_col, "lower": low_col, "bands": bands}
    for track, part in frame.groupby("track"):
        eligible = part.loc[part["checks"] >= min_checks, "rate_pct"].dropna().to_numpy()
        med, lower, _ = mad_band(eligible, k=k) if len(eligible) else (None, None, None)
        bands[track] = (med, lower)
    for r in frame.itertuples():
        med, lower = bands.get(r.track, (None, None))
        med_col.append(med)
        low_col.append(lower)
        if r.checks < min_checks or r.rate_pct is None or (isinstance(r.rate_pct, float) and math.isnan(r.rate_pct)):
            status.append("Too few checks")
        elif lower is not None and r.rate_pct < lower and med - r.rate_pct >= gap:
            status.append("Unreliable")
        else:
            status.append("Normal")
    return {"status": status, "median": med_col, "lower": low_col, "bands": bands}


LABELS = {"detector": "Detector", "track": "Track", "position": "Position (detector number)", "kilometre": "Kilometre", "checks": "Checks",
          "hits": "Hits", "misses": "Misses", "rate_pct": "Detection rate", "ci_low_pct": "95% interval, low", "ci_high_pct": "95% interval, high",
          "false_activations": "False activations", "false_per_1000": "False activations per 1,000 checks",
          "fast_minus_slow_pct": "Fast minus slow rate (percentage points)", "fault_reporting_off": "Fault reporting switched off (reference, see Data health)",
          "status": "Status", "detectors": "Detectors", "weakest_detector": "Weakest detector", "weakest_rate_pct": "Weakest rate",
          "rate_slow_pct": "Rate, slow trains", "rate_medium_pct": "Rate, medium trains", "rate_fast_pct": "Rate, fast trains",
          "band": "Speed band", "speed_range": "Speed range", "week": "Week starting", "date": "Date", "our_misses": "Our misses",
          "counter_increase": "Missed-detection counter increase", "ratio": "Counter increase per our miss",
          "false_counter_increase": "False-detection counter increase", "rate_7d_pct": "Rate, last 7 days", "baseline_pct": "Earlier median",
          "drop_pct": "Drop (percentage points)", "flagged_since": "Flagged since", "first_drop": "First drop", "next_event": "Next failure or outage",
          "event_kind": "Event", "lead_days": "Lead time (days)", "followed": "Followed within 14 days", "variant": "Variant",
          "window_lo_s": "Window, lowest lag", "window_hi_s": "Window, highest lag", "tolerance_s": "Tolerance", "hour": "Hour of day (local)",
          "time_local": "Time", "end_local": "End", "kind": "Kind", "duration_s": "Duration", "speed_kmh": "Passage speed (km/h)",
          "track_median_pct": "Track median", "track_lower_pct": "Track lower band", "k": "Robust deviations", "min_checks": "Minimum checks",
          "unreliable": "Unreliable detectors", "statistic": "Statistic", "value": "Value", "p_value": "p-value", "n": "n"}
FORMATS = {"kilometre": "number", "position": "integer", "week": "timestamp", "date": "timestamp", "flagged_since": "timestamp",
           "first_drop": "timestamp", "next_event": "timestamp", "window_lo_s": "duration_s", "window_hi_s": "duration_s",
           "tolerance_s": "duration_s", "duration_s": "duration_s", "lead_days": "number", "speed_kmh": "number", "ratio": "number",
           "false_per_1000": "number", "hour": "integer"}


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, source=SOURCE, empty=EMPTY, tables=None):
    records = json_safe(data or [])
    names = list(dict.fromkeys(name for record in records for name in record))
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    start, end = _dates(filters)
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or ["fact_event", "dim_object"],
                                      "labels": "Foundation dictionary display names; tag codes only in hover."},
                          chart_hint={"scope_caption": scope, "empty_message": empty,
                                      "source_note": f"{source}, {start.day} {start:%B} to {end.day} {end:%B %Y}", **json_safe(hint or {})})


def _clean(df):
    """Drop internal columns that the app does not show (codes stay for hover)."""
    return df.drop(columns=[c for c in ("idx", "object_key") if c in df.columns])


def _records(frame):
    return [] if frame.empty else frame.replace({np.nan: None}).to_dict("records")


def detector_options():
    """Tag code -> display name for the 76 train detectors (track order)."""
    det = base()["det"]
    return dict(zip(det["tag_code"], det["name"]))


def _det_by_code(code):
    det = base()["det"]
    hit = det.loc[det["tag_code"] == code]
    return None if hit.empty else hit.iloc[0]


@lru_cache(maxsize=1)
def default_detector():
    """The detector with the lowest rate among those with at least 50 checks (default filters)."""
    per = _per_detector(Filters())
    eligible = per.loc[per["checks"] >= MIN_CHECKS].sort_values(["rate_pct", "tag_code"])
    return eligible.iloc[0]["tag_code"] if not eligible.empty else base()["det"].iloc[0]["tag_code"]


@lru_cache(maxsize=8)
def default_window(code):
    """Start of the busiest weekday hour (local) for the detector's track in the default period, as 'YYYY-MM-DDTHH:MM'."""
    row = _det_by_code(code)
    b = base()
    act = b["act"]
    ids = b["det"].loc[b["det"]["track"] == row["track"], "idx"]
    start, end = _dates(Filters())
    part = act[act["idx"].isin(ids) & (act["day"] >= _day_no(start)) & (act["day"] <= _day_no(end))]
    local = pd.to_datetime(part["start_s"], unit="s", utc=True).dt.tz_convert(LOCAL)
    # Local hours start on whole UTC hours (Amsterdam offsets are whole hours), so flooring the epoch avoids the ambiguous
    # hour of the October clock change.
    part = part.assign(hour=(part["start_s"] // 3600 * 3600).astype(np.int64))
    part = part[(local.dt.day_of_week < 5).to_numpy()]
    busiest = part.groupby("hour").size().sort_values(ascending=False, kind="stable")
    return datetime.fromtimestamp(int(busiest.index[0]), tz=LOCAL).strftime("%Y-%m-%dT%H:%M") if len(busiest) else "2026-09-15T08:00"


def _ts_local(seconds):
    return datetime.fromtimestamp(float(seconds), tz=LOCAL).isoformat(timespec="seconds")


# ---------------------------------------------------------------- H-S1 check construction


@register(id="check_construction", question="How are detection checks built, and how sensitive is the detection rate to the check settings?",
          when_to_use="Use to understand the sandwich check behind every detection rate: the neighbour window, the tolerance, the detection messages found and the detector order per track.",
          how_to_read=(CHECK_DOC + " The neighbour window is the 1st to 99th percentile of the time between the first and the second neighbour "
                       "firing for one train (the gap between passages is cut off at the valley of the lag distribution, a data-driven split "
                       "between one train and the next). The tolerance is the 5-second hold time (Given) plus the 95th percentile of activation "
                       "duration. Both are proposals; the table shows the overall rate for narrower and wider settings."),
          outputs="One row per setting variant with window, tolerance, clean checks and overall rate; vocabulary, detector order and duration distribution in the hint.")
def check_construction(filters: Filters):
    b = base()
    w = b["window"]
    det = b["det"]
    order = []
    for track in TRACKS:
        part = det[det["track"] == track].sort_values("num")
        gaps = np.diff(part["km"].to_numpy()) * 1000
        order.append({"track": TRACK_LABEL[track], "detectors": int(len(part)), "first_km": float(part["km"].min()), "last_km": float(part["km"].max()),
                      "spacing_median_m": float(np.median(gaps)), "spacing_min_m": float(gaps.min()), "spacing_max_m": float(gaps.max()),
                      "km_increases_with_number": bool(np.all(gaps > 0))})
    voc = b["vocabulary"]
    vocabulary = [{"message": r.message, "message_class": r.message_class, "direction": r.direction, "events": int(r.events),
                   "detectors": int(r.detectors)} for r in voc.head(16).itertuples() if not str(r.message).startswith("[suppressed")]
    data = b["sensitivity"]
    default_rate = data[0]["rate_pct"]
    spread = [abs(r["rate_pct"] - default_rate) for r in data[1:] if r["rate_pct"] is not None]
    objects = b["all_objects"]
    extra = objects[~objects["tag_code"].str.contains("-CS")]
    return _result("check_construction", f"Neighbour window {w['lag_lo_s']:.1f} to {w['lag_hi_s']:.1f} seconds, tolerance {w['tolerance_s']:.0f} seconds; "
                   f"the overall rate moves by at most {max(spread):.2f} percentage points across settings", filters, data,
                   scope="Whole delivery, all tracks | Clean checks (unavailable periods, system-wide events and maintenance excluded) | Local time",
                   headline=[dict(id="H-S1-window-lo", label="Neighbour window, lowest lag", value=w["lag_lo_s"], unit="seconds"),
                             dict(id="H-S1-window-hi", label="Neighbour window, highest lag", value=w["lag_hi_s"], unit="seconds"),
                             dict(id="H-S1-tolerance", label="Tolerance", value=w["tolerance_s"], unit="seconds"),
                             dict(id="H-S1-valley", label="Split between one train and the next (valley of the lag distribution)", value=w["cut_s"], unit="seconds"),
                             dict(id="R-H01-detectors", label="Train detectors along the tracks", value=int(len(det)), unit="detectors"),
                             dict(id="R-H01-objects", label="Train detector objects in the dictionary", value=int(len(objects)), unit="objects"),
                             dict(id="R-H06-p001", label="Activation duration, 0.1th percentile", value=b["durations"]["quantiles"]["0.001"], unit="seconds"),
                             dict(id="R-H06-median", label="Activation duration, median", value=b["durations"]["quantiles"]["0.5"], unit="seconds")],
                   hint={"window": w, "vocabulary": vocabulary, "order": order, "durations": b["durations"],
                         "extra_objects": [{"tag_code": r.tag_code, "description": r.description, "name": r.display_name_en,
                                            "logbook_rows": int(r.logbook_rows_primary or 0)} for r in extra.itertuples()],
                         "per_track": {t: int((det["track"] == t).sum()) for t in TRACKS}, "speed_bands": b["bands"]["basis"],
                         "speed_cuts": b["bands"]["cuts"], "speed_method": b["bands"]["method"]},
                   caveats=["The neighbour window and the tolerance are data-driven proposals (H-S1).",
                            "Timestamps are logged to the control system's cycle (about 0.2 seconds, often whole seconds), so short lags and the speeds derived from them are coarse."])


# ---------------------------------------------------------------- KPIs, catalogue and track summary


def _suppressed_with_problem(per):
    """Fault-reporting-off detectors that are unreliable or whose false-activation rate is above the robust upper band of all
    detectors (median plus 3.5 robust deviations; proposal)."""
    if per.empty:
        return 0
    rates = per["false_per_1000"].dropna().to_numpy()
    _, _, upper = mad_band(rates, k=FLAG_K) if len(rates) else (None, None, None)
    off = per[per["fault_reporting_off"]]
    return int(sum((r.status == "Unreliable") or (upper is not None and r.false_per_1000 is not None and r.false_per_1000 > upper)
                   for r in off.itertuples()))


@register(id="detection_kpis", question="How reliably do the train detectors see passing trains overall?",
          when_to_use="Use for the headline numbers of the train detection page: checks analysed, overall detection rate, unreliable detectors, weakest track, false activations and detectors with a reliability drop.",
          how_to_read=(CHECK_DOC + " A detector is unreliable when its rate is below its track's robust lower band (the track median minus 3.5 "
                       "robust deviations; a robust deviation is 1.4826 times the median absolute deviation, a spread measure that ignores outliers), "
                       "at least 1 percentage point below the track median and with at least 50 checks (proposals). A false activation is a detection with no neighbour firing nearby and no train on the track section."),
          outputs="Headline metrics H-K1 to H-K6; one row per track with checks and rate.")
def detection_kpis(filters: Filters, track: Track = "all", speed: SpeedBand = "all", include_unavailable: bool = False, as_of: date = DEFAULT_AS_OF):
    per = _per_detector(filters, track, include_unavailable, speed)
    checks = int(per["checks"].sum()) if not per.empty else 0
    hits = int(per["hits"].sum()) if not per.empty else 0
    false = int(per["false_activations"].sum()) if not per.empty else 0
    checks_all = int(per["checks_all_speeds"].sum()) if not per.empty else 0
    unreliable = int((per["status"] == "Unreliable").sum()) if not per.empty else 0
    rows = []
    for t, part in (per.groupby("track") if not per.empty else []):
        n, h = int(part["checks"].sum()), int(part["hits"].sum())
        rows.append({"track": TRACK_LABEL[t], "checks": n, "rate_pct": _pct(h / n) if n else None, "track_code": t})
    weakest = min((r for r in rows if r["rate_pct"] is not None), key=lambda r: r["rate_pct"], default=None)
    watch = reliability_watchlist(filters, as_of=as_of, track=track, include_unavailable=include_unavailable)
    rate = _pct(hits / checks) if checks else None
    title = (f"{rate:.1f}% of {checks:,} train passages were detected; {unreliable} detector{'s' if unreliable != 1 else ''} below "
             f"{'its' if unreliable == 1 else 'their'} track's normal range" if checks else "No checks in this selection")
    lo, hi = wilson(hits, checks)
    return _result("detection_kpis", title, filters, rows, scope=_scope(filters, track, speed, include_unavailable),
                   n=checks,
                   headline=[dict(id="H-K1", label="Checks analysed", value=checks, unit="checks"),
                             dict(id="H-K2", label="Overall detection rate", value=rate, unit="percent"),
                             dict(id="H-K3", label="Unreliable detectors", value=unreliable, unit="detectors"),
                             dict(id="H-K4", label=f"Weakest track: {weakest['track']}" if weakest else "Weakest track",
                                  value=weakest["rate_pct"] if weakest else None, unit="percent"),
                             dict(id="H-K5", label="False activations per 1,000 checks", value=false / checks_all * 1000 if checks_all else None, unit=None),
                             dict(id="H-K6", label=f"Detectors with a reliability drop (as of {as_of.isoformat()})", value=watch.metric("H-T5-flagged"), unit="detectors"),
                             dict(id="H-K2-ci-low", label="Overall rate, 95% interval low", value=_pct(lo), unit="percent"),
                             dict(id="H-K2-ci-high", label="Overall rate, 95% interval high", value=_pct(hi), unit="percent"),
                             dict(id="H-K1-hits", label="Hits", value=hits, unit="checks"),
                             dict(id="H-K5-count", label="False activations", value=false, unit="activations"),
                             dict(id="H-K7", label="Detectors with fault reporting switched off that have a problem (unreliable or many false activations)",
                                  value=_suppressed_with_problem(per), unit="detectors"),
                             dict(id="H-K7-of", label="Detectors with fault reporting switched off", value=int(per["fault_reporting_off"].sum()) if not per.empty else 0,
                                  unit="detectors")],
                   hint={"weakest_track": weakest["track_code"] if weakest else None, "as_of": as_of.isoformat()},
                   caveats=["The unreliable flag (3.5 robust deviations, at least 1 percentage point below the track median, at least 50 checks) is a proposal (H-S2)."])


@register(id="detector_catalogue", question="How reliable is each train detector?",
          when_to_use="Use for the full table of detectors: checks, hits, misses, detection rate with its interval, false activations, the speed difference and the reliability status.",
          how_to_read=(CHECK_SHORT + " The status is Unreliable when the rate is below the track's robust lower band with at least 50 checks "
                       "and at least 1 percentage point below the track median (proposals); the hint holds the count for 2.5 and 5 robust deviations, 30 and 100 minimum checks, and without the 1 point gap. "
                       "The fault-reporting column is a reference flag from Data health: the detector's fault limit was set to 99, so it raises no faults."),
          outputs="One row per detector (76 at most); flag sensitivity in the hint.")
def detector_catalogue(filters: Filters, track: Track = "all", speed: SpeedBand = "all", include_unavailable: bool = False):
    per = _per_detector(filters, track, include_unavailable, speed)
    sensitivity = []
    if not per.empty:
        for k in (2.5, 3.5, 5.0):
            for m in (30, 50, 100):
                for gap in (0.0, FLAG_GAP):
                    f = _flag(per, k=k, min_checks=m, gap=gap)
                    sensitivity.append({"k": k, "min_checks": m, "gap_pct": gap, "unreliable": int(sum(s == "Unreliable" for s in f["status"]))})
    bands = _flag(per)["bands"] if not per.empty else {}
    unreliable = per.loc[per["status"] == "Unreliable"] if not per.empty else per
    names = ", ".join(unreliable.sort_values("rate_pct")["detector"].head(3)) if not per.empty else ""
    title = (f"{len(unreliable)} of {len(per)} detectors are below their track's normal range" + (f": {names}" if names else "")
             if not per.empty else "No detectors in this selection")
    order = per.sort_values(["track", "position"]) if not per.empty else per
    return _result("detector_catalogue", title, filters, _records(_clean(order)), scope=_scope(filters, track, speed, include_unavailable),
                   n=int(per["checks"].sum()) if not per.empty else 0,
                   headline=[dict(id="H-T1-detectors", label="Detectors", value=len(per), unit="detectors"),
                             dict(id="H-T1-unreliable", label="Unreliable detectors", value=len(unreliable), unit="detectors"),
                             dict(id="H-T1-checks", label="Checks", value=int(per["checks"].sum()) if not per.empty else 0, unit="checks")],
                   hint={"sensitivity": sensitivity, "bands": {t: {"median_pct": m, "lower_pct": l} for t, (m, l) in bands.items()}},
                   caveats=["Unreliable is relative to the detector's own track (robust lower band); it is a proposal, not a ProRail rule.",
                            "Fault reporting switched off is a reference flag owned by Data health."])


@register(id="track_summary", question="How do the four tracks compare in detection reliability?",
          when_to_use="Use to compare the tracks: detectors, checks, overall rate, the weakest detector and the rate per speed band.",
          how_to_read=CHECK_SHORT + " Speed bands (slow, medium, fast) come from valleys of the passage-speed distribution (fallback: tertiles).",
          outputs="One row per track; the totals equal the detector catalogue.")
def track_summary(filters: Filters, track: Track = "all", speed: SpeedBand = "all", include_unavailable: bool = False):
    per = _per_detector(filters, track, include_unavailable, speed)
    ag = _agg(filters, track, include_unavailable, speed)
    det = base()["det"]
    track_of = det["track"].to_numpy()[ag["k"].to_numpy()]
    rows = []
    for t in _tracks(filters, track):
        part = per[per["track"] == t] if not per.empty else per
        n, h = int(part["checks"].sum()), int(part["hits"].sum())
        eligible = part[part["checks"] >= MIN_CHECKS].sort_values("rate_pct")
        row = {"track": TRACK_LABEL[t], "detectors": int(len(part)), "checks": n, "hits": h, "rate_pct": _pct(h / n) if n else None,
               "weakest_detector": eligible.iloc[0]["detector"] if not eligible.empty else None,
               "weakest_rate_pct": float(eligible.iloc[0]["rate_pct"]) if not eligible.empty else None}
        in_track = track_of == t
        for i, bnd in enumerate(BANDS):
            part_band = in_track & (ag["band"].to_numpy() == i)
            n_band = float(ag["n"].to_numpy()[part_band].sum())
            row[f"rate_{bnd}_pct"] = _pct(float(ag["h"].to_numpy()[part_band].sum()) / n_band) if n_band else None
        row["track_code"] = t
        rows.append(row)
    valid = [r for r in rows if r["rate_pct"] is not None]
    weakest = min(valid, key=lambda r: r["rate_pct"], default=None)
    title = (f"{weakest['track']} has the lowest detection rate ({weakest['rate_pct']:.1f}%)" if weakest and len(valid) > 1
             else f"{weakest['track']}: detection rate {weakest['rate_pct']:.1f}%" if weakest else "No tracks in this selection")
    return _result("track_summary", title, filters, rows, scope=_scope(filters, track, speed, include_unavailable),
                   n=sum(r["checks"] for r in rows))


# ---------------------------------------------------------------- charts on the overview tab


@register(id="detection_heatmap", question="Where along each track are detections missed?",
          when_to_use="Use to spot weak detectors at a glance: one cell per detector, placed by its position along the track, coloured by detection rate.",
          how_to_read=CHECK_SHORT + " Cells with a dark outline are unreliable detectors (below the track's robust lower band, proposal). Hover shows checks and the 95% interval.",
          outputs="One row per detector with track, position, checks, rate and interval; equal to the detector catalogue.")
def detection_heatmap(filters: Filters, track: Track = "all", speed: SpeedBand = "all", include_unavailable: bool = False):
    per = _per_detector(filters, track, include_unavailable, speed)
    rows = _records(_clean(per[["detector", "track", "position", "kilometre", "checks", "hits", "rate_pct", "ci_low_pct", "ci_high_pct",
                                "status", "fault_reporting_off", "tag_code", "idx"]])) if not per.empty else []
    weak = per[per["status"] == "Unreliable"].sort_values("rate_pct") if not per.empty else per
    title = ("Detection reliability along each track: " + (f"{weak.iloc[0]['detector']} is the weakest ({weak.iloc[0]['rate_pct']:.1f}%)"
             if not weak.empty else "no detector stands out") if rows else "No detectors in this selection")
    return _result("detection_heatmap", title, filters, rows, scope=_scope(filters, track, speed, include_unavailable),
                   n=int(per["checks"].sum()) if not per.empty else 0)


@register(id="detection_weekly", question="How did the detection rate per track change from week to week?",
          when_to_use="Use to see whether detection got better or worse over time, per track; the strike week of 9 September is annotated.",
          how_to_read=CHECK_SHORT + " Each line is one track; a point is the rate of all checks in a week (weeks start on Monday, local time).",
          outputs="One row per track and week with checks and rate; weekly checks add up to the checks analysed.")
def detection_weekly(filters: Filters, track: Track = "all", speed: SpeedBand = "all", include_unavailable: bool = False):
    ag = _agg(filters, track, include_unavailable, speed)
    det = base()["det"]
    rows = []
    total = int(ag["n"].sum())
    if total:
        day = ag["day"].to_numpy()
        frame = pd.DataFrame({"track": det["track"].to_numpy()[ag["k"].to_numpy()], "n": ag["n"].to_numpy(), "h": ag["h"].to_numpy(),
                              "week": day - (day + 3) % 7})  # 1970-01-01 was a Thursday; weeks start on Monday
        weeks = frame.groupby(["track", "week"])[["n", "h"]].sum().reset_index()
        for r in weeks.itertuples():
            rows.append({"track": TRACK_LABEL[r.track], "week": _day_date(r.week).isoformat(), "checks": int(r.n), "hits": int(r.h),
                         "rate_pct": float(r.h / r.n * 100), "track_code": r.track})
    strike_week = (STRIKE_DATE - timedelta(days=STRIKE_DATE.weekday())).isoformat()
    title = "Detection rate per track over time" + (f": lowest week {min(rows, key=lambda r: r['rate_pct'])['rate_pct']:.1f}% "
                                                    f"({min(rows, key=lambda r: r['rate_pct'])['track']})" if rows else "")
    return _result("detection_weekly", title, filters, rows, scope=_scope(filters, track, speed, include_unavailable), n=total,
                   hint={"strike_week": strike_week, "strike_date": STRIKE_DATE.isoformat()})


# ---------------------------------------------------------------- patterns tab


def _logit_fixed_effects(group, x, y, w, l2=1e-4, iterations=100):
    """Binomial logistic regression on grouped counts with one intercept per group (detector) and a common slope on x.

    Newton steps use the block structure of the Hessian (diagonal in the group intercepts), so each step is O(n).
    A tiny ridge penalty keeps intercepts finite for detectors that never miss. Returns the slope and its standard error.
    """
    groups = int(group.max()) + 1
    alpha = np.zeros(groups)
    beta = 0.0
    schur = 1.0
    for _ in range(iterations):
        eta = alpha[group] + beta * x
        p = 1 / (1 + np.exp(-np.clip(eta, -30, 30)))
        W = w * p * (1 - p)
        r = y - w * p
        g_a = np.bincount(group, weights=r, minlength=groups) - l2 * alpha
        g_b = float(np.sum(r * x)) - l2 * beta
        h_aa = np.bincount(group, weights=W, minlength=groups) + l2
        h_ab = np.bincount(group, weights=W * x, minlength=groups)
        h_bb = float(np.sum(W * x * x)) + l2
        schur = h_bb - float(np.sum(h_ab * h_ab / h_aa))
        d_beta = (g_b - float(np.sum(h_ab * g_a / h_aa))) / schur
        d_alpha = (g_a - h_ab * d_beta) / h_aa
        alpha += d_alpha
        beta += d_beta
        if abs(d_beta) < 1e-10 and np.max(np.abs(d_alpha)) < 1e-8:
            break
    return beta, math.sqrt(1 / schur)


@register(id="speed_effect", question="Are fast trains missed more often than slow trains?",
          when_to_use="Use to test ProRail's remark that air turbulence at high speed can affect the detectors: detection rate per speed band and track, a chi-square test and a logistic regression.",
          how_to_read=(CHECK_SHORT + " Passage speed is the distance between the two neighbours divided by the time between their detections. "
                       "Speed bands come from valleys of the speed distribution (fallback: tertiles). The chi-square test asks whether the hit rate "
                       "differs between bands on a track (a small p-value means it does). The logistic regression models hit or miss on speed with one "
                       "term per detector, so it asks whether faster trains are missed more within the same detector; the odds ratio per 10 km/h below 1 "
                       "means faster trains are missed more. Indicative: speed is coarse because timestamps are coarse."),
          outputs="One row per track and speed band with checks, hits, rate and interval; band table (H-T3), chi-square per track and the odds ratio in the hint.")
def speed_effect(filters: Filters, track: Track = "all", include_unavailable: bool = False, band_labels: Literal["kmh", "plain"] = "kmh"):
    b = base()
    det = b["det"]
    cuts = b["bands"]["cuts"]
    ch = _checks(filters, track, include_unavailable, "all", cols=("k", "hit", "band", "speed_kmh"))
    ch = ch[ch["band"].to_numpy() >= 0]
    tracks = det["track"].to_numpy()[ch["k"].to_numpy()]
    rows, tests = [], []
    for t in _tracks(filters, track):
        sel = tracks == t
        table = []
        for i, bnd in enumerate(BANDS):
            part = ch[sel & (ch["band"].to_numpy() == i)]
            n, h = int(len(part)), int(part["hit"].sum())
            lo, hi = wilson(h, n)
            rows.append({"track": TRACK_LABEL[t], "band": BAND_LABEL[bnd], "checks": n, "hits": h, "rate_pct": _pct(h / n) if n else None,
                         "ci_low_pct": _pct(lo), "ci_high_pct": _pct(hi), "track_code": t, "band_code": bnd})
            table.append((h, n - h))
        obs = np.array(table, dtype=float)
        if obs.sum() and (obs.sum(axis=0) > 0).all() and (obs.sum(axis=1) > 0).sum() > 1:
            keep = obs.sum(axis=1) > 0
            obs = obs[keep]
            expected = obs.sum(axis=1, keepdims=True) * obs.sum(axis=0, keepdims=True) / obs.sum()
            stat = float(((obs - expected) ** 2 / expected).sum())
            dof = (obs.shape[0] - 1) * (obs.shape[1] - 1)
            tests.append({"track": TRACK_LABEL[t], "statistic": stat, "dof": dof, "p_value": float(chi2_sf(stat, dof)), "n": int(obs.sum())})
    # Logistic regression on grouped counts: per detector and passage speed rounded to 1 km/h.
    logit = None
    if len(ch) > 100:
        g = pd.DataFrame({"k": ch["k"].to_numpy(), "s": np.round(ch["speed_kmh"].to_numpy()), "hit": ch["hit"].to_numpy().astype(float)})
        g = g.groupby(["k", "s"]).agg(y=("hit", "sum"), w=("hit", "size")).reset_index()
        ks, group = np.unique(g["k"].to_numpy(), return_inverse=True)
        centre = float(np.average(g["s"], weights=g["w"]))
        x = (g["s"].to_numpy() - centre) / 10.0
        slope, se = _logit_fixed_effects(group, x, g["y"].to_numpy(), g["w"].to_numpy().astype(float))
        logit = {"odds_ratio_per_10kmh": math.exp(slope), "ci_low": math.exp(slope - 1.96 * se), "ci_high": math.exp(slope + 1.96 * se),
                 "z": float(slope / se), "n_checks": int(g["w"].sum()), "detectors": int(len(ks)), "speed_centre_kmh": centre}
    band_rows = []
    edges = [0.0] + list(cuts) + [None]
    for i, bnd in enumerate(BANDS):
        part = ch[ch["band"] == i]
        n = int(len(part))
        band_rows.append({"band": BAND_LABEL[bnd], "speed_range": (f"below {cuts[0]:.0f} km/h" if i == 0 else f"{cuts[1]:.0f} km/h and above" if i == 2
                                                                    else f"{cuts[0]:.0f} to {cuts[1]:.0f} km/h"),
                          "checks": n, "rate_pct": _pct(part["hit"].mean()) if n else None,
                          "median_speed_kmh": float(part["speed_kmh"].median()) if n else None})
    # Title: only claim a speed effect where it holds.
    worst = None
    for t in _tracks(filters, track):
        r = {x["band_code"]: x for x in rows if x["track_code"] == t}
        if r.get("fast") and r.get("slow") and r["fast"]["rate_pct"] is not None and r["slow"]["rate_pct"] is not None:
            diff = r["slow"]["rate_pct"] - r["fast"]["rate_pct"]
            p = next((x["p_value"] for x in tests if x["track"] == TRACK_LABEL[t]), 1.0)
            if diff > 0 and p < 0.05 and (worst is None or diff > worst[1]):
                worst = (t, diff)
    if not rows:
        title = "No checks in this selection"
    elif worst:
        title = f"Fast trains are missed more on {TRACK_LABEL[worst[0]].split(' ', 2)[2]} ({worst[1]:.1f} percentage points below slow trains)"
    else:
        title = "No track shows significantly more misses for fast trains"
    return _result("speed_effect", title, filters, rows, scope=_scope(filters, track, "all", include_unavailable), n=int(len(ch)),
                   hint={"bands": band_rows, "cuts": cuts, "basis": b["bands"]["basis"], "method": b["bands"]["method"], "chi_square": tests,
                         "logit": logit, "histogram": b["bands"]["histogram"],
                         **({"band_labels": {"Slow": "Slow passages", "Medium": "Medium passages", "Fast": "Fastest passages"}}
                            if band_labels == "plain" else {})},
                   headline=[dict(id="H-S3-or", label="Odds ratio of a hit per 10 km/h faster (within detector)", value=logit["odds_ratio_per_10kmh"] if logit else None, unit="ratio"),
                             dict(id="H-S3-or-low", label="Odds ratio, 95% interval low", value=logit["ci_low"] if logit else None, unit="ratio"),
                             dict(id="H-S3-or-high", label="Odds ratio, 95% interval high", value=logit["ci_high"] if logit else None, unit="ratio")],
                   caveats=["Indicative: passage speed is derived from coarse timestamps (about 1 second), so speed bands overlap at the edges.",
                            "Nominal speeds above about 160 km/h are not physical: they mean the two neighbours fired about 1 second apart, the "
                            "timestamp resolution. The fast band therefore groups the fastest passages, not their true speed.",
                            "Train types are not known; the speed band is only a proxy for train type (no train number mapping)."])


@register(id="counter_validation", question="Do our missed detections agree with the control system's own missed-detection counter?",
          when_to_use="Use to validate the sandwich checks against the system: per detector, the misses found here against the increase of the missed-detection counter, within the selected dates and the counter data (1 June to 30 September 2026).",
          how_to_read=("Each train detector keeps a missed-detection counter that the control system raises a fault on (more than 10 missed "
                       "detections, Given). The counter increase is the sum of its upward steps; a drop is a reset, after which the new value "
                       "counts as an increase. Spearman's rank correlation (from -1 to 1; 1 means the same ranking of detectors) compares the two; "
                       "the ratio is counter increase per miss found here. Only the selected dates that also have counter data (1 June to 30 September 2026) are used; with the default filters that is 8 June to 30 September."),
          outputs="One row per detector with our misses and the counter increases (H-T4); Spearman correlation and the overall ratio in the headline.",
          )
def counter_validation(filters: Filters, track: Track = "all", include_unavailable: bool = False):
    b = base()
    det = b["det"]
    start, end = _dates(filters)
    start, end = max(start, COUNTER_FROM), min(end, COUNTER_TO)
    ids = _det_ids(filters, track)
    rows = []
    if start <= end:
        ag = _agg(filters, track, include_unavailable, "all", ids=ids, dates=(start, end))
        k = ag["k"].to_numpy().astype(np.int64)
        checks = np.bincount(k, weights=ag["n"].to_numpy().astype(float), minlength=len(det)).astype(np.int64)
        misses = checks - np.bincount(k, weights=ag["h"].to_numpy().astype(float), minlength=len(det)).astype(np.int64)
        fa = _false_agg(filters, track, include_unavailable, ids=ids, dates=(start, end))
        fcount = np.bincount(fa["k"].to_numpy().astype(np.int64), weights=fa["n"].to_numpy().astype(float), minlength=len(det)).astype(np.int64)
        c = b["counters"]
        c = c[(c["local_date"] >= pd.Timestamp(start)) & (c["local_date"] <= pd.Timestamp(end))] if len(c) else c
        miss_c = c[c["quantity"] == "Geen detectie"].groupby("idx")["increase"].sum()
        false_c = c[c["quantity"] == "Aantal foutieve detectie"].groupby("idx")["increase"].sum()
        resets = c[c["quantity"] == "Geen detectie"].groupby("idx")["resets"].sum()
        for i in ids:
            if int(i) not in miss_c.index:
                continue
            r = det.loc[int(i)]
            inc = float(miss_c.get(int(i), 0.0))
            rows.append({"detector": r["name"], "track": r["track"], "checks": int(checks[i]), "our_misses": int(misses[i]),
                         "counter_increase": inc, "ratio": inc / misses[i] if misses[i] else None,
                         "false_activations": int(fcount[i]), "false_counter_increase": float(false_c.get(int(i), 0.0)),
                         "counter_resets": int(resets.get(int(i), 0)), "fault_reporting_off": int(i) in b["suppressed"], "tag_code": r["tag_code"]})
    rho = spearman([r["our_misses"] for r in rows], [r["counter_increase"] for r in rows]) if len(rows) > 2 else None
    rho_false = spearman([r["false_activations"] for r in rows], [r["false_counter_increase"] for r in rows]) if len(rows) > 2 else None
    total_m = sum(r["our_misses"] for r in rows)
    total_c = sum(r["counter_increase"] for r in rows)
    title = (f"Our missed detections against the system's own counter: rank correlation {rho:.2f} over {len(rows)} detectors"
             if rho is not None else "Our missed detections against the system's own counter")
    return _result("counter_validation", title, filters, rows,
                   scope=_scope(filters, track, "all", include_unavailable, f"Counter period {start:%d %b} to {end:%d %b %Y}"),
                   n=len(rows), source=SOURCE_COUNTER, tables=["fact_event", "fact_measurement", "dim_signal", "dim_object"],
                   empty="No missed-detection counter data in this selection (counters cover 1 June to 30 September 2026).",
                   headline=[dict(id="H-S4-rho", label="Spearman correlation, our misses against the counter increase", value=rho, unit="rho"),
                             dict(id="H-S4-ratio", label="Counter increase per miss found here (all detectors)", value=total_c / total_m if total_m else None, unit="ratio"),
                             dict(id="H-S4-misses", label="Misses found here", value=total_m, unit="misses"),
                             dict(id="H-S4-counter", label="Missed-detection counter increase", value=total_c, unit="counts"),
                             dict(id="H-S4-rho-false", label="Spearman correlation, false activations against the false-detection counter", value=rho_false, unit="rho")],
                   caveats=["The counter is reset by the control system (for example after a fault); a drop is treated as a reset, so increases right before a reset within the same minute can be missed.",
                            "The counter may count missed detections by its own rule, which ProRail has not documented; the comparison is a validation, not a ground truth."])


@register(id="false_activations", question="Which detectors fire when no train is there?",
          when_to_use="Use to find detectors with false activations: detections with no neighbour firing nearby and no train on the track section.",
          how_to_read=("A false activation is a detection of a detector while neither neighbour fired within the neighbour window and the "
                       "track sections around it (the track section is the stretch of track whose occupancy the signalling system reports) "
                       "were not occupied. The rate is false activations per 1,000 checks of the detector. The hint holds the count per hour of day (local)."),
          outputs="One row per detector (top 20 by rate in the chart) with false activations and the rate per 1,000 checks; per hour of day in the hint.")
def false_activations(filters: Filters, track: Track = "all", include_unavailable: bool = False, top: int | None = None):
    per = _per_detector(filters, track, include_unavailable, "all")
    fa = _false_agg(filters, track, include_unavailable)
    rows = _records(_clean(per[["detector", "track", "checks", "false_activations", "false_per_1000", "fault_reporting_off", "tag_code", "idx"]]
                           .sort_values(["false_per_1000", "detector"], ascending=[False, True]))) if not per.empty else []
    hours = fa.groupby("hour")["n"].sum().reindex(range(24), fill_value=0)
    if top:
        rows = rows[:top]
    top = rows[0] if rows else None
    title = (f"False activations per detector: {top['detector']} fires most often without a train ({top['false_per_1000']:.1f} per 1,000 checks)"
             if top and top["false_per_1000"] else "False activations per detector")
    total = int(fa["n"].sum())
    checks = int(per["checks_all_speeds"].sum()) if not per.empty else 0
    return _result("false_activations", title, filters, rows, scope=_scope(filters, track, "all", include_unavailable), n=checks,
                   headline=[dict(id="H-S6-false", label="False activations", value=total, unit="activations"),
                             dict(id="H-S6-rate", label="False activations per 1,000 checks", value=total / checks * 1000 if checks else None, unit="per 1,000 checks"),
                             dict(id="H-S6-peak-hour", label="Hour of day with most false activations (local)", value=int(hours.idxmax()) if total else None, unit="hour")],
                   hint={"by_hour": [{"hour": int(h), "false_activations": int(v)} for h, v in hours.items()]},
                   tables=["fact_event", "dim_object"])


# ---------------------------------------------------------------- drill-down tab


def _parse_window(window_start):
    try:
        start = datetime.fromisoformat(str(window_start))
    except (TypeError, ValueError):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=LOCAL)
    return start.timestamp()


@register(id="passage_view", question="What did the detectors of one track see during a chosen half hour?",
          when_to_use="Use to look at individual train passages: every detector of the track in order, its detections as bars and the missed checks marked on the detector that stayed silent.",
          how_to_read=("Each row is one detector of the track, in order along the track. A bar is one detection (from the moment the detector fired "
                       "until it released). A cross marks a missed check: both neighbours saw a train but the detector did not. A train shows "
                       "as a near-vertical column of bars, because it passes the whole track in under a minute; the slope shows its direction."),
          outputs="One row per detection or missed check in the 30-minute window (detector, kind, start, end).")
def passage_view(filters: Filters, detector: str | None = None, window_start: str | None = None, include_unavailable: bool = False):
    b = base()
    code = detector or default_detector()
    row = _det_by_code(code)
    if row is None:
        return _result("passage_view", "Unknown detector", filters, [], scope="Unknown detector", empty="Choose a train detector.")
    window_start = window_start or default_window(code)
    t0 = _parse_window(window_start)
    if t0 is None:
        return _result("passage_view", "Invalid window", filters, [], scope="Invalid window", empty="Type a start time as YYYY-MM-DD HH:MM.")
    t1 = t0 + WINDOW_MINUTES * 60
    det = b["det"]
    part = det[det["track"] == row["track"]].sort_values("num")
    ids = part["idx"].to_numpy()
    act = b["act"]
    a = act[act["idx"].isin(ids) & (act["start_s"] < t1) & (act["start_s"].fillna(0) >= t0 - 120)]
    a = a[(a["end_s"].fillna(a["start_s"] + b["window"]["fill_s"]) >= t0)]
    ch = b["checks"]
    m = ch[ch["k"].isin(ids) & (ch["tf"] >= t0) & (ch["tf"] < t1) & ~ch["hit"]]
    if not include_unavailable:
        m = m[~m["excluded"]]
    names = dict(zip(det["idx"], det["name"]))
    shorts = dict(zip(det["idx"], det["short"]))
    codes = dict(zip(det["idx"], det["tag_code"]))
    nums = dict(zip(det["idx"], det["num"]))
    rows = []
    for r in a.itertuples():
        end = r.end_s if r.end_s == r.end_s and r.end_s is not None else r.start_s + b["window"]["fill_s"]
        rows.append({"detector": names[r.idx], "short": shorts[r.idx], "position": int(nums[r.idx]), "kind": "Detection",
                     "time_local": _ts_local(r.start_s), "end_local": _ts_local(end), "duration_s": float(end - r.start_s),
                     "selected": codes[r.idx] == code, "tag_code": codes[r.idx]})
    for r in m.itertuples():
        expected = (r.win_lo + r.win_hi) / 2
        rows.append({"detector": names[r.k], "short": shorts[r.k], "position": int(nums[r.k]), "kind": "Missed check",
                     "time_local": _ts_local(expected), "end_local": _ts_local(expected), "duration_s": 0.0,
                     "selected": codes[r.k] == code, "speed_kmh": float(r.speed_kmh) if r.speed_kmh == r.speed_kmh else None,
                     "tag_code": codes[r.k]})
    rows.sort(key=lambda x: (x["position"], x["time_local"]))
    missed_sel = sum(1 for x in rows if x["kind"] == "Missed check" and x["selected"])
    start_text = datetime.fromtimestamp(t0, tz=LOCAL)
    missed_all = sum(1 for x in rows if x["kind"] == "Missed check")
    title = f"Train passages at {row['name']}" + (f": {missed_sel} missed check{'s' if missed_sel != 1 else ''} here, {missed_all} on the whole track in this half hour" if rows else "")
    return _result("passage_view", title, filters, rows,
                   scope=f"{start_text:%a %d %b %Y %H:%M} to {(start_text + timedelta(minutes=WINDOW_MINUTES)):%H:%M} | {TRACK_LABEL[row['track']]} | Local time",
                   empty="No detections in this half hour. Choose another start time (trains run less at night and on 9 September).",
                   hint={"detector": code, "detector_name": row["name"], "window_start": window_start, "track": row["track"],
                         "order": [names[i] for i in ids], "order_short": [shorts[i] for i in ids], "window_minutes": WINDOW_MINUTES},
                   headline=[dict(id="H-C6-detections", label="Detections", value=sum(1 for x in rows if x["kind"] == "Detection"), unit="detections"),
                             dict(id="H-C6-missed", label="Missed checks on the track", value=sum(1 for x in rows if x["kind"] == "Missed check"), unit="checks"),
                             dict(id="H-C6-missed-selected", label="Missed checks at the chosen detector", value=missed_sel, unit="checks")])


@register(id="detector_daily_rate", question="How did one detector's detection rate change from day to day?",
          when_to_use="Use to follow one detector over time: daily detection rate with its 95% interval, with the detector's logged outages (from Silent outages) as grey reference bands.",
          how_to_read=CHECK_SHORT + " The grey bands are the detector's outage periods owned by the Silent outages page, shown for reference only.",
          outputs="One row per day with checks, hits, rate and interval; the outage periods in the hint.")
def detector_daily_rate(filters: Filters, detector: str | None = None, include_unavailable: bool = False):
    b = base()
    code = detector or default_detector()
    row = _det_by_code(code)
    if row is None:
        return _result("detector_daily_rate", "Unknown detector", filters, [], scope="Unknown detector", empty="Choose a train detector.")
    idx = int(row["idx"])
    ag = _agg(filters, "all", include_unavailable, "all", ids=np.array([idx]))
    per_day = ag.groupby("day")[["n", "h"]].sum()
    rows = []
    for day, part in per_day.iterrows():
        n, h = int(part["n"]), int(part["h"])
        lo, hi = wilson(h, n)
        rows.append({"date": _day_date(day).isoformat(), "checks": n, "hits": h, "rate_pct": h / n * 100, "ci_low_pct": _pct(lo), "ci_high_pct": _pct(hi)})
    start, end = _dates(filters)
    t0 = datetime.combine(start, datetime.min.time(), LOCAL).timestamp()
    t1 = datetime.combine(end + timedelta(days=1), datetime.min.time(), LOCAL).timestamp()
    bands = [{"start_local": _ts_local(max(s, t0)), "end_local": _ts_local(min(e, t1))} for s, e in b["outages"].get(idx, []) if e > t0 and s < t1]
    n, h = int(ag["n"].sum()), int(ag["h"].sum())
    title = f"{row['name']}: daily detection rate" + (f" (overall {h / n * 100:.1f}%)" if n else "")
    return _result("detector_daily_rate", title, filters, rows, scope=_scope(filters, row["track"], "all", include_unavailable),
                   n=n, hint={"outages": bands, "detector": code, "detector_name": row["name"]},
                   headline=[dict(id="H-C7-checks", label="Checks", value=n, unit="checks"), dict(id="H-C7-rate", label="Detection rate", value=_pct(h / n) if n else None, unit="percent")])


# ---------------------------------------------------------------- early warning tab


def _watch(include_unavailable):
    return base()["watch"][bool(include_unavailable)]


def _watch_matrix(det, ch, include_unavailable):
    """Per detector and day: rolling 7-day rate, earlier median, robust scale and the drop flag (whole period)."""
    if not include_unavailable:
        ch = ch[~ch["excluded"].to_numpy()]
    days = [FIRST_DATE + timedelta(days=i) for i in range((LAST_DATE - FIRST_DATE).days + 1)]
    di = ch["day"].to_numpy() - _day_no(FIRST_DATE)
    ok = (di >= 0) & (di < len(days))
    n = np.zeros((len(det), len(days)))
    h = np.zeros((len(det), len(days)))
    np.add.at(n, (ch["k"].to_numpy()[ok], di[ok]), 1)
    np.add.at(h, (ch["k"].to_numpy()[ok], di[ok]), ch["hit"].to_numpy()[ok].astype(float))
    cn = np.cumsum(n, axis=1)
    chh = np.cumsum(h, axis=1)
    W = WATCH_WINDOW
    roll_n = cn - np.concatenate([np.zeros((len(det), W)), cn[:, :-W]], axis=1)
    roll_h = chh - np.concatenate([np.zeros((len(det), W)), chh[:, :-W]], axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        rolling = roll_h / roll_n
        daily = np.where(n > 0, h / n, np.nan)
    base_median = np.full(n.shape, np.nan)
    scale = np.full(n.shape, np.nan)
    flags = np.zeros(n.shape, dtype=bool)
    assessed = np.zeros(n.shape, dtype=bool)
    for j in range(len(days)):
        end = j - W + 1
        if end < WATCH_MIN_BASELINE:
            continue
        history = daily[:, :end]
        counts = np.sum(~np.isnan(history), axis=1)
        for i in range(len(det)):
            if counts[i] < WATCH_MIN_BASELINE or roll_n[i, j] < WATCH_MIN_CHECKS:
                continue
            med, lower, _ = mad_band(history[i][~np.isnan(history[i])], k=1.0)
            base_median[i, j] = med
            scale[i, j] = med - lower
            assessed[i, j] = True
    flags = _watch_flags(rolling, base_median, scale, assessed, WATCH_K, WATCH_FLOOR)
    return {"days": days, "rolling": rolling, "median": base_median, "scale": scale, "flags": flags, "assessed": assessed, "n": n, "roll_n": roll_n}


def _watch_flags(rolling, median, deviation, assessed, k, floor):
    """Flag: the 7-day rate is below the earlier median by more than k robust deviations and by at least the floor."""
    with np.errstate(invalid="ignore"):
        return assessed & ((median - rolling) > np.maximum(k * deviation, floor))


@register(id="reliability_watchlist", question="Which detectors are getting worse at detecting trains?",
          when_to_use="Use as an early warning: detectors whose detection rate over the last 7 days dropped well below their own earlier level.",
          how_to_read=("For each detector and day, the rate of the last 7 days is compared with the median of the detector's earlier daily rates. "
                       "The detector is flagged when the drop is more than 3.5 robust deviations (1.4826 times the median absolute deviation of the "
                       "earlier daily rates) and at least 0.5 percentage points (a floor, because a detector that was always at 100% has no spread), "
                       "with at least 14 earlier days and at least 50 checks in the 7 days. These are proposals."),
          outputs="One row per flagged detector as of the date: 7-day rate, earlier median, drop and the date the flag started (H-T5).")
def reliability_watchlist(filters: Filters, as_of: date = DEFAULT_AS_OF, track: Track = "all", include_unavailable: bool = False):
    b = base()
    det = b["det"]
    w = _watch(include_unavailable)
    days = w["days"]
    target = max((i for i, d in enumerate(days) if d <= as_of), default=None)
    ids = set(int(i) for i in _det_ids(filters, track))
    rows = []
    assessed = 0
    if target is not None:
        for i in sorted(ids):
            if not w["assessed"][i, target]:
                continue
            assessed += 1
            if not w["flags"][i, target]:
                continue
            since = target
            while since - 1 >= 0 and w["flags"][i, since - 1]:
                since -= 1
            r = det.loc[i]
            rows.append({"detector": r["name"], "track": r["track"], "rate_7d_pct": w["rolling"][i, target] * 100,
                         "baseline_pct": w["median"][i, target] * 100, "drop_pct": (w["median"][i, target] - w["rolling"][i, target]) * 100,
                         "checks_7d": int(w["roll_n"][i, target]), "flagged_since": days[since].isoformat(),
                         "fault_reporting_off": i in b["suppressed"], "tag_code": r["tag_code"]})
    rows.sort(key=lambda r: -r["drop_pct"])
    as_text = f"{as_of.day} {as_of:%B %Y}"
    title = f"Detectors whose reliability is dropping (as of {as_text}): " + (f"{len(rows)} of {assessed}" if rows else f"none of {assessed}")
    return _result("reliability_watchlist", title, filters, rows, scope=_scope(filters, track, "all", include_unavailable, f"As of {as_of.isoformat()}"),
                   n=assessed, empty=f"No detector shows a reliability drop as of {as_of.isoformat()}; {assessed} detectors were assessed.",
                   headline=[dict(id="H-T5-flagged", label="Detectors with a reliability drop", value=len(rows), unit="detectors"),
                             dict(id="H-T5-assessed", label="Detectors assessed", value=assessed, unit="detectors")],
                   hint={"as_of": as_of.isoformat(), "k": WATCH_K, "window_days": WATCH_WINDOW, "min_baseline_days": WATCH_MIN_BASELINE,
                         "min_checks": WATCH_MIN_CHECKS, "floor_pct": WATCH_FLOOR * 100},
                   caveats=["The 3.5 robust deviations, the 0.5 percentage point floor, the 14 earlier days and the 50 checks are proposals."])


def _backtest_core(flags, assessed, days, ids, events):
    """Counts for the backtest of one flag matrix: flagged and evaluated detector-days and whether each was followed within 14 days."""
    day_end = [datetime.combine(d + timedelta(days=1), datetime.min.time(), LOCAL).timestamp() for d in days]
    lo, hi = days.index(BACKTEST_FROM), days.index(BACKTEST_TO)
    out = {"flagged": 0, "flagged_hit": 0, "evaluated": 0, "evaluated_hit": 0, "burden": [], "first": {}}
    for j in range(lo, hi + 1):
        a = sum(1 for i in ids if assessed[i, j])
        if a:
            out["burden"].append(sum(1 for i in ids if flags[i, j]) / a * 100)
    for i in ids:
        starts = [e[0] for e in events.get(i, [])]
        for j in range(lo, hi + 1):
            if not assessed[i, j]:
                continue
            pos = bisect_right(starts, day_end[j])
            has = pos < len(starts) and starts[pos] <= day_end[j] + HORIZON_DAYS * 86400
            out["evaluated"] += 1
            out["evaluated_hit"] += has
            if flags[i, j]:
                out["flagged"] += 1
                out["flagged_hit"] += has
                out["first"].setdefault(i, j)
    hit = out["flagged_hit"] / out["flagged"] if out["flagged"] else None
    base_rate = out["evaluated_hit"] / out["evaluated"] if out["evaluated"] else None
    out.update(hit_rate=hit, base_rate=base_rate, lift=hit / base_rate if hit is not None and base_rate else None, day_end=day_end, lo=lo, hi=hi)
    return out


@register(id="reliability_backtest", question="Does a falling detection rate come before a failure or outage?",
          when_to_use="Use to judge whether the reliability watchlist is a useful early warning: for every flagged detector-day, was there a failure or outage of the same detector within 14 days?",
          how_to_read=("Every detector-day from 22 June to 13 October 2026 is evaluated with the watchlist rule. A flagged day is a hit when a "
                       "failure (Failure landscape) or an outage (Silent outages) of the same detector starts within the next 14 days. The hit "
                       "rate is compared with the base rate, the same share among all evaluated detector-days; lift is hit rate divided by base "
                       "rate (above 1 means the flag adds information). Lead time runs from a detector's first drop to its next failure or outage. "
                       "Alert burden is the share of detectors flagged per day. Indicative."),
          outputs="One row per flagged detector (first drop, next failure or outage, lead time, followed within 14 days) (H-T6); hit rate, base rate, lift and burden in the headline.")
def reliability_backtest(filters: Filters, track: Track = "all", include_unavailable: bool = False):
    b = base()
    det = b["det"]
    w = _watch(include_unavailable)
    days = w["days"]
    ids = sorted(int(i) for i in _det_ids(filters, track))
    events = {}
    for e in b["events"]:
        events.setdefault(e["idx"], []).append((e["start"], e["kind"]))
    for v in events.values():
        v.sort()
    core = _backtest_core(w["flags"], w["assessed"], days, ids, events)
    flagged, evaluated, burden = core["flagged"], core["evaluated"], core["burden"]
    hit_rate, base_rate, lift = core["hit_rate"], core["base_rate"], core["lift"]
    day_end, lo, hi = core["day_end"], core["lo"], core["hi"]
    rows = []
    for i, first_flag in core["first"].items():
        ev = events.get(i, [])
        starts = [e[0] for e in ev]
        r = det.loc[i]
        pos = bisect_right(starts, day_end[first_flag] - 86400)
        nxt = ev[pos] if pos < len(ev) else None
        lead = (nxt[0] - (day_end[first_flag] - 86400)) / 86400 if nxt else None
        rows.append({"detector": r["name"], "track": r["track"], "first_drop": days[first_flag].isoformat(),
                     "next_event": _ts_local(nxt[0])[:16] if nxt else None, "event_kind": ("Failure" if nxt[1] == "failure" else "Outage") if nxt else "None",
                     "lead_days": lead, "followed": bool(lead is not None and lead <= HORIZON_DAYS),
                     "flag_days": int(w["flags"][i, lo:hi + 1].sum()), "tag_code": r["tag_code"]})
    rows.sort(key=lambda r: (r["first_drop"], r["detector"]))
    sensitivity = []
    for k in (2.5, 3.5, 5.0):
        for floor in (0.0, 0.005, 0.01):
            variant = _backtest_core(_watch_flags(w["rolling"], w["median"], w["scale"], w["assessed"], k, floor), w["assessed"], days, ids, events)
            sensitivity.append({"k": k, "floor_pct": floor * 100, "flagged_days": variant["flagged"], "detectors": len(variant["first"]),
                                "hit_rate_pct": _pct(variant["hit_rate"]), "base_rate_pct": _pct(variant["base_rate"]), "lift": variant["lift"],
                                "burden_median_pct": float(np.median(variant["burden"])) if variant["burden"] else None})
    leads = [r["lead_days"] for r in rows if r["followed"]]
    title = ("Does a falling rate come before a failure? " + (f"{hit_rate * 100:.0f}% of flagged detector-days were followed within 14 days "
             f"against a base rate of {base_rate * 100:.0f}% (lift {lift:.1f})" if hit_rate is not None and base_rate else "no flagged detector-days"))
    return _result("reliability_backtest", title, filters, rows,
                   scope=f"Backtest {BACKTEST_FROM:%d %b} to {BACKTEST_TO:%d %b %Y} | " + ("All tracks" if track == "all" else TRACK_LABEL[track]) +
                         (f" | Base rate {base_rate * 100:.1f}% of all evaluated detector-days, hit rate {hit_rate * 100:.1f}%, lift {lift:.1f}"
                          if hit_rate is not None and base_rate else "") +
                         (" | Unavailable periods included" if include_unavailable else " | Unavailable periods excluded") + " | Local time",
                   n=evaluated, empty="No detector was flagged in the backtest period.",
                   headline=[dict(id="H-S5-flagged-days", label="Flagged detector-days", value=flagged, unit="detector-days"),
                             dict(id="H-S5-evaluated-days", label="Evaluated detector-days", value=evaluated, unit="detector-days"),
                             dict(id="H-S5-hit-rate", label="Hit rate (flagged days followed within 14 days)", value=_pct(hit_rate), unit="percent"),
                             dict(id="H-S5-base-rate", label="Base rate (all evaluated days followed within 14 days)", value=_pct(base_rate), unit="percent"),
                             dict(id="H-S5-lift", label="Lift", value=lift, unit=None),
                             dict(id="H-S5-lead-median", label="Median lead time", value=float(np.median(leads)) if leads else None, unit="days"),
                             dict(id="H-S5-burden-median", label="Alert burden, median share of detectors flagged per day", value=float(np.median(burden)) if burden else None, unit="percent"),
                             dict(id="H-S5-burden-max", label="Alert burden, highest daily share", value=max(burden) if burden else None, unit="percent"),
                             dict(id="H-S5-detectors", label="Detectors flagged at least once", value=len(rows), unit="detectors")],
                   hint={"horizon_days": HORIZON_DAYS, "period": [BACKTEST_FROM.isoformat(), BACKTEST_TO.isoformat()], "sensitivity": sensitivity},
                   caveats=["Indicative: failures and outages of train detectors are few, so the hit rate and lift rest on small numbers.",
                            "Failures come from the Failure landscape (strict definition, counted failures) and outages from Silent outages; both are imported read-only. "
                            "Outages that start in a system-wide event are left out, as on the other pages.",
                            "The 3.5 robust deviations and the 0.5 percentage point floor are proposals; the hint holds the sensitivity table."])


H_FUNCTIONS = ["detection_kpis", "detection_heatmap", "detection_weekly", "speed_effect", "counter_validation", "false_activations", "passage_view",
               "detector_daily_rate", "reliability_watchlist", "reliability_backtest", "detector_catalogue", "track_summary", "check_construction"]
WARM_CALLS = [(name, {}) for name in H_FUNCTIONS] + [("reliability_watchlist", {"as_of": SECOND_AS_OF})]
