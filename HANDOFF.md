# OrderFlow Analytics — Handoff (2026-12-28)

## Boot
Follow `C:\Users\marce\AGENTS.md` → `Opencode_Shared\Opencode_PROJECTS_INDEX.md` (OrderFlow Analytics row) → `Opencode_Shared\AGENTS.md` → `Opencode_Shared\TEAMWORK_AGREEMENT.md`. This file is the project handoff. No separate `AGENTS.md`/`STATE.md` in this repo.

## Where things stand
- **Repo:** `C:\Users\marce\OneDrive\Documents\MyDocs\AI_Python_ML_BI\MyProgramsWorkspace\PyDataScience\OrderFlowAnalytics`
- **GitHub:** `https://github.com/mlchallu/orderflow-analytics` (`origin/main`), commit `cef10e6` pushed.
- **Working tree:** clean. This `HANDOFF.md` is the only local change (commit locally; **no push** per owner).
- **Runtime:** `C:\ProgramData\miniconda3\envs\DScienceEnv\python.exe` (Py 3.11.16; pandas, pyarrow, openpyxl, plotly, sklearn, statsmodels, psycopg2-binary, sqlalchemy installed). `nixtlats`/TimeGPT **discarded**.
- **Launch:** double-click `Ejecutar_OrderFlow_Analytics.bat` → Spanish ASCII-safe menu (so Windows console never shows `?`).
- **User guide:** `Guia_OrderFlow_Analytics.docx` (how to run, where to drop the POS export, `.env` overrides).

## Implemented (pure Python, no notebooks required)
| File | Role |
|---|---|
| `analytics_menu.py` | Menu: `[1]` incremental POS, `[1b]` bootstrap/full rebuild, `[2]` coffee-bean reports, `[3]` forecast placeholder, `[4]` KPIs + `output/welcome.html` |
| `analytics/config.py` | Paths + optional `.env`; incremental POS default = `C:\Users\marce\OneDrive\Aventura\00datosOperacionAnalisis\0staging\POS_Nuevos_Registros.xlsx`; full history = `...\4analysis\00VentasRecibosItems4analysisREADY.xlsx`; OrderFlow DB vars optional |
| `analytics/prepare.py` | ApaBI_010-style POS cleansing; SHA1 line key `#rec+Fecha+Hora+Producto+Variante+Q+pre+des` (+ `source_system`); idempotent Parquet master `data_cache/pos_clean_master.parquet` + ingest log; accepts both historical (`DetalleXrecibo`) and PayPal `Raw-Data-Report` headers/sheets |
| `analytics/coffee_beans.py` | ApaBI_014 bar beans + ApaBI_041 pedidos cleaning/union → `data_cache/coffee_beans_sold.parquet` with `source_system` |
| `analytics/reports.py` | **Total-sales KPIs** (see rules below) + separate coffee-bean profit reports (`Profit_ByCoffeeBeans.xlsx`, `CoffeeBeansMonthlyProfit.xlsx`) |
| `analytics/db.py` | Read-only OrderFlow SQL **placeholder** (`fetch_pedidos_orders` schema is TODO — local repo is reference copy only) |
| `.env.example`, `.gitignore` | Config template; excludes `.env`, `data_cache/`, `input/`, `output/`, `__pycache__` |

**Verified baselines:** POS master 112,950 rows (2018-08-03 → 2026-11-30, 0 dup keys); incremental test on Nov-2026 raw report added 1,555 rows, second run +0; `CoffeeBeansSold` 31,786 rows; KPI data through 2026-11-01.

## Confirmed KPI rules (do not re-ask)
**Source (read every run, month by month):** `C:\Users\marce\OneDrive\Aventura\00datosOperacionAnalisis\4analysis\Fac_ExpenseRevenueXmonth.xlsx`, sheet `ConsolidadoFinanzas` (`Mes-Año` header mojibake-tolerant, `Concepto`, `Actual Expense`).
- **Ventas** = sum of `-Actual Expense` where `Concepto` starts with `Ingreso` (incomes are negative).
- **Costos totales de operación** = sum of `Actual Expense` of **all non-Ingreso rows** (fijos, variables, inversiones, honorarios, ahorros, etc.).
- **Utilidad bruta** = Ventas - Gastos Variables (`Concepto` starts with `Gastos Variables`).
- **Utilidad neta** = Ventas - Costos totales de operación; **Margen neto %** = Utilidad neta / Ventas.
- **Margen Operacion** (approved 2026-12-28) = `(Ventas - Costos operativos) / Ventas`, where Costos operativos = all non-Ingreso costs **minus Inversiones** (`Inversión - Equipos/mobiliario/otros`, `Inversión - Gasto en cursos/capacitación/expo/fincas`).
- **Presentation order:** (a) current year **2026** cumulative cards: Ventas acumuladas, Utilidad bruta acumulada, Margen neto, **Margen Operacion**, Utilidad neta; each of the 3 main + Margen Operacion shows **annual % variation vs 2025** (margin in pp, annual only, no quarterly variation); (b) **quarters of 2026 only** (Q1–Q4, same columns, no variation); (c) **annual history 2021–2025 + 2026** (same annual KPIs incl. `Margen Operacion %`, no quarters). Label scope on page: total business sales; coffee beans = separate group/report.
- **UI accents:** menu/BAT = ASCII only; `welcome.html` = UTF-8; Word guide = ASCII-safe.

Verified 2026 (11 months): Ventas $10,825,736 | Utilidad bruta $4,945,835 | Utilidad neta $1,490,676 | Margen neto 13.77% | Margen Operacion 16.13% (+1.20 pp vs 2025).

## Next evolution (order agreed)
1. **OrderFlow DB for Analytics** — owner downloaded `C:\Users\marce\orderflow-analytics\orders_app_latest.dump` (1.26 MB, `latest_dump_name.txt` = `20261228_100059`). Restore to a **local read-only PostgreSQL analytics DB** (no prod credentials needed, do not touch prod). Inspect real schema, update `analytics/db.py` and replace legacy `PedidosClientes.xlsx` extraction (ApaBI_030/041 replacement).
2. **Coffee-bean sales KPI group** (separate from total-sales KPIs) — design + implement on `coffee_beans_sold.parquet` with `source_system` tags (POS manual / OrderFlow).
3. **Deferred:** forecasting cells (menu `[3]` placeholder; nixtlats discarded), remaining 014 monthly/top-product exports, `ApaBI_052` segmentation (co-design separately).

## Locked vs open
| Locked | Open / parked (max 3) |
|---|---|
| Pure-Python menu + `welcome.html`; DScienceEnv; Parquet master; incremental new-only exports; line key + `source_system`; full rebuild option | 1. Local Postgres restore target name/port for the dump |
| KPI formulas above, 2026 + 2021–2025, quarters 2026 only, annual variation only, Margen Operacion excludes investments | 2. V2 steering (self-service? prod/staging operators) — out of scope here |
| OrderFlow = canonical ledger; Zettle & WooCommerce = connected channels (hub-and-spoke, no direct link) | 3. Counter inventory convergence (push replica vs nightly reconcile) — V2 scope |
| Owner downloaded DB dump; **no prod DB access required** for next step | |

**Guardrails:** never ask about UAT (closed); local `orderflow` repo is reference-only (live has evolutions); do not commit/push/deploy without explicit OK; no secrets in git/chat; `.env` stays local.

## Suggested first prompt for the next session
> Read `Opencode_Shared/AGENTS.md` boot order and `OrderFlowAnalytics/HANDOFF.md`. Continue OrderFlow Analytics evolution step 1: inspect and restore the local dump `C:\Users\marce\orderflow-analytics\orders_app_latest.dump` into a local read-only PostgreSQL analytics database (do not touch prod), verify its schema, then propose (plan first, no code yet) how `analytics/db.py` should replace the legacy `PedidosClientes.xlsx` extraction and how `source_system` tagging should work in `coffee_beans_sold.parquet`. Keep total-sales KPI rules from HANDOFF unchanged. No commit/push without my OK.
