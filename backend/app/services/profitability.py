"""Moteur pur de calcul de rentabilité chantier (sans dépendance ORM).

Règles métier BâtiSwift Laz :
- Tous les calculs utilisent Decimal arrondi à 2 décimales (ROUND_HALF_UP).
- Aucune double comptabilisation : les achats déjà liés à une dépense (`source_purchase_id`)
  ne sont pas comptés deux fois ; seuls les achats engagés non encore comptabilisés sont
  exposés séparément en tant qu'engagement non comptabilisé.
- Le coût réel de main-d'œuvre provient des saisies d'heures (`hours * hourly_rate`)
  auxquelles s'ajoutent d'éventuelles dépenses directes catégorisées `labor`.
- La marge calculée est une **marge chantier avant frais généraux et avant impôts**
  (jamais présentée comme un bénéfice net réglementaire).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

TWO_PLACES = Decimal("0.01")


def to_decimal(value: Decimal | int | float | str | None) -> Decimal:
    if value is None or value == "":
        return Decimal("0.00")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def round_money(value: Decimal | int | float | str | None) -> Decimal:
    return to_decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class BudgetData:
    planned_revenue: Decimal = Decimal("0.00")
    materials: Decimal = Decimal("0.00")
    labor: Decimal = Decimal("0.00")
    planned_hours: Decimal = Decimal("0.00")
    subcontract: Decimal = Decimal("0.00")
    other: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class ExpenseData:
    id: str
    category: str  # materials|labor|subcontract|overhead|other
    amount: Decimal
    source_purchase_id: str | None = None


@dataclass(frozen=True)
class PurchaseData:
    id: str
    amount: Decimal
    status: str


@dataclass(frozen=True)
class TimeEntryData:
    hours: Decimal
    hourly_rate: Decimal


@dataclass(frozen=True)
class InvoiceData:
    total: Decimal
    paid: Decimal
    status: str


@dataclass(frozen=True)
class ProfitabilityAlert:
    code: str
    severity: str  # info|warning|critical
    message: str
    variance_amount: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class ProfitabilityReport:
    # Revenus
    planned_revenue: Decimal
    invoiced_revenue: Decimal
    collected_revenue: Decimal
    revenue_basis: Decimal  # CA retenu pour le calcul réel (facturé si > 0, sinon prévu)

    # Coûts prévisionnels
    planned_materials: Decimal
    planned_labor: Decimal
    planned_hours: Decimal
    planned_subcontract: Decimal
    planned_other: Decimal
    planned_total_cost: Decimal

    # Coûts réels
    actual_materials: Decimal
    actual_labor_from_hours: Decimal
    actual_labor_expenses: Decimal
    actual_labor: Decimal
    actual_hours: Decimal
    actual_subcontract: Decimal
    actual_other: Decimal
    actual_total_cost: Decimal

    # Achats engagés non encore comptabilisés en dépense (information anti-double-comptabilisation)
    pending_purchase_commitments: Decimal
    linked_purchase_count: int

    # Marges & écarts (avant frais généraux et avant impôts)
    forecast_margin: Decimal
    forecast_margin_rate: Decimal
    actual_margin: Decimal
    actual_margin_rate: Decimal
    cost_variance: Decimal  # réel - prévu (> 0 = dépassement)
    cost_variance_pct: Decimal
    margin_variance: Decimal  # marge réelle - marge prévue (< 0 = érosion)
    hours_variance: Decimal  # heures réelles - heures prévues

    alerts: list[ProfitabilityAlert] = field(default_factory=list)
    formula_note: str = (
        "Marge chantier avant frais généraux et avant impôts = "
        "Revenu retenu − (Dépenses matériaux + Coût heures & MO + Sous-traitance + Autres dépenses chantier)."
    )

    def to_dict(self) -> dict[str, object]:
        return {
            "planned_revenue": str(self.planned_revenue),
            "invoiced_revenue": str(self.invoiced_revenue),
            "collected_revenue": str(self.collected_revenue),
            "revenue_basis": str(self.revenue_basis),
            "planned_materials": str(self.planned_materials),
            "planned_labor": str(self.planned_labor),
            "planned_hours": str(self.planned_hours),
            "planned_subcontract": str(self.planned_subcontract),
            "planned_other": str(self.planned_other),
            "planned_total_cost": str(self.planned_total_cost),
            "actual_materials": str(self.actual_materials),
            "actual_labor_from_hours": str(self.actual_labor_from_hours),
            "actual_labor_expenses": str(self.actual_labor_expenses),
            "actual_labor": str(self.actual_labor),
            "actual_hours": str(self.actual_hours),
            "actual_subcontract": str(self.actual_subcontract),
            "actual_other": str(self.actual_other),
            "actual_total_cost": str(self.actual_total_cost),
            "pending_purchase_commitments": str(self.pending_purchase_commitments),
            "linked_purchase_count": self.linked_purchase_count,
            "forecast_margin": str(self.forecast_margin),
            "forecast_margin_rate": str(self.forecast_margin_rate),
            "actual_margin": str(self.actual_margin),
            "actual_margin_rate": str(self.actual_margin_rate),
            "cost_variance": str(self.cost_variance),
            "cost_variance_pct": str(self.cost_variance_pct),
            "margin_variance": str(self.margin_variance),
            "hours_variance": str(self.hours_variance),
            "alerts": [
                {
                    "code": a.code,
                    "severity": a.severity,
                    "message": a.message,
                    "variance_amount": str(a.variance_amount),
                }
                for a in self.alerts
            ],
            "formula_note": self.formula_note,
        }


def _safe_pct(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator <= Decimal("0.00"):
        return Decimal("0.00")
    return round_money((numerator / denominator) * Decimal("100"))


def compute_project_profitability(
    budget: BudgetData,
    expenses: Iterable[ExpenseData],
    purchases: Iterable[PurchaseData],
    time_entries: Iterable[TimeEntryData],
    invoices: Iterable[InvoiceData],
) -> ProfitabilityReport:
    # 1. Revenus (exclut les factures annulées)
    invoiced_total = Decimal("0.00")
    collected_total = Decimal("0.00")
    for inv in invoices:
        if inv.status == "Annulée":
            continue
        invoiced_total += to_decimal(inv.total)
        collected_total += to_decimal(inv.paid)

    planned_revenue = round_money(budget.planned_revenue)
    invoiced_revenue = round_money(invoiced_total)
    collected_revenue = round_money(collected_total)
    revenue_basis = invoiced_revenue if invoiced_revenue > Decimal("0.00") else planned_revenue

    # 2. Dépenses réelles (les frais généraux `overhead` ne sont pas affectés à la marge chantier)
    actual_materials = Decimal("0.00")
    actual_labor_expenses = Decimal("0.00")
    actual_subcontract = Decimal("0.00")
    actual_other = Decimal("0.00")
    linked_purchase_ids: set[str] = set()

    for exp in expenses:
        amt = to_decimal(exp.amount)
        if exp.source_purchase_id:
            linked_purchase_ids.add(exp.source_purchase_id)
        if exp.category == "overhead":
            continue
        if exp.category == "materials":
            actual_materials += amt
        elif exp.category == "labor":
            actual_labor_expenses += amt
        elif exp.category == "subcontract":
            actual_subcontract += amt
        else:
            actual_other += amt

    # 3. Engagements achats NON encore comptabilisés en dépense (évite toute double comptabilisation)
    pending_purchase_commitments = Decimal("0.00")
    for pur in purchases:
        if pur.status == "Annulé":
            continue
        if pur.id in linked_purchase_ids:
            continue
        pending_purchase_commitments += to_decimal(pur.amount)

    # 4. Main-d'œuvre issue des saisies d'heures
    actual_hours = Decimal("0.00")
    actual_labor_from_hours = Decimal("0.00")
    for entry in time_entries:
        hrs = to_decimal(entry.hours)
        rate = to_decimal(entry.hourly_rate)
        actual_hours += hrs
        actual_labor_from_hours += hrs * rate

    planned_materials = round_money(budget.materials)
    planned_labor = round_money(budget.labor)
    planned_hours = round_money(budget.planned_hours)
    planned_subcontract = round_money(budget.subcontract)
    planned_other = round_money(budget.other)
    planned_total_cost = round_money(
        planned_materials + planned_labor + planned_subcontract + planned_other
    )

    actual_materials = round_money(actual_materials)
    actual_labor_from_hours = round_money(actual_labor_from_hours)
    actual_labor_expenses = round_money(actual_labor_expenses)
    actual_labor = round_money(actual_labor_from_hours + actual_labor_expenses)
    actual_hours = round_money(actual_hours)
    actual_subcontract = round_money(actual_subcontract)
    actual_other = round_money(actual_other)
    actual_total_cost = round_money(
        actual_materials + actual_labor + actual_subcontract + actual_other
    )
    pending_purchase_commitments = round_money(pending_purchase_commitments)

    # 5. Marges avant frais généraux et avant impôts
    forecast_margin = round_money(planned_revenue - planned_total_cost)
    forecast_margin_rate = _safe_pct(forecast_margin, planned_revenue)
    actual_margin = round_money(revenue_basis - actual_total_cost)
    actual_margin_rate = _safe_pct(actual_margin, revenue_basis)

    cost_variance = round_money(actual_total_cost - planned_total_cost)
    cost_variance_pct = _safe_pct(cost_variance, planned_total_cost)
    margin_variance = round_money(actual_margin - forecast_margin)
    hours_variance = round_money(actual_hours - planned_hours)

    # 6. Alertes explicables
    alerts: list[ProfitabilityAlert] = []
    if planned_total_cost > Decimal("0.00") and cost_variance > Decimal("0.00"):
        severity = "critical" if cost_variance_pct >= Decimal("10.00") else "warning"
        alerts.append(
            ProfitabilityAlert(
                code="COST_OVERRUN",
                severity=severity,
                message=(
                    f"Les coûts réels ({actual_total_cost}) dépassent le budget prévu "
                    f"({planned_total_cost}) de +{cost_variance} ({cost_variance_pct}%)."
                ),
                variance_amount=cost_variance,
            )
        )
    if planned_materials > Decimal("0.00") and actual_materials > planned_materials:
        diff = round_money(actual_materials - planned_materials)
        alerts.append(
            ProfitabilityAlert(
                code="MATERIALS_OVERRUN",
                severity="warning",
                message=(
                    f"Dépassement matériaux : {actual_materials} engagés vs {planned_materials} prévus (+{diff})."
                ),
                variance_amount=diff,
            )
        )
    if planned_hours > Decimal("0.00") and actual_hours > planned_hours:
        alerts.append(
            ProfitabilityAlert(
                code="HOURS_OVERRUN",
                severity="warning",
                message=(
                    f"Dépassement d'heures : {actual_hours} h saisies vs {planned_hours} h prévues (+{hours_variance} h)."
                ),
                variance_amount=hours_variance,
            )
        )
    if actual_margin < Decimal("0.00"):
        alerts.append(
            ProfitabilityAlert(
                code="NEGATIVE_MARGIN",
                severity="critical",
                message=(
                    f"Marge chantier négative avant frais généraux ({actual_margin}). "
                    "Vérifiez les coûts engagés et la facturation."
                ),
                variance_amount=actual_margin,
            )
        )
    if pending_purchase_commitments > Decimal("0.00"):
        alerts.append(
            ProfitabilityAlert(
                code="PENDING_PURCHASES",
                severity="info",
                message=(
                    f"{pending_purchase_commitments} d'achats ne sont pas encore convertis en dépense "
                    "(non inclus dans le réel pour éviter tout double comptage)."
                ),
                variance_amount=pending_purchase_commitments,
            )
        )

    return ProfitabilityReport(
        planned_revenue=planned_revenue,
        invoiced_revenue=invoiced_revenue,
        collected_revenue=collected_revenue,
        revenue_basis=revenue_basis,
        planned_materials=planned_materials,
        planned_labor=planned_labor,
        planned_hours=planned_hours,
        planned_subcontract=planned_subcontract,
        planned_other=planned_other,
        planned_total_cost=planned_total_cost,
        actual_materials=actual_materials,
        actual_labor_from_hours=actual_labor_from_hours,
        actual_labor_expenses=actual_labor_expenses,
        actual_labor=actual_labor,
        actual_hours=actual_hours,
        actual_subcontract=actual_subcontract,
        actual_other=actual_other,
        actual_total_cost=actual_total_cost,
        pending_purchase_commitments=pending_purchase_commitments,
        linked_purchase_count=len(linked_purchase_ids),
        forecast_margin=forecast_margin,
        forecast_margin_rate=forecast_margin_rate,
        actual_margin=actual_margin,
        actual_margin_rate=actual_margin_rate,
        cost_variance=cost_variance,
        cost_variance_pct=cost_variance_pct,
        margin_variance=margin_variance,
        hours_variance=hours_variance,
        alerts=alerts,
    )
