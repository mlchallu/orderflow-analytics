"""Configuration for OrderFlow Analytics.

Reads local .env (never committed) and defines filesystem paths.
Keep all secrets in the .env file, not in code.
"""

from __future__ import annotations

import os
from pathlib import Path

def _stdlib_load_dotenv(dotenv_path: Path | None = None) -> bool:
    """Minimal .env loader for when python-dotenv is not installed.

    Never overrides variables already present in os.environ.
    """
    path = Path(dotenv_path) if dotenv_path is not None else Path(".env")
    if not path.exists():
        return False
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
    return True


try:
    from dotenv import load_dotenv as _real_load_dotenv
except Exception:  # python-dotenv is optional (missing in DScienceEnv)
    load_dotenv = _stdlib_load_dotenv
else:
    def load_dotenv(dotenv_path: Path | None = None) -> bool:
        return bool(_real_load_dotenv(dotenv_path=dotenv_path))


BASE_DIR = Path(__file__).resolve().parent.parent
LEGACY_NOTEBOOK_DIR = Path(
    r"C:\Users\marce\OneDrive\Documents\MyDocs\AI_Python_ML_BI\MyProgramsWorkspace\PyDataScience\ML Jupyter Py code"
)
AVENTURA_ANALYSIS_DIR = Path(r"C:\Users\marce\OneDrive\Aventura\00datosOperacionAnalisis\4analysis")
AVENTURA_STAGING_DIR = Path(r"C:\Users\marce\OneDrive\Aventura\00datosOperacionAnalisis\0staging")

ENV_PATH = BASE_DIR / ".env"
load_dotenv(ENV_PATH)

INPUT_DIR = BASE_DIR / "input"
DATA_CACHE_DIR = BASE_DIR / "data_cache"
OUTPUT_DIR = BASE_DIR / "output"
REPORTS_DIR = OUTPUT_DIR / "reports"
FORECASTS_DIR = OUTPUT_DIR / "forecasts"

POS_MASTER_PARQUET = DATA_CACHE_DIR / "pos_clean_master.parquet"
POS_INGEST_LOG_JSON = DATA_CACHE_DIR / "pos_ingest_log.json"
PEDIDOS_MASTER_PARQUET = DATA_CACHE_DIR / "pedidos_clean_master.parquet"
COFFEE_BEANS_SOLD_PARQUET = DATA_CACHE_DIR / "coffee_beans_sold.parquet"
KPI_SNAPSHOT_JSON = DATA_CACHE_DIR / "kpi_snapshot.json"
WELCOME_HTML = OUTPUT_DIR / "welcome.html"

# Manual POS export (full history for bootstrap; new-only export for incremental loads).
POS_FULL_HISTORY_XLSX = Path(
    os.getenv(
        "POS_FULL_HISTORY_XLSX",
        str(AVENTURA_ANALYSIS_DIR / "00VentasRecibosItems4analysisREADY.xlsx"),
    )
)
# Incremental (new-only) export: save the file in staging with this name (or set .env).
POS_NEW_EXPORT_XLSX = Path(
    os.getenv(
        "POS_NEW_EXPORT_XLSX",
        str(AVENTURA_ANALYSIS_DIR / "0staging" / "POS_Nuevos_Registros.xlsx"),
    )
)
POS_SHEET_NAME = os.getenv("POS_SHEET_NAME", "DetalleXrecibo")

# Legacy reference / manual inputs still used until OrderFlow integration is complete.
PEDIDOS_XLSX = Path(os.getenv("PEDIDOS_XLSX", str(LEGACY_NOTEBOOK_DIR / "PedidosClientes.xlsx")))
BEANS_BAGS_COSTS_XLSX = Path(os.getenv("BEANS_BAGS_COSTS_XLSX", str(LEGACY_NOTEBOOK_DIR / "BeansBagsCosts.xlsx")))
FIX_COSTS_XLSX = Path(os.getenv("FIX_COSTS_XLSX", str(AVENTURA_ANALYSIS_DIR / "FixCostsMonthly.xlsx")))
EXPENSE_REVENUE_XLSX = Path(
    os.getenv("EXPENSE_REVENUE_XLSX", str(AVENTURA_ANALYSIS_DIR / "Fac_ExpenseRevenueXmonth.xlsx"))
)

# Read-only OrderFlow/PostgreSQL connection (used for 030/041 replacement; optional at bootstrap).
ORDERFLOW_DB_HOST = os.getenv("ORDERFLOW_DB_HOST", "localhost")
ORDERFLOW_DB_PORT = int(os.getenv("ORDERFLOW_DB_PORT", "5432"))
ORDERFLOW_DB_NAME = os.getenv("ORDERFLOW_DB_NAME", "orders_app_analytics")
ORDERFLOW_DB_USER = os.getenv("ORDERFLOW_DB_USER", "")
ORDERFLOW_DB_PASSWORD = os.getenv("ORDERFLOW_DB_PASSWORD", "")
ORDERFLOW_ALLOW_REMOTE_DB = os.getenv("ORDERFLOW_ALLOW_REMOTE_DB", "0").strip().lower() in ("1", "true", "si", "yes")

# Canonical line key for POS dedupe (owner-confirmed).
POS_KEY_COLUMNS = ["#rec", "Fecha", "Hora", "Producto", "Variante", "Q", "pre", "des"]

# Safety overlap for incremental loads (days). 0 means trust the key only.
INCREMENTAL_OVERLAP_DAYS = int(os.getenv("INCREMENTAL_OVERLAP_DAYS", "0"))


def ensure_dirs() -> None:
    for path in (INPUT_DIR, DATA_CACHE_DIR, REPORTS_DIR, FORECASTS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def orderflow_db_configured() -> bool:
    return bool(ORDERFLOW_DB_USER and ORDERFLOW_DB_NAME and ORDERFLOW_DB_PASSWORD)
