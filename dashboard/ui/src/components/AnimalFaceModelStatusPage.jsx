import React, { useCallback, useEffect, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

/* ─── helpers ───────────────────────────────────────────────────────────────── */
function fmtDate(v) {
  if (!v) return '—';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString();
}
function fmtPct(v, multiplier = 1) {
  if (v == null) return '—';
  return `${(Number(v) * multiplier).toFixed(1)}%`;
}
function fmtNum(v, dp = 4) { return v != null ? Number(v).toFixed(dp) : '—'; }

function StatusPill({ trained }) {
  return trained
    ? <span className="af-pill af-pill--green">Model Trained</span>
    : <span className="af-pill af-pill--red">Not Trained</span>;
}

function JobBadge({ status }) {
  const s = String(status || 'idle').toLowerCase();
  const cls = s === 'running' ? 'af-pill--amber'
    : s === 'completed' ? 'af-pill--green'
    : s === 'failed' ? 'af-pill--red'
    : 'af-pill--gray';
  return <span className={`af-pill ${cls}`}>{status || 'idle'}</span>;
}

function AccuracyBar({ pct, label }) {
  const col = pct >= 65 ? '#16a34a' : pct >= 35 ? '#d97706' : '#dc2626';
  return (
    <div className="af-acc-bar-row">
      <span className="af-acc-bar-label">{label}</span>
      <div className="af-acc-bar-track">
        <div className="af-acc-bar-fill" style={{ width: `${Math.min(100, pct)}%`, background: col }} />
      </div>
      <span className="af-acc-bar-pct" style={{ color: col }}>{pct.toFixed(1)}%</span>
    </div>
  );
}

/* ─── Main ──────────────────────────────────────────────────────────────────── */
export default function AnimalFaceModelStatusPage() {
  const [data, setData] = useState(null);
  const [experiments, setExperiments] = useState([]);
  const [loading, setLoading] = useState(false);
  const [retraining, setRetraining] = useState(false);
  const [retrainJob, setRetrainJob] = useState(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [activeTab, setActiveTab] = useState('overview');

  const loadAll = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const [statusRes, expRes] = await Promise.allSettled([
        animalFaceAPI.modelStatus(),
        animalFaceAPI.experiments(20),
      ]);
      if (statusRes.status === 'fulfilled') {
        const payload = statusRes.value.data?.data || null;
        setData(payload);
        setRetrainJob(payload?.retrain_job || null);
      } else {
        setError('Unable to load model status.');
      }
      if (expRes.status === 'fulfilled') setExperiments(expRes.value.data?.data || []);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadAll(); }, [loadAll]);

  const pollRetrainStatus = useCallback(async () => {
    try {
      const res = await animalFaceAPI.retrainStatus();
      const job = res.data?.data || null;
      setRetrainJob(job);
      if (job?.status === 'completed' || job?.status === 'failed') {
        await loadAll();
      }
    } catch (_) {}
  }, [loadAll]);

  useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(pollRetrainStatus, 3000);
    return () => clearInterval(id);
  }, [autoRefresh, pollRetrainStatus]);

  const triggerRetrain = async (source = 'manual') => {
    if (!window.confirm(`Trigger a full retrain now? This may take a few minutes.`)) return;
    setRetraining(true); setError(''); setSuccess('');
    try {
      const fn = source === 'disk' ? animalFaceAPI.retrainFromDisk : animalFaceAPI.retrain;
      const res = await fn();
      const payload = res.data?.data || {};
      setRetrainJob(payload.job || null);
      setSuccess(payload.message || 'Retrain started.');
      setTimeout(pollRetrainStatus, 1500);
    } catch (err) {
      setError(err?.response?.data?.message || err?.response?.data?.error || 'Retrain failed.');
    } finally {
      setRetraining(false);
    }
  };

  const triggerFeedbackRetrain = async () => {
    if (!window.confirm('Retrain incorporating feedback corrections?')) return;
    setRetraining(true); setError(''); setSuccess('');
    try {
      const res = await animalFaceAPI.retrainFromFeedback();
      const payload = res.data?.data || {};
      setRetrainJob(payload.job || null);
      setSuccess(payload.message || 'Feedback retrain started.');
      setTimeout(pollRetrainStatus, 1500);
    } catch (err) {
      setError(err?.response?.data?.error || 'Feedback retrain failed.');
    } finally {
      setRetraining(false);
    }
  };

  const model = data?.model || {};
  const mlStatus = data?.ml_status || {};
  const queue = data?.queue || {};
  const stats = data?.stats || {};
  const perAnimalAccuracy = data?.per_animal_accuracy || [];
  const isTrained = Boolean(mlStatus.is_trained);
  const isJobRunning = String(retrainJob?.status || '').toLowerCase() === 'running';
  const jobProgress = Math.max(0, Math.min(100, Number(retrainJob?.progress || 0)));
  const metrics = mlStatus.metrics || {};
  const top1Pct = metrics.top1_accuracy != null ? metrics.top1_accuracy * 100 : null;
  const top5Pct = metrics.top5_accuracy != null ? metrics.top5_accuracy * 100 : null;

  const diskCount = model.disk_animal_count ?? stats.disk_animals_with_images ?? 0;

  return (
    <div className="animal-face-page">
      {error && <div className="af-alert af-alert--error">{error}</div>}
      {success && <div className="af-alert af-alert--success">{success}</div>}

      {/* ── Header row ── */}
      <div className="af-page-header">
        <div>
          <h2 className="af-page-title">Model Status</h2>
          <p className="af-page-subtitle">Monitor model health, accuracy, and training history</p>
        </div>
        <div className="af-header-actions">
          <button className="btn btn-secondary btn-sm" onClick={loadAll} disabled={loading}>
            {loading ? 'Refreshing…' : '↻ Refresh'}
          </button>
          <button
            className="btn btn-primary btn-sm"
            onClick={() => triggerRetrain(diskCount > 0 ? 'disk' : 'manual')}
            disabled={retraining || isJobRunning}
          >
            {retraining || isJobRunning ? `Retraining ${jobProgress}%…` : 'Retrain Now'}
          </button>
          <label className="af-toggle-label">
            <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} />
            Live
          </label>
        </div>
      </div>

      {/* ── Health strip ── */}
      <div className="af-health-strip">
        <div className="af-health-item">
          <StatusPill trained={isTrained} />
          <span className="af-health-sub">{isTrained ? `v${model.version || '—'}` : 'Upload images to train'}</span>
        </div>
        {isTrained && top1Pct != null && (
          <div className="af-health-item">
            <span className="af-health-big" style={{ color: top1Pct >= 50 ? '#16a34a' : top1Pct >= 30 ? '#d97706' : '#dc2626' }}>
              {top1Pct.toFixed(0)}%
            </span>
            <span className="af-health-sub">Top-1 Accuracy</span>
          </div>
        )}
        {isTrained && top5Pct != null && (
          <div className="af-health-item">
            <span className="af-health-big" style={{ color: '#2563eb' }}>{top5Pct.toFixed(0)}%</span>
            <span className="af-health-sub">Top-5 Accuracy</span>
          </div>
        )}
        {isTrained && (
          <div className="af-health-item">
            <span className="af-health-big">{model.n_animals ?? '—'}</span>
            <span className="af-health-sub">Animals in model</span>
          </div>
        )}
        <div className="af-health-item">
          <span className="af-health-big">{diskCount}</span>
          <span className="af-health-sub">Animals on disk</span>
        </div>
        <div className="af-health-item">
          <span className="af-health-big">{stats.predictions ?? 0}</span>
          <span className="af-health-sub">Predictions made</span>
        </div>
        <div className="af-health-item">
          <span className="af-health-big">{queue.review_required_feedback ?? 0}</span>
          <span className="af-health-sub">Feedback for review</span>
        </div>
      </div>

      {/* ── Retrain job progress ── */}
      {(isJobRunning || retrainJob?.status === 'completed' || retrainJob?.status === 'failed') && (
        <div className="af-card">
          <div className="af-card-title af-card-title--row">
            <span>Retrain Job</span>
            <JobBadge status={retrainJob?.status} />
          </div>
          <div className="af-progress-track">
            <div
              className={`af-progress-fill ${retrainJob?.status === 'failed' ? 'af-progress-fill--red' : ''}`}
              style={{ width: `${jobProgress}%` }}
            />
          </div>
          <div className="af-kpi-row">
            <div className="af-kpi"><span>Progress</span><strong>{jobProgress}%</strong></div>
            <div className="af-kpi"><span>Stage</span><strong>{retrainJob?.stage || '—'}</strong></div>
            <div className="af-kpi"><span>Started</span><strong>{fmtDate(retrainJob?.started_at)}</strong></div>
            <div className="af-kpi"><span>Finished</span><strong>{fmtDate(retrainJob?.completed_at)}</strong></div>
          </div>
          {retrainJob?.message && <p className="af-hint" style={{ marginTop: 6 }}>{retrainJob.message}</p>}
          {retrainJob?.error && <div className="af-alert af-alert--error" style={{ marginTop: 8 }}>{retrainJob.error}</div>}
        </div>
      )}

      {/* ── Tab navigation ── */}
      <div className="af-tabs">
        {[
          ['overview', 'Overview'],
          ['per-animal', `Per-Animal (${perAnimalAccuracy.length})`],
          ['experiments', `Experiment Runs (${experiments.length})`],
          ['feedback', `Feedback (${stats.feedback?.total ?? 0})`],
          ['sessions', 'Training Sessions'],
        ].map(([id, label]) => (
          <button
            key={id}
            className={`af-tab ${activeTab === id ? 'af-tab--active' : ''}`}
            onClick={() => setActiveTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {/* ── Tab: Overview ── */}
      {activeTab === 'overview' && (
        <>
          <div className="af-card">
            <div className="af-card-title">Accuracy Metrics</div>
            {isTrained ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {top1Pct != null && <AccuracyBar pct={top1Pct} label="Top-1 Accuracy" />}
                {top5Pct != null && <AccuracyBar pct={top5Pct} label="Top-5 Accuracy" />}
                {metrics.auroc != null && <AccuracyBar pct={metrics.auroc * 100} label="AUROC" />}
                {metrics.mrr != null && <AccuracyBar pct={metrics.mrr * 100} label="MRR" />}
              </div>
            ) : (
              <p className="af-hint">Train the model to see accuracy metrics.</p>
            )}
          </div>

          <div className="af-card">
            <div className="af-card-title">Model Configuration</div>
            <div className="af-kpi-row af-kpi-row--wrap">
              <div className="af-kpi"><span>Version</span><strong className="af-mono">{model.version || '—'}</strong></div>
              <div className="af-kpi"><span>Embedder</span><strong>{model.embedder || '—'}</strong></div>
              <div className="af-kpi"><span>Detector</span><strong>{model.detector || '—'}</strong></div>
              <div className="af-kpi"><span>Retrieval</span><strong>{model.retrieval || '—'}</strong></div>
              <div className="af-kpi"><span>Threshold</span><strong>{model.open_set_threshold ?? '—'}</strong></div>
              <div className="af-kpi"><span>Trained At</span><strong>{fmtDate(model.last_training_at)}</strong></div>
              <div className="af-kpi"><span>Animals</span><strong>{model.n_animals ?? '—'}</strong></div>
              <div className="af-kpi"><span>Images</span><strong>{model.n_images ?? '—'}</strong></div>
              <div className="af-kpi"><span>Replay Buffer</span><strong>{model.replay_buffer_size ?? '—'}</strong></div>
            </div>
          </div>

          <div className="af-card">
            <div className="af-card-title af-card-title--row">
              <span>Quick Actions</span>
            </div>
            <div className="af-action-grid">
              <button
                className="af-action-btn"
                onClick={() => triggerRetrain('disk')}
                disabled={retraining || isJobRunning || diskCount === 0}
              >
                <span className="af-action-icon">🔄</span>
                <strong>Retrain from Disk</strong>
                <span>{diskCount} animals available</span>
              </button>
              <button
                className="af-action-btn"
                onClick={triggerFeedbackRetrain}
                disabled={retraining || isJobRunning}
              >
                <span className="af-action-icon">💬</span>
                <strong>Retrain from Feedback</strong>
                <span>{queue.review_required_feedback ?? 0} corrections pending</span>
              </button>
              <button
                className="af-action-btn"
                onClick={() => triggerRetrain('manual')}
                disabled={retraining || isJobRunning}
              >
                <span className="af-action-icon">⚡</span>
                <strong>Force Full Retrain</strong>
                <span>Uses portal queue or disk</span>
              </button>
            </div>
          </div>
        </>
      )}

      {/* ── Tab: Per-animal ── */}
      {activeTab === 'per-animal' && (
        <div className="af-card">
          <div className="af-card-title">Per-Animal Recognition Accuracy</div>
          {perAnimalAccuracy.length === 0 ? (
            <p className="af-hint">Train the model to see per-animal breakdown.</p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {perAnimalAccuracy.map((row) => (
                <div key={row.animal_id} className="af-per-animal-row">
                  <span className="af-per-animal-id">#{row.animal_id}</span>
                  <div className="af-acc-bar-track af-acc-bar-track--wide">
                    <div
                      className="af-acc-bar-fill"
                      style={{
                        width: `${Math.min(100, row.top1_accuracy * 100)}%`,
                        background: row.top1_accuracy >= 0.6 ? '#16a34a' : row.top1_accuracy >= 0.3 ? '#d97706' : '#dc2626',
                      }}
                    />
                  </div>
                  <span className="af-per-animal-pct">{(row.top1_accuracy * 100).toFixed(0)}%</span>
                  <span className="af-per-animal-imgs">{row.image_count} img</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ── Tab: Experiment Runs ── */}
      {activeTab === 'experiments' && (
        <div className="af-card">
          <div className="af-card-title">MLflow / JSONL Experiment Runs</div>
          {experiments.length === 0 ? (
            <p className="af-hint">No experiment runs recorded yet.</p>
          ) : (
            <div className="af-table-wrap">
              <table className="af-table">
                <thead>
                  <tr>
                    <th>Run ID</th>
                    <th>Name</th>
                    <th>Started</th>
                    <th>Status</th>
                    <th>Top-1</th>
                    <th>Top-5</th>
                    <th>AUROC</th>
                    <th>MRR</th>
                  </tr>
                </thead>
                <tbody>
                  {experiments.map((run) => (
                    <tr key={run.run_id}>
                      <td className="af-mono" style={{ fontSize: 11 }}>{run.run_id}</td>
                      <td>{run.name || '—'}</td>
                      <td style={{ fontSize: 12 }}>{fmtDate(run.started_at)}</td>
                      <td>
                        <span className={`af-pill af-pill--sm ${run.status === 'FINISHED' ? 'af-pill--green' : run.status === 'FAILED' ? 'af-pill--red' : 'af-pill--gray'}`}>
                          {run.status || '—'}
                        </span>
                      </td>
                      <td>{run.metrics?.top1_accuracy != null ? fmtPct(run.metrics.top1_accuracy, 100) : '—'}</td>
                      <td>{run.metrics?.top5_accuracy != null ? fmtPct(run.metrics.top5_accuracy, 100) : '—'}</td>
                      <td>{run.metrics?.auroc != null ? fmtNum(run.metrics.auroc) : '—'}</td>
                      <td>{run.metrics?.mrr != null ? fmtNum(run.metrics.mrr) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* ── Tab: Feedback ── */}
      {activeTab === 'feedback' && (
        <div className="af-card">
          <div className="af-card-title af-card-title--row">
            <span>Recent Feedback</span>
            {(queue.review_required_feedback ?? 0) > 0 && (
              <span className="af-pill af-pill--amber af-pill--sm">{queue.review_required_feedback} for review</span>
            )}
            <button
              className="btn btn-primary btn-sm"
              onClick={triggerFeedbackRetrain}
              disabled={retraining || isJobRunning}
              style={{ marginLeft: 'auto' }}
            >
              ⟳ Retrain from Feedback
            </button>
          </div>
          <div className="af-table-wrap">
            <table className="af-table">
              <thead>
                <tr>
                  <th>Feedback ID</th>
                  <th>Prediction</th>
                  <th>Status</th>
                  <th>Correct Animal</th>
                  <th>Review Required</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {(data?.recent_feedback || []).length === 0 ? (
                  <tr><td colSpan={6} className="af-hint" style={{ padding: 16 }}>No feedback yet — run some identifications first.</td></tr>
                ) : (
                  (data?.recent_feedback || []).map((row) => (
                    <tr key={row.feedback_id}>
                      <td className="af-mono" style={{ fontSize: 11 }}>{row.feedback_id}</td>
                      <td className="af-mono" style={{ fontSize: 11 }}>{row.prediction_id}</td>
                      <td>
                        <span className={`af-pill af-pill--sm ${row.status === 'correct' ? 'af-pill--green' : row.status === 'wrong' ? 'af-pill--red' : 'af-pill--gray'}`}>
                          {row.status}
                        </span>
                      </td>
                      <td>{row.correct_animal_id ? `#${row.correct_animal_id}` : '—'}</td>
                      <td>{row.review_required ? <span className="af-pill af-pill--amber af-pill--sm">Yes</span> : '—'}</td>
                      <td style={{ fontSize: 12 }}>{fmtDate(row.created_at)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ── Tab: Sessions ── */}
      {activeTab === 'sessions' && (
        <div className="af-card">
          <div className="af-card-title">Training Sessions</div>
          <div className="af-table-wrap">
            <table className="af-table">
              <thead>
                <tr><th>Session</th><th>Status</th><th>Animals</th><th>Created</th><th>Completed</th></tr>
              </thead>
              <tbody>
                {(data?.recent_training_sessions || []).length === 0 ? (
                  <tr><td colSpan={5} className="af-hint" style={{ padding: 16 }}>No sessions yet.</td></tr>
                ) : (
                  (data?.recent_training_sessions || []).map((row) => (
                    <tr key={row.session_id}>
                      <td className="af-mono" style={{ fontSize: 11 }}>{row.session_id}</td>
                      <td>
                        <span className={`af-pill af-pill--sm ${row.status === 'completed' ? 'af-pill--green' : row.status === 'failed' ? 'af-pill--red' : 'af-pill--amber'}`}>
                          {row.status}
                        </span>
                      </td>
                      <td>{row.animal_count ?? '—'}</td>
                      <td style={{ fontSize: 12 }}>{fmtDate(row.created_at)}</td>
                      <td style={{ fontSize: 12 }}>{fmtDate(row.completed_at)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
