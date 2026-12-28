"""Report generation (profit, KPIs, welcome HTML).

KPIs de pantalla principal = VENTAS TOTALES del negocio (Fac_ExpenseRevenueXmonth.xlsx).
Reportes de cafe en grano (Profit_ByCoffeeBeans) se mantienen aparte.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config


BEAN_NAME_REPLACEMENTS = {
    "JCL": "Jaltenango",
    "Jaltenango": "Jaltenango",
    "Finca Las Chicharras": "Jaltenango",
    "Las Chicharras Jaltenango": "Jaltenango",
    "Chicharras, CHIAPAS": "Jaltenango",
    "CHIAPAS ": "Jaltenango",
    "CHI, Maragogype": "Maragogype Chiapas",
    "CHIAPAS, Maragogype": "Maragogype Chiapas",
    "Maragogype, Chicharras": "Maragogype Chiapas",
    "FEENL": "FEENL",
    "FCJML": "FCJML",
    "Mantoniebla": "Mantoniebla",
    "SC-212": "Marago F.Santa Cruz",
    "Prueba": "Pruebas de Perfilado",
    "Pocitos": "Pocitos",
    "Esperanza": "Esperanza-Adelitas",
    "CDML": "CDML",
    "EPGMN": "EPGMN",
    "SC-217": "F.Santa Cruz Typica y Bourbon Enmielado",
    "Resiliente": "Resiliente",
    "Varias Fincas": "Varias Fincas Familia Cadena",
    "El Rio": "El Rio",
    "Puebla": "Puebla L.Comunitario",
    "Oaxaca Brujufinca": "Oaxaca Brujufinca",
    "Tenanalco": "Tenanalco",
    "Ernesto Perez, Natural": "Ernesto Perez, Natural",
}

DEFAULT_BEANS_WITH_COST = [
    "Jaltenango",
    "Varias Fincas Familia Cadena",
    "Maragogype Chiapas",
    "Puebla L.Comunitario",
]


@dataclass
class KpiSnapshot:
    # kept for backward compatibility (not used by new total KPIs)
    updated_at: str
    source: str
    period_start: str | None
    period_end: str | None
    total_revenue: float
    total_kg: float
    total_orders_estimated: int
    avg_ticket: float
    gross_profit: float | None
    net_profit: float | None
    net_margin_pct: float | None


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_bean_name(name: object) -> object:
    if pd.isna(name):
        return name
    s = str(name)
    for needle, target in BEAN_NAME_REPLACEMENTS.items():
        if needle.lower() in s.lower():
            return target
    return s


def _normalize_col(name: object) -> str:
    s = str(name).strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"), ("\n", " "), ("�", ""), ("ã", "a")):
        s = s.replace(a, b)
    return " ".join(s.split())


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    norm = {_normalize_col(c): c for c in df.columns}
    for cand in candidates:
        k = _normalize_col(cand)
        if k in norm:
            return norm[k]
    for cand in candidates:
        k = _normalize_col(cand)
        for n, orig in norm.items():
            if k in n or n in k:
                return orig
    return None


def load_finance_monthly(path: Path | None = None) -> pd.DataFrame:
    """Load Fac_ExpenseRevenueXmonth and compute monthly totals.

    Reglas (confirmadas por usuario):
    - Ventas (ingresos) = suma de -Actual Expense donde Concepto inicia con 'Ingreso'.
    - Costos totales de operacion = suma de Actual Expense de filas que NO son Ingreso.
      (incluye gastos fijos, variables, inversiones, honorarios y otros rubros del archivo)
    - Utilidad bruta = Ventas - Gastos Variables.
    - Utilidad neta = Ventas - Costos totales de operacion.
    - % Margen neto = Utilidad neta / Ventas.
    """
    path = Path(path) if path else config.EXPENSE_REVENUE_XLSX
    if not path.exists():
        raise FileNotFoundError(f"No se encontro archivo de finanzas: {path}")
    df = pd.read_excel(path, sheet_name="ConsolidadoFinanzas")
    month_col = _find_col(df, ["Mes-A?o", "Mes-Ano", "Mes", "Date", "Fecha"])
    concept_col = _find_col(df, ["Concepto"])
    amount_col = _find_col(df, ["Actual Expense", "ActualExpense", "Monto", "Amount"])
    if not month_col or not concept_col or not amount_col:
        raise ValueError(
            f"Columnas esperadas no encontradas en {path.name}. Encontradas: {list(df.columns)}"
        )

    out = df[[month_col, concept_col, amount_col]].copy()
    out.columns = ["month", "concept", "actual_expense"]
    out["month"] = pd.to_datetime(out["month"], errors="coerce")
    out["actual_expense"] = pd.to_numeric(out["actual_expense"], errors="coerce").fillna(0)
    out = out.dropna(subset=["month"]).copy()
    out["concept_norm"] = out["concept"].astype(str).str.strip().str.lower()

    out["is_income"] = out["concept_norm"].str.startswith("ingreso")
    out["is_variable"] = out["concept_norm"].str.startswith("gastos variables")
    # Investments: concepts starting with "Inversion..." (accent/mojibake-safe)
    concept_norm_ascii = out["concept_norm"].map(_normalize_col)
    out["is_investment"] = concept_norm_ascii.str.startswith("inversion") | concept_norm_ascii.str.startswith("inversi")

    # Sales: incomes are stored as negative Actual Expense.
    out["sales"] = out.apply(lambda r: -r["actual_expense"] if r["is_income"] else 0.0, axis=1)
    out["variable_cost"] = out.apply(lambda r: r["actual_expense"] if r["is_variable"] else 0.0, axis=1)
    out["total_cost"] = out.apply(lambda r: r["actual_expense"] if not r["is_income"] else 0.0, axis=1)
    out["investment_cost"] = out.apply(lambda r: r["actual_expense"] if (r["is_investment"] and not r["is_income"]) else 0.0, axis=1)
    out["operating_cost"] = out["total_cost"] - out["investment_cost"]

    monthly = (
        out.groupby(pd.Grouper(key="month", freq="MS"), dropna=True)[["sales", "variable_cost", "total_cost", "investment_cost", "operating_cost"]]
        .sum()
        .reset_index()
    )
    monthly["gross_profit"] = monthly["sales"] - monthly["variable_cost"]
    monthly["net_profit"] = monthly["sales"] - monthly["total_cost"]
    monthly["operating_profit"] = monthly["sales"] - monthly["operating_cost"]
    monthly["net_margin_pct"] = monthly.apply(
        lambda r: (r["net_profit"] / r["sales"]) if r["sales"] else None, axis=1
    )
    monthly["operating_margin_pct"] = monthly.apply(
        lambda r: (r["operating_profit"] / r["sales"]) if r["sales"] else None, axis=1
    )
    monthly["year"] = monthly["month"].dt.year
    monthly["quarter"] = monthly["month"].dt.quarter
    monthly["year_quarter"] = monthly["year"].astype(str) + "-Q" + monthly["quarter"].astype(str)
    return monthly.sort_values("month").reset_index(drop=True)


def _pct_variation(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None:
        return None
    if previous == 0:
        return None
    return (current - previous) / abs(previous)


def _aggregate(period_df: pd.DataFrame) -> dict:
    sales = float(period_df["sales"].sum())
    gross = float(period_df["gross_profit"].sum())
    net = float(period_df["net_profit"].sum())
    op_profit = float(period_df["operating_profit"].sum()) if "operating_profit" in period_df.columns else (sales - float(period_df["operating_cost"].sum()))
    margin = (net / sales) if sales else None
    op_margin = (op_profit / sales) if sales else None
    return {
        "sales": sales,
        "gross_profit": gross,
        "net_profit": net,
        "net_margin_pct": margin,
        "operating_profit": op_profit,
        "operating_margin_pct": op_margin,
        "months": int(period_df["month"].nunique()),
    }


def compute_total_kpis(current_year: int = 2026, history_years: int = 5) -> dict:
    monthly = load_finance_monthly()
    years_back = [current_year - i for i in range(history_years, 0, -1)]
    years_all = years_back + [current_year]

    annual = []
    by_year = {}
    for y in years_all:
        d = monthly[monthly["year"] == y]
        row = {"year": y, **_aggregate(d)} if not d.empty else {
            "year": y, "sales": 0.0, "gross_profit": 0.0, "net_profit": 0.0, "net_margin_pct": None,
            "operating_profit": 0.0, "operating_margin_pct": None, "months": 0
        }
        annual.append(row)
        by_year[y] = row

    prev = by_year.get(current_year - 1, {})
    curr = by_year.get(current_year, {})
    annual_variation = {
        "sales_pct": _pct_variation(curr.get("sales"), prev.get("sales")),
        "gross_profit_pct": _pct_variation(curr.get("gross_profit"), prev.get("gross_profit")),
        "net_margin_pp": (
            (curr["net_margin_pct"] - prev["net_margin_pct"])
            if curr.get("net_margin_pct") is not None and prev.get("net_margin_pct") is not None
            else None
        ),
        "operating_margin_pp": (
            (curr["operating_margin_pct"] - prev["operating_margin_pct"])
            if curr.get("operating_margin_pct") is not None and prev.get("operating_margin_pct") is not None
            else None
        ),
        "vs_year": current_year - 1,
    }

    # Quarters for current year only.
    quarters = []
    curr_monthly = monthly[monthly["year"] == current_year]
    for q in [1, 2, 3, 4]:
        d = curr_monthly[curr_monthly["quarter"] == q]
        if d.empty:
            quarters.append({"quarter": f"{current_year}-Q{q}", "sales": None, "gross_profit": None, "net_profit": None, "net_margin_pct": None, "operating_margin_pct": None, "months": 0})
        else:
            quarters.append({"quarter": f"{current_year}-Q{q}", **_aggregate(d)})

    last_month = monthly["month"].max()
    return {
        "updated_at": _now_iso(),
        "source": f"Fac_ExpenseRevenueXmonth.xlsx ({config.EXPENSE_REVENUE_XLSX})",
        "data_through": last_month.date().isoformat() if pd.notna(last_month) else None,
        "current_year": current_year,
        "current": curr,
        "previous_year": prev,
        "annual_variation": annual_variation,
        "quarters_current_year": quarters,
        "annual_last_5_plus_current": annual,
        "notes": [
            "Ventas = suma de ingresos (Concepto inicia con 'Ingreso', signo invertido).",
            "Costos totales = suma de filas que NO son ingreso (incluye gastos fijos, variables, inversiones, honorarios y otros rubros del archivo).",
            "Utilidad bruta = Ventas - Gastos Variables.",
            "Utilidad neta = Ventas - Costos totales.",
            "Margen neto % = Utilidad neta / Ventas.",
            "Margen Operacion = (Ventas - Costos operativos) / Ventas; Costos operativos = todos los rubros NO ingreso menos Inversiones (Inversion - Equipos/mobiliario/otros, Inversion - Gasto en cursos/capacitacion/expo/fincas).",
            "Variacion anual comparada contra el anio anterior completo (solo anual, no trimestral).",
        ],
    }


# ---------------- Coffee-bean reports (separate) ----------------

def load_coffee_beans_sold() -> pd.DataFrame:
    if not config.COFFEE_BEANS_SOLD_PARQUET.exists():
        raise FileNotFoundError(
            "No existe coffee_beans_sold.parquet. Ejecute la preparacion de datos (opcion 1)."
        )
    df = pd.read_parquet(config.COFFEE_BEANS_SOLD_PARQUET)
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    return df


def load_bean_costs() -> tuple[dict[str, float], pd.DataFrame]:
    path = config.BEANS_BAGS_COSTS_XLSX
    if not path.exists():
        raise FileNotFoundError(f"No se encontro archivo de costos: {path}")
    costs = pd.read_excel(path, sheet_name="Sheet1")
    bean_cost_map: dict[str, float] = {}
    for _, row in costs[costs["Components"] != "Bag"].iterrows():
        comp = str(row["Components"]).strip()
        if comp in DEFAULT_BEANS_WITH_COST:
            bean_cost_map[comp] = float(row["Cost"])
    bag_cost_df = costs[costs["Components"] == "Bag"][["SizeKG", "Cost"]].drop_duplicates().sort_values("SizeKG")
    return bean_cost_map, bag_cost_df


def _bag_cost(size_kg: float, bag_sizes: list[float], bag_costs: list[float]) -> float:
    for sz, cost in zip(bag_sizes, bag_costs):
        if size_kg <= float(sz) + 1e-9:
            return float(cost)
    return float(bag_costs[-1])


def load_fix_costs() -> pd.DataFrame:
    path = config.FIX_COSTS_XLSX
    if not path.exists():
        return pd.DataFrame(columns=["YearMonth", "FixedCost"])
    fx = pd.read_excel(path)
    if "Date" in fx.columns and "Amount" in fx.columns:
        out = fx[["Date", "Amount"]].copy()
    elif "YearMonth" in fx.columns and "FixedCost" in fx.columns:
        return fx[["YearMonth", "FixedCost"]].copy()
    else:
        raise ValueError(f"Formato no reconocido en costos fijos: {list(fx.columns)}")
    out["Date"] = pd.to_datetime(out["Date"], errors="coerce")
    out["YearMonth"] = out["Date"].dt.to_period("M").dt.to_timestamp()
    out = out.rename(columns={"Amount": "FixedCost"})
    return out[["YearMonth", "FixedCost"]]


def compute_profit_reports(as_of: pd.Timestamp | None = None) -> dict[str, pd.DataFrame]:
    df = load_coffee_beans_sold()
    bean_cost_map, bag_cost_df = load_bean_costs()
    fix_costs = load_fix_costs()

    df = df.copy()
    df["Beans"] = df["beans"].apply(_normalize_bean_name)
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"])

    max_date = df["Date"].max()
    last_day = pd.Timestamp(max_date.year, max_date.month, 1) + pd.offsets.MonthEnd(1)
    if max_date < last_day:
        cutoff = pd.Timestamp(max_date.year, max_date.month, 1)
        df = df[df["Date"] < cutoff].copy()

    df = df[df["Date"] >= pd.Timestamp("2026-03-01")].copy()
    df["YearMonth"] = df["Date"].dt.to_period("M").dt.to_timestamp()

    bag_sizes = bag_cost_df["SizeKG"].astype(float).tolist()
    bag_cost_values = bag_cost_df["Cost"].astype(float).tolist()

    known = df[df["Beans"].isin(bean_cost_map.keys())].copy()
    known["bean_cost_per_kg"] = known["Beans"].map(bean_cost_map)
    known["bag_cost_per_bag"] = known["size_numeric_kg"].astype(float).apply(
        lambda s: _bag_cost(s, bag_sizes, bag_cost_values)
    )
    known["bean_cost"] = known["kg_sold"] * known["bean_cost_per_kg"]
    known["bag_cost"] = known["Quantity"] * known["bag_cost_per_bag"]
    known["total_cost"] = known["bean_cost"] + known["bag_cost"]
    known["profit"] = known["Amount"] - known["total_cost"]

    agg_bean = known.groupby(["YearMonth", "Beans"], as_index=False).agg(
        TotalRevenue=("Amount", "sum"),
        TotalProfit=("profit", "sum"),
        TotalKG=("kg_sold", "sum"),
    )
    total_kg_month = df.groupby("YearMonth", as_index=False)["kg_sold"].sum().rename(columns={"kg_sold": "TotalKG_all"})
    agg_bean = agg_bean.merge(total_kg_month, on="YearMonth", how="left")
    agg_bean = agg_bean.merge(fix_costs, on="YearMonth", how="left")
    agg_bean["FixedCost"] = agg_bean["FixedCost"].fillna(0)
    agg_bean["TotalKG_all"] = agg_bean["TotalKG_all"].fillna(agg_bean["TotalKG"])
    agg_bean["FixedCostAllocation"] = (agg_bean["TotalKG"] / agg_bean["TotalKG_all"]) * agg_bean["FixedCost"]
    agg_bean["TotalProfit"] = agg_bean["TotalProfit"] - agg_bean["FixedCostAllocation"]
    agg_bean["Profit_by_kg"] = agg_bean["TotalProfit"] / agg_bean["TotalKG"]
    avg_rev_per_kg = agg_bean["TotalRevenue"] / agg_bean["TotalKG"]
    agg_bean["PercentageByKg"] = agg_bean["Profit_by_kg"] / avg_rev_per_kg
    agg_bean["Percentage"] = agg_bean["TotalProfit"] / agg_bean["TotalRevenue"]
    output_bean = (
        agg_bean.rename(columns={"YearMonth": "monthly date", "Beans": "CoffeeBean"})
        [["monthly date", "CoffeeBean", "Profit_by_kg", "PercentageByKg", "TotalProfit", "Percentage"]]
        .sort_values(["monthly date", "CoffeeBean"])
        .reset_index(drop=True)
    )

    agg_month = known.groupby("YearMonth", as_index=False).agg(
        TotalRevenue=("Amount", "sum"),
        TotalProfit=("profit", "sum"),
        TotalKG=("kg_sold", "sum"),
    )
    agg_month = agg_month.merge(fix_costs, on="YearMonth", how="left")
    agg_month["FixedCost"] = agg_month["FixedCost"].fillna(0)
    agg_month["NetProfit"] = agg_month["TotalProfit"] - agg_month["FixedCost"]
    agg_month["ProfitKG"] = agg_month["TotalProfit"] / agg_month["TotalKG"]
    agg_month["NetProfitKG"] = agg_month["NetProfit"] / agg_month["TotalKG"]
    rev_per_kg = agg_month["TotalRevenue"] / agg_month["TotalKG"]
    agg_month["GrossPertgeByKg"] = agg_month["ProfitKG"] / rev_per_kg
    agg_month["NetPertgeByKg"] = agg_month["NetProfitKG"] / rev_per_kg
    agg_month["GrossPercentage"] = agg_month["TotalProfit"] / agg_month["TotalRevenue"]
    agg_month["NetPercentage"] = agg_month["NetProfit"] / agg_month["TotalRevenue"]
    agg_month = agg_month.rename(columns={"YearMonth": "Date"})
    agg_month["CoffeeBean"] = "All Beans"
    output_month = agg_month[
        ["Date","CoffeeBean","TotalProfit","ProfitKG","GrossPertgeByKg","GrossPercentage","NetProfit","NetProfitKG","NetPertgeByKg","NetPercentage","TotalRevenue","TotalKG"]
    ].sort_values("Date").reset_index(drop=True)
    return {"by_bean": output_bean, "by_month": output_month}


def save_profit_reports(reports: dict[str, pd.DataFrame]) -> dict[str, Path]:
    config.ensure_dirs()
    by_bean_path = config.REPORTS_DIR / "Profit_ByCoffeeBeans.xlsx"
    by_month_path = config.REPORTS_DIR / "CoffeeBeansMonthlyProfit.xlsx"
    reports["by_bean"].to_excel(by_bean_path, sheet_name="ByBean", index=False)
    reports["by_month"].to_excel(by_month_path, sheet_name="Monthly", index=False)
    return {"by_bean": by_bean_path, "by_month": by_month_path}


# ---------------- KPI snapshot / welcome page ----------------

def compute_current_month_sales_db() -> dict | None:
    """Ongoing current-month sales from OrderFlow DB (read-only). Not part of closed ledger."""
    if not config.orderflow_db_configured():
        return None
    try:
        from .db import read_sql
    except Exception:
        return None
    try:
        df = read_sql(
            """
            SELECT
                date_trunc('month', current_date)::date AS month_start,
                COALESCE(SUM(total) FILTER (WHERE status <> 'cancelado'), 0) AS sales,
                COUNT(*) FILTER (WHERE status <> 'cancelado') AS orders,
                MAX(created_at)::date AS data_through
            FROM orders
            WHERE created_at >= date_trunc('month', current_date)
              AND status <> 'cancelado'
            """
        )
    except Exception:
        return None
    if df.empty:
        return None
    row = df.iloc[0]
    month_start = pd.to_datetime(row["month_start"], errors="coerce")
    data_through = pd.to_datetime(row["data_through"], errors="coerce")
    return {
        "month_start": month_start.date().isoformat() if pd.notna(month_start) else None,
        "month_label": month_start.strftime("%Y-%m") if pd.notna(month_start) else None,
        "sales": float(row["sales"] or 0),
        "orders": int(row["orders"] or 0),
        "data_through": data_through.date().isoformat() if pd.notna(data_through) else None,
        "source": "OrderFlow DB (solo lectura, no canceladas)",
        "note": "Venta en curso (sin cierre contable); no reemplaza KPIs de Fac_ExpenseRevenueXmonth.xlsx.",
    }


def compute_kpis() -> dict:
    """KPIs principales: ventas totales del negocio (no cafe)."""
    out = compute_total_kpis(current_year=2026, history_years=5)
    out["ongoing_month_sales"] = compute_current_month_sales_db()
    return out


def save_kpi_snapshot(snapshot: dict) -> Path:
    config.ensure_dirs()
    config.KPI_SNAPSHOT_JSON.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return config.KPI_SNAPSHOT_JSON


def _fmt_money(v: float | None) -> str:
    if v is None:
        return "n/d"
    return f"${v:,.0f}"


def _fmt_pct(v: float | None) -> str:
    if v is None:
        return "n/d"
    return f"{v * 100:,.2f}%"


def _fmt_var(v: float | None, is_pp: bool = False) -> str:
    if v is None:
        return "n/d"
    sign = "+" if v > 0 else ""
    if is_pp:
        return f"{sign}{v * 100:,.2f} pp"
    return f"{sign}{v * 100:,.2f}%"


def _var_class(v: float | None) -> str:
    if v is None:
        return "muted"
    if v > 0:
        return "pos"
    if v < 0:
        return "neg"
    return "muted"


def render_welcome_html(snapshot: dict) -> Path:
    config.ensure_dirs()
    curr = snapshot.get("current", {})
    prev = snapshot.get("previous_year", {})
    var = snapshot.get("annual_variation", {})
    quarters = snapshot.get("quarters_current_year", [])
    annual = snapshot.get("annual_last_5_plus_current", [])
    year = snapshot.get("current_year", 2026)
    vs_year = var.get("vs_year", year - 1)

    def esc(s: object) -> str:
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def card(label: str, value: str, variation: str = "", vcls: str = "muted") -> str:
        var_html = f'<div class="var {vcls}">{esc(variation)}</div>' if variation else ""
        return f'''<div class="card"><div class="label">{esc(label)}</div><div class="value">{esc(value)}</div>{var_html}</div>'''

    current_cards = "".join([
        card(f"Ventas acumuladas {year}", _fmt_money(curr.get("sales")), f"vs {vs_year}: {_fmt_var(var.get('sales_pct'))}", _var_class(var.get("sales_pct"))),
        card(f"Utilidad bruta acumulada {year}", _fmt_money(curr.get("gross_profit")), f"vs {vs_year}: {_fmt_var(var.get('gross_profit_pct'))}", _var_class(var.get("gross_profit_pct"))),
        card(f"Margen neto {year}", _fmt_pct(curr.get("net_margin_pct")), f"vs {vs_year}: {_fmt_var(var.get('net_margin_pp'), is_pp=True)}", _var_class(var.get("net_margin_pp"))),
        card("Margen Operacion", _fmt_pct(curr.get("operating_margin_pct")), f"vs {vs_year}: {_fmt_var(var.get('operating_margin_pp'), is_pp=True)}", _var_class(var.get("operating_margin_pp"))),
        card(f"Utilidad neta {year}", _fmt_money(curr.get("net_profit")), "", "muted"),
    ])

    q_rows = ""
    for q in quarters:
        q_rows += f"<tr><td>{esc(q['quarter'])}</td><td>{esc(_fmt_money(q.get('sales')))}</td><td>{esc(_fmt_money(q.get('gross_profit')))}</td><td>{esc(_fmt_pct(q.get('net_margin_pct')))}</td><td>{esc(_fmt_money(q.get('net_profit')))}</td><td>{q.get('months',0)}</td></tr>"

    a_rows = ""
    for row in annual:
        a_rows += f"<tr><td>{row['year']}</td><td>{esc(_fmt_money(row.get('sales')))}</td><td>{esc(_fmt_money(row.get('gross_profit')))}</td><td>{esc(_fmt_pct(row.get('net_margin_pct')))}</td><td>{esc(_fmt_pct(row.get('operating_margin_pct')))}</td><td>{esc(_fmt_money(row.get('net_profit')))}</td><td>{row.get('months',0)}</td></tr>"

    notes = "".join(f"<li>{esc(n)}</li>" for n in snapshot.get("notes", []))
    ongoing = snapshot.get("ongoing_month_sales") or {}
    ongoing_card = ""
    if ongoing.get("month_label"):
        ongoing_card = (
            '<h2>Ventas en curso (OrderFlow DB)</h2><div class="grid">'
            + card(
                f"Ventas {ongoing.get('month_label')} (en curso)",
                _fmt_money(ongoing.get("sales")),
                f"Pedidos no cancelados: {ongoing.get('orders', 0)} | hasta {ongoing.get('data_through', 'n/d')}",
                "muted",
            )
            + '</div><div class="muted">Dato operativo sin cierre contable. No reemplaza los KPIs financieros del archivo Fac_ExpenseRevenueXmonth.xlsx.</div>'
        )

    html = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>OrderFlow Analytics - KPIs</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; background:#f6f7f9; color:#222; }}
    h1 {{ margin-bottom: 4px; }} h2 {{ margin-top: 28px; }}
    .muted {{ color:#666; font-size: 13px; }}
    .grid {{ display:grid; grid-template-columns: repeat(auto-fit,minmax(240px,1fr)); gap:12px; margin:16px 0; }}
    .card {{ background:white; border-radius:10px; padding:16px; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
    .label {{ font-size:12px; color:#666; text-transform:uppercase; letter-spacing:.3px; }}
    .value {{ font-size:28px; font-weight:700; margin-top:6px; }}
    .var {{ margin-top:8px; font-size:13px; font-weight:600; }}
    .pos {{ color:#1a7f37; }} .neg {{ color:#c62828; }}
    table {{ border-collapse: collapse; width:100%; background:white; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
    th, td {{ padding:10px 12px; border-bottom:1px solid #eee; text-align:right; }}
    th {{ background:#fafafa; text-align:right; font-size:12px; color:#555; }}
    td:first-child, th:first-child {{ text-align:left; }}
    ul {{ color:#555; font-size:13px; }}
    .pill {{ display:inline-block; background:#eef3ff; color:#2a4a8a; padding:4px 10px; border-radius:999px; font-size:12px; margin-right:6px; }}
  </style>
</head>
<body>
  <h1>OrderFlow Analytics - Apapacho</h1>
  <div class="muted">Actualizado: {esc(snapshot.get('updated_at',''))}</div>
  <div class="muted">Fuente: {esc(snapshot.get('source',''))}</div>
  <div class="muted">Datos hasta: {esc(str(snapshot.get('data_through','')))} &nbsp; <span class="pill">KPIs de ventas totales del negocio</span><span class="pill">Cafe en grano: reporte aparte</span></div>

  <h2>Año actual ({year}) - acumulado</h2>
  <div class="grid">{current_cards}</div>
  <div class="muted">Variacion anual comparada contra {vs_year} (solo anual, no trimestral).</div>

  {ongoing_card}

  <h2>Trimestres {year} (solo año actual)</h2>
  <table>
    <thead><tr><th>Trimestre</th><th>Ventas</th><th>Utilidad bruta</th><th>Margen neto %</th><th>Utilidad neta</th><th>Meses con datos</th></tr></thead>
    <tbody>{q_rows}</tbody>
  </table>

  <h2>Historico anual (ultimos 5 años + actual)</h2>
  <table>
    <thead><tr><th>Año</th><th>Ventas</th><th>Utilidad bruta</th><th>Margen neto %</th><th>Margen Operacion %</th><th>Utilidad neta</th><th>Meses con datos</th></tr></thead>
    <tbody>{a_rows}</tbody>
  </table>

  <h2>Notas</h2>
  <ul>{notes}</ul>
  <p class="muted">Generado por analytics_menu.py (Python puro, sin servidor). Los reportes de cafe en grano se generan en la opcion 2.</p>
</body>
</html>"""
    config.WELCOME_HTML.write_text(html, encoding="utf-8")
    return config.WELCOME_HTML
