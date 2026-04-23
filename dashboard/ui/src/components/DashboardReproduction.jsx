import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardReproduction.css';

export default function DashboardReproduction() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filters, setFilters] = useState({ farm: '', species: '' });

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [summaryRes, pregnanciesRes] = await Promise.all([
        analyticsAPI.reproductionSummary(),
        analyticsAPI.reproductionPregnancies(),
      ]);
      setData({
        summary: summaryRes.data || {},
        pregnancies: pregnanciesRes.data || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load reproduction dashboard');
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
      const res = await analyticsAPI.exportReport('reproduction');
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'reproduction_export.csv';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Export failed');
    }
  };

  const summary = data?.summary?.summary || {};
  const pregnancyStatus = data?.summary?.pregnancy_status_distribution || {};
  const pregnancyAnalytics = data?.summary?.pregnancy_analytics || {};
  const fertility = data?.summary?.fertility_score || {};
  const active = data?.pregnancies?.active_pregnancies || {};
  const calvingInterval = data?.pregnancies?.calving_interval || {};

  const activeRows = useMemo(() => {
    const rows = active.pregnancies || [];
    const farmFilter = filters.farm.trim().toLowerCase();
    return rows.filter((r) => (farmFilter ? String(r.farm_id).toLowerCase().includes(farmFilter) : true));
  }, [active, filters.farm]);

  const calvingFarmRows = useMemo(() => {
    const dist = calvingInterval.farm_distribution || {};
    return Object.entries(dist).map(([farmId, m]) => ({ farmId, ...m }));
  }, [calvingInterval]);

  const fertilityRows = useMemo(() => {
    const rows = fertility.farm_breakdown || {};
    return Object.entries(rows).map(([farmId, m]) => ({ farmId, ...m }));
  }, [fertility]);

  if (loading) return <div className="reproduction-loader">Loading reproduction data...</div>;
  if (error) return <div className="reproduction-error">Error: {error}</div>;

  const totalActive = Number(active.pregnancy_count || 0);
  const avgCalvingDays = Number(calvingInterval.herd_avg_days || 0);
  const fertilityScore = Number(fertility.herd_fertility_score || 0);
  const breedingEfficiency = Number((pregnancyAnalytics.success_rate || 0) * 100);

  return (
    <div className="dashboard-reproduction">
      <div className="reproduction-header">
        <h2>Reproduction and Breeding</h2>
      </div>

      <div className="reproduction-filters">
        <div className="filter-group">
          <label>Farm:</label>
          <input type="text" name="farm" value={filters.farm} onChange={onFilterChange} placeholder="Farm ID" />
        </div>
        <div className="filter-group">
          <label>Species:</label>
          <select name="species" value={filters.species} onChange={onFilterChange}>
            <option value="">All Species</option>
            <option value="cattle">Cattle</option>
            <option value="goat">Goat</option>
            <option value="sheep">Sheep</option>
          </select>
        </div>
      </div>

      <div className="reproduction-cards">
        <div className="kpi-card pregnancies-card">
          <div className="card-label">Active Pregnancies</div>
          <div className="card-value">{totalActive}</div>
        </div>
        <div className="kpi-card calving-card">
          <div className="card-label">Calving Interval</div>
          <div className="card-value">{Math.round(avgCalvingDays)} days</div>
        </div>
        <div className="kpi-card fertility-card">
          <div className={`card-value ${fertilityScore < 3 ? 'good' : 'fair'}`}>{fertilityScore.toFixed(1)}</div>
          <div className="card-label">Fertility Score</div>
        </div>
        <div className="kpi-card efficiency-card">
          <div className="card-label">Breeding Efficiency</div>
          <div className="card-value">{breedingEfficiency.toFixed(2)}%</div>
        </div>
      </div>

      <div className="reproduction-charts">
        <div className="chart-box">
          <h3>Pregnancy Status Distribution</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'pie',
                labels: Object.keys(pregnancyStatus),
                values: Object.values(pregnancyStatus),
                hole: 0.45,
                textinfo: 'label+percent',
              },
            ]}
            layout={{ height: 300 }}
          />
        </div>

        <div className="chart-box">
          <h3>Fertility Score by Farm</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'bar',
                x: fertilityRows.slice(0, 10).map((r) => r.farmId),
                y: fertilityRows.slice(0, 10).map((r) => Number(r.fertility_score || 0)),
              },
            ]}
            layout={{ height: 300, xaxis: { title: 'Farm' }, yaxis: { title: 'Score' } }}
          />
        </div>

        <div className="chart-box">
          <h3>Calving Interval Distribution</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'histogram',
                x: calvingFarmRows.map((r) => Number(r.avg_calving_interval || 0)),
                nbinsx: 10,
              },
            ]}
            layout={{ height: 300, xaxis: { title: 'Avg Calving Interval (days)' }, yaxis: { title: 'Farms' } }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Active Pregnancies</h3>
          <table className="pregnancies-table">
            <thead>
              <tr>
                <th>Animal ID</th>
                <th>Farm ID</th>
                <th>Conception Date</th>
                <th>Expected Calving</th>
                <th>Days Until Calving</th>
                <th>Stage</th>
              </tr>
            </thead>
            <tbody>
              {activeRows.slice(0, 12).map((p) => (
                <tr key={p.pregnancy_id}>
                  <td>{p.animal_id}</td>
                  <td>{p.farm_id}</td>
                  <td>{p.conception_date || 'N/A'}</td>
                  <td>{p.expected_calving_date || 'N/A'}</td>
                  <td className={Number(p.days_until_calving) < 0 ? 'overdue' : ''}>{p.days_until_calving}</td>
                  <td className={`stage-${p.pregnancy_stage}`}>{p.pregnancy_stage}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="reproduction-actions">
        <button className="btn-export" onClick={downloadCsv}>Export CSV</button>
        <button className="btn-refresh" onClick={fetchData}>Refresh Data</button>
      </div>
    </div>
  );
}
