import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardFinance.css';

function formatCurrencyShort(value) {
  if (!Number.isFinite(value)) return '$0.00';
  if (Math.abs(value) >= 1000000) return `$${(value / 1000000).toFixed(2)}M`;
  if (Math.abs(value) >= 1000) return `$${(value / 1000).toFixed(2)}K`;
  return `$${value.toFixed(2)}`;
}

export default function DashboardFinance() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filters, setFilters] = useState({
    farm: '',
    month: new Date().toISOString().slice(0, 7),
  });

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [summaryRes, trendsRes] = await Promise.all([
        analyticsAPI.financialSummary(),
        analyticsAPI.financialTrends(),
      ]);

      setData({
        summary: summaryRes.data || {},
        trends: trendsRes.data || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load finance dashboard');
    } finally {
      setLoading(false);
    }
  };

  const onFilterChange = (e) => {
    const { name, value } = e.target;
    setFilters((prev) => ({ ...prev, [name]: value }));
  };

  const downloadCsv = async () => {
    try {
      const res = await analyticsAPI.exportReport('finance');
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'financial_export.csv';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Export failed');
    }
  };

  const summary = data?.summary?.summary || {};
  const trends = data?.trends?.trends || {};

  const farmMetrics = useMemo(() => {
    const raw = data?.summary?.farm_metrics || {};
    const rows = Object.entries(raw).map(([farmId, metrics]) => {
      const totalIncome = Number(metrics.total_income || 0);
      const totalExpense = Number(metrics.total_expense || 0);
      const net = totalIncome - totalExpense;
      return { farmId, totalIncome, totalExpense, net };
    });

    const farmFilter = filters.farm.trim().toLowerCase();
    return rows
      .filter((r) => (farmFilter ? String(r.farmId).toLowerCase().includes(farmFilter) : true))
      .sort((a, b) => b.totalIncome - a.totalIncome);
  }, [data, filters.farm]);

  const trendSeries = useMemo(() => {
    const daily = trends.daily || {};
    const x = Object.keys(daily).sort();
    const income = x.map((d) => Number(daily[d]?.income || 0));
    const expense = x.map((d) => Math.abs(Number(daily[d]?.expense || 0)));
    return { x, income, expense };
  }, [trends]);

  const categoryBreakdown = useMemo(() => {
    const cat = data?.summary?.by_category || {};
    const income = [];
    const expense = [];
    Object.entries(cat).forEach(([name, amount]) => {
      const val = Number(amount || 0);
      if (val >= 0) income.push({ name, value: val });
      else expense.push({ name, value: Math.abs(val) });
    });
    income.sort((a, b) => b.value - a.value);
    expense.sort((a, b) => b.value - a.value);
    return { income: income.slice(0, 8), expense: expense.slice(0, 8) };
  }, [data]);

  if (loading) return <div className="finance-loader">Loading financial data...</div>;
  if (error) return <div className="finance-error">Error: {error}</div>;

  const totalIncome = Number(summary.total_income || 0);
  const totalExpense = Number(summary.total_expense || 0);
  const netProfit = Number(summary.net_profit || 0);
  const margin = totalIncome ? (netProfit / totalIncome) * 100 : 0;

  return (
    <div className="dashboard-finance">
      <div className="finance-header">
        <h2>Financial Performance</h2>
      </div>

      <div className="finance-filters">
        <div className="filter-group">
          <label>Farm:</label>
          <input type="text" name="farm" value={filters.farm} onChange={onFilterChange} placeholder="Farm ID" />
        </div>
        <div className="filter-group">
          <label>Month/Year:</label>
          <input type="month" name="month" value={filters.month} onChange={onFilterChange} />
        </div>
      </div>

      <div className="finance-cards">
        <div className="kpi-card revenue-card">
          <div className="card-label">YTD Revenue</div>
          <div className="card-value">{formatCurrencyShort(totalIncome)}</div>
        </div>
        <div className="kpi-card expense-card">
          <div className="card-label">YTD Expense</div>
          <div className="card-value">{formatCurrencyShort(totalExpense)}</div>
        </div>
        <div className="kpi-card profit-card">
          <div className={`card-value ${netProfit >= 0 ? 'positive' : 'negative'}`}>{formatCurrencyShort(netProfit)}</div>
        </div>
        <div className="kpi-card margin-card">
          <div className="card-label">Profit Margin</div>
          <div className={`card-value ${margin >= 0 ? 'positive' : 'negative'}`}>{margin.toFixed(2)}%</div>
        </div>
      </div>

      <div className="finance-charts">
        <div className="chart-box">
          <h3>Revenue vs Expense Trend</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              { type: 'scatter', mode: 'lines+markers', name: 'Revenue', x: trendSeries.x, y: trendSeries.income },
              { type: 'scatter', mode: 'lines+markers', name: 'Expense', x: trendSeries.x, y: trendSeries.expense },
            ]}
            layout={{ height: 300, xaxis: { title: 'Date' }, yaxis: { title: 'Amount' } }}
          />
        </div>

        <div className="chart-box">
          <h3>Income by Category</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'pie',
                labels: categoryBreakdown.income.map((i) => i.name),
                values: categoryBreakdown.income.map((i) => i.value),
                textinfo: 'label+percent',
                hole: 0.4,
              },
            ]}
            layout={{ height: 300 }}
          />
        </div>

        <div className="chart-box">
          <h3>Expense by Category</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'pie',
                labels: categoryBreakdown.expense.map((i) => i.name),
                values: categoryBreakdown.expense.map((i) => i.value),
                textinfo: 'label+percent',
                hole: 0.4,
              },
            ]}
            layout={{ height: 300 }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Top Farms by Revenue</h3>
          <table className="farm-revenue-table">
            <thead>
              <tr>
                <th>Farm ID</th>
                <th>Revenue</th>
                <th>Expense</th>
                <th>Net Profit</th>
              </tr>
            </thead>
            <tbody>
              {farmMetrics.slice(0, 10).map((r) => (
                <tr key={r.farmId}>
                  <td>{r.farmId}</td>
                  <td className="positive">{formatCurrencyShort(r.totalIncome)}</td>
                  <td className="negative">{formatCurrencyShort(r.totalExpense)}</td>
                  <td className={r.net >= 0 ? 'positive' : 'negative'}>{formatCurrencyShort(r.net)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="finance-actions">
        <button className="btn-export" onClick={downloadCsv}>Export CSV</button>
        <button className="btn-refresh" onClick={fetchData}>Refresh Data</button>
      </div>
    </div>
  );
}
