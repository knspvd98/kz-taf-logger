"""Append-only daily logger for KZ aviation TAF, METAR/SPECI, and live 48h NWP.

Uses the Python standard library.

Notes on data provenance & train/serve skew:
- aviationweather.gov `/api/data/metar` accepts `&hours=3` so hourly cron runs
  capture :30 reports and unscheduled SPECI updates.
- aviationweather.gov `/api/data/taf` returns the latest bulletin per ICAO
  (it rejects `&hours=...`); deduplication key includes `issueTime` and
  `rawTAF` so `TAF AMD` amendments with identical `validTimeFrom` are preserved.
- Open-Meteo free API is non-commercial and downscales surface variables to
  airport elevation (e.g. UAAA=678 m vs coarser GFS 0.25 deg grid orography).
  In `ecmwf_ifs025`, `temperature_80m` and `visibility` are null on Open-Meteo,
  so we fetch `gfs_seamless` and `ecmwf_ifs025` explicitly with `fetched_at_utc`
  and `target_init_utc` metadata; for production inference matching dynamical.org
  training geometry, pull the latest init directly from AWS/dynamical.org.
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import math
import sys
import urllib.parse
import urllib.request
from pathlib import Path

AIRPORTS: dict[str, tuple[float, float]] = {
    "UAAA": (43.352, 77.041),
    "UACC": (51.022, 71.467),
    "UAII": (42.364, 69.479),
    "UATE": (43.860, 51.092),
    "UATG": (47.122, 51.821),
    "UATT": (50.246, 57.207),
    "UAKK": (49.671, 73.334),
    "UAUU": (53.207, 63.550),
    "UARR": (51.151, 51.543),
    "UAOO": (44.707, 65.592),
    "UACP": (54.775, 69.183),
    "UACK": (53.329, 69.595),
    "UADD": (42.854, 71.304),
    "UASP": (52.195, 77.074),
    "UAKD": (47.708, 67.738),
    "UAAH": (46.893, 75.005),
    "UASS": (50.351, 80.234),
    "UAAT": (45.125, 78.442),
    "UAIT": (43.311, 68.551),
}

FOREIGN_AIRPORTS: dict[str, tuple[float, float]] = {
    "UCFM": (43.0613, 74.4776),  # Bishkek (KG)
    "UCFO": (40.6090, 72.7933),  # Osh (KG)
    "LIML": (45.4451, 9.2767),   # Milan Linate (IT)
    "EDDF": (50.0379, 8.5622),   # Frankfurt (DE)
    "KSFO": (37.6213, -122.379), # San Francisco (US)
}

AWC_AIRPORTS: dict[str, tuple[float, float]] = {**AIRPORTS, **FOREIGN_AIRPORTS}
ICAO_PARAM = ",".join(AIRPORTS.keys())
AWC_ICAO_PARAM = ",".join(AWC_AIRPORTS.keys())
USER_AGENT = "kz-aviation-wx-log/1.0"
DATA_DIR = Path(__file__).resolve().parent / "data"


def fetch_json(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else []


def load_existing_keys(path: Path, key_fn) -> set[tuple]:
    keys: set[tuple] = set()
    if not path.exists():
        return keys
    with path.open("rb") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                keys.add(key_fn(json.loads(line)))
            except (AttributeError, KeyError, ValueError, TypeError, RecursionError):
                continue
    return keys


def append_deduped(path: Path, records: list[dict], key_fn, fetched_at_utc: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = load_existing_keys(path, key_fn)
    previous = dt.date.fromisoformat(path.stem) - dt.timedelta(days=1)
    seen.update(load_existing_keys(path.with_name(f"{previous}.jsonl"), key_fn))
    added = 0
    # Isolate an interrupted final line before appending another JSON object.
    if path.exists() and path.stat().st_size:
        with path.open("rb+") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                f.write(b"\n")
    with path.open("a", encoding="utf-8") as f:
        for rec in records:
            rec_with_ts = {**rec, "fetched_at_utc": fetched_at_utc}
            k = key_fn(rec_with_ts)
            if k in seen:
                continue
            seen.add(k)
            f.write(
                json.dumps(rec_with_ts, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
            )
            added += 1
    return added


def collect_awc(kind: str, day: str, fetched_at_utc: str) -> int:
    if kind == "metar":
        # hours=12 buffers against GitHub Actions cron delays while deduplicating against today & yesterday
        url = f"https://aviationweather.gov/api/data/metar?ids={AWC_ICAO_PARAM}&format=json&hours=12"
        key_fn = lambda r: (r.get("icaoId"), r.get("obsTime"), r.get("metarType"), r.get("rawOb"))
    else:
        # /api/data/taf rejects `&hours=...`; always returns latest bulletin per station.
        # Include issueTime + rawTAF so TAF AMD amendments with the same validTimeFrom are kept.
        url = f"https://aviationweather.gov/api/data/taf?ids={AWC_ICAO_PARAM}&format=json"
        key_fn = lambda r: (r.get("icaoId"), r.get("issueTime"), r.get("rawTAF"))

    records = fetch_json(url)
    if not isinstance(records, list) or not records:
        raise ValueError(f"[{kind}] empty or invalid AWC payload")
    fetched_at_utc = utc_now()
    day = fetched_at_utc[:10]
    fetched_ts = parse_utc(fetched_at_utc)
    raw, stamp = ("rawTAF", "issueTime") if kind == "taf" else ("rawOb", "reportTime")
    valid_records = []
    skipped = 0
    for r in records:
        try:
            if (
                not isinstance(r, dict)
                or r.get("icaoId") not in AWC_AIRPORTS
                or not isinstance(r.get(raw), str)
                or r["icaoId"] not in r[raw].split()[:4]
                or parse_utc(r.get(stamp)) > fetched_ts
            ):
                skipped += 1
                continue
            json.dumps(r, allow_nan=False)
            valid_records.append(r)
        except (ValueError, TypeError):
            skipped += 1
    if not valid_records:
        raise ValueError(f"[{kind}] no valid records in AWC payload (skipped={skipped})")
    if skipped:
        print(f"[{kind}] skipped {skipped} invalid/future record(s)", file=sys.stderr)

    out = DATA_DIR / kind / f"{day}.jsonl"
    added = append_deduped(out, valid_records, key_fn, fetched_at_utc)
    print(f"[{kind}] fetched={len(records)} added={added} -> {out}")
    return added


def eligible_synoptic_cycle(now: dt.datetime) -> str:
    """Latest synoptic cycle (00/06/12/18Z) that is at least 5 hours old."""
    if now.tzinfo is None:
        raise ValueError("Expected timezone-aware timestamp")
    ref = now.astimezone(dt.timezone.utc) - dt.timedelta(hours=5)
    cycle_hour = (ref.hour // 6) * 6
    cycle = ref.replace(hour=cycle_hour, minute=0, second=0, microsecond=0)
    return cycle.strftime("%Y-%m-%dT%H:%M:%SZ")


FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "dew_point_2m",
    "surface_pressure",
    "cloud_cover",
    "cloud_cover_low",
    "visibility",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "wind_speed_80m",
    "wind_direction_80m",
    "temperature_80m",
    "precipitation",
    "weather_code",
    "shortwave_radiation",
)
MODELS = "gfs_seamless,ecmwf_ifs025"


def parse_utc(value: str) -> dt.datetime:
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    stamp = dt.datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Missing timezone")
    return stamp.astimezone(dt.timezone.utc)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def valid_nwp(rec: dict, cycle: str) -> bool:
    try:
        if rec["targetCycleUtc"] != cycle or rec["models"] != MODELS or rec["modelInitVerified"] is not False:
            return False
        stamp = parse_utc(rec["fetched_at_utc"])
        if eligible_synoptic_cycle(stamp) != cycle or rec["runBucket"] != rec["fetched_at_utc"][:13]:
            return False
        lat, lon = AIRPORTS[rec["icaoId"]]
        data = rec["data"]
        if (
            data["utc_offset_seconds"] != 0
            or not abs(data["latitude"] - lat) < 0.4
            or not abs(data["longitude"] - lon) < 0.4
        ):
            return False
        grid = data["hourly"]
        start = stamp.replace(minute=0, second=0, microsecond=0)
        if grid["time"] != [(start + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(1, 49)]:
            return False
        for model in MODELS.split(","):
            if data["hourly_units"][f"wind_speed_10m_{model}"] != "m/s":
                return False
            for field in FIELDS:
                values = grid[f"{field}_{model}"]
                if not isinstance(values, list) or len(values) != 48:
                    return False
                optional = model == "ecmwf_ifs025" and field in ("visibility", "temperature_80m")
                for v in values:
                    if optional and v is None:
                        continue
                    if type(v) not in (int, float) or not math.isfinite(v):
                        return False
        return True
    except (TypeError, KeyError, ValueError, OverflowError):
        return False


def collect_nwp(day: str, fetched_at_utc: str, target_cycle_utc: str, models: str = MODELS) -> int:
    lats = ",".join(f"{lat:.3f}" for lat, _ in AIRPORTS.values())
    lons = ",".join(f"{lon:.3f}" for _, lon in AIRPORTS.values())
    params = {
        "latitude": lats,
        "longitude": lons,
        "hourly": ",".join(FIELDS),
        "models": models,
        "wind_speed_unit": "ms",
        "forecast_days": "3",
        "timezone": "UTC",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    payload = fetch_json(url, timeout=45)
    if not isinstance(payload, list):
        raise ValueError("Invalid NWP payload")
    fetched_at_utc = utc_now()
    day = fetched_at_utc[:10]
    stamp = parse_utc(fetched_at_utc)
    if target_cycle_utc != eligible_synoptic_cycle(stamp):
        raise ValueError("Cycle changed during fetch")

    codes = list(AIRPORTS.keys())
    if len(payload) != len(codes):
        raise ValueError(f"[nwp] expected {len(codes)} airport payloads, got {len(payload)}")
    run_bucket = fetched_at_utc[:13]  # YYYY-MM-DDTHH
    records = []
    for idx, item in enumerate(payload):
        if not isinstance(item, dict) or not isinstance(item.get("hourly"), dict):
            raise ValueError("Missing hourly NWP")
        grid = item["hourly"]
        times = grid.get("time")
        if not isinstance(times, list) or not all(isinstance(t, str) for t in times):
            raise ValueError("Missing NWP time grid")
        if any(not isinstance(v, list) or len(v) != len(times) for v in grid.values()):
            raise ValueError("Misaligned NWP arrays")
        keep = [i for i, t in enumerate(times) if t > stamp.strftime("%Y-%m-%dT%H:%M")][:48]
        item["hourly"] = {k: [v[i] for i in keep] for k, v in grid.items()}
        records.append(
            {
                "fetched_at_utc": fetched_at_utc,
                "icaoId": codes[idx],
                "runBucket": run_bucket,
                "targetCycleUtc": target_cycle_utc,
                "modelInitVerified": False,  # Open-Meteo /v1/forecast does not expose exact model_init_time
                "sourceElevationM": item.get("elevation"),
                "models": models,
                "data": item,
            }
        )

    if not all(valid_nwp(r, target_cycle_utc) for r in records):
        raise ValueError("Invalid or incomplete 48-hour NWP response")
    if _has_nwp_for_cycle(day, target_cycle_utc) or _has_nwp_for_cycle(
        target_cycle_utc[:10], target_cycle_utc
    ):
        return 0
    key_fn = lambda r: (r["icaoId"], r["fetched_at_utc"], r["models"])

    out = DATA_DIR / "nwp" / f"{day}.jsonl"
    added = append_deduped(out, records, key_fn, fetched_at_utc)
    print(f"[nwp] target_cycle={target_cycle_utc} fetched={len(records)} added={added} -> {out}")
    return added


def _has_nwp_for_cycle(day: str, target_cycle_utc: str) -> bool:
    path = DATA_DIR / "nwp" / f"{day}.jsonl"
    if not path.exists():
        return False
    runs: dict[str, set[str]] = {}
    with path.open("rb") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if valid_nwp(rec, target_cycle_utc):
                runs.setdefault(rec["fetched_at_utc"], set()).add(rec["icaoId"])
    return any(codes == AIRPORTS.keys() for codes in runs.values())


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    fetched_at_utc = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    day = now.strftime("%Y-%m-%d")
    cycle_dt_str = eligible_synoptic_cycle(now)
    cycle_day = cycle_dt_str[:10]
    force_nwp = "--with-nwp" in sys.argv
    run_nwp = force_nwp or (
        not _has_nwp_for_cycle(day, cycle_dt_str) and not _has_nwp_for_cycle(cycle_day, cycle_dt_str)
    )

    errors = 0
    for kind in ("taf", "metar"):
        try:
            collect_awc(kind, day, fetched_at_utc)
        except (OSError, http.client.HTTPException, TypeError, ValueError, OverflowError) as exc:
            print(f"[{kind}] ERROR: {exc}", file=sys.stderr)
            errors += 1

    if run_nwp:
        try:
            collect_nwp(day, fetched_at_utc, cycle_dt_str)
        except (OSError, http.client.HTTPException, TypeError, ValueError, OverflowError) as exc:
            print(f"[nwp] ERROR: {exc}", file=sys.stderr)
            errors += 1

    return 1 if errors > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
