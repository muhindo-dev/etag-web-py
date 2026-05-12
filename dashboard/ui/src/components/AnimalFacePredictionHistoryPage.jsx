import React, { useCallback, useEffect, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

const STATUS_COLORS = { correct: '#22c55e', wrong: '#ef4444', unknown: '#f59e0b' };

function FeedbackBadge({ status }) {
  if (!status) return <span className="af-badge af-badge--neutral">pending</span>;
  return (
    <span className="af-badge" style={{ background: STATUS_COLORS[status] || '#6b7280', color: '#fff' }}>
      {status}
    </span>
  );
}

function fmtDate(ts) {
  if (!ts) return '—';
  return new Date(ts).toLocaleString();
}

function fmtPct(v) { return `${Number(v || 0).toFixed(1)}%`; }

export default function AnimalFacePredictionHistoryPage() {
  const [predictions, setPredictions] = useState([]);
  const [animalMap, setAnimalMap] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [feedbackRow, setFeedbackRow] = useState(null); // prediction_id currently being actioned
  const [selectedRankMap, setSelectedRankMap] = useState({});

  const fetchData = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const res = await animalFaceAPI.predictions(50);
      const preds = res.data?.data || [];
      setPredictions(preds);
      // lookup animal names for all unique top-5 animal_ids
      const ids = [...new Set(preds.flatMap((p) => p.top5_animal_ids || []).filter(Boolean))];
      if (ids.length) {
        try {
          const lRes = await animalFaceAPI.lookupAnimals(ids);
          setAnimalMap(lRes.data?.data || {});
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
    const predictionId = pred.prediction_id;
    const selectedRank = selectedRankMap[predictionId];
    const selectedCandidate = (pred.top5 || []).find((r) => Number(r.rank) === Number(selectedRank));

    if ((status === 'correct' || status === 'wrong') && !selectedCandidate) {
      setError(`Select one candidate first for prediction ${predictionId} before marking it ${status}.`);
      return;
    }

    setError(''); setSuccess('');
    try {
      await animalFaceAPI.feedback({
        prediction_id: predictionId,
        status,
        require_selection: status === 'correct' || status === 'wrong',
        selected_rank: selectedCandidate?.rank,
        selected_animal_id: selectedCandidate?.animal_id,
        selected_matched_image: selectedCandidate?.matched_image,
        predicted_animal_id: selectedCandidate?.animal_id,
        correct_animal_id: status === 'wrong' ? Number(selectedCandidate?.animal_id) : undefined,
      });
      setSuccess(`Feedback "${status}" submitted for prediction ${predictionId}.`);
      setFeedbackRow(null);
      // Optimistically update local state
      setPredictions((prev) =>
        prev.map((p) =>
          p.prediction_id === predictionId
            ? {
                ...p,
                user_feedback: status,
                post_review_label:
                  status === 'wrong'
                    ? Number(selectedCandidate?.animal_id)
                    : status === 'correct'
                      ? Number(selectedCandidate?.animal_id)
                      : p.post_review_label,
              }
            : p
        )
      );
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to submit feedback.');
    }
  };

  const topAnimalName = (pred) => {
    const id = pred.top5_animal_ids?.[0];
    if (!id) return '—';
    const info = animalMap[String(id)];
    return info ? `${info.label} (#${id})` : `#${id}`;
  };

  const candidateLabel = (pred, rank) => {
    const candidate = (pred.top5 || []).find((r) => Number(r.rank) === Number(rank));
    if (!candidate) return `#${rank}`;
    const id = candidate.animal_id;
    const info = animalMap[String(id)];
    const name = info?.label ? `${info.label} (#${id})` : `#${id}`;
    return `R${candidate.rank}: ${name}`;
  };

  return (
    <div className="animal-face-page">
      <div className="animal-face-hero">
        <h2>Prediction History</h2>
        <p>Review past identifications, track feedback status, and submit corrections inline to improve the model.</p>
      </div>

      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="animal-face-card">
        <div className="animal-face-card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>Recent Predictions</span>
          <button className="btn btn-secondary btn-sm" onClick={fetchData} disabled={loading}>{loading ? 'Loading…' : '↻ Refresh'}</button>
        </div>

        {loading && <div className="af-result-loading"><div className="af-spinner" /><span>Loading…</span></div>}

        {!loading && predictions.length === 0 && (
          <p className="animal-face-subtle">No predictions yet. Run a detection first.</p>
        )}

        {!loading && predictions.length > 0 && (
          <div className="animal-face-table-wrap">
            <table className="animal-face-table">
              <thead>
                <tr>
                  <th>Prediction ID</th>
                  <th>Captured</th>
                  <th>Top-1 Match</th>
                  <th>Confidence</th>
                  <th>Unknown?</th>
                  <th>Feedback</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {predictions.map((pred) => {
                  const isExpanded = feedbackRow === pred.prediction_id;
                  const hasFeedback = !!pred.user_feedback;
                  return (
                    <React.Fragment key={pred.prediction_id}>
                      <tr>
                        <td className="af-mono" style={{ fontSize: 11 }}>{pred.prediction_id}</td>
                        <td>{fmtDate(pred.captured_at)}</td>
                        <td>{topAnimalName(pred)}</td>
                        <td>{pred.calibrated_percentages?.[0] != null ? fmtPct(pred.calibrated_percentages[0]) : '—'}</td>
                        <td>{pred.is_unknown ? <span className="af-badge" style={{ background: '#f59e0b', color: '#fff' }}>Yes</span> : <span className="af-badge af-badge--neutral">No</span>}</td>
                        <td><FeedbackBadge status={pred.user_feedback} /></td>
                        <td>
                          {!hasFeedback && (
                            <button className="btn btn-secondary btn-xs" onClick={() => setFeedbackRow(isExpanded ? null : pred.prediction_id)}>
                              {isExpanded ? 'Cancel' : 'Give Feedback'}
                            </button>
                          )}
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className="af-feedback-inline-row">
                          <td colSpan={7}>
                            <div className="af-feedback-inline">
                              <button className="btn btn-success btn-xs" onClick={() => sendFeedback(pred, 'correct')}>✓ Correct</button>
                              <button className="btn btn-warning btn-xs" onClick={() => sendFeedback(pred, 'wrong')}>✗ Wrong</button>
                              <button className="btn btn-secondary btn-xs" onClick={() => sendFeedback(pred, 'unknown')}>? Unknown</button>
                              <select
                                value={selectedRankMap[pred.prediction_id] ?? ''}
                                onChange={(e) => setSelectedRankMap((m) => ({ ...m, [pred.prediction_id]: Number(e.target.value) || '' }))}
                                style={{ marginLeft: 8, minWidth: 240 }}
                              >
                                <option value="">Select matched candidate (required for correct/wrong)</option>
                                {(pred.top5 || []).map((r) => (
                                  <option key={`${pred.prediction_id}-${r.rank}`} value={r.rank}>
                                    {candidateLabel(pred, r.rank)}
                                  </option>
                                ))}
                              </select>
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
        )}
      </div>
    </div>
  );
}
