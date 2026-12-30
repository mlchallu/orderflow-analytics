# OrderFlow Analytics — Handoff (2026-12-28)

## Boot
Follow `C:\Users\marce\AGENTS.md` → `Opencode_Shared\Opencode_PROJECTS_INDEX.md` (OrderFlow Analytics row) → `Opencode_Shared\AGENTS.md` → `Opencode_Shared\TEAMWORK_AGREEMENT.md`. This file is the project handoff. No separate `AGENTS.md`/`STATE.md` in this repo.

## Where things stand
- **Repo:** `C:\Users\marce\OneDrive\Documents\MyDocs\AI_Python_ML_BI\MyProgramsWorkspace\PyDataScience\OrderFlowAnalytics`
- **GitHub:** `https://github.com/mlchallu/orderflow-analytics` — `main` pushed to `origin/main` on 2026-12-28 with owner OK (includes step-1 commit and prior HANDOFF commit `991225e`).
- **Working tree:** clean after commit/push. Local `.env` and rebuilt `data_cache/*.parquet` stay local (gitignored).
- **Runtime:** `C:\ProgramData\miniconda3\envs\DScienceEnv\python.exe` (Py 3.11.16; pandas, pyarrow, openpyxl, plotly, sklearn, statsmodels, psycopg2-binary, sqlalchemy installed). `nixtlats`/TimeGPT **discarded**.
- **Launch:** double-click `Ejecutar_OrderFlow_Analytics.bat` → Spanish ASCII-safe menu (so Windows console never shows `?`).
- **User guide:** `Guia_OrderFlow_Analytics.docx` (how to run, where to drop the POS export, `.env` overrides).

## Implemented (pure Python, no notebooks required)
| File | Role |
|---|---|
| `analytics_menu.py` | Menu: `[1]` incremental POS, `[1b]` bootstrap/full rebuild, `[2]` coffee-bean reports, `[2b]` per-line coffee margin 12 complete months (OrderFlow DB), `[3]` forecast placeholder, `[4]` KPIs + `output/welcome.html` |
| `analytics/config.py` | Paths + optional `.env`; incremental POS default = `C:\Users\marce\OneDrive\Aventura\00datosOperacionAnalisis\0staging\POS_Nuevos_Registros.xlsx`; full history = `...\4analysis\00VentasRecibosItems4analysisREADY.xlsx`; OrderFlow DB vars optional |
| `analytics/prepare.py` | ApaBI_010-style POS cleansing; SHA1 line key `#rec+Fecha+Hora+Producto+Variante+Q+pre+des` (+ `source_system`); idempotent Parquet master `data_cache/pos_clean_master.parquet` + ingest log; accepts both historical (`DetalleXrecibo`) and PayPal `Raw-Data-Report` headers/sheets |
| `analytics/coffee_beans.py` | ApaBI_014 bar beans (`paypal_pos_manual`) + OrderFlow DB coffee lines (`orderflow`, filtered by catalog `is_coffee` + variant `weight_kg`/size attr) → atomic `data_cache/coffee_beans_sold.parquet`. Refuses to mix `orderflow` + `pedi2_legacy`. |
| `analytics/reports.py` | **Total-sales KPIs** (see rules below — untouched) + separate coffee-bean profit reports (`Profit_ByCoffeeBeans.xlsx`, `CoffeeBeansMonthlyProfit.xlsx`) |
| `analytics/db.py` | Read-only OrderFlow SQL against local replica: `get_engine` (URL-encoded, read-only session + statement timeout, localhost-only guard unless `ORDERFLOW_ALLOW_REMOTE_DB=1`), `read_sql` (`SET TRANSACTION READ ONLY`), `fetch_pedidos_orders` + `fetch_coffee_order_lines` / `fetch_caja_variant_costs` / `fetch_insumo_bag_variants` (for `[2b]`). |
| `analytics/coffee_margin.py`, `tests/test_coffee_margin.py` | `[2b]` per-line coffee sale price, bean cost and bag/box cost over last 12 complete months from OrderFlow DB → `output/reports/CoffeeMargins_12m.xlsx`. Pure builder unit-tested (`unittest`, 9 tests). |
| `.env.example`, `.gitignore` | Config template; excludes `.env`, `data_cache/`, `input/`, `output/`, `__pycache__` |

**Verified baselines:** POS master 112,950 rows (2018-08-03 → 2026-11-30, 0 dup keys); incremental test on Nov-2026 raw report added 1,555 rows, second run +0; `CoffeeBeansSold` now **30,656 rows** (`paypal_pos_manual` 15,401 + `orderflow` 15,255, 0 dup keys); total-sales KPI data through 2026-11-01 (baseline unchanged, verified below).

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

## Step 1 DONE (2026-12-28) — OrderFlow DB replaces PedidosClientes.xlsx (owner approved & executed)
- **Local DB:** `orders_app_analytics` on `localhost:5432` already held exact dump content (`orders_app_latest.dump`, 51 tables, 0 row/tuple diffs; max `orders.created_at` = **2026-12-24 11:17:22**). No re-restore run. Prod and local `orders_app`/`orderapp` untouched.
- **Read-only enforced & tested:** role `orderflow_analytics_ro` (`NOSUPERUSER`, `SELECT` on `public` only) + `default_transaction_read_only=on` on role and DB. `UPDATE` rejected (`ReadOnlySqlTransaction`), `pg_shadow` denied. Local gitignored `.env` holds only `ORDERFLOW_DB_*` (user `orderflow_analytics_ro`, db `orders_app_analytics`).
- **Implemented (owner OK):**
  - `config.py`: stdlib `.env` fallback when `python-dotenv` missing (not installed in `DScienceEnv`; never overrides existing env vars); `ORDERFLOW_DB_NAME` default `orders_app_analytics`; `ORDERFLOW_ALLOW_REMOTE_DB` default off; `orderflow_db_configured()` requires USER+NAME+PASSWORD.
  - `db.py`: `URL.create`, cached engine (`pool_pre_ping`, `default_transaction_read_only=on`, `statement_timeout=120000`), `SET TRANSACTION READ ONLY` per query, localhost-only guard (`ORDERFLOW_ALLOW_REMOTE_DB=1` override). `fetch_pedidos_orders()` joins `orders → customers, order_items → product_variant → product` + `product_attributes` (size & `is_coffee`), `o.status <> 'cancelado'`, returns `LineId`/`OrderId`/`LegacyOrderId`/`IsCoffee`/`SizeAttr`/`WeightKg`/`Cantidad`/`Precio Final` (`qty*unit_price`)/`OrderTotal`.
  - `coffee_beans.py` + `analytics_menu.py`: OrderFlow branch in `clean_pedidos` filters `IsCoffee` (not name regex), `size_numeric_kg` = `WeightKg`>0 else `get_size_in_kg(SizeAttr)`, `source_row_id = orderflow|{OrderId}|{LineId}`. Strict either/or in `_build_coffee_master()`: `orderflow` when DB works; `pedi2_legacy` Excel fallback only on DB error/unconfigured (warning printed); never unioned (ValueError guard + atomic Parquet replace).
- **Verified after implementation:**
  - `fetch_pedidos_orders()` returns 24,619 non-cancelled lines (24,622 total − 3 lines of the single `'cancelado'` order; 0 missing customers); `transaction_read_only=on` confirmed in-session.
  - Cleaned `orderflow` = **15,255 coffee lines** (15,257 `is_coffee` lines minus 2 unweighed `'Caja ... x kg'` lines), dates `2020-09-20 → 2026-12-24`, 55,619.5 kg, 0 duplicate keys, 0 nulls. Same 9 Parquet columns.
  - New `coffee_beans_sold.parquet` rebuilt via `analytics_menu._build_coffee_master()`: **30,656 rows** = 15,401 `paypal_pos_manual` + 15,255 `orderflow` (no `pedi2_legacy`).
  - **Total-sales KPIs identical before & after** and match baseline (Ventas $10,825,736 | Utilidad bruta $4,945,835 | Utilidad neta $1,490,676 | Margen neto 13.77% | Margen Operacion 16.13%, +1.20 pp vs 2025). `reports.py` not modified.
- **Measured data-quality differences vs old `PedidosClientes.xlsx` (explains why kg went from 58,515 to 55,619.5):**
  - Legacy Excel counted **shipping fees as coffee weight**: `Env foráneo 1kg eco` (2,307 kg) + `Env foráneo B` (1,890 kg) + `EnvUSA...` (40 kg) = **4,237 kg of phantom coffee from shipping** because `split_product_beans_size` put `'Env foráneo B'` in `beans` (bypassing `Envío|Envio` regex) and `'5KG'`/`'1kg'` in `size`. Also `Pruebas de Perfilado` (service) leaked in. OrderFlow `is_coffee` excludes all of these and excludes merch/cups that have `weight_kg=1.00` in DB.
  - PK `source_row_id` preserves all lines: legacy string key silently collapsed 98 identical lines (16,483 cleaned → 16,385 in old Parquet); DB has 192 duplicate `(order_id, variant_id, qty, unit_price)` lines that now all survive.
  - Real catalog bean names (`p.name`) raise costed-bean mapping coverage from 79.0% to 87.3% of kg (`Esperanza-Adelitas` instead of code `FEENL`, etc.).
  - Coverage: DB includes post-2026-12-03 native OrderFlow orders (through Dec 24) and 11,153 migrated Pedi2 orders via `legacy_id`. Not in DB `legacy_id`: **392 Excel-only `Id Orden`** (391 from 2020–2021, 1 from 2026; 631 legacy-cleaned rows / 368.15 kg by legacy logic) — excluded because `PedidosClientes.xlsx` is no longer read on the DB path.
- **Web page (WooCommerce) status (verified):** web-page orders are **not** currently in `coffee_beans_sold.parquet` from any Excel — old Parquet had only `paypal_pos_manual` and `pedi2_legacy`, and legacy `ApaBI_030`/`041` read only Pedi2 GDrive + Zettle bar POS. Once WooCommerce flows into OrderFlow DB, its lines will automatically enter via `fetch_pedidos_orders()` tagged `orderflow` (no channel filter on the query). An interim separate WooCommerce Excel feed would be a new explicit `source_system` if owner wants it before then.
- **Rollback copy:** pre-change `coffee_beans_sold.parquet` backed up at `C:\Users\marce\AppData\Local\Temp\opencode\coffee_beans_sold_before_step1.parquet`.

## Per-line coffee margin 12m report (menu `[2b]`) — implemented locally 2026-12-30 (uncommitted)
- **Locked rules (owner):**
  - Period = last 12 rolling complete months (excludes current partial month); run on 2026-12-30 → `2025-12-01` to `2026-11-30` inclusive. Computed dynamically from `date.today()` (`last_complete_months_period`).
  - Source = OrderFlow DB `orders_app_analytics` read-only (`status <> 'cancelado'`, `is_coffee=true`). Does NOT mix bar POS (`paypal_pos_manual`) or `PedidosClientes.xlsx`.
  - Net sale per line = `quantity * unit_price` (never `list_price`).
  - Bag cost from DB `Insumos` → `Bolsa venta café` (id 466) variant `cost`: 250g=$18, 1kg=$30, 3kg=$34, 5kg=$48. Missing bag sizes map to immediate larger available bag: 150g→250g ($18), 500g→1kg ($30), 2kg→3kg ($34). Returnable box x kg = **$0 bag cost** (`kg_sold = quantity`).
  - Bean cost per kg = primarily `product_variant.cost` ($/kg) of the same product's `Caja ... grado alimentario x kg` variant (`caja_db`): Jaltenango Lavado $324/kg, Varias Fincas Familia Cadena $338/kg, Maragogype $371/kg, Hidalgo Marsellesa $490/kg, Descafeinado $389/kg (not sold in this 12m window). Verified DB bag variant `cost` is total presentation cost (bean + bag: Maragogype 1kg $401 = $371+$30; Descafeinado 1kg $419 = $389+$30; Público General $364/1kg & $1,036/3kg → $334/kg). Fallback when product has no box cost (`variant_cost_menos_bolsa`): `(variant.cost - bag_unit_cost)/size_kg` median per product. Otherwise `N/D` (never `cogs_pct` 40% or `BeansBagsCosts.xlsx`).
  - Missing-cost lines keep `CostoGrano`/`CostoTotal`/`MargenBruto`/`MargenBrutoPct` blank (NaN) so partial costs are never summed as total cost; summaries compute margins over `VentaConCosto` only.
- **Measured results (2025-12-01 → 2026-11-30, current DB costs):**
  - 2,403 lines / 1,430 orders / 19,352.45 kg / net sales $10,051,108 (reconciled exactly with independent SQL). All lines are migrated orders (`legacy_id` present).
  - Complete cost known: 1,347 lines (56.05%), 18,210.3 kg (**94.10% of kg**), $8,935,349 (**88.90% of revenue**). Cost on those = $6,458,825.05 ($6,051,401.05 bean + $407,424.00 bags) → **gross margin $2,476,523.95 (27.72%)**, $135.996/kg margin.
  - Top costed products: Varias Fincas $5,236,008 sales, margin $1,533,849 (29.29%); Jaltenango Lavado $3,560,651 sales, margin $881,136 (24.75%); Maragogype $138,690 sales, margin $61,538.95 (44.37%).
  - N/D: 1,056 lines, 37 products, 1,142.15 kg, $1,115,759 sales (11.10% of sales). Top N/D: Puebla Lote Comunitario ($322,870; no box variant), Veracruz Pocitos ($250,195; no box variant) — together 51% of N/D sales.
  - Workbook `output/reports/CoffeeMargins_12m.xlsx` sheets: `Resumen`, `ResumenMensual`, `ResumenProducto`, `ResumenTamano`, `DetalleLineas` (2,403 rows), `SinCostoGrano` (exact box variant ID or bag-variant action to fill `cost` in OrderFlow), `CostosBolsa`, `CostosGranoCatalogo`, `Notas`.
  - Note: restored dump initially dropped RO grants on new tables; refreshed `GRANT SELECT` on `public` to `orderflow_analytics_ro` (local DB privilege fix only, not in repo).
  - Total-sales KPIs verified unchanged (Ventas $10,825,736, Utilidad bruta $4,945,835, Utilidad neta $1,490,676, Margen neto 13.77%, Margen Operacion 16.13%, +1.20pp vs 2025). Existing `[2]` reports untouched.

## Next evolution (order agreed)
1. ~~**OrderFlow DB for Analytics**~~ - **DONE** (implemented, verified locally, committed & pushed 2026-12-28 with owner OK).
2. **Coffee-bean sales KPI group** (separate from total-sales KPIs) — NEXT. Design (plan first) + implement on `coffee_beans_sold.parquet` with `source_system` tags (`paypal_pos_manual` vs `orderflow`). Per-line margin `[2b]` done locally (pending commit OK; optional: owner fills N/D bean costs in OrderFlow).
3. **Deferred:** forecasting cells (menu `[3]` placeholder; nixtlats discarded), remaining 014 monthly/top-product exports, `ApaBI_052` segmentation (co-design separately).

## Locked vs open
| Locked | Open / parked (max 3) |
|---|---|
| Pure-Python menu + `welcome.html`; DScienceEnv; Parquet master; incremental new-only exports; line key + `source_system`; full rebuild option | 1. Step-2 coffee KPI revenue basis: line `Amount` (`unit_price*quantity`, owner-approved default) vs prorated `orders.total` (actual charged) — revisit in step-2 KPI design |
| KPI formulas above, 2026 + 2021–2025, quarters 2026 only, annual variation only, Margen Operacion excludes investments | 2. V2 steering (self-service? prod/staging operators) — out of scope here |
| OrderFlow = canonical ledger; Zettle & WooCommerce = connected channels (hub-and-spoke, no direct link) | 3. Counter inventory convergence (push replica vs nightly reconcile) — V2 scope |
| Local analytics DB = `localhost:5432/orders_app_analytics` with RO role `orderflow_analytics_ro`; dump content verified identical; **no prod DB access required** | |
| OrderFlow DB (`source_system='orderflow'`) is sole pedidos source when DB works; `PedidosClientes.xlsx` (`pedi2_legacy`) fallback-only on DB failure, never mixed; `Amount = unit_price*quantity`; POS stays `paypal_pos_manual` from Excel | |
| `[2b]` 12 complete months; net sale `qty*unit_price`; bean $/kg from caja `cost` (fallback bag `variant.cost` less bag cost / kg); bag cost from `Insumos` `Bolsa venta café` with immediate-larger size mapping; caja x kg bag=$0; N/D blank, never estimated | |

**Guardrails:** never ask about UAT (closed); local `orderflow` repo is reference-only (live has evolutions); do not commit/push/deploy without explicit OK; no secrets in git/chat; `.env` stays local; owner prefers very concise replies (expand only on request).

## Suggested first prompt for the next session
> Read `Opencode_Shared/AGENTS.md` boot order and `OrderFlowAnalytics/HANDOFF.md`. Step 1 and `[2b]` per-line coffee margin (12 complete months, OrderFlow DB caja bean $/kg + Insumos bag costs) are implemented and verified locally (check `git status` — commit `[2b]` only if owner gives OK). Next on owner request: propose (plan first) the coffee-bean sales KPI group on `coffee_beans_sold.parquet` using `source_system` tags (`paypal_pos_manual` vs `orderflow`), separate from total-sales KPIs. Keep total-sales KPI rules unchanged. No commit/push without my OK.
