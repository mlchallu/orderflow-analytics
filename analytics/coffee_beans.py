"""Coffee-beans transformation logic.

Derived from ApaBI_014 (bar/CT) and ApaBI_041 (Pedi2 + union).
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from . import config

POS_SOURCE_MANUAL = "paypal_pos_manual"
ORDERFLOW_SOURCE = "orderflow"
PEDI2_LEGACY_SOURCE = "pedi2_legacy"


def extract_kg_from_variante(variante: object) -> float:
    """Extract kg value from a POS Variante string (ApaBI_014 logic)."""
    if pd.isna(variante):
        return 0.0
    s = str(variante).lower()
    s = re.sub(r",\s*any.*", "", s)

    if "cuarto" in s:
        return 0.25
    if "medio" in s and "kg" in s:
        return 0.5
    if "cliente apapachado" in s:
        return 1.0
    if "huevo" in s and "cartoon" in s:
        return 1.0

    match = re.search(r"(\d+(?:\.\d+)?)\s*(kg|kr|gr)", s)
    if not match:
        return 0.0
    value = float(match.group(1))
    unit = match.group(2)
    if unit in ("kg", "kr"):
        return value
    if unit == "gr":
        return value / 1000.0
    return 0.0


def normalize_beans_variante(series: pd.Series) -> pd.Series:
    replacements = {
        "cuarto kg": "250gr",
        "medio kg": "500gr",
        "cliente apapachado kg": "1kg",
        "medio kg.": "500gr",
        "kg": "1kg",
        "1kg, any": "1kg",
    }
    out = series.astype("string").fillna("")
    lower = out.str.lower().str.strip()
    for needle, target in replacements.items():
        mask = lower.str.contains(re.escape(needle.lower()), na=False)
        out.loc[mask] = target
        lower = out.str.lower().str.strip()
    return out


def build_barra_beans(pos_master: pd.DataFrame) -> pd.DataFrame:
    """Build coffee-beans sold in bar/CT from cleaned POS master (ApaBI_014)."""
    df = pos_master.copy()
    beans_unit = ["kg", "kr", "gr"]
    variante = df["Variante"].astype("string").fillna("///")
    mask = variante.str.lower().apply(lambda x: any(u in str(x) for u in beans_unit))
    beans = df.loc[mask].copy()

    # Remove non-bean products that include bean-like units in Variante.
    drop_pattern = "|".join(
        [
            "Grande ",
            "Yogurt con granola",
            "Aeropress 35gr",
            "Chocochispa Grande",
            "Galleta de Nutella GRANDE",
        ]
    )
    beans = beans[~beans["Variante"].astype("string").fillna("").str.contains(drop_pattern, case=False, na=False)].copy()
    beans["Variante"] = normalize_beans_variante(beans["Variante"])
    beans["Kg"] = beans["Variante"].apply(extract_kg_from_variante)
    beans["KG_sold"] = pd.to_numeric(beans["Q"], errors="coerce").fillna(0) * beans["Kg"]
    beans = beans[beans["KG_sold"] > 0].copy()

    out = pd.DataFrame(
        {
            "Date": pd.to_datetime(beans["Date"], errors="coerce"),
            "beans": beans["Product"].astype("string"),
            "size": beans["Variante"].astype("string"),
            "Quantity": pd.to_numeric(beans["Q"], errors="coerce"),
            "Amount": pd.to_numeric(beans["Fin"], errors="coerce"),
            "size_numeric_kg": beans["Kg"],
            "kg_sold": beans["KG_sold"],
            "source_system": beans.get("source_system", POS_SOURCE_MANUAL),
            "source_row_id": beans.get("source_row_id"),
        }
    )
    return out


def split_product_beans_size(product: object) -> tuple[object, object]:
    """Split Pedi2/OrderFlow product into (beans, size) (ApaBI_041 logic)."""
    if pd.isna(product):
        return product, None
    text = str(product)
    pattern = r"(\d+(?:\.\d+)?\s*(?:gr|g|kg|kgr|ml|l|lt)(?:\s*-\s*\d+\s*gr)?)"
    matches = list(re.finditer(pattern, text, re.IGNORECASE))
    if not matches:
        return text.strip(), None
    last = matches[-1]
    size = re.sub(r"^[\s\-]+", "", last.group(0)).strip()
    beans = text[: last.start()].strip()
    if beans.endswith("-"):
        beans = beans[:-1].strip()
    return beans, size


def get_size_in_kg(size: object) -> float | None:
    if pd.isna(size):
        return None
    s = str(size).lower().strip().replace(",", ".")
    match = re.search(r"(\d+\.?\d*)\s*(gr|g|kg|kgr|ml|l|lt)", s)
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2)
    if unit == "kg" or unit == "kgr":
        return value
    if unit in ("gr", "g"):
        return value / 1000.0
    # volume units are not coffee-bean weight
    if unit in ("ml", "l", "lt"):
        return None
    return None


def _normalize_col_name(name: object) -> str:
    s = str(name).strip().lower()
    # common mojibake/encoding variants seen in legacy files (e.g. C�digo Producto)
    for a, b in (
        ("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"),
        ("ñ", "n"), ("�", ""), ("ã", "a"), ("³", "o"),
    ):
        s = s.replace(a, b)
    return " ".join(s.split())


def _resolve_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {_normalize_col_name(c): c for c in df.columns}
    for cand in candidates:
        key = _normalize_col_name(cand)
        if key in normalized:
            return normalized[key]
    # loose contains match
    for col in df.columns:
        norm = _normalize_col_name(col)
        for cand in candidates:
            if _normalize_col_name(cand) in norm or norm in _normalize_col_name(cand):
                return col
    return None


def _clean_orderflow_lines(df: pd.DataFrame, source_system: str) -> pd.DataFrame:
    """Clean OrderFlow DB lines using catalog is_coffee flag and variant weights."""
    df = df[df["IsCoffee"].astype(bool)].copy()
    df["beans"] = df["Product"].astype("string").str.strip()
    df["size"] = df["SizeAttr"].astype("string").fillna("").str.strip()

    weight_kg = pd.to_numeric(df["WeightKg"], errors="coerce")
    size_fallback = pd.to_numeric(df["size"].apply(get_size_in_kg), errors="coerce")
    kg_from_attr = weight_kg.where(weight_kg.notna() & (weight_kg > 0), size_fallback)
    # Bulk coffee sold by kg in food-grade box (e.g. "Caja ... x kg"): Quantity = kg.
    box_kg = kg_from_attr.isna() & df["size"].astype("string").str.contains(
        r"\bx\s*kg\b|grado alimentario", case=False, na=False, regex=True
    )
    df["size_numeric_kg"] = kg_from_attr.where(~box_kg, 1.0)
    df["kg_sold"] = df["Quantity"] * df["size_numeric_kg"]
    df = df[(df["kg_sold"].notna()) & (df["kg_sold"] != 0)].copy()

    df["source_system"] = source_system
    df["source_row_id"] = (
        source_system + "|" + df["OrderId"].astype("string").fillna("")
        + "|" + df["LineId"].astype("string").fillna("")
    )
    cols = ["Date", "beans", "size", "Quantity", "Amount", "size_numeric_kg", "kg_sold", "source_system", "source_row_id"]
    return df[cols].copy()


def clean_pedidos(df_ped: pd.DataFrame, source_system: str) -> pd.DataFrame:
    """Clean OrderFlow DB or legacy Pedi2 Excel order lines and compute kg_sold (ApaBI_041)."""
    df = df_ped.copy()
    rename = {
        "Nombre y Apellido": "Cliente",
        "Fecha de Pedido": "Date",
        "Precio Final": "Amount",
        "CA3digo Producto": "Product",
        "Cantidad": "Quantity",
    }
    for src, dst in rename.items():
        if src in df.columns and dst not in df.columns:
            df = df.rename(columns={src: dst})

    # resilient resolution for legacy mojibake headers (e.g. 'C�digo Producto')
    fallback = {
        "Date": ["Fecha de Pedido", "Date", "Fecha"],
        "Product": ["CA3digo Producto", "Codigo Producto", "C digo Producto", "Producto", "Product"],
        "Quantity": ["Cantidad", "Quantity", "Q"],
        "Amount": ["Precio Final", "Amount", "PcioVtaFinal", "Fin"],
        "Cliente": ["Nombre y Apellido", "Cliente"],
        "Id Orden": ["Id Orden", "Order Id", "Orden"],
    }
    for target, candidates in fallback.items():
        if target not in df.columns:
            found = _resolve_column(df, candidates)
            if found and found != target:
                df = df.rename(columns={found: target})

    needed = ["Date", "Product", "Quantity", "Amount"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise ValueError(f"Pedidos sin columnas requeridas: {missing}. Columnas: {list(df.columns)}")

    df = df.dropna(subset=["Date", "Quantity", "Amount"]).copy()
    df["Date"] = pd.to_datetime(df["Date"].astype("string").str.slice(0, 10), errors="coerce")
    df["Product"] = df["Product"].astype("string").str.strip()
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce")
    df["Quantity"] = pd.to_numeric(df["Quantity"], errors="coerce")

    # OrderFlow DB rows carry explicit catalog metadata (no name-size parsing needed).
    if {"LineId", "OrderId", "IsCoffee", "SizeAttr", "WeightKg"}.issubset(df.columns):
        return _clean_orderflow_lines(df, source_system)

    split = df["Product"].apply(lambda x: pd.Series(split_product_beans_size(x), index=["beans", "size"]))
    df = pd.concat([df, split], axis=1)

    bad = "Promo|Promoci|Taza|Bolsa|Envío|Envio|Prensa|Playera|Cataci|Charola|V60|Lata|Botella|Peltre|Libro|Manga|Aeropress|Cuchara|Paquete"
    df = df[~df["beans"].astype("string").fillna("").str.contains(bad, case=False, na=False)].copy()

    df["size_numeric_kg"] = df["size"].apply(get_size_in_kg)
    df["kg_sold"] = df["Quantity"] * df["size_numeric_kg"]
    df = df[(df["kg_sold"].notna()) & (df["kg_sold"] != 0)].copy()

    df["source_system"] = source_system
    # Stable id for dedupe when source id is unavailable.
    id_col = "Id Orden" if "Id Orden" in df.columns else None
    if id_col:
        df["source_row_id"] = (
            source_system + "|" + df[id_col].astype("string").fillna("") + "|" + df["Product"].astype("string").fillna("")
            + "|" + df["Quantity"].astype("string").fillna("") + "|" + df["Amount"].astype("string").fillna("")
        )
    else:
        df["source_row_id"] = (
            source_system + "|" + df["Date"].astype("string").fillna("") + "|" + df["Product"].astype("string").fillna("")
            + "|" + df["Quantity"].astype("string").fillna("") + "|" + df["Amount"].astype("string").fillna("")
        )

    out = df[["Date", "beans", "size", "Quantity", "Amount", "size_numeric_kg", "kg_sold", "source_system", "source_row_id"]].copy()
    return out


def load_pedidos_from_excel(path: Path | None = None) -> pd.DataFrame:
    path = path or config.PEDIDOS_XLSX
    if not path.exists():
        raise FileNotFoundError(f"No se encontró archivo de pedidos: {path}")
    df = pd.read_excel(path)
    return clean_pedidos(df, source_system=PEDI2_LEGACY_SOURCE)


def build_coffee_beans_sold(
    pos_master: pd.DataFrame,
    pedidos: pd.DataFrame | None = None,
    save: bool = True,
) -> pd.DataFrame:
    """Union bar/CT POS beans + pedidos beans into CoffeeBeansSold master.

    OrderFlow DB and legacy Pedi2 Excel cover the same historical orders, so they
    must never be unioned together (different source_system tags would both survive dedupe).
    """
    barra = build_barra_beans(pos_master)
    frames = [barra]
    if pedidos is not None and not pedidos.empty:
        if "source_system" in pedidos.columns:
            tags = set(pedidos["source_system"].dropna().unique())
            if {ORDERFLOW_SOURCE, PEDI2_LEGACY_SOURCE}.issubset(tags):
                raise ValueError(
                    "No se pueden mezclar fuentes orderflow y pedi2_legacy en pedidos (doble conteo)."
                )
        frames.append(pedidos)
    out = pd.concat(frames, ignore_index=True)
    out["Date"] = pd.to_datetime(out["Date"], errors="coerce")
    out = out.drop_duplicates(subset=["source_system", "source_row_id"], keep="last")
    out = out.sort_values(["Date", "source_system", "beans"], kind="mergesort", na_position="last")
    if save:
        import os

        config.ensure_dirs()
        tmp_path = config.COFFEE_BEANS_SOLD_PARQUET.with_suffix(".parquet.tmp")
        out.to_parquet(tmp_path, index=False, engine="pyarrow")
        os.replace(tmp_path, config.COFFEE_BEANS_SOLD_PARQUET)
    return out
