"""Coffee-bean per-line sale price, bean cost and bag/box cost over rolling complete months.

Rules (owner-confirmed 2026-12-30):
- Source: OrderFlow DB read-only replica (`orders_app_analytics`), coffee lines
  (`product_attributes.is_coffee = true`) of non-cancelled orders (`status <> 'cancelado'`).
  Bar POS (`paypal_pos_manual`) and legacy Excel are NOT mixed into this report.
- Period: last N rolling COMPLETE months (excludes current partial month), default N=12.
- Net sale per line = quantity * unit_price (real net unit price charged; never list_price).
- Bean cost per line = costo_grano_kg * kg_vendidos (prorated by kg sold):
  * Primary costo_grano_kg: `product_variant.cost` ($/kg) of the product's box variants
    ("Caja ... grado alimentario x kg" / "Caja ... x kg") in OrderFlow DB. For a box line,
    its own variant cost is used when present.
  * Fallback costo_grano_kg: `(variant.cost - bag_unit_cost) / unit_size_kg` derived from the
    product's non-box variants that do have `variant.cost` (bag variant cost in DB includes bag).
  * Otherwise N/D: no estimated cost (`cogs_pct` or BeansBagsCosts.xlsx are NOT used).
- Bag cost: from DB `Insumos` -> bag product ("Bolsa venta café"), `product_variant.cost` per bag.
  Sizes without their own bag use the immediate larger available bag size
  (150g->250g, 500g->1kg, 2kg->3kg with current DB bag sizes 250g/1kg/3kg/5kg).
  Returnable boxes ("Caja ... x kg") have bag cost $0 and kg_sold = quantity (kg).
- Lines without full cost (bean cost N/D) keep CostoGrano/CostoTotal/MargenBruto empty (NaN) so
  partial costs are never summed as total cost. Summary margins are over VentaConCosto only.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .coffee_beans import get_size_in_kg

SOURCE_CAJA = "caja_db"
SOURCE_VARIANT_FALLBACK = "variant_cost_menos_bolsa"
SOURCE_MISSING = "N/D"

STANDARD_BAG_SIZES_KG = [0.15, 0.25, 0.50, 1.0, 2.0, 3.0, 5.0]

DETAIL_COLUMNS = [
    "Fecha", "Mes", "OrderId", "LineId", "LegacyOrderId", "CustomerId", "Cliente",
    "ProductoId", "Producto", "Categoria", "VarianteId", "Tamano", "TipoEmpaque",
    "Cantidad", "KgPorUnidad", "KgVendidos",
    "PrecioUnitarioNeto", "PrecioLista", "VentaNeta", "VentaPorKg",
    "CostoGranoPorKg", "CostoGrano", "CostoBolsaUnitario", "CostoBolsa",
    "CostoTotal", "MargenBruto", "MargenBrutoPct",
    "FuenteCostoGrano", "TieneCosto",
]


def last_complete_months_period(months: int = 12, as_of: date | None = None) -> tuple[date, date]:
    """Return (start_inclusive, end_exclusive) for the last `months` complete calendar months."""
    if months <= 0:
        raise ValueError("months debe ser > 0")
    as_of = as_of or date.today()
    end_exclusive = date(as_of.year, as_of.month, 1)
    month_index = end_exclusive.year * 12 + (end_exclusive.month - 1) - months
    start_inclusive = date(month_index // 12, month_index % 12 + 1, 1)
    return start_inclusive, end_exclusive


def is_box_size(size_attr: object) -> bool:
    """True for bulk returnable box variants like 'Caja Amarilla grado alimentario x kg'."""
    if size_attr is None or (isinstance(size_attr, float) and np.isnan(size_attr)):
        return False
    s = str(size_attr).strip().lower()
    if not s:
        return False
    if get_size_in_kg(s) is not None:
        # Explicit gram/kg size (e.g. '1kg', '250g') is treated by its own bag size.
        return False
    if "grado alimentario" in s or "x kg" in s or "xkg" in s:
        return True
    return "caja" in s


def unit_weight_kg(weight_kg: object, size_attr: object) -> float | None:
    """Kg per sold unit: variant weight_kg > 0, else parsed size attr, else 1.0 for box x kg."""
    w = pd.to_numeric(pd.Series([weight_kg]), errors="coerce").iloc[0]
    if pd.notna(w) and float(w) > 0:
        return _round_kg(float(w))
    parsed = get_size_in_kg(size_attr)
    if parsed is not None and parsed > 0:
        return _round_kg(parsed)
    if is_box_size(size_attr):
        return 1.0
    return None


def _round_kg(value: float) -> float:
    return round(float(value), 6)


def build_bag_cost_map(bag_variants_df: pd.DataFrame) -> dict[float, float]:
    """Map bag size in kg -> bag unit cost from Insumos bag variants (e.g. 0.25->18, 1->30)."""
    if bag_variants_df is None or bag_variants_df.empty:
        return {}
    df = bag_variants_df.copy()
    df["size_kg"] = [
        unit_weight_kg(w, s) for w, s in zip(df.get("WeightKg"), df["SizeAttr"])
    ]
    df["BagCost"] = pd.to_numeric(df["BagCost"], errors="coerce")
    df = df.dropna(subset=["size_kg", "BagCost"])
    df = df[df["BagCost"] > 0]
    if df.empty:
        return {}
    return {float(k): float(v) for k, v in df.groupby("size_kg")["BagCost"].median().items()}


def resolve_bag_cost(size_kg: float | None, is_box: bool, bag_cost_map: dict[float, float]) -> tuple[float | None, float | None, str]:
    """Return (unit_bag_cost, applied_bag_size_kg, rule_label)."""
    if is_box:
        return 0.0, None, "Caja retornable: costo bolsa = $0"
    if size_kg is None or size_kg <= 0 or not bag_cost_map:
        return None, None, "Sin costo de bolsa disponible"
    for k in sorted(bag_cost_map):
        if size_kg <= k + 1e-9:
            rule = "Costo directo BD Insumos" if abs(size_kg - k) <= 1e-9 else "Bolsa inmediata superior (BD Insumos)"
            return float(bag_cost_map[k]), float(k), rule
    max_k = max(bag_cost_map)
    return float(bag_cost_map[max_k]), float(max_k), "Mayor bolsa disponible (tamano > max)"


def _size_label_kg(size_kg: float) -> str:
    grams = size_kg * 1000.0
    if grams < 1000.0:
        return f"{int(round(grams))}g"
    kg = size_kg
    return f"{int(round(kg))}kg" if abs(kg - round(kg)) < 1e-9 else f"{kg:g}kg"


def _join_int_ids(values) -> str:
    ints = sorted({int(v) for v in values if pd.notna(v)})
    return ", ".join(str(v) for v in ints)


def build_product_bean_costs(
    enriched_lines: pd.DataFrame,
    box_costs_df: pd.DataFrame,
    bag_cost_map: dict[float, float],
) -> pd.DataFrame:
    """Compute bean cost per kg per ProductId and catalog metadata (box ids/prices, source)."""
    # Collect all products seen in lines or box catalog.
    prod_meta: dict[int, dict] = {}

    def ensure(pid: int) -> dict:
        if pid not in prod_meta:
            prod_meta[pid] = {
                "ProductoId": int(pid),
                "Producto": "",
                "Categoria": "",
                "_box_costs": [],
                "_box_vids": [],
                "_box_all_vids": [],
                "_box_prices": [],
            }
        return prod_meta[pid]

    if box_costs_df is not None and not box_costs_df.empty:
        for _, r in box_costs_df.iterrows():
            if pd.isna(r.get("ProductId")):
                continue
            info = ensure(int(r["ProductId"]))
            if pd.notna(r.get("Product")) and not info["Producto"]:
                info["Producto"] = str(r["Product"])
            cost = pd.to_numeric(pd.Series([r.get("BoxCostPerKg")]), errors="coerce").iloc[0]
            price = pd.to_numeric(pd.Series([r.get("BoxPricePerKg")]), errors="coerce").iloc[0]
            vid = r.get("VariantId")
            if pd.notna(vid):
                info["_box_all_vids"].append(int(vid))
            if pd.notna(cost) and float(cost) > 0:
                info["_box_costs"].append(float(cost))
                if pd.notna(vid):
                    info["_box_vids"].append(int(vid))
            if pd.notna(price) and float(price) > 0:
                info["_box_prices"].append(float(price))

    if enriched_lines is not None and not enriched_lines.empty:
        for _, r in enriched_lines.iterrows():
            info = ensure(int(r["ProductoId"]))
            info["Producto"] = str(r["Producto"])
            info["Categoria"] = str(r["Categoria"]) if pd.notna(r["Categoria"]) else ""

    rows = []
    for pid in sorted(prod_meta):
        info = prod_meta[pid]
        cost_per_kg = np.nan
        source = SOURCE_MISSING
        origin_vids = ""

        if info["_box_costs"]:
            cost_per_kg = float(np.median(info["_box_costs"]))
            source = SOURCE_CAJA
            origin_vids = _join_int_ids(info["_box_vids"])
        elif enriched_lines is not None and not enriched_lines.empty:
            sub = enriched_lines[(enriched_lines["ProductoId"] == pid) & (~enriched_lines["_is_box"])]
            candidates = []
            cand_vids = []
            for _, r in sub.iterrows():
                vc = pd.to_numeric(pd.Series([r["VariantCost"]]), errors="coerce").iloc[0]
                skg = r["_unit_kg"]
                if pd.isna(vc) or float(vc) <= 0 or skg is None or skg <= 0:
                    continue
                bag_unit, _, _ = resolve_bag_cost(skg, False, bag_cost_map)
                if bag_unit is None:
                    continue
                derived = (float(vc) - float(bag_unit)) / float(skg)
                if derived > 0:
                    candidates.append(derived)
                    cand_vids.append(r["VarianteId"])
            if candidates:
                cost_per_kg = round(float(np.median(candidates)), 4)
                source = SOURCE_VARIANT_FALLBACK
                origin_vids = _join_int_ids(cand_vids)

        rows.append(
            {
                "ProductoId": pid,
                "Producto": info["Producto"],
                "Categoria": info["Categoria"],
                "CostoGranoPorKg": cost_per_kg,
                "FuenteCostoGrano": source,
                "VariantesOrigenCosto": origin_vids,
                "VarianteCajaIds": _join_int_ids(info["_box_all_vids"]),
                "PrimeraVarianteCajaId": min(info["_box_all_vids"]) if info["_box_all_vids"] else np.nan,
                "PrecioCajaPorKg": float(np.median(info["_box_prices"])) if info["_box_prices"] else np.nan,
            }
        )
    return pd.DataFrame(rows)


def build_line_table(
    lines_df: pd.DataFrame,
    box_costs_df: pd.DataFrame,
    bag_variants_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build per-line economics DataFrame and per-product bean cost catalog DataFrame."""
    bag_cost_map = build_bag_cost_map(bag_variants_df)

    df = lines_df.rename(
        columns={
            "CustomerName": "Cliente",
            "ProductId": "ProductoId",
            "Product": "Producto",
            "Category": "Categoria",
            "VariantId": "VarianteId",
        }
    ).copy()
    df["Fecha"] = pd.to_datetime(df["Date"], errors="coerce")
    df["Mes"] = df["Fecha"].dt.strftime("%Y-%m")
    df["Tamano"] = df["SizeAttr"].astype("string").fillna("").str.strip()
    df.loc[df["Tamano"] == "", "Tamano"] = "Sin tamano"
    df["Cantidad"] = pd.to_numeric(df["Quantity"], errors="coerce")
    df["PrecioUnitarioNeto"] = pd.to_numeric(df["UnitPrice"], errors="coerce")
    df["PrecioLista"] = pd.to_numeric(df["ListPrice"], errors="coerce")
    df["VentaNeta"] = df["Cantidad"] * df["PrecioUnitarioNeto"]
    df["VariantCost"] = pd.to_numeric(df["VariantCost"], errors="coerce")

    df["_is_box"] = df["SizeAttr"].apply(is_box_size)
    df["_unit_kg"] = [unit_weight_kg(w, s) for w, s in zip(df["WeightKg"], df["SizeAttr"])]
    df["KgPorUnidad"] = pd.to_numeric(df["_unit_kg"], errors="coerce")
    df["KgVendidos"] = df["Cantidad"] * df["KgPorUnidad"]
    df["TipoEmpaque"] = np.where(df["_is_box"], "Caja x kg", "Bolsa")

    prod_costs = build_product_bean_costs(df, box_costs_df, bag_cost_map)
    prod_cost_index = prod_costs.set_index("ProductoId") if not prod_costs.empty else pd.DataFrame()

    bean_cost_kg_values = []
    bean_sources = []
    bag_unit_values = []
    for _, r in df.iterrows():
        pid = int(r["ProductoId"])
        bag_unit, _, _ = resolve_bag_cost(r["_unit_kg"], bool(r["_is_box"]), bag_cost_map)
        bag_unit_values.append(bag_unit)

        bean_kg_cost = np.nan
        source = SOURCE_MISSING
        if not prod_cost_index.empty and pid in prod_cost_index.index:
            row_pc = prod_cost_index.loc[pid]
            if isinstance(row_pc, pd.DataFrame):
                row_pc = row_pc.iloc[0]
            prod_cost = pd.to_numeric(pd.Series([row_pc["CostoGranoPorKg"]]), errors="coerce").iloc[0]
            prod_source = row_pc["FuenteCostoGrano"]
            if pd.notna(prod_cost) and float(prod_cost) > 0:
                bean_kg_cost = float(prod_cost)
                source = str(prod_source)

        # A box line with its own explicit cost uses its own $/kg cost directly.
        if r["_is_box"] and pd.notna(r["VariantCost"]) and float(r["VariantCost"]) > 0:
            bean_kg_cost = float(r["VariantCost"])
            source = SOURCE_CAJA

        bean_cost_kg_values.append(bean_kg_cost)
        bean_sources.append(source)

    df["CostoGranoPorKg"] = bean_cost_kg_values
    df["FuenteCostoGrano"] = bean_sources
    df["CostoBolsaUnitario"] = bag_unit_values

    has_full_cost = df["CostoGranoPorKg"].notna() & df["CostoBolsaUnitario"].notna() & df["KgVendidos"].notna()
    df["TieneCosto"] = np.where(has_full_cost, "SI", "NO")
    df["CostoBolsa"] = df["CostoBolsaUnitario"] * df["Cantidad"]

    df["CostoGrano"] = np.where(has_full_cost, df["CostoGranoPorKg"] * df["KgVendidos"], np.nan)
    df["CostoTotal"] = np.where(has_full_cost, df["CostoGrano"] + df["CostoBolsa"], np.nan)
    df["MargenBruto"] = np.where(has_full_cost, df["VentaNeta"] - df["CostoTotal"], np.nan)
    df["MargenBrutoPct"] = np.where(
        has_full_cost & (df["VentaNeta"] != 0),
        df["MargenBruto"] / df["VentaNeta"],
        np.nan,
    )
    df["VentaPorKg"] = np.where(df["KgVendidos"] > 0, df["VentaNeta"] / df["KgVendidos"], np.nan)

    out = df.copy()
    if "LegacyOrderId" in out.columns:
        out["LegacyOrderId"] = out["LegacyOrderId"].apply(lambda v: "" if pd.isna(v) else str(v))
    else:
        out["LegacyOrderId"] = ""
    out = out.sort_values(["Fecha", "OrderId", "LineId"], kind="mergesort").reset_index(drop=True)
    return out[DETAIL_COLUMNS].copy(), prod_costs


def _agg_metrics(g: pd.DataFrame) -> dict:
    known = g[g["TieneCosto"] == "SI"]
    sales_total = float(g["VentaNeta"].sum())
    sales_known = float(known["VentaNeta"].sum())
    kg_total = float(g["KgVendidos"].sum())
    kg_known = float(known["KgVendidos"].sum())
    has_known = len(known) > 0
    bean_c = float(known["CostoGrano"].sum()) if has_known else np.nan
    bag_c = float(known["CostoBolsa"].sum()) if has_known else np.nan
    tot_c = (bean_c + bag_c) if has_known else np.nan
    margin = (sales_known - tot_c) if has_known else np.nan
    return {
        "LineasTotal": int(len(g)),
        "PedidosTotal": int(g["OrderId"].nunique()),
        "KgTotal": kg_total,
        "VentaNetaTotal": sales_total,
        "LineasConCosto": int(len(known)),
        "KgConCosto": kg_known,
        "PctKgConCosto": (kg_known / kg_total) if kg_total else np.nan,
        "VentaConCosto": sales_known,
        "PctVentaConCosto": (sales_known / sales_total) if sales_total else np.nan,
        "CostoGrano": bean_c,
        "CostoBolsa": bag_c,
        "CostoTotal": tot_c,
        "MargenBruto": margin,
        "MargenBrutoPct": (margin / sales_known) if sales_known else np.nan,
        "MargenPorKg": (margin / kg_known) if kg_known else np.nan,
        "LineasSinCosto": int(len(g) - len(known)),
        "KgSinCosto": kg_total - kg_known,
        "VentaSinCosto": sales_total - sales_known,
    }


def build_monthly_summary(line_table: pd.DataFrame, period_start: date, months: int) -> pd.DataFrame:
    periods = pd.period_range(start=pd.Timestamp(period_start), periods=months, freq="M")
    rows = []
    for p in periods:
        label = p.strftime("%Y-%m")
        g = line_table[line_table["Mes"] == label]
        row = {"Mes": label}
        row.update(_agg_metrics(g))
        rows.append(row)
    total_row = {"Mes": "Total 12M" if months == 12 else f"Total {months}M"}
    total_row.update(_agg_metrics(line_table))
    rows.append(total_row)
    return pd.DataFrame(rows)


def build_product_summary(line_table: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (pid, prod, cat), g in line_table.groupby(["ProductoId", "Producto", "Categoria"], dropna=False):
        row = {"ProductoId": pid, "Producto": prod, "Categoria": cat}
        known_costs = g["CostoGranoPorKg"].dropna()
        row["CostoGranoPorKg"] = float(known_costs.median()) if not known_costs.empty else np.nan
        sources = sorted({s for s in g["FuenteCostoGrano"].dropna().unique() if s != SOURCE_MISSING})
        row["FuenteCostoGrano"] = ", ".join(sources) if sources else SOURCE_MISSING
        row.update(_agg_metrics(g))
        rows.append(row)
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values("VentaNetaTotal", ascending=False, kind="mergesort").reset_index(drop=True)
    return out


def build_size_summary(line_table: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (size_label, pack_type), g in line_table.groupby(["Tamano", "TipoEmpaque"], dropna=False):
        row = {
            "Tamano": size_label,
            "TipoEmpaque": pack_type,
            "KgPorUnidad": float(g["KgPorUnidad"].median()) if g["KgPorUnidad"].notna().any() else np.nan,
            "CostoBolsaUnitario": float(g["CostoBolsaUnitario"].median()) if g["CostoBolsaUnitario"].notna().any() else np.nan,
        }
        row.update(_agg_metrics(g))
        rows.append(row)
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["TipoEmpaque", "KgPorUnidad"], ascending=[False, True], kind="mergesort").reset_index(drop=True)
    return out


def build_missing_cost_summary(
    line_table: pd.DataFrame,
    prod_costs: pd.DataFrame,
    period_start: date,
    months: int,
) -> pd.DataFrame:
    missing = line_table[line_table["CostoGranoPorKg"].isna()]
    total_sales = float(line_table["VentaNeta"].sum())
    pc_index = prod_costs.set_index("ProductoId") if not prod_costs.empty else pd.DataFrame()

    rows = []
    for (pid, prod, cat), g in missing.groupby(["ProductoId", "Producto", "Categoria"], dropna=False):
        sizes = sorted({str(s) for s in g["Tamano"].dropna().unique()})
        pc_row = None
        if not pc_index.empty and pid in pc_index.index:
            pc_row = pc_index.loc[pid]
            if isinstance(pc_row, pd.DataFrame):
                pc_row = pc_row.iloc[0]
        caja_id = None
        if pc_row is not None and pd.notna(pc_row.get("PrimeraVarianteCajaId")):
            caja_id = int(pc_row["PrimeraVarianteCajaId"])
        if caja_id is not None:
            action = (
                f"Capturar cost ($/kg de grano) en variante caja ID {caja_id} en OrderFlow "
                "y volver a generar este reporte"
            )
        else:
            action = (
                "Sin variante caja x kg en BD: capturar cost (costo de la presentacion) en sus "
                "variantes de bolsa — se resta costo de bolsa y se divide entre kg — o crear variante caja con cost en $/kg"
            )
        venta_nd = float(g["VentaNeta"].sum())
        rows.append(
            {
                "ProductoId": pid,
                "Producto": prod,
                "Categoria": cat,
                "TamanosVendidos": ", ".join(sizes),
                "VarianteIdsVendidos": _join_int_ids(g["VarianteId"]),
                "LineasSinCostoGrano": int(len(g)),
                "Pedidos": int(g["OrderId"].nunique()),
                "KgSinCostoGrano": float(g["KgVendidos"].sum()),
                "VentaSinCostoGrano": venta_nd,
                f"PctVentaTotal{months}M": (venta_nd / total_sales) if total_sales else np.nan,
                "PrimeraFecha": g["Fecha"].min(),
                "UltimaFecha": g["Fecha"].max(),
                "VarianteCajaIdSugerida": caja_id,
                "AccionSugerida": action,
            }
        )
    out = pd.DataFrame(rows)
    if not out.empty:
        out["VarianteCajaIdSugerida"] = out["VarianteCajaIdSugerida"].astype("Int64")
        out = out.sort_values("VentaSinCostoGrano", ascending=False, kind="mergesort").reset_index(drop=True)
    return out


def build_bag_cost_reference(line_table: pd.DataFrame, bag_variants_df: pd.DataFrame) -> pd.DataFrame:
    bag_cost_map = build_bag_cost_map(bag_variants_df)
    sizes = set(STANDARD_BAG_SIZES_KG)
    for skg in line_table["KgPorUnidad"].dropna().unique():
        if skg not in bag_cost_map and skg > 0 and skg < 50:
            sizes.add(float(skg))
    rows = []
    for skg in sorted(sizes):
        cost, applied_kg, rule = resolve_bag_cost(skg, False, bag_cost_map)
        rows.append(
            {
                "Tamano": _size_label_kg(skg),
                "TipoEmpaque": "Bolsa",
                "KgPorUnidad": skg,
                "BolsaAplicada": _size_label_kg(applied_kg) if applied_kg is not None else "",
                "CostoBolsaUnitario": cost,
                "Regla": rule,
            }
        )
    rows.append(
        {
            "Tamano": "Caja ... x kg (retornable)",
            "TipoEmpaque": "Caja x kg",
            "KgPorUnidad": 1.0,
            "BolsaAplicada": "Sin bolsa",
            "CostoBolsaUnitario": 0.0,
            "Regla": "Caja retornable: costo bolsa = $0 (solo costo grano)",
        }
    )
    return pd.DataFrame(rows)


def build_bean_cost_catalog(line_table: pd.DataFrame, prod_costs: pd.DataFrame) -> pd.DataFrame:
    if prod_costs.empty:
        return prod_costs.copy()
    out = prod_costs.copy()
    sold_pids = set(int(p) for p in line_table["ProductoId"].dropna().unique())
    out["VendidoEnPeriodo"] = np.where(out["ProductoId"].isin(sold_pids), "SI", "NO")
    out["CostoGranoPorKg"] = pd.to_numeric(out["CostoGranoPorKg"], errors="coerce")
    cols = [
        "ProductoId", "Producto", "Categoria", "CostoGranoPorKg", "FuenteCostoGrano",
        "VariantesOrigenCosto", "VarianteCajaIds", "PrecioCajaPorKg", "VendidoEnPeriodo",
    ]
    return out[cols].sort_values(["Producto", "ProductoId"], kind="mergesort").reset_index(drop=True)


def _notes_rows(period_start: date, period_end_excl: date, months: int) -> pd.DataFrame:
    last_day_str = _period_end_last_day(period_end_excl).isoformat()
    return pd.DataFrame(
        [
            ("Fuente", "OrderFlow DB local orders_app_analytics (solo lectura): order_items + orders (status <> 'cancelado') + product_variant + product con is_coffee=true."),
            ("Alcance", "Solo pedidos OrderFlow (incluye pedidos migrados Pedi2 con legacy_id). No mezcla POS barra (paypal_pos_manual) ni PedidosClientes.xlsx."),
            ("Periodo", f"Ultimos {months} meses completos: {period_start.isoformat()} a {last_day_str} inclusive (excluye mes en curso)."),
            ("Venta neta linea", "VentaNeta = Cantidad * PrecioUnitarioNeto (order_items.unit_price real cobrado neto de descuentos; nunca list_price)."),
            ("Kg vendidos", "KgVendidos = Cantidad * KgPorUnidad (weight_kg de la variante; si NULL se parsea Tamano, ej. '3kg'->3.0). Caja x kg: KgPorUnidad=1, por lo que Cantidad ya esta en kg."),
            ("Costo grano (primario)", "costo_grano_por_kg = product_variant.cost ($/kg) de la variante Caja x kg del MISMO producto (caja_db). CostoGrano = costo_grano_por_kg * KgVendidos. Para linea de caja con cost propio, se usa su propio cost."),
            ("Costo grano (respaldo)", f"Si el producto no tiene costo en caja: (variant.cost - costo_bolsa_unitaria) / KgPorUnidad de sus variantes de bolsa con cost (`{SOURCE_VARIANT_FALLBACK}`)."),
            ("Costo grano N/D", "Si el producto no tiene ni costo de caja ni cost de variante utilizable: FuenteCostoGrano='N/D'. NO se estima ni se usa cogs_pct (40%) ni BeansBagsCosts.xlsx."),
            ("Costo bolsa", "Leido de BD product categoria Insumos -> producto 'Bolsa venta café' (variant.cost por bolsa). costo_bolsa_linea = CostoBolsaUnitario * Cantidad."),
            ("Mapeo bolsas", "Tamano sin bolsa propia usa la bolsa de tamano inmediato superior disponible en BD: 150g->250g, 500g->1kg, 2kg->3kg (con bolsas BD actuales 250g/1kg/3kg/5kg)."),
            ("Cajas x kg", "Ventas en caja retornable ('Caja ... grado alimentario x kg') tienen costo de bolsa/empaque = $0 (solo costo grano)."),
            ("Lineas N/D en DetalleLineas", "Cuando falta costo de grano (TieneCosto='NO'), CostoGrano, CostoTotal, MargenBruto y MargenBrutoPct quedan vacios (no se suman costos parciales). CostoBolsa si se muestra informativo."),
            ("Totales en resumenes", "En ResumenMensual / ResumenProducto / ResumenTamano, las columnas CostoGrano, CostoBolsa, CostoTotal, MargenBruto, MargenBrutoPct y MargenPorKg corresponden SOLO a las lineas con costo completo (VentaConCosto). VentaNetaTotal incluye todas las lineas; VentaSinCosto muestra la parte N/D."),
            ("Tipo de margen", "Margen bruto de producto = VentaNeta - CostoGrano - CostoBolsa (antes de costos fijos, operacion, envios o impuestos no desglosados en linea). Moneda MXN."),
            ("Costos actuales", "Los costos usados son los valores actuales de BD al momento de correr el reporte (no costos historicos de la fecha de venta)."),
            ("Como completar faltantes", "La hoja SinCostoGrano indica exactamente en que variante caja ID capturar `cost` ($/kg) en OrderFlow (o `cost` en variantes de bolsa). Al regenerar [2b] se recalcula todo."),
        ],
        columns=["Tema", "Detalle"],
    )


def _fmt_date_str(ts) -> str:
    t = pd.to_datetime(ts, errors="coerce")
    return t.strftime("%Y-%m-%d") if pd.notna(t) else "n/d"


def build_resumen_table(
    line_table: pd.DataFrame,
    prod_costs: pd.DataFrame,
    period_start: date,
    period_end_excl: date,
    months: int,
) -> pd.DataFrame:
    m = _agg_metrics(line_table)
    last_day_str = (_period_end_last_day(period_end_excl)).isoformat()
    missing = line_table[line_table["CostoGranoPorKg"].isna()]
    rows = [
        ("Periodo y fuente", f"Periodo ({months} meses completos)", f"{period_start.isoformat()} a {last_day_str}"),
        ("Periodo y fuente", "Generado", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Periodo y fuente", "Fuente", "OrderFlow DB orders_app_analytics (solo lectura, status <> 'cancelado', is_coffee=true)"),
        ("Totales 12M (todas las lineas)", "Lineas de cafe", m["LineasTotal"]),
        ("Totales 12M (todas las lineas)", "Pedidos distintos con cafe", m["PedidosTotal"]),
        ("Totales 12M (todas las lineas)", "Kg de cafe vendidos", m["KgTotal"]),
        ("Totales 12M (todas las lineas)", "Venta neta total (MXN)", m["VentaNetaTotal"]),
        ("Cobertura de costo", "Lineas con costo completo (SI)", m["LineasConCosto"]),
        ("Cobertura de costo", "% de lineas con costo", (m["LineasConCosto"] / m["LineasTotal"]) if m["LineasTotal"] else np.nan),
        ("Cobertura de costo", "% de kg con costo", m["PctKgConCosto"]),
        ("Cobertura de costo", "% de venta con costo", m["PctVentaConCosto"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Venta neta con costo (MXN)", m["VentaConCosto"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Costo de grano (MXN)", m["CostoGrano"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Costo de bolsas (MXN)", m["CostoBolsa"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Costo total grano + bolsa (MXN)", m["CostoTotal"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Margen bruto (MXN)", m["MargenBruto"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Margen bruto % (sobre VentaConCosto)", m["MargenBrutoPct"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Margen bruto por kg (MXN/kg)", m["MargenPorKg"]),
        ("Margen sobre lineas CON costo (VentaConCosto)", "Venta neta por kg (MXN/kg)", (m["VentaConCosto"] / m["KgConCosto"]) if m["KgConCosto"] else np.nan),
        ("Pendiente N/D (sin costo de grano en BD)", "Lineas sin costo de grano (N/D)", m["LineasSinCosto"]),
        ("Pendiente N/D (sin costo de grano en BD)", "Kg sin costo de grano", m["KgSinCosto"]),
        ("Pendiente N/D (sin costo de grano en BD)", "Venta neta sin costo de grano (MXN)", m["VentaSinCosto"]),
        ("Pendiente N/D (sin costo de grano en BD)", "% de venta sin costo de grano", (m["VentaSinCosto"] / m["VentaNetaTotal"]) if m["VentaNetaTotal"] else np.nan),
        ("Pendiente N/D (sin costo de grano en BD)", "Productos distintos con venta N/D", int(missing["ProductoId"].nunique())),
    ]
    return pd.DataFrame(rows, columns=["Seccion", "Indicador", "Valor"])


def _period_end_last_day(period_end_excl: date) -> date:
    return (pd.Timestamp(period_end_excl) - pd.Timedelta(days=1)).date()


def build_coffee_margin_tables(
    lines_df: pd.DataFrame,
    box_costs_df: pd.DataFrame,
    bag_variants_df: pd.DataFrame,
    period_start: date,
    period_end_excl: date,
    months: int = 12,
) -> dict[str, pd.DataFrame]:
    """Pure builder: returns all report sheets as DataFrames (no DB access)."""
    line_table, prod_costs = build_line_table(lines_df, box_costs_df, bag_variants_df)
    return {
        "Resumen": build_resumen_table(line_table, prod_costs, period_start, period_end_excl, months),
        "ResumenMensual": build_monthly_summary(line_table, period_start, months),
        "ResumenProducto": build_product_summary(line_table),
        "ResumenTamano": build_size_summary(line_table),
        "DetalleLineas": line_table,
        "SinCostoGrano": build_missing_cost_summary(line_table, prod_costs, period_start, months),
        "CostosBolsa": build_bag_cost_reference(line_table, bag_variants_df),
        "CostosGranoCatalogo": build_bean_cost_catalog(line_table, prod_costs),
        "Notas": _notes_rows(period_start, period_end_excl, months),
    }


PCT_COLUMNS = {
    "MargenBrutoPct", "PctKgConCosto", "PctVentaConCosto", "PctVenta12M",
    "PctVentaTotal12M", "% de lineas con costo", "% de kg con costo", "% de venta con costo", "% de venta sin costo de grano",
}


def _apply_excel_formatting(writer: pd.ExcelWriter) -> None:
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E78")

    for name, ws in writer.sheets.items():
        if ws.max_row < 1:
            continue
        ws.freeze_panes = "A2"
        if name not in ("Resumen", "Notas"):
            ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill

        headers = {cell.column: str(cell.value or "") for cell in ws[1]}
        for col_idx in range(1, ws.max_column + 1):
            header = headers.get(col_idx, "")
            max_len = len(header)
            for row_idx in range(2, ws.max_row + 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                val = cell.value
                if val is not None:
                    text_len = len(f"{val:,.2f}") if isinstance(val, float) else len(str(val))
                    if text_len > max_len:
                        max_len = text_len

                is_num = isinstance(val, (int, float)) and not isinstance(val, bool)
                if isinstance(val, (datetime, date)):
                    cell.number_format = "yyyy-mm-dd"
                elif name == "Resumen" and is_num and col_idx == 3:
                    indicador = str(ws.cell(row=row_idx, column=2).value or "")
                    if indicador.startswith("%"):
                        cell.number_format = "0.00%"
                    elif "MXN" in indicador or "kg" in indicador.lower() or isinstance(val, float):
                        cell.number_format = "#,##0.00"
                    else:
                        cell.number_format = "#,##0"
                elif is_num:
                    if header in PCT_COLUMNS or header.endswith("Pct") or header.startswith("Pct"):
                        cell.number_format = "0.00%"
                    elif header in ("OrderId", "LineId", "ProductoId", "VarianteId", "CustomerId", "Cantidad") or header.startswith("Lineas") or header.startswith("Pedidos"):
                        cell.number_format = "#,##0"
                    elif any(tok in header for tok in ("Venta", "Costo", "Precio", "Margen", "Kg", "kg")):
                        cell.number_format = "#,##0.00"

            if name == "Notas" and header == "Detalle":
                width_cap = 125
            elif header in ("AccionSugerida", "Valor"):
                width_cap = 95
            else:
                width_cap = 45
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 11), width_cap)


def save_coffee_margin_reports(tables: dict[str, pd.DataFrame], path: Path | None = None) -> Path:
    config.ensure_dirs()
    target = Path(path) if path is not None else (config.REPORTS_DIR / "CoffeeMargins_12m.xlsx")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(target.stem + ".tmp.xlsx")
    try:
        with pd.ExcelWriter(tmp_path, engine="openpyxl") as writer:
            for sheet_name, df in tables.items():
                safe_name = sheet_name[:31]
                df.to_excel(writer, sheet_name=safe_name, index=False)
            _apply_excel_formatting(writer)
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target


def run_coffee_margin_report(
    months: int = 12,
    as_of: date | None = None,
    save: bool = True,
    output_path: Path | None = None,
) -> tuple[dict[str, pd.DataFrame], Path | None]:
    """Fetch from read-only OrderFlow DB, compute tables and write Excel workbook."""
    from .db import fetch_caja_variant_costs, fetch_coffee_order_lines, fetch_insumo_bag_variants

    period_start, period_end_excl = last_complete_months_period(months=months, as_of=as_of)
    lines_df = fetch_coffee_order_lines(period_start, period_end_excl)
    box_costs_df = fetch_caja_variant_costs()
    bag_variants_df = fetch_insumo_bag_variants()

    tables = build_coffee_margin_tables(
        lines_df=lines_df,
        box_costs_df=box_costs_df,
        bag_variants_df=bag_variants_df,
        period_start=period_start,
        period_end_excl=period_end_excl,
        months=months,
    )
    path = save_coffee_margin_reports(tables, path=output_path) if save else None
    return tables, path
