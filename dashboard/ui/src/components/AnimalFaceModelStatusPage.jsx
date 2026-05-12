import React, { useCallback, useEffect, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

function fmtDate(value) {
  if (!value) return '—';
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  return dt.toLocaleString();
}

function fmtPct(v) { return v != null ? `${Number(v).toFixed(1)}%` : '—'; }
function fmtNum(v, dp = 4) { return v != null ? Number(v).toFixed(dp) : '—'; }

function retrainBadgeClass(status) {
  const s = String(status || '').toLowerCase();
  if (s === 'running') return 'animal-face-badge is-warn';
  if (s === 'completed') return 'animal-face-badge is-good';
  if (s === 'failed') return 'animal-face-badge is-bad';
  return 'animal-face-badge';
}

function queueItemStatus(item) {
  const used = Number(item?.used_images || 0);
  const total = Number(item?.total_images || 0);

  if (used > 0) {
    return { label: 'Used In Training', className: 'animal-face-badge is-good' };
  }
  if (total > 0) {
    return { label: 'Pending', className: 'animal-face-badge is-warn' };
  }
  return { label: 'No Images', className: 'animal-face-badge is-bad' };
}

export default function AnimalFaceModelStatusPage() {
  const [data, setData] = useState(null);
  const [experiments, setExperiments] = useState([]);
  const [pendingAnimals, setPendingAnimals] = useState([]);
  const [pendingSelection, setPendingSelection] = useState({});
  const [loading, setLoading] = useState(false);
  const [retraining, setRetraining] = useState(false);
  const [retrainingFromFeedback, setRetrainingFromFeedback] = useState(false);
  const [triggeringSessionId, setTriggeringSessionId] = useState('');
  const [removingPending, setRemovingPending] = useState(false);
  const [retrainJob, setRetrainJob] = useState(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const loadAll = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const [statusRes, expRes, selectedRes] = await Promise.allSettled([
        animalFaceAPI.modelStatus(),
        animalFaceAPI.experiments(20),
        animalFaceAPI.selectedAnimals(),
      ]);
      if (statusRes.status === 'fulfilled') {
        const payload = statusRes.value.data?.data || null;
        setData(payload);
        setRetrainJob(payload?.retrain_job || null);
        const pending = payload?.pending_training_animals;
        if (Array.isArray(pending)) {
          setPendingAnimals(pending);
        }
      }
      else setError(statusRes.reason?.response?.data?.error || 'Unable to load model status.');
      if (expRes.status === 'fulfilled') setExperiments(expRes.value.data?.data || []);
      if (statusRes.status !== 'fulfilled' && selectedRes?.status === 'fulfilled') {
        setPendingAnimals(selectedRes.value.data?.data || []);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  const selectedAnimalIds = Object.entries(pendingSelection)
    .filter(([, checked]) => Boolean(checked))
    .map(([id]) => Number(id));

  const togglePendingSelection = (animalId, checked) => {
    setPendingSelection((prev) => ({ ...prev, [animalId]: checked }));
  };

  const clearPendingSelection = () => setPendingSelection({});

  const removeSelectedPending = async () => {
    const idsToRemove = selectedAnimalIds;
    if (!idsToRemove.length) {
      setError('Select at least one pending animal to remove.');
      return;
    }
    setRemovingPending(true);
    setError('');
    setSuccess('');
    try {
      const remainingIds = pendingAnimals
        .map((row) => Number(row.animal_id))
        .filter((id) => Number.isFinite(id) && !idsToRemove.includes(id));
      await animalFaceAPI.saveSelectedAnimals(remainingIds);
      setSuccess(`Removed ${idsToRemove.length} pending animal(s) from training queue.`);
      clearPendingSelection();
      await loadAll();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to remove selected pending animals.');
    } finally {
      setRemovingPending(false);
    }
  };

  const removeSinglePending = async (animalId) => {
    setRemovingPending(true);
    setError('');
    setSuccess('');
    try {
      const remainingIds = pendingAnimals
        .map((row) => Number(row.animal_id))
        .filter((id) => Number.isFinite(id) && id !== Number(animalId));
      await animalFaceAPI.saveSelectedAnimals(remainingIds);
      setSuccess(`Removed animal #${animalId} from pending training list.`);
      setPendingSelection((prev) => {
        const next = { ...prev };
        delete next[animalId];
        return next;
      });
      await loadAll();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to remove pending animal.');
    } finally {
      setRemovingPending(false);
    }
  };

  useEffect(() => { loadAll(); }, [loadAll]);

  const pollRetrainStatus = useCallback(async () => {
    try {
      const res = await animalFaceAPI.retrainStatus();
      const job = res.data?.data || null;
      setRetrainJob(job);
      if (job?.status === 'running') {
        setRetraining(false);
      }
      if (job?.status === 'completed' || job?.status === 'failed') {
        await loadAll();
      }
    } catch {
      // Polling errors are intentionally non-blocking for page UX.
    }
  }, [loadAll]);

  useEffect(() => {
    if (!autoRefresh) return undefined;
    const id = window.setInterval(() => {
      pollRetrainStatus();
    }, 3000);
    return () => window.clearInterval(id);
  }, [autoRefresh, pollRetrainStatus]);

  const onRetrain = async () => {
    if (!window.confirm('Force a full retrain now? This may take several minutes.')) return;
    setRetraining(true); setError(''); setSuccess('');
    try {
      const res = await animalFaceAPI.retrain();
      const payload = res.data?.data || {};
      setRetrainJob(payload.job || null);
      setSuccess(payload.message || 'Retrain request received.');
      setTimeout(pollRetrainStatus, 1200);
    } catch (err) {
      setError(err?.response?.data?.error || 'Retrain failed.');
    } finally {
      setRetraining(false);
    }
  };

  const onRetrainFromFeedback = async () => {
    const reviewCount = queue?.review_required_feedback ?? 0;
    const msg = reviewCount > 0
      ? `Retrain the model incorporating ${reviewCount} feedback correction(s)? This may take several minutes.`
      : 'No feedback corrections are flagged for review yet. Trigger a feedback retrain anyway (uses all selected training animals)?';
    if (!window.confirm(msg)) return;
    setRetrainingFromFeedback(true); setError(''); setSuccess('');
    try {
      const res = await animalFaceAPI.retrainFromFeedback();
      const payload = res.data?.data || {};
      setRetrainJob(payload.job || null);
      setSuccess(payload.message || 'Feedback retrain started.');
      setTimeout(pollRetrainStatus, 1200);
    } catch (err) {
      const msg409 = err?.response?.data?.data?.message;
      setError(msg409 || err?.response?.data?.error || 'Feedback retrain failed.');
    } finally {
      setRetrainingFromFeedback(false);
    }
  };

  const triggerSessionTraining = async (sessionId, status) => {
    const current = String(status || '').toLowerCase();
    if (current === 'completed') {
      setError('This session is already completed.');
      return;
    }
    if (current === 'failed') {
      setError('This session failed previously. Create a new session or retrain now.');
      return;
    }
    if (triggeringSessionId || retraining || isJobRunning) {
      setError('Another training job is in progress. Please wait.');
      return;
    }
    if (!window.confirm(`Trigger training for session ${sessionId}?`)) return;

    setTriggeringSessionId(sessionId);
    setError('');
    setSuccess('');
    try {
      await animalFaceAPI.completeTrainingSession(sessionId);
      setSuccess(`Training triggered for session ${sessionId}.`);
      await loadAll();
      setTimeout(pollRetrainStatus, 1000);
    } catch (err) {
      setError(err?.response?.data?.error || `Failed to trigger training for session ${sessionId}.`);
    } finally {
      setTriggeringSessionId('');
    }
  };

  const stats = data?.stats || {};
  const model = data?.model || {};
  const mlStatus = data?.ml_status || {};
  const queue = data?.queue || {};
  const isJobRunning = String(retrainJob?.status || '').toLowerCase() === 'running';
  const jobProgress = Math.max(0, Math.min(100, Number(retrainJob?.progress || 0)));
  const metrics = mlStatus.metrics || model.metrics || {};
  const perAnimal = mlStatus.per_animal || [];

  return (
    <div className="animal-face-page">
      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="animal-face-actions-row animal-face-actions-row--right">
        <button className="btn btn-secondary btn-sm" onClick={loadAll} disabled={loading || retraining}>
          {loading ? 'Refreshing…' : '↻ Refresh'}
        </button>
        <button
          className="btn btn-primary btn-sm"
          onClick={onRetrain}
          disabled={loading || retraining || isJobRunning}
          style={{ marginLeft: 8 }}
        >
          {retraining || isJobRunning ? `Retraining ${jobProgress}%` : 'Retrain Now'}
        </button>
        <label className="animal-face-inline-toggle" style={{ marginTop: 0 }}>
          <input
            type="checkbox"
            checked={autoRefresh}
            onChange={(e) => setAutoRefresh(Boolean(e.target.checked))}
          />
          Auto refresh
        </label>
      </div>

      <div className="animal-face-card">
        <div className="animal-face-card-title">Retrain Job</div>
        <div className="animal-face-retrain-head">
          <span className={retrainBadgeClass(retrainJob?.status)}>{retrainJob?.status || 'idle'}</span>
          <span className="animal-face-subtle">Stage: {retrainJob?.stage || 'idle'}</span>
          <span className="animal-face-subtle">Job: {retrainJob?.job_id || '—'}</span>
        </div>
        <div className="animal-face-progress-wrap" aria-label="Retrain progress">
          <div className="animal-face-progress-bar" style={{ width: `${jobProgress}%` }} />
        </div>
        <div className="animal-face-kpi-row">
          <div className="animal-face-kpi"><strong>Progress</strong><div>{jobProgress}%</div></div>
          <div className="animal-face-kpi"><strong>Started</strong><div>{fmtDate(retrainJob?.started_at)}</div></div>
          <div className="animal-face-kpi"><strong>Completed</strong><div>{fmtDate(retrainJob?.completed_at)}</div></div>
        </div>
        <p className="animal-face-subtle" style={{ marginTop: 8 }}>{retrainJob?.message || 'No retrain job has run yet.'}</p>
        {retrainJob?.error ? <div className="animal-face-alert animal-face-alert--error" style={{ marginTop: 8 }}>{retrainJob.error}</div> : null}
      </div>

      <div className="animal-face-metric-grid">
        <div className="animal-face-metric-card"><span>Selected Animals</span><strong>{queue.selected_animals ?? 0}</strong></div>
        <div className="animal-face-metric-card"><span>Ready For Training</span><strong>{queue.selected_animals_ready ?? 0}</strong></div>
        <div className="animal-face-metric-card"><span>Queued Sessions</span><strong>{queue.queued_training_sessions ?? 0}</strong></div>
        <div className="animal-face-metric-card"><span>Feedback For Review</span><strong>{queue.review_required_feedback ?? 0}</strong></div>
        <div className="animal-face-metric-card"><span>Pending Continual Updates</span><strong>{queue.continual_pending_updates ?? 0}</strong></div>
        <div className="animal-face-metric-card"><span>Learning Loop Health</span><strong>{(queue.selected_animals_ready || 0) >= 2 ? 'Ready' : 'Needs data'}</strong></div>
      </div>

      <div className="animal-face-card">
        <div className="animal-face-card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>Pending For Training</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              className="btn btn-secondary btn-xs"
              disabled={removingPending || selectedAnimalIds.length === 0}
              onClick={removeSelectedPending}
            >
              Remove Selected ({selectedAnimalIds.length})
            </button>
          </div>
        </div>

        {(pendingAnimals || []).length === 0 ? (
          <p className="animal-face-subtle">No pending animals. Select animals and attach images in training pages.</p>
        ) : (
          <div className="animal-face-table-wrap">
            <table className="animal-face-table">
              <thead>
                <tr>
                  <th>Select</th>
                  <th>Animal</th>
                  <th>Status</th>
                  <th>Images</th>
                  <th>Ready</th>
                  <th>Remove</th>
                </tr>
              </thead>
              <tbody>
                {pendingAnimals.map((item) => {
                  const main = item.main_image ? [item.main_image] : [];
                  const extras = Array.isArray(item.extra_images) ? item.extra_images : [];
                  const imgs = [...main, ...extras].filter(Boolean).slice(0, 6);
                  const ready = Number(item.ready_images || 0);
                  const total = Number(item.total_images || imgs.length || 0);
                  const qStatus = queueItemStatus(item);

                  return (
                    <tr key={item.animal_id}>
                      <td>
                        <input
                          type="checkbox"
                          checked={Boolean(pendingSelection[item.animal_id])}
                          onChange={(e) => togglePendingSelection(item.animal_id, e.target.checked)}
                        />
                      </td>
                      <td>
                        <strong>{item.label || `#${item.animal_id}`}</strong>
                        <div className="animal-face-subtle">#{item.animal_id}</div>
                      </td>
                      <td><span className={qStatus.className}>{qStatus.label}</span></td>
                      <td>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          {imgs.length === 0 ? (
                            <span className="animal-face-subtle">No images</span>
                          ) : imgs.map((img, idx) => {
                            const p = img?.path;
                            if (!p) return null;
                            return (
                              <img
                                key={`${item.animal_id}-${idx}`}
                                src={animalFaceAPI.trainingFileUrl(p)}
                                alt={`animal-${item.animal_id}-${idx}`}
                                className="animal-face-preview-mini"
                                style={{ width: 44, height: 44, borderRadius: 6 }}
                              />
                            );
                          })}
                        </div>
                      </td>
                      <td>{ready} / {total}</td>
                      <td>
                        <button
                          className="btn btn-warning btn-xs"
                          disabled={removingPending}
                          onClick={() => removeSinglePending(item.animal_id)}
                        >
                          Remove
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ── Core KPI cards ── */}
      <div className="animal-face-metric-grid">
        <div className="animal-face-metric-card"><span>Model Version</span><strong>{model.version || '—'}</strong></div>
        <div className="animal-face-metric-card"><span>Status</span><strong>{model.status || '—'}</strong></div>
        <div className="animal-face-metric-card"><span>Registered Animals</span><strong>{stats.registered_animals ?? '—'}</strong></div>
        <div className="animal-face-metric-card"><span>Training Sessions</span><strong>{stats.training_sessions ?? '—'}</strong></div>
        <div className="animal-face-metric-card"><span>Predictions</span><strong>{stats.predictions ?? '—'}</strong></div>
        <div className="animal-face-metric-card"><span>Feedback Items</span><strong>{stats.feedback?.total ?? '—'}</strong></div>
      </div>

      {/* ── Accuracy metric cards (from ml_status.metrics) ── */}
      {Object.keys(metrics).length > 0 && (
        <div className="animal-face-metric-grid">
          {metrics.top1_accuracy != null && (
            <div className="animal-face-metric-card animal-face-metric-card--accent">
              <span>Top-1 Accuracy</span><strong>{fmtPct(metrics.top1_accuracy * 100)}</strong>
            </div>
          )}
          {metrics.top5_accuracy != null && (
            <div className="animal-face-metric-card animal-face-metric-card--accent">
              <span>Top-5 Accuracy</span><strong>{fmtPct(metrics.top5_accuracy * 100)}</strong>
            </div>
          )}
          {metrics.auroc != null && (
            <div className="animal-face-metric-card animal-face-metric-card--accent">
              <span>AUROC</span><strong>{fmtNum(metrics.auroc)}</strong>
            </div>
          )}
          {metrics.mrr != null && (
            <div className="animal-face-metric-card animal-face-metric-card--accent">
              <span>MRR</span><strong>{fmtNum(metrics.mrr)}</strong>
            </div>
          )}
        </div>
      )}

      {/* ── Model configuration ── */}
      <div className="animal-face-card">
        <div className="animal-face-card-title">Model Stack Configuration</div>
        <div className="animal-face-kpi-row">
          <div className="animal-face-kpi"><strong>Detector:</strong> {model.detector || '—'}</div>
          <div className="animal-face-kpi"><strong>Embedder:</strong> {model.embedder || '—'}</div>
          <div className="animal-face-kpi"><strong>Retrieval:</strong> {model.retrieval || '—'}</div>
          <div className="animal-face-kpi"><strong>Augmentation:</strong> {model.augmentation || '—'}</div>
          <div className="animal-face-kpi"><strong>Tracking:</strong> {model.experiment_tracking || '—'}</div>
          <div className="animal-face-kpi"><strong>Open-Set Threshold:</strong> {model.open_set_threshold ?? '—'}</div>
          <div className="animal-face-kpi"><strong>Last Training:</strong> {fmtDate(model.last_training_at)}</div>
        </div>
      </div>

      {/* ── MLflow experiment runs ── */}
      {experiments.length > 0 && (
        <div className="animal-face-card">
          <div className="animal-face-card-title">MLflow Experiment Runs</div>
          <div className="animal-face-table-wrap">
            <table className="animal-face-table">
              <thead>
                <tr>
                  <th>Run ID</th>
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
                    <td>{fmtDate(run.started_at)}</td>
                    <td>{run.status || '—'}</td>
                    <td>{run.metrics?.top1_accuracy != null ? fmtPct(run.metrics.top1_accuracy * 100) : '—'}</td>
                    <td>{run.metrics?.top5_accuracy != null ? fmtPct(run.metrics.top5_accuracy * 100) : '—'}</td>
                    <td>{run.metrics?.auroc != null ? fmtNum(run.metrics.auroc) : '—'}</td>
                    <td>{run.metrics?.mrr != null ? fmtNum(run.metrics.mrr) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ── Per-animal breakdown ── */}
      {perAnimal.length > 0 && (
        <div className="animal-face-card">
          <div className="animal-face-card-title">Per-Animal Recognition Breakdown</div>
          <div className="animal-face-table-wrap">
            <table className="animal-face-table">
              <thead><tr><th>Animal ID</th><th>Top-1 Acc</th><th>Top-5 Acc</th><th>Images</th></tr></thead>
              <tbody>
                {perAnimal.map((row) => (
                  <tr key={row.animal_id}>
                    <td>#{row.animal_id}</td>
                    <td>{row.top1_accuracy != null ? fmtPct(row.top1_accuracy * 100) : '—'}</td>
                    <td>{row.top5_accuracy != null ? fmtPct(row.top5_accuracy * 100) : '—'}</td>
                    <td>{row.image_count ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ── Recent training sessions ── */}
      <div className="animal-face-card">
        <div className="animal-face-card-title">Recent Training Sessions</div>
        <div className="animal-face-table-wrap">
          <table className="animal-face-table">
            <thead>
              <tr><th>Session</th><th>Status</th><th>Animals</th><th>Created</th><th>Completed</th><th>Action</th></tr>
            </thead>
            <tbody>
              {(data?.recent_training_sessions || []).length === 0 ? (
                <tr><td colSpan="6">No training sessions yet.</td></tr>
              ) : (
                (data?.recent_training_sessions || []).map((row) => (
                  <tr key={row.session_id}>
                    <td>{row.session_id}</td>
                    <td>{row.status}</td>
                    <td>{row.animal_count}</td>
                    <td>{fmtDate(row.created_at)}</td>
                    <td>{fmtDate(row.completed_at)}</td>
                    <td>
                      {String(row.status || '').toLowerCase() === 'queued' || String(row.status || '').toLowerCase() === 'training' ? (
                        <button
                          className="btn btn-primary btn-xs"
                          disabled={
                            Boolean(triggeringSessionId)
                            || retraining
                            || isJobRunning
                          }
                          onClick={() => triggerSessionTraining(row.session_id, row.status)}
                        >
                          {triggeringSessionId === row.session_id ? 'Triggering…' : 'Trigger'}
                        </button>
                      ) : (
                        <span className="animal-face-subtle">—</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* ── Recent feedback ── */}
      <div className="animal-face-card">
        <div className="animal-face-card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>
            Recent Feedback
            {(queue?.review_required_feedback ?? 0) > 0 && (
              <span className="animal-face-badge is-warn" style={{ marginLeft: 8, fontSize: 11 }}>
                {queue.review_required_feedback} for review
              </span>
            )}
          </span>
          <button
            className="btn btn-primary btn-sm"
            onClick={onRetrainFromFeedback}
            disabled={loading || retraining || retrainingFromFeedback || isJobRunning}
            title="Retrain model using feedback corrections"
          >
            {retrainingFromFeedback ? 'Starting…' : '⟳ Retrain from Feedback'}
          </button>
        </div>
        <div className="animal-face-table-wrap">
          <table className="animal-face-table">
            <thead>
              <tr><th>Feedback ID</th><th>Prediction</th><th>Status</th><th>Correct Animal</th><th>Review Required</th><th>Created</th></tr>
            </thead>
            <tbody>
              {(data?.recent_feedback || []).length === 0 ? (
                <tr><td colSpan="6">No feedback records yet.</td></tr>
              ) : (
                (data?.recent_feedback || []).map((row) => (
                  <tr key={row.feedback_id}>
                    <td>{row.feedback_id}</td>
                    <td>{row.prediction_id}</td>
                    <td>{row.status}</td>
                    <td>{row.correct_animal_id || '—'}</td>
                    <td>{row.review_required ? 'Yes' : 'No'}</td>
                    <td>{fmtDate(row.created_at)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
