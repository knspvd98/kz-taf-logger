# kz-taf-logger

Append-only observations for the prospective comparison in [`kz-fogcast`](https://github.com/knspvd98/kz-fogcast). Run locally with Python 3.12 and the standard library.

```sh
python -m unittest -v
python collect.py
python collect.py --with-nwp
```

The scheduled job collects the latest AWC TAF and 12 hours of METAR/SPECI for 19 Kazakhstan airports plus 5 foreign validation airports (`UCFM`, `UCFO`, `LIML`, `EDDF`, `KSFO`). It checks the current and previous UTC day for duplicates. Amendments with different raw text are retained. Each record carries the time the response was collected. A failed source returns a nonzero exit status. The workflow still saves successful sources.

Because GitHub Actions `schedule` triggers can be delayed or skipped under load, an optional Cloudflare Worker dispatcher is included under [`ops/cf-cron-trigger/`](ops/cf-cron-trigger/README.md) to trigger `workflow_dispatch` on an exact 15-minute cadence.

The NWP archive records the next 48 full UTC hours from Open-Meteo for GFS seamless and ECMWF IFS 0.25°. The target cycle is the latest 00/06/12/18 UTC run at least five hours old. Open-Meteo cannot verify the initialization time, so `modelInitVerified` is false. These downscaled forecasts are separate from the dynamical.org inputs used in training and inference. ECMWF visibility and 80 m temperature can be null. A complete batch requires the same fetch timestamp, cycle and valid hourly data at all 19 stations. The force flag requests another fetch while keeping complete batches deduplicated.

Daily JSONL files are under `data/metar`, `data/taf` and `data/nwp`. Twice-hourly sampling can miss amendments between polls. Gaps longer than the AWC lookback require separate recovery.

## License & Data Notices

Collector code and documentation are released under the [MIT License](LICENSE). Raw third-party `METAR`/`TAF` bulletins and `Open-Meteo` forecasts under `data/` are **not** relicensed under MIT; see [NOTICE.md](NOTICE.md) for source terms and attributions.
