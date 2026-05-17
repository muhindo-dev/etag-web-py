import React, { useCallback, useEffect, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

function fmtDate(ts) {
  if (!ts) return '—';
  return new Date(ts).toLocaleString();
}
function fmtPct(v) { return `${Number(v || 0).toFixed(1)}%`; }

function ConfBadge({ pct }) {
  const n = Number(pct || 0);
  const col = n >= 65 ? '#16a34a' : n >= 40 ? '#d97706' : '#dc2626';
  return <span style={{ color: col, fontWeight: 700 }}>{fmtPct(n)}</span>;
}

function FbBadge({ status }) {
  if (!status) return <span className="af-pill af-pill--gray af-pill--sm">pending</span>;
  const cls = status === 'correct' ? 'af-pill--green' : status === 'wrong' ? 'af-pill--red' : 'af-pill--amber';
  return <span className={`af-pill ${cls} af-pill--sm`}>{status}</span>;
}

export default function AnimalFacePredictionHistoryPage() {
  const [predictions, setPredictions] = useState([]);
  const [animalMap, setAnimalMap] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [expandedId, setExpandedId] = useState(null);
  const [selectedRankMap, setSelectedRankMap] = useState({});
  const [filter, setFilter] = useState('all'); // all | pending | correct | wrong

  const fetchData = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const res = await animalFaceAPI.predictions(100);
      const preds = res.data?.data || [];
      setPredictions(preds);
      const ids = [...new Set(preds.flatMap((p) => (p.top5_animal_ids || [])).filter(Boolean))];
      if (ids.length) {
        try {
          const lr = await animalFaceAPI.lookupAnimals(ids);
          setAnimalMap(lr.data?.data || {});
        } catch (_) {}
      }
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to load prediction history.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  const sendFeedback = async (pred, status) => {
    const pid = pred.prediction_id;
    const rank = selectedRankMap[pid];
    const candidate = (pred.top5 || []).find((r) => Number(r.rank) === Number(rank));
    if ((status === 'correct' || status === 'wrong') && !candidate) {
      setError(`Select a candidate first for prediction ${pid}.`);
      return;
    }
    setError(''); setSuccess('');
    try {
      await animalFaceAPI.feedback({
        prediction_id: pid,
        status,
        require_selection: status === 'correct' || status === 'wrong',
        selected_rank: candidate?.rank,
        selected_animal_id: candidate?.animal_id,
        selected_matched_image: candidate?.matched_image,
        predicted_animal_id: candidate?.animal_id,
        correct_animal_id: status === 'wrong' ? Number(candidate?.animal_id) : undefined,
      });
      setSuccess(`Feedback "${status}" submitted for ${pid}.`);
      setExpandedId(null);
      setPredictions((prev) =>
        prev.map((p) => p.prediction_id === pid ? { ...p, user_feedback: status } : p)
      );
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to submit feedback.');
    }
  };

  const animalName = (id) => {
    const info = animalMap[String(id)];
    return info ? `${info.label} (#${id})` : `#${id}`;
  };

  const filtered = predictions.filter((p) => {
    if (filter === 'pending') return !p.user_feedback;
    if (filter === 'correct') return p.user_feedback === 'correct';
    if (filter === 'wrong') return p.user_feedback === 'wrong';
    return true;
  });

  const counts = {
    all: predictions.length,
    pending: predictions.filter((p) => !p.user_feedback).length,
    correct: predictions.filter((p) => p.user_feedback === 'correct').length,
    wrong: predictions.filter((p) => p.user_feedback === 'wrong').length,
  };

  return (
    <div className="animal-face-page">
      <div className="af-page-header">
        <div>
          <h2 className="af-page-title">Prediction History</h2>
          <p className="af-page-subtitle">Review past identifications and submit corrections</p>
        </div>
        <div className="af-header-actions">
          <button className="btn btn-secondary btn-sm" onClick={fetchData} disabled={loading}>
            {loading ? 'Loading…' : '↻ Refresh'}
          </button>
        </div>
      </div>

      {error && <div className="af-alert af-alert--error">{error}</div>}
      {success && <div className="af-alert af-alert--success">{success}</div>}

      {/* Filter tabs */}
      <div className="af-tabs">
        {[
          ['all', `All (${counts.all})`],
          ['pending', `Needs Feedback (${counts.pending})`],
          ['correct', `Correct (${counts.correct})`],
          ['wrong', `Wrong (${counts.wrong})`],
        ].map(([id, label]) => (
          <button
            key={id}
            className={`af-tab ${filter === id ? 'af-tab--active' : ''}`}
            onClick={() => setFilter(id)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="af-card">
        {loading && (
          <div className="af-loading-state"><div className="af-spinner-lg" /><p>Loading…</p></div>
        )}
        {!loading && filtered.length === 0 && (
          <p className="af-hint" style={{ padding: 20, textAlign: 'center' }}>
            {filter === 'all' ? 'No predictions yet. Run a detection first.' : `No ${filter} predictions.`}
          </p>
        )}
        {!loading && filtered.length > 0 && (
          <div className="af-pred-list">
            {filtered.map((pred) => {
              const topId = pred.top5_animal_ids?.[0];
              const topConf = pred.calibrated_percentages?.[0];
              const matchedImg = pred.top5?.[0]?.matched_image;
              const isExpanded = expandedId === pred.prediction_id;
              const hasFb = Boolean(pred.user_feedback);

              return (
                <div key={pred.prediction_id} className={`af-pred-card ${isExpanded ? 'af-pred-card--open' : ''}`}>
                  <div className="af-pred-card-main">
                    {/* Matched thumbnail */}
                    <div className="af-pred-thumb-wrap">
                      {matchedImg ? (
                        <img
                          src={animalFaceAPI.trainingFileUrl(matchedImg)}
                          alt="match"
                          className="af-pred-thumb"
                          onError={(e) => { e.target.style.display = 'none'; }}
                        />
                      ) : (
                        <div className="af-pred-thumb af-pred-thumb--empty">?</div>
                      )}
                    </div>

                    {/* Info */}
                    <div className="af-pred-info">
                      <div className="af-pred-top-row">
                        <strong className="af-mono" style={{ fontSize: 12 }}>{pred.prediction_id}</strong>
                        {pred.is_unknown
                          ? <span className="af-pill af-pill--amber af-pill--sm">Unknown</span>
                          : topConf != null && <ConfBadge pct={topConf} />}
                        <FbBadge status={pred.user_feedback} />
                      </div>
                      <div className="af-pred-animal">
                        {pred.is_unknown
                          ? <span className="af-hint">No match above threshold</span>
                          : topId && <span>Best match: <strong>{animalName(topId)}</strong></span>}
                      </div>
                      <div className="af-pred-date">{fmtDate(pred.captured_at)}</div>
                    </div>

                    {/* Actions */}
                    <div className="af-pred-actions">
                      {!hasFb && (
                        <button
                          className="btn btn-secondary btn-xs"
                          onClick={() => setExpandedId(isExpanded ? null : pred.prediction_id)}
                        >
                          {isExpanded ? 'Cancel' : 'Feedback'}
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Expanded feedback panel */}
                  {isExpanded && (
                    <div className="af-pred-expand">
                      <div className="af-pred-candidates">
                        {(pred.top5 || []).map((r) => (
                          <label key={r.rank} className="af-candidate-option">
                            <input
                              type="radio"
                              name={`cand-${pred.prediction_id}`}
                              value={r.rank}
                              checked={Number(selectedRankMap[pred.prediction_id]) === Number(r.rank)}
                              onChange={() => setSelectedRankMap((m) => ({ ...m, [pred.prediction_id]: r.rank }))}
                            />
                            <span className="af-mono" style={{ fontSize: 11 }}>Rank {r.rank}:</span>
                            <strong>{animalName(r.animal_id)}</strong>
                            <span className="af-hint">{fmtPct(r.percentage ?? 0)}</span>
                            {r.matched_image && (
                              <img
                                src={animalFaceAPI.trainingFileUrl(r.matched_image)}
                                alt=""
                                className="af-candidate-thumb"
                                onError={(e) => { e.target.style.display = 'none'; }}
                              />
                            )}
                          </label>
                        ))}
                      </div>
                      <div className="af-feedback-row">
                        <button className="btn btn-success btn-xs" onClick={() => sendFeedback(pred, 'correct')}>✓ Correct</button>
                        <button className="btn btn-danger btn-xs" onClick={() => sendFeedback(pred, 'wrong')}>✗ Wrong</button>
                        <button className="btn btn-secondary btn-xs" onClick={() => sendFeedback(pred, 'unknown')}>? Not Sure</button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
