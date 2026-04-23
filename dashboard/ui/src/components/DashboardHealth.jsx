import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardHealth.css';

function riskLevel(score) {
  if (score < 0.3) return 'low';
  if (score < 0.7) return 'medium';
  return 'high';
}

export default function DashboardHealth() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filters, setFilters] = useState({
    farm: '',
    district: '',
    startDate: '',
    endDate: '',
  });

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [diseaseRes, mortalityRes, warningsRes, qualityRes] = await Promise.all([
        analyticsAPI.diseaseRisk(),
        analyticsAPI.mortalityRisk(),
        analyticsAPI.earlyWarnings(),
        analyticsAPI.quality(),
      ]);

      setData({
        diseaseRisk: diseaseRes.data || {},
        mortalityRisk: mortalityRes.data || {},
        earlyWarnings: warningsRes.data || {},
        quality: qualityRes.data || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load health dashboard');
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
      const res = await analyticsAPI.exportReport('health');
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'health_risk_export.csv';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Export failed');
    }
  };

  const farmsCombined = useMemo(() => {
    if (!data) return [];
    const disease = data.diseaseRisk?.farms || {};
    const mortality = data.mortalityRisk?.farms || {};
    const farmIds = Array.from(new Set([...Object.keys(disease), ...Object.keys(mortality)]));

    const out = farmIds.map((farmId) => {
      const diseaseScore = Number(disease[farmId]?.score || 0);
      const mortalityScore = Number(mortality[farmId]?.score || 0);
      return {
        farmId,
        diseaseScore,
        mortalityScore,
        combinedScore: (diseaseScore + mortalityScore) / 2,
      };
    });

    const farmFilter = filters.farm.trim().toLowerCase();
    return out
      .filter((r) => (farmFilter ? String(r.farmId).toLowerCase().includes(farmFilter) : true))
      .sort((a, b) => b.combinedScore - a.combinedScore);
  }, [data, filters.farm]);

  const warningsFiltered = useMemo(() => {
    const warnings = data?.earlyWarnings?.warnings || [];
    const farmFilter = filters.farm.trim().toLowerCase();
    const start = filters.startDate ? new Date(filters.startDate) : null;
    const end = filters.endDate ? new Date(filters.endDate) : null;

    return warnings.filter((w) => {
      const farmOk = farmFilter ? String(w.farm_id || '').toLowerCase().includes(farmFilter) : true;
      const created = w.created_at ? new Date(w.created_at) : null;
      const startOk = start && created ? created >= start : true;
      const endOk = end && created ? created <= end : true;
      return farmOk && startOk && endOk;
    });
  }, [data, filters]);

  const riskCounts = useMemo(() => {
    const counts = { low: 0, medium: 0, high: 0 };
    farmsCombined.forEach((r) => {
      counts[riskLevel(r.combinedScore)] += 1;
    });
    return counts;
  }, [farmsCombined]);

  const timelineByDay = useMemo(() => {
    const map = {};
    warningsFiltered.forEach((w) => {
      const d = (w.created_at || '').slice(0, 10);
      if (!d) return;
      map[d] = (map[d] || 0) + 1;
    });
    const days = Object.keys(map).sort();
    return {
      x: days,
      y: days.map((d) => map[d]),
    };
  }, [warningsFiltered]);

  if (loading) return <div className="health-loader">Loading health data...</div>;
  if (error) return <div className="health-error">Error: {error}</div>;

  const warningCount = warningsFiltered.length;
  const qualityScore = data?.quality?.overall_score ? Math.round(data.quality.overall_score * 100) : 0;

  return (
    <div className="dashboard-health">
      <div className="health-header">
        <h2>Health and Risk Overview</h2>
      </div>

      <div className="health-filters">
        <div className="filter-group">
          <label>Farm:</label>
          <input type="text" name="farm" value={filters.farm} onChange={onFilterChange} placeholder="Farm ID" />
        </div>
        <div className="filter-group">
          <label>District:</label>
          <input type="text" name="district" value={filters.district} onChange={onFilterChange} placeholder="District" />
        </div>
        <div className="filter-group">
          <label>Start Date:</label>
          <input type="date" name="startDate" value={filters.startDate} onChange={onFilterChange} />
        </div>
        <div className="filter-group">
          <label>End Date:</label>
          <input type="date" name="endDate" value={filters.endDate} onChange={onFilterChange} />
        </div>
      </div>

      <div className="health-cards">
        <div className="kpi-card disease-card">
          <div className="card-label">High Risk Farms</div>
          <div className="card-value">{riskCounts.high}</div>
          <div className="card-breakdown">Medium {riskCounts.medium} | Low {riskCounts.low}</div>
        </div>
        <div className="kpi-card mortality-card">
          <div className="card-label">Active Warnings</div>
          <div className="card-value">{warningCount}</div>
          <div className="card-breakdown">Filtered by selected dates and farm</div>
        </div>
        <div className="kpi-card quality-card">
          <div className="card-label">Data Quality</div>
          <div className="card-value">{qualityScore}%</div>
          <div className="card-breakdown">Latest scorecard quality index</div>
        </div>
      </div>

      <div className="health-charts">
        <div className="chart-box">
          <h3>Risk Distribution</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'bar',
                x: ['Low', 'Medium', 'High'],
                y: [riskCounts.low, riskCounts.medium, riskCounts.high],
                marker: { color: ['#C49A6C', '#8A4F08', '#6B3C00'] },
              },
            ]}
            layout={{ height: 280 }}
          />
        </div>

        <div className="chart-box">
          <h3>Warnings Timeline</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'scatter',
                mode: 'lines+markers',
                x: timelineByDay.x,
                y: timelineByDay.y,
                line: { color: '#6B3C00' },
              },
            ]}
            layout={{ height: 280, xaxis: { title: 'Date' }, yaxis: { title: 'Warnings' } }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Top Farms by Combined Risk</h3>
          <table className="risk-table">
            <thead>
              <tr>
                <th>Farm ID</th>
                <th>Disease Risk</th>
                <th>Mortality Risk</th>
                <th>Combined Risk</th>
              </tr>
            </thead>
            <tbody>
              {farmsCombined.slice(0, 10).map((row) => (
                <tr key={row.farmId}>
                  <td>{row.farmId}</td>
                  <td>{(row.diseaseScore * 100).toFixed(1)}%</td>
                  <td>{(row.mortalityScore * 100).toFixed(1)}%</td>
                  <td>{(row.combinedScore * 100).toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="health-actions">
        <button className="btn-export" onClick={downloadCsv}>Export CSV</button>
        <button className="btn-refresh" onClick={fetchData}>Refresh Data</button>
      </div>
    </div>
  );
}
