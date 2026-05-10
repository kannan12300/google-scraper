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
