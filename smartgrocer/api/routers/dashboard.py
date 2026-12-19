from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query

from ...dashboard import kpis
from ..dependencies import get_db, require_roles

router = APIRouter(prefix="/api", tags=["dashboard"])


def _range(start: date | None, end: date | None) -> tuple[str, str, date | None]:
    today = date.today()
    start_date = start or (today - timedelta(days=29))
    end_inclusive = end or today
    end_exclusive = end_inclusive + timedelta(days=1)
    return start_date.isoformat(), end_exclusive.isoformat(), end_inclusive


@router.get("/dashboard/summary")
def dashboard_summary(
    start: date | None = None,
    end: date | None = None,
    conn=Depends(get_db),
    user=Depends(require_roles("owner", "admin")),
):
    start_iso, end_iso, _ = _range(start, end)
    return {
        "data": {
            "sales": kpis.sales_summary(conn, start_iso, end_iso),
            "daily": kpis.daily_series(conn, start_iso, end_iso),
            "stock_value": kpis.stock_value(conn),
            "low_stock": kpis.low_stock(conn, 50),
            "expiring": kpis.expiring(conn, 30),
            "customer_credit": kpis.credit_ageing(conn),
            "supplier_payables": kpis.supplier_payables(conn),
        }
    }


@router.get("/sales/daily")
def daily_sales(
    start: date | None = None,
    end: date | None = None,
    conn=Depends(get_db),
    user=Depends(require_roles("owner", "admin")),
):
    start_iso, end_iso, _ = _range(start, end)
    return {"data": kpis.daily_series(conn, start_iso, end_iso)}


@router.get("/sales/top-products")
def top_products(
    start: date | None = None,
    end: date | None = None,
    limit: int = Query(default=15, ge=1, le=500),
    by: str = Query(default="sales", pattern="^(sales|profit|qty)$"),
    conn=Depends(get_db),
    user=Depends(require_roles("owner", "admin")),
):
    start_iso, end_iso, _ = _range(start, end)
    return {"data": kpis.top_products(conn, start_iso, end_iso, limit=limit, by=by)}


@router.get("/inventory/summary")
def inventory_summary(
    limit: int = Query(default=50, ge=1, le=5000),
    conn=Depends(get_db),
    user=Depends(require_roles("owner", "admin", "cashier")),
):
    return {
        "data": {
            "stock_value": kpis.stock_value(conn),
            "low_stock": kpis.low_stock(conn, limit),
            "expiring": kpis.expiring(conn, 30),
        }
    }
