"""Data preparation / cleansing pipeline.

Implements the legacy ApaBI_010/014/030/041 cleansing logic as reusable Python
functions with an incremental Parquet master.

Key design decisions (owner-confirmed):
- Runtime: DScienceEnv.
- Master store: Parquet (pyarrow available).
- POS exports are NEW-only during normal operation; bootstrap uses full-history file.
- Line key for dedupe: #rec + Fecha + Hora + Producto + Variante + Q + pre + des.
- nixtlats/TimeGPT discarded.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import config

POS_SOURCE_MANUAL = "paypal_pos_manual"
ORDERFLOW_SOURCE = "orderflow"

POS_RAW_COLUMNS = ["Fecha", "Hora", "#rec", "Producto", "Variante", "Q", "pre", "des", "Fin"]

# Raw PayPal POS "Raw-Data-Report" exports use different headers/sheet names.
POS_COLUMN_ALIASES = {
    "#rec": ["#rec", "Numero de recibo:", "N�mero de recibo:", "Número de recibo:", "Numero de recibo", "Receipt number"],
    "Producto": ["Producto", "Nombre", "Product"],
    "Variante": ["Variante", "Variant"],
    "Q": ["Q", "Cantidad", "Quantity"],
    "pre": ["pre", "Precio\n (MXN)", "Precio (MXN)", "Price (MXN)", "Precio"],
    "des": ["des", "Descuento (MXN)", "Discount (MXN)", "Descuento"],
    "Fin": ["Fin", "Precio final (MXN)", "Final price (MXN)", "Precio final"],
    "Fecha": ["Fecha", "Date"],
    "Hora": ["Hora", "Time"],
}


@dataclass
class PrepResult:
    master_rows: int
    new_rows: int
    source_file: str
    mode: str
    master_path: Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_text(value: object) -> str:
    if pd.isna(value):
        return ""
    return str(value).strip()


def _file_fingerprint(path: Path) -> dict:
    stat = path.stat()
    return {"name": path.name, "size": stat.st_size, "mtime": int(stat.st_mtime)}


def make_line_key(df: pd.DataFrame, source_system: str) -> pd.Series:
    def row_key(row: pd.Series) -> str:
        parts = [source_system]
        for col in config.POS_KEY_COLUMNS:
            parts.append(_normalize_text(row.get(col, "")))
        raw = "|".join(parts)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    return df.apply(row_key, axis=1)


def _normalize_col(name: object) -> str:
    s = str(name).strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"), ("\n", " "), ("�", "")):
        s = s.replace(a, b)
    return " ".join(s.split())


def _resolve_pos_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename = {}
    norm_cols = {_normalize_col(c): c for c in df.columns}
    for target, candidates in POS_COLUMN_ALIASES.items():
        if target in df.columns:
            continue
        found = None
        for cand in candidates:
            nc = _normalize_col(cand)
            if nc in norm_cols:
                found = norm_cols[nc]
                break
        if found is None:
            # loose contains match
            for cand in candidates:
                nc = _normalize_col(cand)
                for norm, orig in norm_cols.items():
                    if nc and (nc in norm or norm in nc):
                        found = orig
                        break
                if found:
                    break
        if found:
            rename[found] = target
    out = df.rename(columns=rename).copy()
    return out


def load_pos_export(path: Path, sheet_name: str | None = None) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"No se encontró el archivo de exportación POS: {path}")
    sheet = sheet_name or config.POS_SHEET_NAME
    try:
        df = pd.read_excel(path, sheet_name=sheet)
    except Exception:
        # Raw PayPal POS reports often use Sheet0 / first sheet.
        df = pd.read_excel(path, sheet_name=0)
    df = _resolve_pos_columns(df)
    missing = [c for c in POS_RAW_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            "La exportación POS no tiene las columnas esperadas. "
            f"Faltan: {missing}. Columnas encontradas: {list(df.columns)}"
        )
    return df.copy()


def clean_pos_records(df: pd.DataFrame, source_system: str = POS_SOURCE_MANUAL) -> pd.DataFrame:
    """Clean raw POS rows (ApaBI_010 logic, vectorized/safe where practical)."""
    out = df.copy()

    # Keep expected columns and preserve originals as strings where useful.
    for col in POS_RAW_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan

    # Basic numeric coercion.
    out["Q"] = pd.to_numeric(out["Q"], errors="coerce")
    out["pre"] = pd.to_numeric(out["pre"], errors="coerce")
    out["des"] = pd.to_numeric(out["des"], errors="coerce").fillna(0)
    out["Fin"] = pd.to_numeric(out["Fin"], errors="coerce")

    # Drop useless zero-sales rows (same as 010).
    out = out[out["Fin"].fillna(0) != 0].copy()

    # Date normalization (010): mixed datatypes -> string -> first 10 chars -> datetime.
    out["Fecha_raw"] = out["Fecha"]
    out["Fecha"] = out["Fecha"].astype("string").str.slice(0, 10)
    out["Date"] = pd.to_datetime(out["Fecha"], errors="coerce")
    out["Hora"] = out["Hora"].astype("string")

    # Product normalization.
    out["Producto"] = out["Producto"].fillna("SIN PRODUCTO").astype("string").str.strip()
    out["Variante"] = out["Variante"].fillna("///").astype("string").str.strip()

    out["Producto"] = out["Producto"].replace({"Expresso": "Espresso", "ColdBrew": "Cold Brew"})

    # Main-customer name normalization (010 replacements).
    replacements = {
        "hercule": "HERCULES",
        "jardin": "HERCULES",
        "almace": "HERCULES",
        "urbin": "URBINA",
        "olinka": "OLINKA",
        "olinca": "OLINKA",
        "gil ": "GIL",
        "gil/": "GIL",
        "luis gil": "GIL",
        "gil": "GIL",
        "honor": "S.HONORE",
        "cosme": "S.COSME",
    }
    lower_prod = out["Producto"].str.lower()
    for needle, target in replacements.items():
        mask = lower_prod.str.contains(needle.lower(), na=False)
        out.loc[mask, "Producto"] = target
        lower_prod = out["Producto"].str.lower()

    out["Product"] = (out["Producto"].astype("string") + " " + out["Variante"].astype("string")).str.strip()
    out["Product"] = out["Product"].str.replace(" ///", "", regex=False).str.strip()

    # Espresso hidden-char / short-name normalization (010).
    espresso_mask = out["Product"].str.contains("Espress", case=False, na=False) & (out["Product"].str.len() < 15)
    out.loc[espresso_mask, "Product"] = "Espresso Sin Leche"

    out["source_system"] = source_system
    out["source_row_id"] = make_line_key(out, source_system)
    out["ingested_at"] = _now_iso()

    # Keep stable column order plus useful metadata.
    ordered = [
        "Date",
        "Fecha",
        "Hora",
        "#rec",
        "Producto",
        "Variante",
        "Product",
        "Q",
        "pre",
        "des",
        "Fin",
        "source_system",
        "source_row_id",
        "ingested_at",
    ]
    for col in ordered:
        if col not in out.columns:
            out[col] = np.nan
    return out[ordered].copy()


def _read_master(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


def _write_master(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False, engine="pyarrow")


def _write_log(log: dict) -> None:
    config.POS_INGEST_LOG_JSON.parent.mkdir(parents=True, exist_ok=True)
    config.POS_INGEST_LOG_JSON.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare_pos_master(
    mode: str = "incremental",
    source_path: Path | None = None,
    sheet_name: str | None = None,
) -> PrepResult:
    """Prepare/update the POS clean master.

    mode:
      - "bootstrap": read full-history export and rebuild master.
      - "incremental": read new-only export and append unseen rows.
      - "full_rebuild": alias of bootstrap (re-read full history and rebuild).
    """
    config.ensure_dirs()
    mode = mode.lower().strip()
    if mode == "full_rebuild":
        mode = "bootstrap"
    if mode not in {"bootstrap", "incremental"}:
        raise ValueError("mode debe ser 'bootstrap', 'incremental' o 'full_rebuild'")

    if source_path is None:
        source_path = config.POS_FULL_HISTORY_XLSX if mode == "bootstrap" else config.POS_NEW_EXPORT_XLSX

    raw = load_pos_export(source_path, sheet_name=sheet_name)
    cleaned = clean_pos_records(raw, source_system=POS_SOURCE_MANUAL)

    if mode == "bootstrap":
        master = cleaned.drop_duplicates(subset=["source_row_id"], keep="last").copy()
        new_rows = len(master)
    else:
        existing = _read_master(config.POS_MASTER_PARQUET)
        if existing.empty:
            # No master yet: treat first incremental as bootstrap-like load.
            master = cleaned.drop_duplicates(subset=["source_row_id"], keep="last").copy()
            new_rows = len(master)
        else:
            existing_keys = set(existing["source_row_id"].astype(str))
            incoming = cleaned.drop_duplicates(subset=["source_row_id"], keep="last").copy()
            new_mask = ~incoming["source_row_id"].astype(str).isin(existing_keys)
            new_part = incoming.loc[new_mask].copy()
            master = pd.concat([existing, new_part], ignore_index=True)
            master = master.drop_duplicates(subset=["source_row_id"], keep="last")
            new_rows = len(new_part)

    # Stable sort for readability.
    if "Date" in master.columns:
        master = master.sort_values(["Date", "#rec"], kind="mergesort", na_position="last")

    _write_master(master, config.POS_MASTER_PARQUET)
    log = {
        "updated_at": _now_iso(),
        "mode": mode,
        "source_file": str(source_path),
        "source_fingerprint": _file_fingerprint(source_path),
        "rows_in_source": int(len(raw)),
        "rows_cleaned_source": int(len(cleaned)),
        "new_rows_added": int(new_rows),
        "master_rows": int(len(master)),
        "master_path": str(config.POS_MASTER_PARQUET),
        "key_columns": config.POS_KEY_COLUMNS,
    }
    _write_log(log)
    return PrepResult(
        master_rows=len(master),
        new_rows=new_rows,
        source_file=str(source_path),
        mode=mode,
        master_path=config.POS_MASTER_PARQUET,
    )


def load_pos_master() -> pd.DataFrame:
    master = _read_master(config.POS_MASTER_PARQUET)
    if master.empty:
        raise FileNotFoundError(
            "No existe el master POS. Ejecute primero la opción 1 (bootstrap o incremental)."
        )
    return master
