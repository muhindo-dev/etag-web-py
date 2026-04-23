import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardVaccination.css';

export default function DashboardVaccination() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filters, setFilters] = useState({ farm: '', district: '' });

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [summaryRes, trendsRes] = await Promise.all([
        analyticsAPI.vaccinationSummary(),
        analyticsAPI.vaccinationTrends(),
      ]);
      setData({
        summary: summaryRes.data || {},
        trends: trendsRes.data || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load vaccination dashboard');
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
      const res = await analyticsAPI.exportReport('vaccination');
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'vaccination_export.csv';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Export failed');
    }
  };

  const summary = data?.summary?.summary || {};
  const campaignBreakdown = data?.summary?.campaign_breakdown || [];
  const districtMetrics = data?.summary?.district_metrics || {};
  const trendsWeekly = data?.trends?.trends?.weekly || [];
  const farmAnalysis = data?.trends?.farm_analysis || {};

  const districtRows = useMemo(
    () => Object.values(districtMetrics).sort((a, b) => Number(b.total_animals_vaccinated || 0) - Number(a.total_animals_vaccinated || 0)),
    [districtMetrics]
  );

  const farmRows = useMemo(() => {
    const rows = Object.values(farmAnalysis.farm_metrics || {});
    const farmFilter = filters.farm.trim().toLowerCase();
    const districtFilter = filters.district.trim().toLowerCase();

    return rows
      .filter((item) => {
        const farmOk = farmFilter ? String(item.farm_id || '').toLowerCase().includes(farmFilter) : true;
        const districtOk = districtFilter ? String(item.district_id || '').toLowerCase().includes(districtFilter) : true;
        return farmOk && districtOk;
      })
      .sort((a, b) => Number(b.total_animals_vaccinated || 0) - Number(a.total_animals_vaccinated || 0));
  }, [farmAnalysis, filters]);

  if (loading) return <div className="vaccination-loader">Loading vaccination data...</div>;
  if (error) return <div className="vaccination-error">Error: {error}</div>;

  return (
    <div className="dashboard-vaccination">
      <div className="vaccination-header">
        <h2>Preventive Health and Vaccination Coverage</h2>
      </div>

      <div className="vaccination-filters">
        <div className="filter-group">
          <label>Farm:</label>
          <input type="text" name="farm" value={filters.farm} onChange={onFilterChange} placeholder="Farm ID" />
        </div>
        <div className="filter-group">
          <label>District:</label>
          <input type="text" name="district" value={filters.district} onChange={onFilterChange} placeholder="District ID" />
        </div>
      </div>

      <div className="vaccination-cards">
        <div className="kpi-card doses-card">
          <div className="card-label">Total Doses</div>
          <div className="card-value">{Number(summary.total_doses || 0).toLocaleString()}</div>
        </div>
        <div className="kpi-card animals-card">
          <div className="card-label">Animals Vaccinated</div>
          <div className="card-value">{Number(summary.total_animals_vaccinated || 0).toLocaleString()}</div>
        </div>
        <div className="kpi-card campaigns-card">
          <div className="card-label">Campaign Batches</div>
          <div className="card-value">{Number(summary.campaign_batches || 0).toLocaleString()}</div>
        </div>
        <div className="kpi-card ratio-card">
          <div className="card-label">Dose/Animal Ratio</div>
          <div className="card-value">{Number(summary.dose_to_animal_ratio || 0).toFixed(2)}</div>
        </div>
      </div>

      <div className="vaccination-charts">
        <div className="chart-box">
          <h3>Weekly Vaccination Throughput</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'scatter',
                mode: 'lines+markers',
                name: 'Animals Vaccinated',
                x: trendsWeekly.map((r) => r.date),
                y: trendsWeekly.map((r) => Number(r.animals_vaccinated || 0)),
                line: { color: '#6B3C00' },
              },
              {
                type: 'scatter',
                mode: 'lines+markers',
                name: 'Doses',
                x: trendsWeekly.map((r) => r.date),
                y: trendsWeekly.map((r) => Number(r.doses || 0)),
                line: { color: '#A36826' },
              },
            ]}
            layout={{ height: 300, xaxis: { title: 'Date' }, yaxis: { title: 'Volume' } }}
          />
        </div>

        <div className="chart-box">
          <h3>Campaign Batch Distribution</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'bar',
                x: campaignBreakdown.slice(0, 10).map((r) => r.vaccination_batch_number),
                y: campaignBreakdown.slice(0, 10).map((r) => Number(r.total_animals_vaccinated || 0)),
                marker: { color: '#8A4F08' },
              },
            ]}
            layout={{ height: 300, xaxis: { title: 'Batch' }, yaxis: { title: 'Animals Vaccinated' } }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Top Districts by Vaccination Activity</h3>
          <table className="vaccination-table">
            <thead>
              <tr>
                <th>District</th>
                <th>Active Farms</th>
                <th>Records</th>
                <th>Doses</th>
                <th>Animals Vaccinated</th>
                <th>Ratio</th>
              </tr>
            </thead>
            <tbody>
              {districtRows.slice(0, 12).map((row) => (
                <tr key={row.district_id}>
                  <td>{row.district_id}</td>
                  <td>{row.active_farms}</td>
                  <td>{row.records}</td>
                  <td>{Number(row.total_doses || 0).toLocaleString()}</td>
                  <td>{Number(row.total_animals_vaccinated || 0).toLocaleString()}</td>
                  <td>{Number(row.dose_to_animal_ratio || 0).toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="chart-box full-width">
          <h3>Farm Coverage Watchlist</h3>
          <table className="vaccination-table">
            <thead>
              <tr>
                <th>Farm ID</th>
                <th>District</th>
                <th>Records</th>
                <th>Doses</th>
                <th>Animals Vaccinated</th>
                <th>Ratio</th>
              </tr>
            </thead>
            <tbody>
              {farmRows.slice(0, 15).map((row) => (
                <tr key={row.farm_id}>
                  <td>{row.farm_id}</td>
                  <td>{row.district_id}</td>
                  <td>{row.records}</td>
                  <td>{Number(row.total_doses || 0).toLocaleString()}</td>
                  <td>{Number(row.total_animals_vaccinated || 0).toLocaleString()}</td>
                  <td className={Number(row.dose_to_animal_ratio || 0) > 1.15 || Number(row.dose_to_animal_ratio || 0) < 0.85 ? 'ratio-alert' : ''}>
                    {Number(row.dose_to_animal_ratio || 0).toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="vaccination-actions">
        <button className="btn-export" onClick={downloadCsv}>Export CSV</button>
        <button className="btn-refresh" onClick={fetchData}>Refresh Data</button>
      </div>
    </div>
  );
}