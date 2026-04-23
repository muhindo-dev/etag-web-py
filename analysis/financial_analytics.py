"""
Financial Analytics Module (B6-01) - Corrected for Actual Schema

Analyzes farm financial health across transactions, expenses, revenue, and profitability.
Provides metrics for income/expense trends, cost per unit, and cashflow forecasting.

Uses: transactions (transaction_date, is_income, amount), events (created_at)
Note: transaction_date may be NULL, so we fall back to created_at

Usage:
    python -m orchestration.analyze_financial_metrics --days 90
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_settings

logger = logging.getLogger(__name__)


def _get_db_latest_date():
    """Get the latest date from events table for anchoring analyses."""
    with get_session() as session:
        result = session.execute(text("SELECT MAX(created_at) FROM events")).scalar()
        if result:
            return result.date() if hasattr(result, 'date') else result
        return datetime.now().date()


def _get_dairy_production(farm_id=None, start_date=None, end_date=None):
    """Get dairy production metrics (milk liters) aggregated by farm/date."""
    with get_session() as session:
        query = """
            SELECT 
                farm_id,
                DATE(created_at) as event_date,
                COUNT(DISTINCT animal_id) as milking_animals,
                COALESCE(SUM(CAST(milk AS DECIMAL(10, 2))), 0) as milk_liters
            FROM events
            WHERE type = 'Milking'
        """
        params = {}

        if start_date:
            query += " AND DATE(created_at) >= :start_date"
            params["start_date"] = start_date

        if end_date:
            query += " AND DATE(created_at) <= :end_date"
            params["end_date"] = end_date

        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " GROUP BY farm_id, DATE(created_at) ORDER BY farm_id, event_date DESC"

        rows = session.execute(text(query), params).mappings().all()
        df = pd.DataFrame([dict(r) for r in rows]) if rows else pd.DataFrame()
        
        # Ensure numeric types
        if not df.empty:
            df["milk_liters"] = pd.to_numeric(df["milk_liters"], errors="coerce").fillna(0).astype(float)
        
        return df


def get_transactions_data(farm_id=None, start_date=None, end_date=None):
    """
    Extract transaction data from DB.
    Note: transaction_date may be NULL, so we use COALESCE with created_at
    """
    with get_session() as session:
        query = """
            SELECT 
                farm_id, 
                COALESCE(transaction_date, created_at) as trans_date,
                is_income, 
                amount, 
                description, 
                created_at 
            FROM transactions 
            WHERE 1=1
        """
        params = {}

        if start_date:
            query += " AND DATE(COALESCE(transaction_date, created_at)) >= :start_date"
            params["start_date"] = start_date

        if end_date:
            query += " AND DATE(COALESCE(transaction_date, created_at)) <= :end_date"
            params["end_date"] = end_date

        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " ORDER BY COALESCE(transaction_date, created_at) DESC"

        rows = session.execute(text(query), params).mappings().all()
        df = pd.DataFrame([dict(r) for r in rows])

        if df.empty:
            return df

        # Clean data - ensure all are proper Python types (not Decimal)
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0).astype(float)
        df["trans_date"] = pd.to_datetime(df["trans_date"])
        df["is_income"] = df["is_income"].astype(bool)

        return df


def compute_income_expense_breakdown(df):
    """Compute income and expense totals by description category."""
    if df.empty:
        return {
            "income_by_category": {},
            "expense_by_category": {},
            "total_income": 0,
            "total_expense": 0,
            "net_profit": 0,
        }

    income_df = df[df["is_income"] == True]
    expense_df = df[df["is_income"] == False]

    income_by_desc = (
        income_df.groupby("description")["amount"].sum().to_dict() if not income_df.empty else {}
    )
    expense_by_desc = (
        expense_df.groupby("description")["amount"].sum().to_dict() if not expense_df.empty else {}
    )

    total_income = float(income_df["amount"].sum()) if not income_df.empty else 0
    total_expense = float(expense_df["amount"].sum()) if not expense_df.empty else 0

    return {
        "income_by_category": income_by_desc,
        "expense_by_category": expense_by_desc,
        "total_income": total_income,
        "total_expense": total_expense,
        "net_profit": total_income - total_expense,
    }


def compute_financial_trends(df, granularity="daily"):
    """Compute daily/weekly/monthly trends for income, expense, net profit."""
    if df.empty:
        return []

    df = df.copy()
    freq = {"daily": "D", "weekly": "W", "monthly": "M"}.get(granularity, "D")

    income_df = df[df["is_income"] == True].set_index("trans_date")["amount"].resample(freq).sum()
    expense_df = df[df["is_income"] == False].set_index("trans_date")["amount"].resample(freq).sum()

    trends = []
    all_dates = set(income_df.index) | set(expense_df.index)

    for date in sorted(all_dates):
        income = float(income_df.get(date, 0))
        expense = float(expense_df.get(date, 0))
        trends.append(
            {"date": date.strftime("%Y-%m-%d"), "income": income, "expense": expense, "net_profit": income - expense}
        )

    return trends


def compute_farm_financial_metrics(df, dairy_df=None):
    """Compute per-farm profitability metrics."""
    if df.empty:
        return {"farm_metrics": {}, "profitability_rank": []}

    farm_metrics = {}

    for farm_id, farm_data in df.groupby("farm_id"):
        income = float(farm_data[farm_data["is_income"] == True]["amount"].sum())
        expense = float(farm_data[farm_data["is_income"] == False]["amount"].sum())
        net_profit = income - expense

        cost_per_liter = None
        if dairy_df is not None and not dairy_df.empty:
            farm_dairy = dairy_df[dairy_df["farm_id"] == farm_id]
            if not farm_dairy.empty:
                total_milk = farm_dairy["milk_liters"].sum()
                if total_milk > 0:
                    cost_per_liter = round(expense / total_milk, 2)

        farm_metrics[str(farm_id)] = {
            "farm_id": farm_id,
            "total_income": round(income, 2),
            "total_expense": round(expense, 2),
            "net_profit": round(net_profit, 2),
            "profitability_pct": round((net_profit / income * 100) if income > 0 else 0, 2),
            "cost_per_liter": cost_per_liter,
        }

    profitability_rank = sorted(farm_metrics.values(), key=lambda x: x["net_profit"], reverse=True)[:10]

    return {"farm_metrics": farm_metrics, "profitability_rank": profitability_rank}


def forecast_cashflow(df, days_ahead=30):
    """Simple linear regression forecast of income/expense for next N days."""
    if df.empty or len(df) < 2:
        return {"forecasted_income": 0, "forecasted_expense": 0, "forecasted_net": 0}

    try:
        from sklearn.linear_model import LinearRegression
        from numpy import array

        df = df.copy()
        df["day_num"] = (df["trans_date"] - df["trans_date"].min()).dt.days

        # Income forecast
        income_df = df[df["is_income"] == True]
        if not income_df.empty and len(income_df) > 1:
            X = income_df["day_num"].values.reshape(-1, 1)
            y = income_df["amount"].values
            model = LinearRegression().fit(X, y)
            forecasted_income = max(0, float(model.predict(array([[len(df) + days_ahead]]))[0]))
        else:
            forecasted_income = 0

        # Expense forecast
        expense_df = df[df["is_income"] == False]
        if not expense_df.empty and len(expense_df) > 1:
            X = expense_df["day_num"].values.reshape(-1, 1)
            y = expense_df["amount"].values
            model = LinearRegression().fit(X, y)
            forecasted_expense = max(0, float(model.predict(array([[len(df) + days_ahead]]))[0]))
        else:
            forecasted_expense = 0

        return {
            "forecasted_income": round(forecasted_income, 2),
            "forecasted_expense": round(forecasted_expense, 2),
            "forecasted_net": round(forecasted_income - forecasted_expense, 2),
        }

    except Exception as e:
        logger.warning(f"Cashflow forecast failed: {e}. Returning zeros.")
        return {"forecasted_income": 0, "forecasted_expense": 0, "forecasted_net": 0}


def generate_financial_report(days=90, include_forecast=True, farm_id=None):
    """Orchestrator: assemble complete financial report."""
    logger.info(f"Generating financial report for {days} days (farm_id={farm_id})")

    latest_date = _get_db_latest_date()
    start_date = latest_date - timedelta(days=days)

    transactions_df = get_transactions_data(farm_id=farm_id, start_date=start_date, end_date=latest_date)

    if transactions_df.empty:
        logger.warning(f"No transaction data found for {farm_id=}, {start_date=}, {latest_date=}")
        return None

    dairy_df = _get_dairy_production(farm_id=farm_id, start_date=start_date, end_date=latest_date)

    breakdown = compute_income_expense_breakdown(transactions_df)
    daily_trends = compute_financial_trends(transactions_df, granularity="daily")
    weekly_trends = compute_financial_trends(transactions_df, granularity="weekly")
    farm_metrics_dict = compute_farm_financial_metrics(transactions_df, dairy_df)

    forecast = forecast_cashflow(transactions_df, days_ahead=30) if include_forecast else {}

    report = {
        "period": {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": latest_date.strftime("%Y-%m-%d"),
            "days": days,
        },
        "summary": {
            "total_income": breakdown["total_income"],
            "total_expense": breakdown["total_expense"],
            "net_profit": breakdown["net_profit"],
            "profitability_pct": round(
                (breakdown["net_profit"] / breakdown["total_income"] * 100)
                if breakdown["total_income"] > 0
                else 0,
                2,
            ),
        },
        "by_category": {
            "income": breakdown["income_by_category"],
            "expense": breakdown["expense_by_category"],
        },
        "trends": {"daily": daily_trends, "weekly": weekly_trends},
        "farm_metrics": farm_metrics_dict["farm_metrics"],
        "profitability_rank": farm_metrics_dict["profitability_rank"],
    }

    if include_forecast:
        report["forecast_30_days"] = forecast

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "financial"
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    output_file = output_dir / f"financial_report_{timestamp}.json"

    with open(output_file, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Financial report saved to {output_file}")

    return report
