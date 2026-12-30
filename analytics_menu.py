"""OrderFlow Analytics - menu principal (Python puro).

Ejecutar con el interprete de DScienceEnv:
  C:\ProgramData\miniconda3\envs\DScienceEnv\python.exe analytics_menu.py

Opciones:
  1) Preparar datos POS (incremental, solo registros nuevos)
  1b) Bootstrap/reconstruccion completa desde exportacion historica
  2) Generar reportes basicos
  2b) Margen cafe 12 meses completos por linea (OrderFlow DB: grano + bolsa)
  3) Pronosticos (placeholder)
  4) Actualizar/abrir pagina KPI de bienvenida
"""

from __future__ import annotations

import traceback
import webbrowser

from analytics import config
from analytics.coffee_beans import build_coffee_beans_sold, load_pedidos_from_excel
from analytics.prepare import load_pos_master, prepare_pos_master
from analytics.reports import compute_kpis, compute_profit_reports, render_welcome_html, save_kpi_snapshot, save_profit_reports


def _pause() -> None:
    input("\nPresiona Enter para continuar...")


def _print_header() -> None:
    config.ensure_dirs()
    print("=" * 72)
    print("OrderFlow Analytics - Apapacho")
    print("Fuente: exportacion PayPal POS (manual, solo lectura local) + pedidos/OrderFlow")
    print("Entorno recomendado: DScienceEnv")
    print("=" * 72)


def action_prepare_incremental() -> None:
    print("\n[1] Preparacion incremental (solo registros nuevos)")
    print(f"Archivo de entrada: {config.POS_NEW_EXPORT_XLSX}")
    result = prepare_pos_master(mode="incremental", source_path=config.POS_NEW_EXPORT_XLSX)
    print(f"OK. Filas nuevas agregadas: {result.new_rows}. Total master: {result.master_rows}.")
    _build_coffee_master()


def action_bootstrap() -> None:
    print("\n[1b] Bootstrap / reconstruccion completa")
    print(f"Archivo historico: {config.POS_FULL_HISTORY_XLSX}")
    confirm = input("Esto reconstruye el master POS. Escribe SI para continuar: ").strip().upper()
    if confirm != "SI":
        print("Cancelado.")
        return
    result = prepare_pos_master(mode="bootstrap", source_path=config.POS_FULL_HISTORY_XLSX)
    print(f"OK. Master reconstruido. Filas: {result.master_rows}.")
    _build_coffee_master()


def _build_coffee_master() -> None:
    pos_master = load_pos_master()
    pedidos = None
    # OrderFlow DB is the canonical pedidos source. Legacy PedidosClientes.xlsx (Pedi2)
    # is only a fallback if the DB is unavailable, and is never unioned with it.
    if config.orderflow_db_configured():
        try:
            from analytics.coffee_beans import ORDERFLOW_SOURCE, clean_pedidos
            from analytics.db import fetch_pedidos_orders

            print("Cargando pedidos desde OrderFlow DB (solo lectura)...")
            raw = fetch_pedidos_orders()
            pedidos = clean_pedidos(raw, source_system=ORDERFLOW_SOURCE)
        except Exception as exc:
            print(f"AVISO: no se pudo leer OrderFlow DB ({exc}). Se usara archivo legacy de pedidos.")
    if pedidos is None and config.PEDIDOS_XLSX.exists():
        print(f"AVISO: usando fallback legacy PedidosClientes.xlsx (solo pedidos Pedi2): {config.PEDIDOS_XLSX}")
        pedidos = load_pedidos_from_excel(config.PEDIDOS_XLSX)
    elif pedidos is None:
        print("AVISO: no hay pedidos disponibles (ni DB OrderFlow ni PedidosClientes.xlsx). Se usara solo POS.")
    beans = build_coffee_beans_sold(pos_master=pos_master, pedidos=pedidos, save=True)
    print(f"CoffeeBeansSold master generado: {len(beans)} filas -> {config.COFFEE_BEANS_SOLD_PARQUET}")
    if "source_system" in beans.columns:
        for tag, count in beans.groupby("source_system").size().items():
            print(f"  - {tag}: {count} filas")


def action_reports() -> None:
    print("\n[2] Generando reportes basicos...")
    reports = compute_profit_reports()
    paths = save_profit_reports(reports)
    for name, path in paths.items():
        print(f"- {name}: {path}")
    snapshot = compute_kpis()
    save_kpi_snapshot(snapshot)
    html = render_welcome_html(snapshot)
    print(f"KPIs actualizados: {config.KPI_SNAPSHOT_JSON}")
    print(f"Pagina de bienvenida: {html}")


def action_coffee_margin_12m() -> None:
    from analytics.coffee_margin import run_coffee_margin_report

    print("\n[2b] Margen cafe en grano: ultimos 12 meses completos (por linea de pedido)")
    if not config.orderflow_db_configured():
        print("ERROR: OrderFlow DB no configurada en .env (se requiere para costos de caja y bolsas Insumos).")
        return
    print("Leyendo OrderFlow DB (solo lectura): lineas de cafe, costos caja y bolsas Insumos...")
    tables, path = run_coffee_margin_report(months=12, save=True)
    det = tables["DetalleLineas"]
    res = tables["Resumen"].set_index("Indicador")["Valor"]
    meses_df = tables["ResumenMensual"]
    p0 = meses_df.iloc[0]["Mes"]
    p1 = meses_df.iloc[-2]["Mes"] if len(meses_df) >= 2 else p0
    print(f"Periodo: {p0} a {p1} (12 meses completos; mes en curso excluido)")
    print(f"Lineas cafe: {len(det):,} | Kg: {res['Kg de cafe vendidos']:,.2f} | Venta neta total: ${res['Venta neta total (MXN)']:,.2f}")
    print(f"Con costo completo: {int(res['Lineas con costo completo (SI)']):,} lineas ({res['% de kg con costo']*100:.2f}% de kg, {res['% de venta con costo']*100:.2f}% de venta)")
    print(f"Margen bruto (sobre lineas con costo): ${res['Margen bruto (MXN)']:,.2f} ({res['Margen bruto % (sobre VentaConCosto)']*100:.2f}%)")
    print(f"Sin costo de grano (N/D): {int(res['Lineas sin costo de grano (N/D)']):,} lineas, venta ${res['Venta neta sin costo de grano (MXN)']:,.2f}")
    print(f"Excel generado: {path}")


def action_forecast() -> None:
    print("\n[3] Pronosticos")
    print("Aun no implementado en esta primera iteracion.")
    print("Se migraran los modelos de pronostico despues de estabilizar preparacion + reportes.")


def action_welcome() -> None:
    print("\n[4] Actualizando KPIs y abriendo pagina de bienvenida...")
    snapshot = compute_kpis()
    save_kpi_snapshot(snapshot)
    html = render_welcome_html(snapshot)
    updated_at = snapshot.get("updated_at", "") if isinstance(snapshot, dict) else getattr(snapshot, "updated_at", "")
    print(f"Datos actualizados: {updated_at}")
    print(f"Pagina: {html}")
    webbrowser.open(html.as_uri())


def main() -> None:
    actions = {
        "1": action_prepare_incremental,
        "1B": action_bootstrap,
        "2": action_reports,
        "2B": action_coffee_margin_12m,
        "3": action_forecast,
        "4": action_welcome,
    }
    while True:
        _print_header()
        print("Menu:")
        print("  [1]  Preparar datos (incremental: solo registros nuevos)")
        print("  [1b] Bootstrap/reconstruccion completa (lee historico completo)")
        print("  [2]  Reportes basicos (utilidad por cafe/mes)")
        print("  [2b] Margen cafe 12 meses completos por linea (OrderFlow DB: grano + bolsa)")
        print("  [3]  Pronosticos")
        print("  [4]  Actualizar y abrir KPIs (welcome.html)")
        print("  [0]  Salir")
        choice = input("Opcion: ").strip().upper()
        if choice == "0":
            print("Saliendo.")
            return
        action = actions.get(choice)
        if not action:
            print("Opcion no valida.")
            _pause()
            continue
        try:
            action()
        except Exception:
            print("\nERROR durante la ejecucion:")
            traceback.print_exc()
        _pause()


if __name__ == "__main__":
    main()
