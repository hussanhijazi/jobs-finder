"""Search for a term (e.g. "Android") on the careers pages of companies
listed at https://github.com/yanirs/established-remote,
https://github.com/remoteintech/remote-jobs and
https://github.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto,
plus the Rebase Jobs API (https://rebasedev.com.br/jobs/api) when
REBASE_JOBS_TOKEN is set and the open issues of https://github.com/velrino/jobs."""
import logging
from pathlib import Path

# Project root, one level above the package: cache, .env and data/ live there.
ROOT = Path(__file__).resolve().parent.parent
CACHE_FILE = ROOT / ".companies_cache.json"
ENV_FILE = ROOT / ".env"
REPORTS_DIR = ROOT / "data"

log = logging.getLogger("finder")
