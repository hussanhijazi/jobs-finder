"""Shared HTTP session for every outgoing request."""
import requests
from urllib3.util.retry import Retry

# A bare User-Agent is not enough: some hosts 403 unless the request looks like a
# real navigation. Measured: 2 of 8 sampled 403s clear with these headers alone,
# no browser needed.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
MAX_WORKERS = 100

SESSION = requests.Session()
SESSION.headers.update(HEADERS)
_retry = Retry(total=2, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
_adapter = requests.adapters.HTTPAdapter(
    pool_connections=MAX_WORKERS, pool_maxsize=MAX_WORKERS, max_retries=_retry
)
SESSION.mount("http://", _adapter)
SESSION.mount("https://", _adapter)
