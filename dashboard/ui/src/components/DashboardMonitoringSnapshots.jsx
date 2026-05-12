import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  FiAlertTriangle,
  FiBarChart2,
  FiCheckCircle,
  FiClock,
  FiLayers,
  FiPlay,
  FiRefreshCcw,
  FiShield,
  FiTrash2,
  FiX,
} from 'react-icons/fi';
import { monitoringAPI } from '../services/api';
import '../styles/DashboardMonitoring.css';

function todayIsoLocal() {
  const now = new Date();
  const local = new Date(now.getTime() - (now.getTimezoneOffset() * 60000));
  return local.toISOString().slice(0, 10);
}

function daysAgoIsoLocal(days) {
  const now = new Date();
  now.setDate(now.getDate() - Number(days || 0));
  const local = new Date(now.getTime() - (now.getTimezoneOffset() * 60000));
  return local.toISOString().slice(0, 10);
}

function dateTimeLocalPlusDays(days, hour = 9, minute = 0) {
  const next = new Date();
  next.setDate(next.getDate() + Number(days || 0));
  next.setHours(hour, minute, 0, 0);
  const local = new Date(next.getTime() - (next.getTimezoneOffset() * 60000));
  return local.toISOString().slice(0, 16);
}

function fmtDate(iso) {
  if (!iso) return '—';

  try {
    return new Date(iso).toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

function fmtDay(isoDate) {
  if (!isoDate) return '—';
  try {
    return new Date(`${isoDate}T00:00:00`).toLocaleDateString(undefined, {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    });
  } catch {
    return isoDate;
  }
}

function fmtDuration(startIso, endIso) {
  if (!startIso || !endIso) return '—';

  const diff = new Date(endIso) - new Date(startIso);
  if (Number.isNaN(diff) || diff < 0) return '—';
  if (diff < 1000) return `${diff}ms`;
  return `${(diff / 1000).toFixed(1)}s`;
}

function statusBadge(status) {
  const map = {
    healthy: { cls: 'snap-badge snap-badge--ok', label: 'Healthy' },
    warning: { cls: 'snap-badge snap-badge--warn', label: 'Warning' },
    critical: { cls: 'snap-badge snap-badge--crit', label: 'Critical' },
    no_data: { cls: 'snap-badge snap-badge--neutral', label: 'No Data' },
    completed: { cls: 'snap-badge snap-badge--ok', label: 'Done' },
    running: { cls: 'snap-badge snap-badge--warn', label: 'Running' },
    failed: { cls: 'snap-badge snap-badge--crit', label: 'Failed' },
    pass: { cls: 'snap-badge snap-badge--ok', label: 'Pass' },
    breach: { cls: 'snap-badge snap-badge--crit', label: 'Breach' },
    skipped: { cls: 'snap-badge snap-badge--neutral', label: 'Skipped' },
  };

  const value = map[status] || { cls: 'snap-badge snap-badge--neutral', label: status || '—' };
  return <span className={value.cls}>{value.label}</span>;
}

function scoreTone(score) {
  const pct = Number(score || 0);
  if (pct >= 75) return 'ok';
  if (pct >= 50) return 'warn';
  return 'crit';
}

function ScoreBar({ score }) {
  const pct = Math.max(0, Math.min(100, Number(score || 0)));
  const tone = scoreTone(pct);

  return (
    <div className="snap-score-bar">
      <div className={`snap-score-fill snap-score-fill--${tone}`} style={{ width: `${pct}%` }} />
      <span className="snap-score-label">{pct.toFixed(0)}%</span>
    </div>
  );
}

function SnapshotModal({ title, subtitle, onClose, children, wide = false }) {
  useEffect(() => {
    function onKeyDown(event) {
      if (event.key === 'Escape') onClose();
    }

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    document.addEventListener('keydown', onKeyDown);

    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [onClose]);

  return (
    <div className="snap-modal-overlay" onClick={onClose}>
      <div
        className={`snap-modal ${wide ? 'snap-modal--wide' : ''}`}
        onClick={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="snap-modal-head">
          <div>
            <div className="snap-modal-eyebrow">Snapshot History</div>
            <h3 className="snap-modal-title">{title}</h3>
            {subtitle ? <p className="snap-modal-subtitle">{subtitle}</p> : null}
          </div>
          <button type="button" className="snap-modal-close" onClick={onClose} aria-label="Close dialog">
            <FiX />
          </button>
        </div>
        <div className="snap-modal-body">{children}</div>
      </div>
    </div>
  );
}

function EmptyState({ title, body, action }) {
  return (
    <div className="snap-empty-state">
      <div className="snap-empty-icon">
        <FiBarChart2 />
      </div>
      <h3>{title}</h3>
      <p>{body}</p>
      {action}
    </div>
  );
}

function RunMetric({ label, value, tone = 'neutral' }) {
  return (
    <div className={`snap-run-metric snap-run-metric--${tone}`}>
      <span className="snap-run-metric-label">{label}</span>
      <strong className="snap-run-metric-value">{value}</strong>
    </div>
  );
}

function getRunFarmInfo(run) {
  const farmIds = Array.isArray(run?.farm_ids)
    ? run.farm_ids.map((id) => String(id)).filter(Boolean)
    : [];
  const farmNames = Array.isArray(run?.farm_names)
    ? run.farm_names.map((name) => String(name)).filter(Boolean)
    : [];

  if (farmIds.length > 1 || farmNames.length > 1) {
    const total = farmIds.length || farmNames.length;
    return {
      key: 'multi',
      farmIds,
      label: `${total} farms`,
    };
  }

  if (farmIds.length === 1 || farmNames.length === 1) {
    const id = farmIds[0] || '';
    const name = farmNames[0] || null;
    return {
      key: id || name || 'single',
      farmIds: id ? [id] : [],
      label: name || `Farm #${id}`,
    };
  }

  const farmId = run?.target_farm_id || run?.farm_id || run?.farm?.id || null;
  const farmName = run?.target_farm_name || run?.farm_name || run?.farm?.name || null;

  if (farmId || farmName) {
    const label = farmName ? String(farmName) : `Farm #${farmId}`;
    return {
      key: String(farmId || label),
      farmIds: farmId ? [String(farmId)] : [],
      label,
    };
  }

  return { key: 'all-tracked', farmIds: [], label: 'All tracked farms' };
}

/* ── Farm Performance Trend Chart ───────────────────────────────────────── */

function FarmTrendChart({ farmId, farmName }) {
  const [trend, setTrend] = useState([]);
  const [loading, setLoading] = useState(false);
  const [showChart, setShowChart] = useState(false);
  const chartRef = useRef(null);
  const plotlyRef = useRef(null);

  // Fetch trend data whenever farm changes
  useEffect(() => {
    if (!farmId) { setTrend([]); return; }
    let cancelled = false;
    setLoading(true);
    monitoringAPI.farmTrend(farmId, 60)
      .then((res) => { if (!cancelled) setTrend(res?.data?.data || []); })
      .catch(() => { if (!cancelled) setTrend([]); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [farmId]);

  // Draw chart once data + ref are ready
  useEffect(() => {
    if (!showChart || !chartRef.current || trend.length < 2) return;
    let alive = true;
    (async () => {
      const mod = await import('plotly.js-dist-min');
      plotlyRef.current = mod.default || mod;
      if (!alive || !chartRef.current) return;
      const Plotly = plotlyRef.current;

      const dates = trend.map((r) => r.snapshot_date || r.evaluated_at?.slice(0, 10) || '');
      const pct = trend.map((r) => Number(r.points_percent ?? 0));
      const dq = trend.map((r) => Number(r.total_data_quality_points ?? 0));
      const kpi = trend.map((r) => Number(r.total_kpi_points ?? 0));
      const maxAbsPointsSeries = trend.map((r) => {
        const dqVal = Math.abs(Number(r.total_data_quality_points ?? 0));
        const kpiVal = Math.abs(Number(r.total_kpi_points ?? 0));
        return Math.max(dqVal, kpiVal);
      });
      const statusColors = trend.map((r) => {
        const s = r.overall_status;
        if (s === 'healthy') return '#4a9e6a';
        if (s === 'warning') return '#c8922a';
        if (s === 'critical') return '#cc3a3a';
        return '#9a8370';
      });

      const data = [
        {
          x: dates, y: pct, type: 'scatter', mode: 'lines+markers', name: 'Score %',
          yaxis: 'y', line: { color: '#6b4020', width: 2.5 },
          marker: { color: statusColors, size: 7, line: { color: '#fff', width: 1.5 } },
          hovertemplate: '%{y:.0f}%<br>%{x}<extra>Score</extra>',
        },
        {
          x: dates, y: dq, type: 'scatter', mode: 'lines', name: 'DQ Pts',
          yaxis: 'y2', line: { color: '#5588cc', width: 1.5, dash: 'dot' },
          hovertemplate: '%{y:+d}<extra>DQ Pts</extra>',
        },
        {
          x: dates, y: kpi, type: 'scatter', mode: 'lines', name: 'KPI Pts',
          yaxis: 'y2', line: { color: '#4a9e6a', width: 1.5, dash: 'dot' },
          hovertemplate: '%{y:+d}<extra>KPI Pts</extra>',
        },
      ];

      const maxPts = Math.max(1, ...maxAbsPointsSeries);
      const layout = {
        autosize: true,
        margin: { l: 44, r: 44, t: 18, b: 48 },
        legend: { orientation: 'h', y: -0.22, font: { size: 11 } },
        xaxis: { type: 'category', tickangle: -35, tickfont: { size: 10 }, automargin: true },
        yaxis: { title: 'Score %', range: [0, 110], titlefont: { size: 11 }, tickfont: { size: 10 }, side: 'left' },
        yaxis2: { title: 'Points', overlaying: 'y', side: 'right', range: [-maxPts * 1.3, maxPts * 1.3], titlefont: { size: 11 }, tickfont: { size: 10 }, zeroline: true, zerolinecolor: '#ccc' },
        shapes: [
          { type: 'rect', xref: 'paper', yref: 'y', x0: 0, x1: 1, y0: 75, y1: 110, fillcolor: '#e8f7ee', opacity: 0.35, line: { width: 0 } },
          { type: 'rect', xref: 'paper', yref: 'y', x0: 0, x1: 1, y0: 50, y1: 75, fillcolor: '#fff8e6', opacity: 0.35, line: { width: 0 } },
          { type: 'rect', xref: 'paper', yref: 'y', x0: 0, x1: 1, y0: 0, y1: 50, fillcolor: '#fff0f0', opacity: 0.35, line: { width: 0 } },
        ],
        plot_bgcolor: '#fdfaf7',
        paper_bgcolor: '#fdfaf7',
      };

      Plotly.newPlot(chartRef.current, data, layout, { responsive: true, displaylogo: false, displayModeBar: false });
    })();
    return () => {
      alive = false;
      if (plotlyRef.current && chartRef.current) plotlyRef.current.purge(chartRef.current);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showChart, trend]);

  if (loading) return <div className="snap-trend-loading">Loading trend data…</div>;
  if (trend.length < 2) return null;

  const latest = trend[trend.length - 1];
  const prev = trend[trend.length - 2];
  const delta = Number(latest.points_percent ?? 0) - Number(prev.points_percent ?? 0);
  const deltaSign = delta > 0 ? '+' : '';
  const deltaTone = delta > 0 ? 'ok' : delta < 0 ? 'crit' : 'neutral';

  return (
    <div className="snap-trend-panel">
      <div className="snap-trend-head">
        <span className="snap-trend-title">Performance Trend — {farmName || `Farm #${farmId}`}</span>
        <div className="snap-trend-meta">
          <span className={`snap-trend-delta snap-trend-delta--${deltaTone}`}>{deltaSign}{delta.toFixed(0)}% vs prev</span>
          <span className="snap-trend-pts">
            Latest DQ/KPI: {Number(latest.total_data_quality_points ?? 0) > 0 ? '+' : ''}{Number(latest.total_data_quality_points ?? 0)} / {Number(latest.total_kpi_points ?? 0) > 0 ? '+' : ''}{Number(latest.total_kpi_points ?? 0)} pts
          </span>
          <span className="snap-trend-count">{trend.length} snapshots</span>
          <button type="button" className="snap-trend-toggle" onClick={() => setShowChart((v) => !v)}>
            {showChart ? 'Hide Chart ▲' : 'Show Chart ▼'}
          </button>
        </div>
      </div>
      {showChart && (
        <div className="snap-trend-chart" ref={chartRef} />
      )}
    </div>
  );
}

export default function DashboardMonitoringSnapshots() {
  const [runs, setRuns] = useState([]);
  const [activeFarms, setActiveFarms] = useState([]);
  const [runFilter, setRunFilter] = useState('active');
  const [farmFilter, setFarmFilter] = useState('all');
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [activeRunId, setActiveRunId] = useState(null);
  const [runDetail, setRunDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [activeSnapshotId, setActiveSnapshotId] = useState(null);
  const [expandedKpiIds, setExpandedKpiIds] = useState(() => new Set());
  const [showGenerateModal, setShowGenerateModal] = useState(false);
  const [generateStartDate, setGenerateStartDate] = useState(() => daysAgoIsoLocal(30));
  const [generateEndDate, setGenerateEndDate] = useState(todayIsoLocal);
  const [existingSnapshotBehavior, setExistingSnapshotBehavior] = useState('skip');
  const [keepResolvedOverrides, setKeepResolvedOverrides] = useState(true);

  // Resolve modal state
  const [resolveTarget, setResolveTarget] = useState(null); // { snapshotId, kpiName, kpiLabel, currentDqStatus, currentKpiStatus, currentDqPoints, currentKpiPoints }
  const [resolveForm, setResolveForm] = useState({
    resolution_note: '',
    override_dq_status: 'pass',
    override_dq_points: '0',
    override_kpi_status: 'pass',
    override_kpi_points: '0',
    next_tracking_start_at: dateTimeLocalPlusDays(7),
  });
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState('');
  const resolveNoteSuggestions = [
    'Reviewed and accepted for this period.',
    'Issue acknowledged; monitoring next cycle.',
    'Manual correction completed.',
    'Seasonal variance accepted.',
  ];

  const loadRuns = useCallback(async () => {
    setLoading(true);
    setError('');

    try {
      const [runsResponse, activeProfilesResponse] = await Promise.all([
        monitoringAPI.listRuns(100),
        monitoringAPI.listProfiles(true),
      ]);
      setRuns(runsResponse?.data?.data || []);

      const farms = (activeProfilesResponse?.data?.data || [])
        .map((profile) => {
          const farmId = profile?.farm_id ?? profile?.id;
          if (!farmId) return null;
          const farmName = profile?.farm_name || profile?.name || null;
          return {
            key: String(farmId),
            label: farmName ? String(farmName) : `Farm #${farmId}`,
          };
        })
        .filter(Boolean)
        .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));

      setActiveFarms(farms);
    } catch {
      setError('Failed to load snapshot runs.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  const activeSnapshot = useMemo(() => {
    if (!runDetail?.snapshots?.length || !activeSnapshotId) return null;
    return runDetail.snapshots.find((snapshot) => snapshot.id === activeSnapshotId) || null;
  }, [activeSnapshotId, runDetail]);

  // Reset accordion state when switching farms
  useEffect(() => { setExpandedKpiIds(new Set()); }, [activeSnapshotId]);

  useEffect(() => {
    if (farmFilter === 'all') return;
    if (!activeFarms.some((farm) => farm.key === farmFilter)) {
      setFarmFilter('all');
    }
  }, [activeFarms, farmFilter]);

  const activeFarmIds = useMemo(
    () => new Set(activeFarms.map((farm) => String(farm.key)).filter(Boolean)),
    [activeFarms],
  );

  const filteredRuns = useMemo(() => {
    const fromTs = fromDate ? new Date(`${fromDate}T00:00:00`).getTime() : null;
    const toTs = toDate ? new Date(`${toDate}T23:59:59.999`).getTime() : null;

    return runs.filter((run) => {
      const farm = getRunFarmInfo(run);
      const status = String(run?.status || '').toLowerCase();
      const runTs = new Date(
        run?.snapshot_date
          ? `${run.snapshot_date}T12:00:00`
          : (run?.completed_at || run?.started_at || run?.created_at || ''),
      ).getTime();

      if (runFilter === 'active') {
        // Default "Active" should only show runs tied to actively tracked farms.
        if (activeFarmIds.size > 0 && !farm.farmIds.some((id) => activeFarmIds.has(String(id)))) return false;
        if (typeof run?.is_active === 'boolean' && !run.is_active) return false;
        if (typeof run?.is_active !== 'boolean' && status === 'failed') return false;
      }

      if (farmFilter !== 'all' && !farm.farmIds.includes(String(farmFilter))) return false;
      if (fromTs && (Number.isNaN(runTs) || runTs < fromTs)) return false;
      if (toTs && (Number.isNaN(runTs) || runTs > toTs)) return false;

      return true;
    });
  }, [activeFarmIds, farmFilter, fromDate, runFilter, runs, toDate]);

  const latestRun = filteredRuns[0] || null;

  const stats = useMemo(
    () => {
      const latestDqPct = latestRun?.agg_dq_percent ?? null;
      const latestKpiPct = latestRun?.agg_kpi_percent ?? null;
      const hasPoints = (latestRun?.agg_max_points ?? 0) > 0;
      return {
        total: filteredRuns.length,
        lastDqPct: hasPoints ? latestDqPct : null,
        lastKpiPct: hasPoints ? latestKpiPct : null,
        lastDate: latestRun?.snapshot_date || latestRun?.completed_at || latestRun?.started_at || null,
        criticalRuns: filteredRuns.filter((run) => Number(run.farms_critical || 0) > 0).length,
      };
    },
    [filteredRuns, latestRun],
  );

  const isGenerateRangeInvalid = useMemo(() => {
    if (!generateStartDate || !generateEndDate) return false;
    return new Date(generateStartDate).getTime() > new Date(generateEndDate).getTime();
  }, [generateEndDate, generateStartDate]);

  const openGenerateModal = useCallback(() => {
    const today = todayIsoLocal();
    setGenerateStartDate(daysAgoIsoLocal(30));
    setGenerateEndDate(today);
    setExistingSnapshotBehavior('skip');
    setKeepResolvedOverrides(true);
    setShowGenerateModal(true);
  }, []);

  const handleGenerate = useCallback(async ({ startDate, endDate, behavior, forceReset } = {}) => {
    setGenerating(true);
    setError('');
    setSuccess('');

    try {
      const response = await monitoringAPI.runLive({
        run_mode: 'manual',
        trigger_source: 'ui',
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        existing_snapshot_behavior: behavior || 'skip',
        force_override_reset: forceReset || false,
      });

      const payload = response?.data?.data;
      if (payload?.message) {
        setSuccess(payload.message);
      } else if (payload?.range?.total_days) {
        setSuccess(`Snapshots persisted for ${payload.runs?.length || 0} day(s) in the selected range.`);
      } else {
        setSuccess('Snapshot generated successfully.');
      }
      setActiveRunId(null);
      setActiveSnapshotId(null);
      setRunDetail(null);
      await loadRuns();
    } catch (err) {
      setError(err?.response?.data?.message || 'Failed to generate snapshot.');
    } finally {
      setGenerating(false);
    }
  }, [loadRuns]);

  const handleOpenRun = useCallback(async (run) => {
    setActiveRunId(run.id);
    setActiveSnapshotId(null);
    setRunDetail(null);
    setDetailLoading(true);
    setError('');

    try {
      const response = await monitoringAPI.getRunSnapshots(run.id);
      const detail = response?.data?.data || null;
      setRunDetail(detail);
      if (detail?.snapshots?.length) {
        setActiveSnapshotId(detail.snapshots[0].id);
      }
    } catch {
      setError('Failed to load run details.');
    } finally {
      setDetailLoading(false);
    }
  }, []);

  function handleCloseRun() {
    setActiveRunId(null);
    setActiveSnapshotId(null);
    setRunDetail(null);
    setDetailLoading(false);
  }

  function openResolveModal(snapshot, kpi) {
    const defaultPositiveScore = Math.max(
      Number(kpi.point_weight ?? 0),
      Math.abs(Number(kpi.kpi_points ?? 0)),
      0,
    );

    setResolveTarget({
      snapshotId: snapshot.id,
      kpiName: kpi.kpi_name,
      kpiLabel: kpi.kpi_label,
      currentDqStatus: kpi.data_quality_status || '',
      currentKpiStatus: kpi.kpi_status || kpi.status || '',
      currentDqPoints: kpi.data_quality_points ?? '',
      currentKpiPoints: kpi.kpi_points ?? '',
      isAlreadyResolved: !!kpi.is_resolved,
      existingResolutionId: kpi.resolution_id || null,
    });
    setResolveForm({
      resolution_note: '',
      override_dq_status: 'pass',
      override_dq_points: '0',
      override_kpi_status: 'pass',
      override_kpi_points: String(defaultPositiveScore),
      next_tracking_start_at: dateTimeLocalPlusDays(7),
    });
    setResolveError('');
  }

  function closeResolveModal() {
    setResolveTarget(null);
    setResolveError('');
  }

  async function handleSubmitResolve(event) {
    event.preventDefault();
    if (!resolveTarget) return;
    const note = resolveForm.resolution_note.trim();
    if (!note) { setResolveError('Resolution note is required.'); return; }

    setResolving(true);
    setResolveError('');
    try {
      const payload = {
        resolution_note: note,
        override_dq_status: resolveForm.override_dq_status || null,
        override_kpi_status: resolveForm.override_kpi_status || null,
        override_dq_points: resolveForm.override_dq_points !== '' ? Number(resolveForm.override_dq_points) : null,
        override_kpi_points: resolveForm.override_kpi_points !== '' ? Number(resolveForm.override_kpi_points) : null,
        next_tracking_start_at: resolveForm.next_tracking_start_at || null,
      };
      const response = await monitoringAPI.resolveKpi(resolveTarget.snapshotId, resolveTarget.kpiName, payload);
      const updated = response?.data?.data;
      // Refresh the run detail so the KPI table reflects the override
      if (activeRunId) {
        const fresh = await monitoringAPI.getRunSnapshots(activeRunId);
        setRunDetail(fresh?.data?.data || null);
      }
      // Update snapshot totals in the runDetail inline from response
      if (updated?.snapshot) {
        setRunDetail((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            snapshots: prev.snapshots.map((s) =>
              s.id === resolveTarget.snapshotId
                ? {
                    ...s,
                    total_data_quality_points: updated.snapshot.total_data_quality_points,
                    total_kpi_points: updated.snapshot.total_kpi_points,
                    max_points_possible: updated.snapshot.max_points_possible,
                    points_percent: updated.snapshot.points_percent,
                    overall_status: updated.snapshot.overall_status,
                  }
                : s,
            ),
          };
        });
      }
      setSuccess(`KPI "${resolveTarget.kpiLabel}" marked as resolved.`);
      closeResolveModal();
    } catch (err) {
      setResolveError(err?.response?.data?.message || 'Failed to save resolution.');
    } finally {
      setResolving(false);
    }
  }

  async function handleUnresolve(resolutionId, kpiLabel) {
    if (!window.confirm(`Remove the resolution override for "${kpiLabel}"? The KPI will revert to its computed score on the next re-generation.`)) return;
    try {
      await monitoringAPI.deleteResolution(resolutionId);
      if (activeRunId) {
        const fresh = await monitoringAPI.getRunSnapshots(activeRunId);
        setRunDetail(fresh?.data?.data || null);
      }
      setSuccess(`Resolution for "${kpiLabel}" removed.`);
    } catch (err) {
      setError(err?.response?.data?.message || 'Failed to remove resolution.');
    }
  }

  async function handleDeleteSnapshot(snapshot) {
    if (!snapshot?.id) return;

    const farmLabel = snapshot.farm_name || `Farm #${snapshot.farm_id}`;
    const confirmed = window.confirm(
      `Delete snapshot for ${farmLabel} on ${fmtDay(snapshot.evaluated_at || snapshot.snapshot_date)}? This will remove KPI rows and alerts for this snapshot.`,
    );
    if (!confirmed) return;

    try {
      setError('');
      setSuccess('');
      const response = await monitoringAPI.deleteSnapshot(snapshot.id);
      const payload = response?.data?.data || {};

      if (activeRunId) {
        try {
          const fresh = await monitoringAPI.getRunSnapshots(activeRunId);
          const detail = fresh?.data?.data || null;
          setRunDetail(detail);
          if (detail?.snapshots?.length) {
            setActiveSnapshotId(detail.snapshots[0].id);
          } else {
            setActiveSnapshotId(null);
            setActiveRunId(null);
          }
        } catch {
          setActiveSnapshotId(null);
          setActiveRunId(null);
          setRunDetail(null);
        }
      }

      await loadRuns();

      setSuccess(
        payload.deleted_run
          ? 'Snapshot deleted. Parent run had no remaining snapshots and was removed.'
          : 'Snapshot deleted successfully.',
      );
    } catch (err) {
      setError(err?.response?.data?.message || 'Failed to delete snapshot.');
    }
  }

  return (
    <div className="dashboard-monitoring dashboard-monitoring--list">
      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="snap-stats-grid">
        <div className="snap-stat-card">
          <span className="snap-stat-icon"><FiLayers /></span>
          <span className="snap-stat-lbl">Total Runs</span>
          <span className="snap-stat-val">{stats.total}</span>
        </div>

        <div className="snap-stat-card">
          <span className="snap-stat-icon"><FiBarChart2 /></span>
          <span className="snap-stat-lbl">Last DQ / KPI Pts</span>
          <span className="snap-stat-val snap-stat-val--small snap-stat-dq-kpi">
            {stats.lastDqPct !== null ? (
              <>
                <span className={`snap-run-pts-pct--${scoreTone(stats.lastDqPct)}`}>{stats.lastDqPct.toFixed(0)}%</span>
                <span className="snap-stat-sep"> / </span>
                <span className={`snap-run-pts-pct--${scoreTone(stats.lastKpiPct)}`}>{stats.lastKpiPct.toFixed(0)}%</span>
              </>
            ) : '—'}
          </span>
        </div>

        <div className="snap-stat-card">
          <span className="snap-stat-icon"><FiClock /></span>
          <span className="snap-stat-lbl">Last Run</span>
          <span className="snap-stat-val snap-stat-val--small">{fmtDate(stats.lastDate)}</span>
        </div>

        <div className="snap-stat-card snap-stat-card--critical">
          <span className="snap-stat-icon"><FiAlertTriangle /></span>
          <span className="snap-stat-lbl">Runs with Criticals</span>
          <span className="snap-stat-val snap-stat-val--crit">{stats.criticalRuns}</span>
        </div>
      </div>

      <div className="snap-toolbar">
        <div className="snap-toolbar-meta">
          <span>{filteredRuns.length} of {runs.length} run{runs.length === 1 ? '' : 's'}</span>
          {latestRun ? <span>{statusBadge(latestRun.status)}</span> : null}
        </div>

        <div className="snap-header-tools">
          <div className="snap-run-filters" role="tablist" aria-label="Run filters">
            {[
              { value: 'active', label: 'Active' },
              { value: 'all', label: 'All' },
            ].map((option) => (
              <button
                key={option.value}
                type="button"
                className={`snap-run-filter-btn ${runFilter === option.value ? 'snap-run-filter-btn--active' : ''}`}
                onClick={() => setRunFilter(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>

          <div className="snap-filter-fields">
            <select
              className="snap-filter-input"
              value={farmFilter}
              onChange={(event) => setFarmFilter(event.target.value)}
              aria-label="Filter by farm"
            >
              <option value="all">All farms</option>
              {activeFarms.map((farm) => (
                <option key={farm.key} value={farm.key}>{farm.label}</option>
              ))}
            </select>
            <input
              type="date"
              className="snap-filter-input snap-filter-input--date"
              value={fromDate}
              onChange={(event) => setFromDate(event.target.value)}
              aria-label="From date"
            />
            <input
              type="date"
              className="snap-filter-input snap-filter-input--date"
              value={toDate}
              onChange={(event) => setToDate(event.target.value)}
              aria-label="To date"
            />
          </div>

          <div className="snap-header-actions">
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadRuns} disabled={loading || generating}>
              <FiRefreshCcw /> Refresh
            </button>
            <button type="button" className="btn btn-primary btn-sm" onClick={openGenerateModal} disabled={generating}>
              <FiPlay /> {generating ? 'Generating…' : 'Generate Snapshot'}
            </button>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="snap-loading-state">
          <div className="snap-loading-spinner" />
          <div>
            <strong>Loading snapshot history…</strong>
            <p>Fetching run summaries and preparing your archive view.</p>
          </div>
        </div>
      ) : runs.length === 0 ? (
        <EmptyState
          title="No snapshots yet"
          body="Generate the first monitoring snapshot to start building a historical record of farm KPI performance."
          action={(
            <button type="button" className="btn btn-primary btn-sm" onClick={openGenerateModal}>
              <FiPlay /> Generate First Snapshot
            </button>
          )}
        />
      ) : filteredRuns.length === 0 ? (
        <EmptyState
          title="No runs for this filter"
          body="Try another filter to view more snapshot runs."
          action={(
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setRunFilter('all')}>
              Show All Runs
            </button>
          )}
        />
      ) : (
        <div className="snap-run-cards">
          {filteredRuns.map((run) => {
            const dqPct  = Number(run.agg_dq_percent ?? 0);
            const kpiPct = Number(run.agg_kpi_percent ?? 0);
            const hasPoints = (run.agg_max_points ?? 0) > 0;
            const fmtPts = (n) => `${n > 0 ? '+' : ''}${n}`;

            return (
              <button
                key={run.id}
                type="button"
                className="snap-run-card snap-run-card--button"
                onClick={() => handleOpenRun(run)}
              >
                <div className="snap-run-card-top">
                  <div>
                    <div className="snap-run-card-date">
                      {run.snapshot_date ? fmtDay(run.snapshot_date) : fmtDate(run.completed_at || run.started_at)}
                    </div>
                    <div className="snap-run-card-subtitle">
                      <span className="snap-run-card-farm">{getRunFarmInfo(run).label}</span>
                      <span className="snap-run-mode">#{run.id}</span>
                      <span>{run.run_mode}</span>
                      <span>{run.trigger_source || 'system'}</span>
                    </div>
                  </div>
                  <div className="snap-run-card-status">{statusBadge(run.status)}</div>
                </div>

                {hasPoints ? (
                  <div className="snap-run-pts-bars">
                    <div className="snap-run-pts-row">
                      <span className="snap-run-pts-lbl snap-run-pts-lbl--dq">DQ</span>
                      <div className="snap-run-pts-track">
                        <div className={`snap-run-pts-fill snap-pts-lane-fill--${scoreTone(dqPct)}`} style={{ width: `${Math.min(100, dqPct)}%` }} />
                      </div>
                      <span className={`snap-run-pts-pct snap-run-pts-pct--${scoreTone(dqPct)}`}>{dqPct.toFixed(0)}%</span>
                      <span className="snap-run-pts-raw">{fmtPts(run.agg_total_dq_points ?? 0)}</span>
                    </div>
                    <div className="snap-run-pts-row">
                      <span className="snap-run-pts-lbl snap-run-pts-lbl--kpi">KPI</span>
                      <div className="snap-run-pts-track">
                        <div className={`snap-run-pts-fill snap-pts-lane-fill--${scoreTone(kpiPct)}`} style={{ width: `${Math.min(100, kpiPct)}%` }} />
                      </div>
                      <span className={`snap-run-pts-pct snap-run-pts-pct--${scoreTone(kpiPct)}`}>{kpiPct.toFixed(0)}%</span>
                      <span className="snap-run-pts-raw">{fmtPts(run.agg_total_kpi_points ?? 0)}</span>
                    </div>
                  </div>
                ) : (
                  <div className="snap-run-card-score">
                    <ScoreBar score={run.average_score} />
                  </div>
                )}

                <div className="snap-run-metrics">
                  <RunMetric label="Farms" value={run.farms_evaluated ?? run.total_farms ?? '—'} />
                  <RunMetric label="Healthy" value={run.farms_healthy ?? 0} tone="ok" />
                  <RunMetric label="Warning" value={run.farms_warning ?? 0} tone="warn" />
                  <RunMetric label="Critical" value={run.farms_critical ?? 0} tone="crit" />
                </div>

                <div className="snap-run-card-footline">
                  <span className="snap-run-card-note">{fmtDuration(run.started_at, run.completed_at)} duration</span>
                </div>
              </button>
            );
          })}
        </div>
      )}

      {showGenerateModal && (
        <SnapshotModal
          title="Generate a New Snapshot"
          subtitle="This will run monitoring immediately and store a new historical snapshot for the currently tracked farms."
          onClose={() => !generating && setShowGenerateModal(false)}
        >
          <div className="snap-confirm">
            <div className="snap-confirm-icon"><FiCheckCircle /></div>
            <div className="snap-confirm-copy">
              <h4>Create snapshots for selected day range</h4>
              <p>Only one snapshot per farm per day is allowed.</p>
            </div>
          </div>

          <div className="snap-generate-grid">
            <label className="snap-generate-field">
              <span>Start Date</span>
              <input
                type="date"
                className="snap-filter-input snap-filter-input--date"
                value={generateStartDate}
                onChange={(event) => setGenerateStartDate(event.target.value)}
              />
            </label>

            <label className="snap-generate-field">
              <span>End Date</span>
              <input
                type="date"
                className="snap-filter-input snap-filter-input--date"
                value={generateEndDate}
                onChange={(event) => setGenerateEndDate(event.target.value)}
              />
            </label>
          </div>

          <div className="snap-generate-behavior">
            <label className="snap-generate-choice">
              <input
                type="radio"
                name="existingSnapshotBehavior"
                value="skip"
                checked={existingSnapshotBehavior === 'skip'}
                onChange={(event) => setExistingSnapshotBehavior(event.target.value)}
              />
              <span>Skip existing snapshot for same farm/day</span>
            </label>
            <label className="snap-generate-choice">
              <input
                type="radio"
                name="existingSnapshotBehavior"
                value="update"
                checked={existingSnapshotBehavior === 'update'}
                onChange={(event) => setExistingSnapshotBehavior(event.target.value)}
              />
              <span>Update existing snapshot for same farm/day</span>
            </label>
          </div>

          {isGenerateRangeInvalid ? (
            <div className="monitoring-alert monitoring-alert-error">End date must be on or after start date.</div>
          ) : null}

          <div className="snap-generate-behavior">
            <label className="snap-generate-choice snap-generate-choice--override">
              <input
                type="checkbox"
                checked={keepResolvedOverrides}
                onChange={(e) => setKeepResolvedOverrides(e.target.checked)}
              />
              <span>
                Keep resolved KPI overrides when updating existing snapshots
                <small className="snap-generate-choice-hint">Uncheck to clear all resolutions and recompute scores from raw data.</small>
              </span>
            </label>
          </div>

          <div className="snap-confirm-actions">
            <button type="button" className="btn btn-secondary" onClick={() => setShowGenerateModal(false)} disabled={generating}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={generating || isGenerateRangeInvalid}
              onClick={async () => {
                await handleGenerate({
                  startDate: generateStartDate,
                  endDate: generateEndDate,
                  behavior: existingSnapshotBehavior,
                  forceReset: !keepResolvedOverrides,
                });
                setShowGenerateModal(false);
              }}
            >
              <FiPlay /> {generating ? 'Generating…' : 'Generate Now'}
            </button>
          </div>
        </SnapshotModal>
      )}

      {activeRunId && (
        <SnapshotModal
          title={runDetail ? `Snapshot Run #${runDetail.run.id}` : `Run #${activeRunId}`}
          subtitle={
            runDetail
              ? `${fmtDate(runDetail.run.completed_at || runDetail.run.started_at)} · ${runDetail.run.run_mode}`
              : 'Loading snapshot run details'
          }
          onClose={handleCloseRun}
          wide
        >
          {detailLoading ? (
            <div className="snap-loading-state snap-loading-state--modal">
              <div className="snap-loading-spinner" />
              <div>
                <strong>Loading run details…</strong>
                <p>Preparing farm-by-farm KPI evidence for this snapshot.</p>
              </div>
            </div>
          ) : !runDetail ? (
            <EmptyState title="Run details unavailable" body="We couldn’t load the farm and KPI breakdown for this run." />
          ) : (
            <div className="snap-run-detail">

              {/* Run meta strip */}
              <div className="snap-run-meta-strip">
                <span className={`snap-run-meta-pill snap-run-meta-pill--${runDetail.run.status}`}>{runDetail.run.status}</span>
                <span className="snap-run-meta-pill snap-run-meta-pill--neutral">{fmtDuration(runDetail.run.started_at, runDetail.run.completed_at)}</span>
                <span className="snap-run-meta-pill snap-run-meta-pill--neutral">trigger: {runDetail.run.trigger_source || 'system'}</span>
                <span className="snap-run-meta-pill snap-run-meta-pill--neutral">scope: {runDetail.run.target_scope || 'all'}</span>
                <span className="snap-run-meta-pill snap-run-meta-pill--count">{runDetail.snapshots.length} farm{runDetail.snapshots.length !== 1 ? 's' : ''}</span>
              </div>

              {runDetail.snapshots.length === 0 ? (
                <div className="snap-empty-run-notice">
                  <p>No farm snapshots linked to this run.</p>
                  <p className="snap-empty-run-sub">Snapshots may have been updated to a newer run. Browse other runs in history.</p>
                </div>
              ) : (
                <>
                  {/* Farm header — name + stats + overall badge */}
                  {activeSnapshot && (() => {
                    const maxPts = activeSnapshot.max_points_possible || 0;
                    const dqPts  = activeSnapshot.total_data_quality_points ?? 0;
                    const kpiPts = activeSnapshot.total_kpi_points ?? 0;
                    const calcPct = (pts) => maxPts > 0
                      ? Math.min(100, Math.max(0, Math.round(((pts + maxPts) / (2 * maxPts)) * 1000) / 10))
                      : 0;
                    const dqPct  = calcPct(dqPts);
                    const kpiPct = calcPct(kpiPts);
                    const fmtPts = (n) => `${n > 0 ? '+' : ''}${n}`;
                    return (
                      <div className="snap-detail-farm-head">
                        <div className="snap-detail-farm-info">
                          <span className="snap-detail-farm-name">{activeSnapshot.farm_name || `Farm #${activeSnapshot.farm_id}`}</span>
                          <span className="snap-detail-farm-sub">
                            {activeSnapshot.kpis_checked ?? 0} KPIs checked
                            {(activeSnapshot.breaches_count ?? 0) > 0 && <span className="snap-farm-stat snap-farm-stat--breach">&ensp;{activeSnapshot.breaches_count} breach{activeSnapshot.breaches_count !== 1 ? 'es' : ''}</span>}
                            {(activeSnapshot.warnings_count ?? 0) > 0 && <span className="snap-farm-stat snap-farm-stat--warn">&ensp;{activeSnapshot.warnings_count} warning{activeSnapshot.warnings_count !== 1 ? 's' : ''}</span>}
                          </span>
                          {/* Dual points tracker — DQ and KPI on the same scale */}
                          {maxPts > 0 && (
                            <div className="snap-pts-tracker">
                              <div className="snap-pts-col snap-pts-col--dq">
                                <span className="snap-pts-col-label">Data Quality</span>
                                <span className={`snap-pts-col-pct snap-pts-col-pct--${scoreTone(dqPct)}`}>{dqPct.toFixed(0)}%</span>
                                <div className="snap-pts-col-bar">
                                  <div className={`snap-pts-col-fill snap-pts-lane-fill--${scoreTone(dqPct)}`} style={{ width: `${dqPct}%` }} />
                                </div>
                                <span className="snap-pts-col-raw">{fmtPts(dqPts)} pts</span>
                              </div>
                              <div className="snap-pts-divider" />
                              <div className="snap-pts-col snap-pts-col--kpi">
                                <span className="snap-pts-col-label">KPI Result</span>
                                <span className={`snap-pts-col-pct snap-pts-col-pct--${scoreTone(kpiPct)}`}>{kpiPct.toFixed(0)}%</span>
                                <div className="snap-pts-col-bar">
                                  <div className={`snap-pts-col-fill snap-pts-lane-fill--${scoreTone(kpiPct)}`} style={{ width: `${kpiPct}%` }} />
                                </div>
                                <span className="snap-pts-col-raw">{fmtPts(kpiPts)} pts</span>
                              </div>
                            </div>
                          )}
                        </div>
                        <div className="snap-detail-farm-actions">
                          {statusBadge(activeSnapshot.overall_status)}
                          <button
                            type="button"
                            className="btn btn-danger btn-xs"
                            onClick={() => handleDeleteSnapshot(activeSnapshot)}
                            title="Delete this snapshot"
                          >
                            <FiTrash2 /> Delete Snapshot
                          </button>
                        </div>
                      </div>
                    );
                  })()}

                  {/* KPI table — full width */}
                  {activeSnapshot?.kpis?.length ? (
                    <div className="snap-kpi-table-wrap">
                      <table className="snap-kpi-table">
                        <thead>
                          <tr>
                            <th className="snap-kpi-th snap-kpi-th--expander" aria-label="Expand"></th>
                            <th className="snap-kpi-th snap-kpi-th--name">KPI Indicator</th>
                            <th className="snap-kpi-th snap-kpi-th--metric">Target</th>
                            <th className="snap-kpi-th snap-kpi-th--metric">Actual</th>
                            <th className="snap-kpi-th snap-kpi-th--status">Data Quality</th>
                            <th className="snap-kpi-th snap-kpi-th--status">KPI Result</th>
                            <th className="snap-kpi-th snap-kpi-th--pts" title="Data Quality points / KPI Result points (same weight scale)">DQ&thinsp;/&thinsp;KPI Pts</th>
                            <th className="snap-kpi-th snap-kpi-th--resolve" aria-label="Actions"></th>
                          </tr>
                        </thead>
                        <tbody>
                          {activeSnapshot.kpis.map((kpi) => {
                            const rowKey = kpi.id || `${activeSnapshot.id}-${kpi.kpi_name}`;
                            const dataQualityStatus = kpi.data_quality_status || 'skipped';
                            const rawKpiStatus = kpi.kpi_status || kpi.status || 'skipped';
                            const shouldGateKpiPass = rawKpiStatus === 'pass' && dataQualityStatus !== 'pass' && !['skipped', 'no_data', ''].includes(dataQualityStatus);
                            const effectiveKpiStatus = shouldGateKpiPass ? dataQualityStatus : rawKpiStatus;
                            const effectiveKpiMessage = shouldGateKpiPass
                              ? `${kpi.kpi_message ? `${kpi.kpi_message} ` : ''}Downgraded because data quality is ${dataQualityStatus}.`
                              : kpi.kpi_message;
                            const isSkipped = dataQualityStatus === 'skipped' && effectiveKpiStatus === 'skipped';
                            const hasDetails = !isSkipped && (kpi.data_quality_message || effectiveKpiMessage);
                            const isExpanded = expandedKpiIds.has(rowKey);
                            const rowStatus = (() => {
                              const dq = String(dataQualityStatus || '').toLowerCase();
                              const kp = String(effectiveKpiStatus || '').toLowerCase();
                              if (dq === 'breach' || kp === 'breach') return 'breach';
                              if (dq === 'warning' || kp === 'warning') return 'warning';
                              if (dq === 'pass' || kp === 'pass') return 'pass';
                              return 'skipped';
                            })();
                            const toggleRow = hasDetails ? () => setExpandedKpiIds((prev) => {
                              const next = new Set(prev);
                              if (next.has(rowKey)) next.delete(rowKey); else next.add(rowKey);
                              return next;
                            }) : undefined;
                            return (
                              <React.Fragment key={rowKey}>
                                <tr
                                  className={`snap-kpi-row snap-kpi-row--${rowStatus}${hasDetails ? ' snap-kpi-row--expandable' : ''}${isExpanded ? ' snap-kpi-row--expanded' : ''}`}
                                  onClick={toggleRow}
                                >
                                  <td className="snap-kpi-td snap-kpi-td--expander">
                                    {hasDetails && (
                                      <span className={`snap-kpi-chevron${isExpanded ? ' snap-kpi-chevron--open' : ''}`}>›</span>
                                    )}
                                  </td>
                                  <td className="snap-kpi-td snap-kpi-td--name">
                                    <span className="snap-kpi-td-label">{kpi.kpi_label}</span>
                                  </td>
                                  <td className="snap-kpi-td snap-kpi-td--metric">{kpi.threshold_text ?? '—'}</td>
                                  <td className="snap-kpi-td snap-kpi-td--metric snap-kpi-td--actual">{kpi.actual_text ?? '—'}</td>
                                  <td className="snap-kpi-td snap-kpi-td--status">{statusBadge(dataQualityStatus)}</td>
                                  <td className="snap-kpi-td snap-kpi-td--status">{statusBadge(effectiveKpiStatus)}</td>
                                  <td className="snap-kpi-td snap-kpi-td--pts">
                                    <div className="snap-kpi-pts-split">
                                      <span
                                        className={`snap-kpi-pts-half snap-kpi-pts-half--dq snap-kpi-pts-half--${kpi.data_quality_status || 'skipped'}`}
                                        title={`Data Quality: ${Number(kpi.data_quality_points ?? 0) > 0 ? '+' : ''}${Number(kpi.data_quality_points ?? 0)} pts`}
                                      >
                                        {Number(kpi.data_quality_points ?? 0) > 0 ? '+' : ''}{Number(kpi.data_quality_points ?? 0)}
                                      </span>
                                      <span className="snap-kpi-pts-sep" aria-hidden="true">/</span>
                                      <span
                                        className={`snap-kpi-pts-half snap-kpi-pts-half--kpi snap-kpi-pts-half--${kpi.kpi_status || 'skipped'}`}
                                        title={`KPI Result: ${Number(kpi.kpi_points ?? 0) > 0 ? '+' : ''}${Number(kpi.kpi_points ?? 0)} pts`}
                                      >
                                        {Number(kpi.kpi_points ?? 0) > 0 ? '+' : ''}{Number(kpi.kpi_points ?? 0)}
                                      </span>
                                    </div>
                                  </td>
                                  <td className="snap-kpi-td snap-kpi-td--resolve" onClick={(e) => e.stopPropagation()}>
                                    {kpi.is_resolved ? (
                                      <div className="snap-kpi-resolved-cell">
                                        <span className="snap-kpi-resolved-badge" title="Score override applied">
                                          <FiShield /> Resolved
                                        </span>
                                        <button
                                          type="button"
                                          className="snap-kpi-unresolve-btn"
                                          title="Remove resolution"
                                          onClick={() => handleUnresolve(kpi.resolution_id, kpi.kpi_label)}
                                        >
                                          <FiX />
                                        </button>
                                      </div>
                                    ) : (
                                      <button
                                        type="button"
                                        className="snap-kpi-resolve-btn"
                                        title="Mark as resolved"
                                        onClick={() => openResolveModal(activeSnapshot, kpi)}
                                      >
                                        <FiShield /> Resolve
                                      </button>
                                    )}
                                  </td>
                                </tr>
                                {hasDetails && isExpanded && (
                                  <tr className={`snap-kpi-msg-row snap-kpi-msg-row--${rowStatus}`}>
                                    <td colSpan={8} className="snap-kpi-msg-td">
                                      <div className="snap-kpi-msg-grid">
                                        {kpi.data_quality_message && (
                                          <span className="snap-kpi-msg-item snap-kpi-msg-item--dq">
                                            <strong>Data Quality ({Number(kpi.data_quality_points || 0) > 0 ? '+' : ''}{Number(kpi.data_quality_points || 0)})</strong>{kpi.data_quality_message}
                                          </span>
                                        )}
                                        {effectiveKpiMessage && (
                                          <span className="snap-kpi-msg-item snap-kpi-msg-item--kpi">
                                            <strong>KPI Result ({Number(kpi.kpi_points || 0) > 0 ? '+' : ''}{Number(kpi.kpi_points || 0)})</strong>{effectiveKpiMessage}
                                          </span>
                                        )}
                                      </div>
                                    </td>
                                  </tr>
                                )}
                              </React.Fragment>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : activeSnapshot ? (
                    <EmptyState title="No KPI records" body="This farm snapshot does not include KPI-level rows." />
                  ) : null}

                  {/* Points performance trend chart — per active farm */}
                  {activeSnapshot && (
                    <FarmTrendChart
                      farmId={activeSnapshot.farm_id}
                      farmName={activeSnapshot.farm_name}
                    />
                  )}

                  {/* Farm selector — at bottom, shown only when >1 farm */}
                  {runDetail.snapshots.length > 1 && (
                    <div className="snap-farm-tabs">
                      {runDetail.snapshots.map((snapshot) => (
                        <button
                          type="button"
                          key={snapshot.id}
                          className={`snap-farm-tab snap-farm-tab--${snapshot.overall_status} ${activeSnapshotId === snapshot.id ? 'snap-farm-tab--active' : ''}`}
                          onClick={() => setActiveSnapshotId(snapshot.id)}
                        >
                          <span className="snap-farm-tab-name">{snapshot.farm_name || `Farm #${snapshot.farm_id}`}</span>
                          <span className="snap-farm-tab-badge">{statusBadge(snapshot.overall_status)}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </SnapshotModal>
      )}

      {resolveTarget && (
        <SnapshotModal
          title="Resolve Issue"
          subtitle={`${resolveTarget.kpiLabel} · Snapshot #${resolveTarget.snapshotId}`}
          onClose={closeResolveModal}
        >
          <form onSubmit={handleSubmitResolve} className="snap-resolve-form">
            <div className="snap-resolve-meta">
              <span>DQ: <strong>{resolveTarget.currentDqStatus}</strong> ({Number(resolveTarget.currentDqPoints) > 0 ? '+' : ''}{resolveTarget.currentDqPoints})</span>
              <span>KPI: <strong>{resolveTarget.currentKpiStatus}</strong> ({Number(resolveTarget.currentKpiPoints) > 0 ? '+' : ''}{resolveTarget.currentKpiPoints})</span>
            </div>

            <label className="snap-resolve-label">
              Note <span className="snap-resolve-required">*</span>
              <textarea
                className="snap-resolve-textarea"
                rows={3}
                required
                placeholder="Brief reason for resolving this issue"
                value={resolveForm.resolution_note}
                onChange={(e) => setResolveForm((p) => ({ ...p, resolution_note: e.target.value }))}
              />
              <div className="snap-resolve-suggestions">
                {resolveNoteSuggestions.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    className="snap-resolve-suggestion"
                    onClick={() => setResolveForm((p) => ({ ...p, resolution_note: suggestion }))}
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </label>

            <div className="snap-resolve-override-grid">
              <fieldset className="snap-resolve-fieldset">
                <legend>Data Quality Override (optional)</legend>
                <label>
                  Status
                  <select
                    value={resolveForm.override_dq_status}
                    onChange={(e) => setResolveForm((p) => ({ ...p, override_dq_status: e.target.value }))}
                  >
                    <option value="">Keep current ({resolveTarget.currentDqStatus})</option>
                    <option value="pass">Pass</option>
                    <option value="warning">Warning</option>
                    <option value="breach">Breach</option>
                  </select>
                </label>
                <label>
                  Points
                  <input
                    type="number"
                    placeholder={`Current: ${resolveTarget.currentDqPoints}`}
                    value={resolveForm.override_dq_points}
                    onChange={(e) => setResolveForm((p) => ({ ...p, override_dq_points: e.target.value }))}
                  />
                </label>
              </fieldset>

              <fieldset className="snap-resolve-fieldset">
                <legend>KPI Result Override (optional)</legend>
                <label>
                  Status
                  <select
                    value={resolveForm.override_kpi_status}
                    onChange={(e) => setResolveForm((p) => ({ ...p, override_kpi_status: e.target.value }))}
                  >
                    <option value="">Keep current ({resolveTarget.currentKpiStatus})</option>
                    <option value="pass">Pass</option>
                    <option value="warning">Warning</option>
                    <option value="breach">Breach</option>
                  </select>
                </label>
                <label>
                  Points
                  <input
                    type="number"
                    placeholder={`Current: ${resolveTarget.currentKpiPoints}`}
                    value={resolveForm.override_kpi_points}
                    onChange={(e) => setResolveForm((p) => ({ ...p, override_kpi_points: e.target.value }))}
                  />
                </label>
              </fieldset>
            </div>

            <label className="snap-resolve-label">
              Pause future alerts until (optional)
              <input
                type="datetime-local"
                value={resolveForm.next_tracking_start_at}
                onChange={(e) => setResolveForm((p) => ({ ...p, next_tracking_start_at: e.target.value }))}
              />
              <span className="snap-resolve-hint-sm">If set, this KPI will not trigger new alerts until this date.</span>
            </label>

            {resolveError && <div className="monitoring-alert monitoring-alert-error">{resolveError}</div>}

            <div className="snap-confirm-actions">
              <button type="button" className="btn btn-secondary" onClick={closeResolveModal} disabled={resolving}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={resolving}>
                <FiShield /> {resolving ? 'Saving…' : 'Save Resolution'}
              </button>
            </div>
          </form>
        </SnapshotModal>
      )}
    </div>
  );
}
