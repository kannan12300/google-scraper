# Google Trends Browser Scraper

Backend-only FastAPI/Docker-friendly scraper project.

## Google Trends Browser Capture

Install Python dependencies, then install Chromium for Playwright:

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Run a raw browser network capture:

```bash
python -m app.cli collect-google-trends-browser --region IN
```

By default the browser opens visibly for debugging. To run headless:

```bash
GOOGLE_TRENDS_HEADLESS=true python -m app.cli collect-google-trends-browser --region IN
```

Captured useful responses are saved under:

```text
data/google_trends_captured/{region}/{timestamp}/
```

Run global collection across the default region list:

```bash
python -m app.cli collect-google-trends-global
```

Limit or override regions:

```bash
python -m app.cli collect-google-trends-global --regions IN,US,AE,GB
python -m app.cli collect-google-trends-global --limit 10
```

Global collection runs one country at a time by default, waits 8-20 seconds between countries, continues when one region fails, and writes normalized i0OFE parser output to:

```text
data/google_trends_normalized/{REGION}/latest.json
```

Build daily, weekly, monthly, export, and index files:

```bash
python -m app.cli build-google-trends-daily
python -m app.cli build-google-trends-weekly
python -m app.cli build-google-trends-monthly
python -m app.cli build-google-trends-all
```

Manual daily pipeline:

```bash
python -m app.cli collect-google-trends-global
python -m app.cli build-google-trends-all
python -m app.cli publish-trends-data --push --message "data: update Google Trends"
```

## Hybrid Recovery Architecture

```text
Primary path
Playwright Chromium
  -> trends.google.com network responses
  -> batchexecute RPC payload capture
  -> i0OFE / trend-like payload detection
  -> raw response files + manifest
  -> best-effort parser

Fallback path
Normal capture fails or finds no i0OFE payload
  -> Browser Use recovery layer
  -> reopen / consent / retry / natural scroll
  -> return control to Playwright network interception
```

Playwright network interception remains the primary extraction system because direct response payloads are faster, cheaper, and more reliable than visual extraction. Browser Use is an augmentation layer only: it helps recover navigation, consent, empty pages, and retry flows, then hands control back to the existing response capture pipeline.

Browser Use is disabled by default:

```bash
python -m app.cli collect-google-trends-browser --region IN
```

Enable the recovery layer explicitly from the CLI:

```bash
python -m app.cli collect-google-trends-browser --region IN --agent browser_use
```

Or through environment variables:

```bash
GOOGLE_TRENDS_AGENT_ENABLED=true GOOGLE_TRENDS_AGENT_MODE=browser_use python -m app.cli collect-google-trends-browser --region IN
```

Additional browser resilience options:

```bash
GOOGLE_TRENDS_HEADLESS=true
GOOGLE_TRENDS_PERSISTENT_CONTEXT=true
GOOGLE_TRENDS_STORAGE_STATE=data/google_trends_storage_state.json
DATA_REPO_URL=https://github.com/kannan12300/scraped-data.git
DATA_REPO_LOCAL_PATH=../scraped-data
```

The Browser Use layer must not parse screenshots, visually extract trend text, or replace the network capture/parser pipeline. Normal operation does not require an OpenAI API key.

## Publishing Clean Data

Scraper code stays in this project. Clean outputs can be published to the separate public data repository:

```bash
python -m app.cli publish-trends-data
python -m app.cli publish-trends-data --message "data: update Google Trends snapshot"
python -m app.cli publish-trends-data --push
```

The publisher clones or pulls `DATA_REPO_URL` into `DATA_REPO_LOCAL_PATH`, then copies only clean outputs:

```text
data/google_trends_daily/      -> google-scraper/google-trends/daily-trends/
data/google_trends_weekly/     -> google-scraper/google-trends/weekly-trends/
data/google_trends_monthly/    -> google-scraper/google-trends/monthly-trends/
data/google_trends_normalized/ -> google-scraper/google-trends/regions/{REGION}/latest.json
data/google_trends_exports/    -> google-scraper/google-trends/exports/
data/indexes/                  -> google-scraper/google-trends/indexes/
```

Raw browser captures, cookies, local sessions, and `.env` files are not copied. Pushing requires `--push`; local data repo commits are created without pushing by default.

Published data repo structure:

```text
google-scraper/
  google-trends/
    daily-trends/
      latest.json
      YYYY-MM-DD.json
    weekly-trends/
      latest.json
      YYYY-WW.json
    monthly-trends/
      latest.json
      YYYY-MM.json
    regions/
      IN/latest.json
      US/latest.json
      AE/latest.json
    exports/
      latest_global.csv
      latest_global_ai.jsonl
    indexes/
      latest_global.json
```
