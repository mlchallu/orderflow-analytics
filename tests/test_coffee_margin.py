"""Unit tests for analytics.coffee_margin (pure logic; no DB connection required)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.coffee_margin import (  # noqa: E402
    SOURCE_CAJA,
    SOURCE_MISSING,
    SOURCE_VARIANT_FALLBACK,
    build_bag_cost_map,
    build_coffee_margin_tables,
    is_box_size,
    last_complete_months_period,
    resolve_bag_cost,
)


def _bag_variants() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"ProductId": 466, "Product": "Bolsa venta café", "VariantId": 959, "SizeAttr": "1kg", "WeightKg": None, "BagCost": 30.0},
            {"ProductId": 466, "Product": "Bolsa venta café", "VariantId": 960, "SizeAttr": "250g", "WeightKg": None, "BagCost": 18.0},
            {"ProductId": 466, "Product": "Bolsa venta café", "VariantId": 961, "SizeAttr": "3kg", "WeightKg": None, "BagCost": 34.0},
            {"ProductId": 466, "Product": "Bolsa venta café", "VariantId": 962, "SizeAttr": "5kg", "WeightKg": None, "BagCost": 48.0},
        ]
    )


def _box_costs(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(
        rows,
        columns=["ProductId", "Product", "VariantId", "SizeAttr", "BoxCostPerKg", "BoxPricePerKg", "IsActive"],
    )


def _line(line_id, order_id, pid, prod, vid, size, weight, vcost, qty, price, day="2026-01-15"):
    return {
        "LineId": line_id,
        "OrderId": order_id,
        "LegacyOrderId": f"L{order_id}",
        "CustomerId": 10,
        "CustomerName": "Cliente Prueba",
        "Date": day,
        "Status": "entregado",
        "ProductId": pid,
        "Product": prod,
        "Category": "Tradicional",
        "VariantId": vid,
        "SizeAttr": size,
        "WeightKg": weight,
        "VariantCost": vcost,
        "VariantPrice": price,
        "Quantity": qty,
        "UnitPrice": price,
        "ListPrice": price * 1.2,
        "NetAmount": qty * price,
    }


class TestPeriodAndSizes(unittest.TestCase):
    def test_period_12_complete_months_excludes_partial_current_month(self):
        start, end_excl = last_complete_months_period(12, as_of=date(2026, 12, 30))
        self.assertEqual(start, date(2025, 12, 1))
        self.assertEqual(end_excl, date(2026, 12, 1))

    def test_period_crosses_year_boundary(self):
        start, end_excl = last_complete_months_period(12, as_of=date(2027, 1, 3))
        self.assertEqual(start, date(2026, 1, 1))
        self.assertEqual(end_excl, date(2027, 1, 1))

    def test_box_detection(self):
        self.assertTrue(is_box_size("Caja Amarilla grado alimentario x kg"))
        self.assertTrue(is_box_size("Caja Azul grado alimentario x kg"))
        self.assertFalse(is_box_size("250g"))
        self.assertFalse(is_box_size("1kg"))
        self.assertFalse(is_box_size("5kg"))


class TestBagCosts(unittest.TestCase):
    def test_bag_cost_map_and_immediate_larger_rule(self):
        bag_map = build_bag_cost_map(_bag_variants())
        self.assertEqual(bag_map, {0.25: 18.0, 1.0: 30.0, 3.0: 34.0, 5.0: 48.0})

        # 150g -> 250g ($18); 500g -> 1kg ($30); 2kg -> 3kg ($34)
        expected = {0.15: (18.0, 0.25), 0.25: (18.0, 0.25), 0.50: (30.0, 1.0), 1.0: (30.0, 1.0), 2.0: (34.0, 3.0), 3.0: (34.0, 3.0), 5.0: (48.0, 5.0)}
        for size_kg, (cost, applied_kg) in expected.items():
            unit_cost, got_applied, _ = resolve_bag_cost(size_kg, False, bag_map)
            self.assertEqual(unit_cost, cost, f"bag cost for {size_kg}")
            self.assertEqual(got_applied, applied_kg, f"applied bag for {size_kg}")

        box_cost, _, _ = resolve_bag_cost(1.0, True, bag_map)
        self.assertEqual(box_cost, 0.0)


class TestLineEconomics(unittest.TestCase):
    def test_owner_example_prorated_bean_cost_two_250g_bags(self):
        # Bean $300/kg, 2 bags of 250g -> $150 bean cost + cost of two 250g bags ($36).
        lines = pd.DataFrame(
            [
                _line(1, 100, 229, "Jaltenango Lavado", 447, "250g", 0.25, np.nan, 2, 100.0)
            ]
        )
        boxes = _box_costs([(229, "Jaltenango Lavado", 893, "Caja Amarilla grado alimentario x kg", 300.0, 450.0, True)])
        tables = build_coffee_margin_tables(
            lines, boxes, _bag_variants(), date(2025, 12, 1), date(2026, 12, 1), months=12
        )
        r = tables["DetalleLineas"].iloc[0]
        self.assertEqual(r["KgVendidos"], 0.5)
        self.assertEqual(r["VentaNeta"], 200.0)
        self.assertEqual(r["PrecioUnitarioNeto"], 100.0)
        self.assertEqual(r["PrecioLista"], 120.0)  # list_price not used in VentaNeta
        self.assertEqual(r["CostoGranoPorKg"], 300.0)
        self.assertAlmostEqual(r["CostoGrano"], 150.0)
        self.assertAlmostEqual(r["CostoBolsa"], 36.0)
        self.assertAlmostEqual(r["CostoTotal"], 186.0)
        self.assertAlmostEqual(r["MargenBruto"], 14.0)
        self.assertEqual(r["FuenteCostoGrano"], SOURCE_CAJA)
        self.assertEqual(r["TieneCosto"], "SI")

    def test_box_sale_zero_bag_cost_and_qty_is_kg(self):
        lines = pd.DataFrame(
            [
                _line(2, 101, 233, "Varias Fincas", 894, "Caja Azul grado alimentario x kg", None, 338.0, 35, 450.0)
            ]
        )
        boxes = _box_costs([(233, "Varias Fincas", 894, "Caja Azul grado alimentario x kg", 338.0, 460.0, True)])
        tables = build_coffee_margin_tables(
            lines, boxes, _bag_variants(), date(2025, 12, 1), date(2026, 12, 1), months=12
        )
        r = tables["DetalleLineas"].iloc[0]
        self.assertEqual(r["TipoEmpaque"], "Caja x kg")
        self.assertEqual(r["KgVendidos"], 35.0)
        self.assertEqual(r["CostoBolsaUnitario"], 0.0)
        self.assertEqual(r["CostoBolsa"], 0.0)
        self.assertAlmostEqual(r["CostoGrano"], 338.0 * 35.0)
        self.assertAlmostEqual(r["CostoTotal"], 338.0 * 35.0)

    def test_size_attr_fallback_when_weight_kg_null_and_bag_mapping_2kg_to_3kg(self):
        lines = pd.DataFrame(
            [
                _line(3, 102, 999, "Cafe X", 1, "2kg", None, np.nan, 1, 900.0),
                _line(4, 103, 999, "Cafe X", 2, "3kg", None, np.nan, 2, 1200.0),
            ]
        )
        boxes = _box_costs([(999, "Cafe X", 99, "Caja Amarilla grado alimentario x kg", 300.0, 450.0, True)])
        tables = build_coffee_margin_tables(
            lines, boxes, _bag_variants(), date(2025, 12, 1), date(2026, 12, 1), months=12
        )
        r2 = tables["DetalleLineas"].iloc[0]
        r3 = tables["DetalleLineas"].iloc[1]
        self.assertEqual(r2["KgPorUnidad"], 2.0)
        self.assertEqual(r2["CostoBolsaUnitario"], 34.0)  # 2kg uses 3kg bag
        self.assertEqual(r2["CostoGrano"], 600.0)  # 2 kg * 300/kg
        self.assertEqual(r3["KgPorUnidad"], 3.0)
        self.assertEqual(r3["KgVendidos"], 6.0)  # 2 units of 3kg
        self.assertEqual(r3["CostoBolsa"], 68.0)  # 2 bags of 3kg ($34 each)
        self.assertEqual(r3["CostoGrano"], 1800.0)

    def test_variant_cost_fallback_minus_bag_cost(self):
        # No box cost. Variant 1kg cost=364, 3kg cost=1036 -> both imply 334/kg bean cost.
        lines = pd.DataFrame(
            [
                _line(5, 104, 231, "Jaltenango Publico", 458, "1kg", 1.0, 364.0, 3, 520.0),
                _line(6, 105, 231, "Jaltenango Publico", 895, "3kg", None, 1036.0, 1, 1500.0),
            ]
        )
        boxes = _box_costs([])
        tables = build_coffee_margin_tables(
            lines, boxes, _bag_variants(), date(2025, 12, 1), date(2026, 12, 1), months=12
        )
        r1 = tables["DetalleLineas"].iloc[0]
        r3 = tables["DetalleLineas"].iloc[1]
        self.assertEqual(r1["FuenteCostoGrano"], SOURCE_VARIANT_FALLBACK)
        self.assertAlmostEqual(r1["CostoGranoPorKg"], 334.0)
        self.assertAlmostEqual(r1["CostoGrano"], 334.0 * 3.0)
        self.assertAlmostEqual(r1["CostoBolsa"], 30.0 * 3.0)
        self.assertAlmostEqual(r3["CostoGrano"], 334.0 * 3.0)
        self.assertAlmostEqual(r3["CostoBolsa"], 34.0)

    def test_missing_bean_cost_is_nd_and_excluded_from_margin_totals(self):
        lines = pd.DataFrame(
            [
                _line(7, 106, 236, "Puebla Lote", 478, "1kg", 1.0, np.nan, 2, 690.0, day="2026-02-10"),
                _line(8, 107, 229, "Jaltenango Lavado", 448, "1kg", 1.0, np.nan, 1, 470.0, day="2026-02-11"),
            ]
        )
        boxes = _box_costs([(229, "Jaltenango Lavado", 893, "Caja Amarilla grado alimentario x kg", 300.0, 450.0, True)])
        tables = build_coffee_margin_tables(
            lines, boxes, _bag_variants(), date(2025, 12, 1), date(2026, 12, 1), months=12
        )
        det = tables["DetalleLineas"]
        nd = det[det["ProductoId"] == 236].iloc[0]
        self.assertEqual(nd["FuenteCostoGrano"], SOURCE_MISSING)
        self.assertEqual(nd["TieneCosto"], "NO")
        self.assertTrue(pd.isna(nd["CostoGrano"]))
        self.assertTrue(pd.isna(nd["CostoTotal"]))
        self.assertTrue(pd.isna(nd["MargenBruto"]))
        self.assertEqual(nd["CostoBolsa"], 60.0)

        monthly = tables["ResumenMensual"]
        self.assertEqual(len(monthly), 13)  # 12 complete months + total row
        self.assertEqual(monthly.iloc[0]["Mes"], "2025-12")
        self.assertEqual(monthly.iloc[11]["Mes"], "2026-11")
        self.assertEqual(monthly.iloc[-1]["Mes"], "Total 12M")

        feb = monthly[monthly["Mes"] == "2026-02"].iloc[0]
        self.assertEqual(feb["VentaNetaTotal"], 1380.0 + 470.0)
        self.assertEqual(feb["VentaConCosto"], 470.0)
        self.assertEqual(feb["VentaSinCosto"], 1380.0)
        self.assertAlmostEqual(feb["CostoTotal"], 300.0 + 30.0)
        self.assertAlmostEqual(feb["MargenBruto"], 470.0 - 330.0)
        self.assertAlmostEqual(feb["MargenBrutoPct"], 140.0 / 470.0)

        missing_sheet = tables["SinCostoGrano"]
        self.assertEqual(len(missing_sheet), 1)
        self.assertEqual(missing_sheet.iloc[0]["ProductoId"], 236)
        self.assertIn("caja", missing_sheet.iloc[0]["AccionSugerida"].lower())

        prod_nd_row = tables["ResumenProducto"][tables["ResumenProducto"]["ProductoId"] == 236].iloc[0]
        self.assertTrue(pd.isna(prod_nd_row["CostoTotal"]))
        self.assertTrue(pd.isna(prod_nd_row["MargenBruto"]))
        self.assertTrue(pd.isna(prod_nd_row["MargenBrutoPct"]))
        self.assertEqual(prod_nd_row["VentaSinCosto"], 1380.0)


if __name__ == "__main__":
    unittest.main()
