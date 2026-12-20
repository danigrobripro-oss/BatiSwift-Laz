"""Tests unitaires purs du moteur de rentabilité (stdlib unittest & pytest).

Exécutables immédiatement sans PostgreSQL ni dépendance tierce :
    python3 -m unittest backend/tests/test_profitability.py -v
"""
from __future__ import annotations

import os
import sys
import unittest
from decimal import Decimal

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.profitability import (  # noqa: E402
    BudgetData,
    ExpenseData,
    InvoiceData,
    PurchaseData,
    TimeEntryData,
    compute_project_profitability,
    round_money,
)


class TestProfitabilityEngine(unittest.TestCase):
    def test_forecast_vs_actual_with_labor_hours_and_no_double_count(self) -> None:
        budget = BudgetData(
            planned_revenue=Decimal("50000.00"),
            materials=Decimal("15000.00"),
            labor=Decimal("12000.00"),
            planned_hours=Decimal("250.00"),
            subcontract=Decimal("5000.00"),
            other=Decimal("1000.00"),
        )
        purchases = [
            # Achat déjà converti en dépense : NE DOIT PAS être compté deux fois
            PurchaseData(id="pur_1", amount=Decimal("8000.00"), status="Reçu"),
            # Achat engagé non converti en dépense : exposé séparément en info
            PurchaseData(id="pur_2", amount=Decimal("2500.00"), status="Commandé"),
            # Achat annulé : ignoré
            PurchaseData(id="pur_3", amount=Decimal("999.00"), status="Annulé"),
        ]
        expenses = [
            ExpenseData(id="exp_1", category="materials", amount=Decimal("8000.00"), source_purchase_id="pur_1"),
            ExpenseData(id="exp_2", category="materials", amount=Decimal("3000.00")),
            ExpenseData(id="exp_3", category="subcontract", amount=Decimal("4500.00")),
            ExpenseData(id="exp_4", category="other", amount=Decimal("500.00")),
            # Frais généraux : exclus de la marge chantier avant frais généraux
            ExpenseData(id="exp_5", category="overhead", amount=Decimal("2200.00")),
        ]
        time_entries = [
            TimeEntryData(hours=Decimal("100.00"), hourly_rate=Decimal("45.00")),
            TimeEntryData(hours=Decimal("40.50"), hourly_rate=Decimal("50.00")),
        ]
        invoices = [
            InvoiceData(total=Decimal("52000.00"), paid=Decimal("30000.00"), status="Partielle"),
            InvoiceData(total=Decimal("9999.00"), paid=Decimal("0.00"), status="Annulée"),
        ]

        report = compute_project_profitability(budget, expenses, purchases, time_entries, invoices)

        self.assertEqual(report.planned_total_cost, Decimal("33000.00"))
        self.assertEqual(report.forecast_margin, Decimal("17000.00"))
        self.assertEqual(report.forecast_margin_rate, Decimal("34.00"))

        self.assertEqual(report.invoiced_revenue, Decimal("52000.00"))
        self.assertEqual(report.collected_revenue, Decimal("30000.00"))
        self.assertEqual(report.revenue_basis, Decimal("52000.00"))

        # Vérifie l'absence de double comptabilisation et l'exclusion des frais généraux
        self.assertEqual(report.actual_materials, Decimal("11000.00"))
        self.assertEqual(report.linked_purchase_count, 1)
        self.assertEqual(report.pending_purchase_commitments, Decimal("2500.00"))

        # Coût main-d'œuvre : 100*45 + 40.5*50 = 4500 + 2025 = 6525
        self.assertEqual(report.actual_hours, Decimal("140.50"))
        self.assertEqual(report.actual_labor_from_hours, Decimal("6525.00"))
        self.assertEqual(report.actual_labor, Decimal("6525.00"))

        # Coût réel total = 11000 + 6525 + 4500 + 500 = 22525
        self.assertEqual(report.actual_total_cost, Decimal("22525.00"))
        self.assertEqual(report.actual_margin, Decimal("29475.00"))
        self.assertEqual(report.cost_variance, Decimal("-10475.00"))

        alert_codes = {a.code for a in report.alerts}
        self.assertIn("PENDING_PURCHASES", alert_codes)
        self.assertNotIn("COST_OVERRUN", alert_codes)
        self.assertNotIn("NEGATIVE_MARGIN", alert_codes)

    def test_cost_overrun_hours_overrun_and_negative_margin_alerts(self) -> None:
        budget = BudgetData(
            planned_revenue=Decimal("10000.00"),
            materials=Decimal("3000.00"),
            labor=Decimal("4000.00"),
            planned_hours=Decimal("80.00"),
        )
        expenses = [
            ExpenseData(id="exp_m", category="materials", amount=Decimal("6500.00")),
            ExpenseData(id="exp_l", category="labor", amount=Decimal("500.00")),
        ]
        time_entries = [
            TimeEntryData(hours=Decimal("100.00"), hourly_rate=Decimal("45.00")),
        ]
        report = compute_project_profitability(budget, expenses, [], time_entries, [])

        # Aucune facture → utilise le CA prévu comme base
        self.assertEqual(report.revenue_basis, Decimal("10000.00"))
        # Réel = 6500 + (4500 + 500) = 11500
        self.assertEqual(report.actual_total_cost, Decimal("11500.00"))
        self.assertEqual(report.actual_margin, Decimal("-1500.00"))
        self.assertEqual(report.hours_variance, Decimal("20.00"))

        codes = {a.code for a in report.alerts}
        self.assertIn("COST_OVERRUN", codes)
        self.assertIn("MATERIALS_OVERRUN", codes)
        self.assertIn("HOURS_OVERRUN", codes)
        self.assertIn("NEGATIVE_MARGIN", codes)

    def test_zero_revenue_and_decimal_rounding(self) -> None:
        self.assertEqual(round_money(Decimal("12.345")), Decimal("12.35"))
        self.assertEqual(round_money(Decimal("12.344")), Decimal("12.34"))
        report = compute_project_profitability(BudgetData(), [], [], [], [])
        self.assertEqual(report.forecast_margin_rate, Decimal("0.00"))
        self.assertEqual(report.actual_margin_rate, Decimal("0.00"))
        self.assertEqual(report.cost_variance_pct, Decimal("0.00"))


if __name__ == "__main__":
    unittest.main()
