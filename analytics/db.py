"""Read-only access to OrderFlow PostgreSQL.

This module is the only place that should know how to read OrderFlow data.
When the Zettle/WooCommerce canonical ledger is integrated into OrderFlow,
reports should keep working by changing queries here (or the view they read).
"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from . import config

LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1"}


@lru_cache(maxsize=1)
def get_engine():
    if not config.orderflow_db_configured():
        raise RuntimeError(
            "OrderFlow DB no configurada. Defina ORDERFLOW_DB_USER/NAME/PASSWORD en .env"
        )
    host = (config.ORDERFLOW_DB_HOST or "").strip()
    if host.lower() not in LOCAL_DB_HOSTS and not config.ORDERFLOW_ALLOW_REMOTE_DB:
        raise RuntimeError(
            f"ORDERFLOW_DB_HOST={host!r} no es local. Solo se permite localhost por defecto "
            "(defina ORDERFLOW_ALLOW_REMOTE_DB=1 solo si realmente se requiere)."
        )
    url = URL.create(
        "postgresql+psycopg2",
        username=config.ORDERFLOW_DB_USER,
        password=config.ORDERFLOW_DB_PASSWORD,
        host=host,
        port=config.ORDERFLOW_DB_PORT,
        database=config.ORDERFLOW_DB_NAME,
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        future=True,
        connect_args={
            "connect_timeout": 10,
            "options": "-c default_transaction_read_only=on -c statement_timeout=120000",
        },
    )


def close_engine() -> None:
    """Dispose cached engine (useful if .env settings change during a session)."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()


def read_sql(query: str, params: dict | None = None) -> pd.DataFrame:
    engine = get_engine()
    with engine.begin() as conn:
        # First statement inside the transaction makes THIS transaction read-only.
        conn.execute(text("SET TRANSACTION READ ONLY"))
        return pd.read_sql_query(text(query), conn, params=params)


def fetch_pedidos_orders() -> pd.DataFrame:
    """Fetch OrderFlow order lines (canonical replacement for legacy PedidosClientes.xlsx).

    Verified against restored dump orders_app_latest.dump (PostgreSQL 16, migration 044):
    - Grain: one row per order_items line (LineId = order_items.id, OrderId = orders.id).
    - Excludes cancelled orders (o.status = 'cancelado').
    - Date is orders.created_at::date (matches legacy 'Fecha de Pedido' on 100% of matched orders).
    - Product size lives in product_variant.weight_kg / product_attributes (variant_attr_id),
      not in product_variant.bag_size (all NULL). IsCoffee comes from category attributes.
    - Precio Final is quantity * unit_price (legacy 'Precio Final' parity); OrderTotal is
      orders.total (actual charged order total, equal to legacy 'PcioVtaFinal').
    """
    query = """
    SELECT
        oi.id                              AS "LineId",
        o.id                               AS "OrderId",
        o.legacy_id                        AS "LegacyOrderId",
        c.name                             AS "Nombre y Apellido",
        o.created_at::date::text           AS "Fecha de Pedido",
        p.name                             AS "Product",
        pa_var.name                        AS "SizeAttr",
        pv.weight_kg                       AS "WeightKg",
        pa_cat.name                        AS "Category",
        COALESCE(pa_cat.is_coffee, FALSE)  AS "IsCoffee",
        oi.quantity                        AS "Cantidad",
        oi.unit_price                      AS "UnitPrice",
        (oi.quantity * oi.unit_price)      AS "Precio Final",
        o.total                            AS "OrderTotal"
    FROM orders o
    JOIN customers c ON c.id = o.customer_id
    JOIN order_items oi ON oi.order_id = o.id
    JOIN product_variant pv ON pv.id = oi.variant_id
    JOIN product p ON p.id = pv.product_id
    LEFT JOIN product_attributes pa_var ON pa_var.id = pv.variant_attr_id
    LEFT JOIN product_attributes pa_cat ON pa_cat.id = p.category_id
    WHERE o.status <> 'cancelado'
    ORDER BY o.created_at DESC, oi.id
    """
    return read_sql(query)


def fetch_coffee_order_lines(start_date, end_date) -> pd.DataFrame:
    """Fetch non-cancelled coffee order lines in [start_date, end_date) (dates or ISO strings).

    Net line revenue = quantity * unit_price (real charged unit price, not list_price).
    Includes variant cost/weight/size so line economics can be computed outside SQL.
    """
    query = """
    SELECT
        oi.id                              AS "LineId",
        o.id                               AS "OrderId",
        o.legacy_id                        AS "LegacyOrderId",
        c.id                               AS "CustomerId",
        c.name                             AS "CustomerName",
        o.created_at::date                 AS "Date",
        o.status                           AS "Status",
        p.id                               AS "ProductId",
        p.name                             AS "Product",
        COALESCE(pa_cat.name, p.category)  AS "Category",
        pv.id                              AS "VariantId",
        pa_var.name                        AS "SizeAttr",
        pv.weight_kg                       AS "WeightKg",
        pv.cost                            AS "VariantCost",
        pv.price                           AS "VariantPrice",
        oi.quantity                        AS "Quantity",
        oi.unit_price                      AS "UnitPrice",
        oi.list_price                      AS "ListPrice",
        (oi.quantity * oi.unit_price)      AS "NetAmount"
    FROM orders o
    JOIN customers c ON c.id = o.customer_id
    JOIN order_items oi ON oi.order_id = o.id
    JOIN product_variant pv ON pv.id = oi.variant_id
    JOIN product p ON p.id = pv.product_id
    LEFT JOIN product_attributes pa_var ON pa_var.id = pv.variant_attr_id
    LEFT JOIN product_attributes pa_cat ON pa_cat.id = p.category_id
    WHERE o.status <> 'cancelado'
      AND COALESCE(pa_cat.is_coffee, FALSE) = TRUE
      AND o.created_at >= CAST(:start_date AS timestamp)
      AND o.created_at <  CAST(:end_date AS timestamp)
    ORDER BY o.created_at, o.id, oi.id
    """
    return read_sql(query, {"start_date": str(start_date)[:10], "end_date": str(end_date)[:10]})


def fetch_caja_variant_costs() -> pd.DataFrame:
    """Fetch coffee box variants (Caja ... x kg / grado alimentario) with cost and price.

    Includes rows with NULL cost so missing-cost products can point to the exact box
    variant where bean cost per kg ($/kg) should be captured in OrderFlow.
    """
    query = """
    SELECT
        p.id                AS "ProductId",
        p.name              AS "Product",
        pv.id               AS "VariantId",
        pa_var.name         AS "SizeAttr",
        pv.cost             AS "BoxCostPerKg",
        pv.price            AS "BoxPricePerKg",
        pv.is_active        AS "IsActive"
    FROM product_variant pv
    JOIN product p ON p.id = pv.product_id
    LEFT JOIN product_attributes pa_var ON pa_var.id = pv.variant_attr_id
    LEFT JOIN product_attributes pa_cat ON pa_cat.id = p.category_id
    WHERE COALESCE(pa_cat.is_coffee, FALSE) = TRUE
      AND (
          lower(coalesce(pa_var.name, '')) LIKE '%caja%'
          OR lower(coalesce(pa_var.name, '')) LIKE '%grado alimentario%'
          OR lower(coalesce(pa_var.name, '')) LIKE '%x kg%'
      )
    ORDER BY p.id, pv.id
    """
    return read_sql(query)


def fetch_insumo_bag_variants() -> pd.DataFrame:
    """Fetch bag variants from Insumos products (e.g. 'Bolsa venta café') and their cost."""
    query = """
    SELECT
        p.id                AS "ProductId",
        p.name              AS "Product",
        pv.id               AS "VariantId",
        pa_var.name         AS "SizeAttr",
        pv.weight_kg        AS "WeightKg",
        pv.cost             AS "BagCost",
        pv.is_active        AS "IsActive"
    FROM product p
    JOIN product_variant pv ON pv.product_id = p.id
    LEFT JOIN product_attributes pa_var ON pa_var.id = pv.variant_attr_id
    LEFT JOIN product_attributes pa_cat ON pa_cat.id = p.category_id
    WHERE lower(coalesce(pa_cat.name, p.category, '')) LIKE '%insumo%'
      AND lower(p.name) LIKE '%bolsa%'
      AND pv.cost IS NOT NULL
      AND pv.cost > 0
    ORDER BY p.id, pv.id
    """
    return read_sql(query)
