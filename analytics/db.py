"""Read-only access to OrderFlow PostgreSQL.

This module is the only place that should know how to read OrderFlow data.
When the Zettle/WooCommerce canonical ledger is integrated into OrderFlow,
reports should keep working by changing queries here (or the view they read).
"""

from __future__ import annotations

import pandas as pd
from sqlalchemy import create_engine, text

from . import config


def get_engine():
    if not config.orderflow_db_configured():
        raise RuntimeError(
            "OrderFlow DB no configurada. Defina ORDERFLOW_DB_USER/NAME/PASSWORD en .env"
        )
    url = (
        f"postgresql+psycopg2://{config.ORDERFLOW_DB_USER}:{config.ORDERFLOW_DB_PASSWORD}"
        f"@{config.ORDERFLOW_DB_HOST}:{config.ORDERFLOW_DB_PORT}/{config.ORDERFLOW_DB_NAME}"
    )
    return create_engine(url, pool_pre_ping=True, future=True)


def read_sql(query: str, params: dict | None = None) -> pd.DataFrame:
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"))
        return pd.read_sql_query(text(query), conn, params=params)


def fetch_pedidos_orders() -> pd.DataFrame:
    """Placeholder query for OrderFlow orders (replaces Pedi2 Google Drive extract).

    TODO: confirm table/column names against live OrderFlow schema before use.
    The local repo is a reference copy; live may differ.
    """
    query = """
    SELECT
        o.order_id::text AS "Id Orden",
        c.name AS "Nombre y Apellido",
        o.created_at::date::text AS "Fecha de Pedido",
        o.total_amount AS "PcioVtaFinal",
        p.name AS "CA3digo Producto",
        oi.quantity AS "Cantidad",
        oi.line_total AS "Precio Final"
    FROM orders o
    JOIN customers c ON c.customer_id = o.customer_id
    JOIN order_items oi ON oi.order_id = o.order_id
    JOIN products p ON p.product_id = oi.product_id
    WHERE o.status NOT IN ('cancelled', 'void')
    ORDER BY o.created_at DESC
    """
    return read_sql(query)
