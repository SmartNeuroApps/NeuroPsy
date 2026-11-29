"""Pearson correlation of power-band features with hit/miss."""
from __future__ import annotations

import os
from typing import Iterable, List

import numpy as np
import pandas as pd
from scipy import stats

from .config import SignalSpec
from .plotting import CorrelationPlots, ExperimentPlots


class CorrelationAnalyzer:
    """Computes correlations; no I/O."""

    def __init__(self, signal: SignalSpec):
        self.signal = signal

    def canonical_order(self, columns: Iterable[str]) -> List[str]:
        """``{band}_{electrode}`` columns band-major (all alpha, then beta, ...);
        anything that does not match keeps its place at the end."""
        columns = list(columns)
        ordered = [f"{band}_{e}" for band in self.signal.band_plot_order
                   for e in self.signal.electrodes if f"{band}_{e}" in columns]
        return ordered + [c for c in columns if c not in ordered]

    def pearson_table(self, features: pd.DataFrame, outcome: np.ndarray) -> pd.DataFrame:
        """sensor, correlation, p_value for every feature, in canonical order."""
        features = features[self.canonical_order(features.columns)]
        rows = []
        for col in features.columns:
            try:
                corr, p_value = stats.pearsonr(features[col], outcome)
            except Exception:
                corr, p_value = np.nan, np.nan
            rows.append({"sensor": col, "correlation": corr, "p_value": p_value})
        return pd.DataFrame(rows)


class CorrelationReporter:
    """Writes the correlation table and its figures.

    One table feeds both bar plots, so the CSV and the plots cannot drift apart.
    The value plot and the p-value plot are always separate figures.
    """

    def __init__(self, analyzer: CorrelationAnalyzer, correlation_plots: CorrelationPlots,
                 experiment_plots: ExperimentPlots):
        self.analyzer = analyzer
        self.correlation_plots = correlation_plots
        self.experiment_plots = experiment_plots

    def report(self, features: pd.DataFrame, outcome: np.ndarray, tag, kind: str, out_dir: str) -> pd.DataFrame:
        """``tag`` is an experiment id, or e.g. "all_experiments" for pooled data."""
        os.makedirs(out_dir, exist_ok=True)
        features = features[self.analyzer.canonical_order(features.columns)].reset_index(drop=True)
        table = self.analyzer.pearson_table(features, np.asarray(outcome))
        path = os.path.join(out_dir, f"pearson_correlation_table_{self.correlation_plots.exp_tag(tag)}_{kind}.csv")
        table.to_csv(path, index=False)
        print(f"Saved -> {path}")
        self.correlation_plots.correlation(table, tag, kind, out_dir)
        self.correlation_plots.p_values(table, tag, kind, out_dir)
        self.experiment_plots.sensor_heatmap(features, tag, kind, out_dir)
        return table
