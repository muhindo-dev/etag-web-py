"""
CLI entrypoint for Financial Analytics (B6-01)

Usage:
    python -m orchestration.analyze_financial_metrics --days 90
    python -m orchestration.analyze_financial_metrics --days 90 --farm_id 128
"""

import argparse
import sys

from analysis.financial_analytics import generate_financial_report


def main():
    parser = argparse.ArgumentParser(
        description="Generate financial analytics report for farm(s)"
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Number of days to look back (default: 90)",
    )
    parser.add_argument(
        "--farm_id",
        type=int,
        default=None,
        help="Optional farm ID to filter by",
    )
    parser.add_argument(
        "--skip-forecast",
        action="store_true",
        help="Skip 30-day cashflow forecast",
    )

    args = parser.parse_args()

    try:
        report = generate_financial_report(
            days=args.days,
            farm_id=args.farm_id,
            include_forecast=not args.skip_forecast,
        )

        if report is None:
            print("ERROR: No financial data available for the given parameters.", file=sys.stderr)
            sys.exit(1)

        print(f"✓ Financial report generated successfully.")
        print(f"  Period: {report['period']['start_date']} to {report['period']['end_date']}")
        print(f"  Total Income: ${report['summary']['total_income']:,.2f}")
        print(f"  Total Expense: ${report['summary']['total_expense']:,.2f}")
        print(f"  Net Profit: ${report['summary']['net_profit']:,.2f}")
        print(f"  Profitability: {report['summary']['profitability_pct']}%")
        print(f"  Farm Count: {len(report['farm_metrics'])}")

        if "forecast_30_days" in report:
            print(f"\n  30-Day Forecast:")
            print(f"    Forecasted Income: ${report['forecast_30_days']['forecasted_income']:,.2f}")
            print(f"    Forecasted Expense: ${report['forecast_30_days']['forecasted_expense']:,.2f}")
            print(f"    Forecasted Net: ${report['forecast_30_days']['forecasted_net']:,.2f}")

    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
