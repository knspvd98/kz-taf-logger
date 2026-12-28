# External Cron Dispatcher (Cloudflare Workers)

GitHub Actions `schedule` triggers can be delayed or dropped under load. This zero-dependency Cloudflare Worker runs every 15 minutes (`*/15 * * * *`) on the free tier and reliably dispatches:

- `kz-taf-logger/.github/workflows/collect.yml` every 15 minutes (`with_nwp: false` so `collect.py` still collects NWP on `05/11/17/23 UTC` without over-fetching Open-Meteo).
- `kz-fogcast/.github/workflows/live-inference.yml` at `:15` and `:45` UTC on `05/11/17/23 UTC`.

## Deploy (2 minutes)

1. Create a fine-grained GitHub Personal Access Token scoped **only** to `kz-taf-logger` and `kz-fogcast` with **Actions: Read and write** permission.
2. Deploy from this directory:

```bash
npx wrangler login
npx wrangler secret put GH_PAT
npx wrangler deploy
```
