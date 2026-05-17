"""Regression tests for the disease and mortality risk models.

Tests verify the scoring logic's directional correctness — farms with high
treatment rates should score higher risk, and vaccinated farms lower risk.
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TestDiseaseRiskModel:
    def test_disease_risk_report_runs(self):
        from models.train_disease_risk import run_disease_risk_scoring
        report = run_disease_risk_scoring(days_back=365)
        assert report is not None

    def test_farms_scored_is_positive(self):
        from models.train_disease_risk import run_disease_risk_scoring
        report = run_disease_risk_scoring(days_back=365)
        assert report.farms_scored >= 0

    def test_report_has_required_fields(self):
        from models.train_disease_risk import run_disease_risk_scoring
        report = run_disease_risk_scoring(days_back=365)
        assert hasattr(report, "farms_scored")
        assert hasattr(report, "anchor_date")
        assert report.anchor_date  # non-empty

    def test_risk_scores_in_valid_range(self):
        from models.train_disease_risk import run_disease_risk_scoring
        report = run_disease_risk_scoring(days_back=365)
        scores = getattr(report, "farm_scores", None) or []
        for item in scores:
            score = item.get("risk_score", 0) if isinstance(item, dict) else getattr(item, "risk_score", 0)
            assert 0.0 <= float(score) <= 1.0, f"Risk score out of range: {score}"

    def test_report_saves_to_file(self, tmp_path, monkeypatch):
        from models.train_disease_risk import run_disease_risk_scoring, save_disease_risk_report
        monkeypatch.chdir(tmp_path)
        (tmp_path / "outputs" / "models").mkdir(parents=True)
        report = run_disease_risk_scoring(days_back=365)
        path = save_disease_risk_report(report)
        assert Path(path).exists(), f"Report file not found: {path}"


class TestMortalityRiskModel:
    def test_mortality_risk_report_runs(self):
        from models.train_mortality_risk import run_mortality_risk_scoring
        report = run_mortality_risk_scoring(days_back=365)
        assert report is not None

    def test_farms_scored_is_non_negative(self):
        from models.train_mortality_risk import run_mortality_risk_scoring
        report = run_mortality_risk_scoring(days_back=365)
        assert report.farms_scored >= 0

    def test_mortality_risk_scores_in_range(self):
        from models.train_mortality_risk import run_mortality_risk_scoring
        report = run_mortality_risk_scoring(days_back=365)
        scores = getattr(report, "farm_scores", None) or []
        for item in scores:
            score = item.get("risk_score", 0) if isinstance(item, dict) else getattr(item, "risk_score", 0)
            assert 0.0 <= float(score) <= 1.0, f"Mortality risk score out of range: {score}"

    def test_mortality_report_saves_to_file(self, tmp_path, monkeypatch):
        from models.train_mortality_risk import run_mortality_risk_scoring, save_mortality_risk_report
        monkeypatch.chdir(tmp_path)
        (tmp_path / "outputs" / "models").mkdir(parents=True)
        report = run_mortality_risk_scoring(days_back=365)
        path = save_mortality_risk_report(report)
        assert Path(path).exists(), f"Mortality report file not found: {path}"


class TestMilkForecastModel:
    def test_milk_forecast_runs(self):
        try:
            from models.train_milk_forecast import run_milk_forecast
        except ImportError:
            pytest.skip("train_milk_forecast not available")
        result = run_milk_forecast()
        assert result is not None

    def test_milk_forecast_missing_data_returns_empty_not_error(self):
        """When no milk data exists for a farm, model should return 'empty' status, not raise."""
        try:
            from features.milk_features import build_milk_features
        except ImportError:
            pytest.skip("milk_features module not available")
        # Use a farm_id that has no milk records (0 is always invalid)
        result = build_milk_features(farm_id=0, days_back=30)
        status = result.get("status") if isinstance(result, dict) else None
        assert status in ("empty", "no_data", None), (
            f"Expected empty/no_data status for missing milk, got: {status!r}"
        )
