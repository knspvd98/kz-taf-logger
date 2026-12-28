# Third-Party Data Notices and License Scope

The [MIT License](LICENSE) applies **only** to the Python collection scripts, tests, workflow configuration, and documentation written by Dias Konyspayev. It does **not** grant rights over third-party weather data or aviation weather bulletins collected under `data/`.

## Sources

- **NOAA Aviation Weather Center (AWC):** `data/metar/` and `data/taf/` contain unmodified observations and TAF bulletins disseminated via the [AWC API](https://aviationweather.gov/data/api/) from multiple national issuers. See the [NWS Disclaimer](https://www.weather.gov/disclaimer) regarding third-party information. A blanket redistribution license for raw international bulletins is not claimed or granted by this repository.
- **Open-Meteo:** `data/nwp/` contains hourly point forecasts retrieved from [Open-Meteo](https://open-meteo.com/en/licence) (`CC BY 4.0` for data; upstream model attributions apply, including NOAA GFS and ECMWF IFS).

No provider endorses this project. Collected data are for non-operational research verification only.
