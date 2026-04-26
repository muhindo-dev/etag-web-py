import { useCallback, useEffect, useRef, useState } from 'react';
import { farmsAPI } from '../../services/api';
import './FarmIdAutocomplete.css';

/**
 * AJAX autocomplete for Farm ID.
 *
 * Props:
 *   value       – current farm_id (number or '')
 *   onChange    – called with (farmId: number|'', farmRow: object|null)
 *   readOnly    – lock the field (edit mode)
 *   required    – HTML required
 */
export default function FarmIdAutocomplete({ value, onChange, readOnly = false, required = false }) {
  const [inputText, setInputText]     = useState(value !== '' ? String(value) : '');
  const [results, setResults]         = useState([]);
  const [open, setOpen]               = useState(false);
  const [loading, setLoading]         = useState(false);
  const [selected, setSelected]       = useState(null); // the chosen farm row
  const debounceRef                   = useRef(null);
  const containerRef                  = useRef(null);

  // Sync controlled value changes (e.g. when editing an existing profile the parent sets value)
  useEffect(() => {
    if (value !== '' && String(value) !== inputText && !selected) {
      setInputText(String(value));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  // Close dropdown on outside click
  useEffect(() => {
    function handleClick(e) {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClick);
    return () => document.removeEventListener('mousedown', handleClick);
  }, []);

  const search = useCallback((q) => {
    if (!q || q.length < 1) {
      setResults([]);
      setOpen(false);
      return;
    }
    setLoading(true);
    farmsAPI.search(q, 15)
      .then((res) => {
        const rows = res?.data?.data || [];
        setResults(rows);
        setOpen(rows.length > 0);
      })
      .catch(() => setResults([]))
      .finally(() => setLoading(false));
  }, []);

  function handleInputChange(e) {
    const raw = e.target.value;
    setInputText(raw);
    setSelected(null);
    onChange('', null);

    clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => search(raw.trim()), 220);
  }

  function handleSelect(row) {
    const label = buildLabel(row);
    setInputText(label);
    setSelected(row);
    setOpen(false);
    setResults([]);
    onChange(row.id, row);
  }

  function handleKeyDown(e) {
    if (e.key === 'Escape') setOpen(false);
  }

  return (
    <div ref={containerRef} className="fac-wrap">
      <div className="fac-input-row">
        <input
          className={`fac-input ${selected ? 'fac-input--selected' : ''}`}
          type="text"
          value={inputText}
          onChange={handleInputChange}
          onFocus={() => { if (results.length) setOpen(true); }}
          onKeyDown={handleKeyDown}
          placeholder="Search by name, ID, holding code…"
          readOnly={readOnly}
          required={required}
          autoComplete="off"
          spellCheck={false}
        />
        {loading && <span className="fac-spinner" aria-hidden="true" />}
      </div>

      {selected && (
        <div className="fac-badge">
          <span className="fac-badge-id">#{selected.id}</span>
          {selected.farm_type && <span className="fac-badge-type">{selected.farm_type}</span>}
          <span className="fac-badge-animals">{getAnimalsCount(selected)} animals</span>
          {selected.district_name && (
            <span className="fac-badge-loc">{selected.district_name}</span>
          )}
        </div>
      )}

      {open && results.length > 0 && (
        <ul className="fac-dropdown" role="listbox">
          {results.map((row) => (
            <li
              key={row.id}
              role="option"
              className="fac-item"
              onMouseDown={(e) => { e.preventDefault(); handleSelect(row); }}
            >
              <span className="fac-item-id">#{row.id}</span>
              <span className="fac-item-name">{row.name || '—'}</span>
              <span className="fac-item-meta">
                {[row.holding_code, row.farm_type, row.district_name].filter(Boolean).join(' · ')}
              </span>
              {row.farm_owner_name && (
                <span className="fac-item-owner">{row.farm_owner_name}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function buildLabel(row) {
  const parts = [row.name, row.holding_code].filter(Boolean);
  return parts.length ? `${row.id} – ${parts.join(' / ')}` : String(row.id);
}

function getAnimalsCount(row) {
  const direct = Number(row?.animals_count || 0);
  if (direct > 0) return direct;

  const cattle = Number(row?.cattle_count || 0);
  const sheep = Number(row?.sheep_count || 0);
  const goats = Number(row?.goats_count || 0);
  const pigs = Number(row?.pigs_count || 0);
  return cattle + sheep + goats + pigs;
}
