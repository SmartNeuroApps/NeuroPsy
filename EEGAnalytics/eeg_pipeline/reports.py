"""Higher-level reports built from the lower layers."""
from __future__ import annotations

import os
from typing import Dict

import numpy as np
import pandas as pd

from .config import Config, TaskSpec
from .correlation import CorrelationAnalyzer, CorrelationReporter
from .data import Dataset, ExperimentRepository
from .plotting import ExperimentPlots, ModelPlots
from .signal_processing import IcaCleaner, PowerBandExtractor


class SingleExperimentReport:
    """Everything for one chosen experiment: output plots, detection-vs-metric
    plots, and its own correlation table and figures."""

    def __init__(self, config: Config, repository: ExperimentRepository, extractor: PowerBandExtractor,
                 cleaner: IcaCleaner, plots: ExperimentPlots, correlation: CorrelationReporter,
                 analyzer: CorrelationAnalyzer):
        self.config = config
        self.repository = repository
        self.extractor = extractor
        self.cleaner = cleaner
        self.plots = plots
        self.correlation = correlation
        self.analyzer = analyzer

    def generate(self, task: TaskSpec, exp_id: int, dataset: Dataset, use_ica: bool = True) -> None:
        out_dir = task.results_dir
        os.makedirs(out_dir, exist_ok=True)
        events = self.repository.load_events(task, exp_id)
        detect_success, match_times = events.detect_success, events.match_times

        self.plots.output(detect_success, exp_id, task.kind, out_dir)
        self.plots.hit_miss(detect_success, exp_id, task.kind, out_dir)

        # Full-resolution (not block-averaged) power bands for the three
        # detection-vs-metric plots.
        raw = self.repository.load_raw_eeg(task, exp_id)
        signal = self.cleaner.clean(raw).raw_clean if use_ica else self.cleaner.filter_only(raw)
        pb_full = self.extractor.from_raw(signal)
        args = (match_times, detect_success, exp_id, task.kind, out_dir)
        self.plots.detection_vs_cognitive_load(pb_full, *args)
        self.plots.detection_vs_attention(pb_full, *args)
        self.plots.detection_vs_responsive_attention(pb_full, *args)

        # This experiment's trial features, taken from the dataset already built.
        mask = dataset.exp_ids == exp_id
        if mask.sum() > 0:
            features = dataset.X[mask].reset_index(drop=True)
            self.correlation.report(features, dataset.y[mask], exp_id, task.kind, out_dir)
        else:
            print(f"[skip] Pearson/correlation plots for experiment {exp_id}: not found in the built dataset "
                  f"(likely using a cached cleaned dataset from before this experiment was added).")


class ModelSummaryReport:
    """Cross-task table: one row per technique, attention vs. cognitive load."""

    DISPLAY_NAMES = {"Logistic Regression": "Logistic regression",
                     "Linear Regression": "Linear regression",
                     "HMM": "Hidden Markov Model"}

    def __init__(self, plots: ModelPlots, summary_dir: str):
        self.plots = plots
        self.summary_dir = summary_dir

    def build(self, attention: Dict[str, float], memory: Dict[str, float]) -> pd.DataFrame:
        names = list(dict.fromkeys(list(attention) + list(memory)))
        return pd.DataFrame([{
            "ML technique": self.DISPLAY_NAMES.get(n, n),
            "Accuracy of ident. of attention pattern": attention.get(n, np.nan),
            "Accuracy of ident. of cognitive load pattern": memory.get(n, np.nan)} for n in names])

    def write(self, attention: Dict[str, float], memory: Dict[str, float]) -> pd.DataFrame:
        table = self.build(attention, memory)
        path = os.path.join(self.summary_dir, "model_accuracy_summary.csv")
        table.to_csv(path, index=False)
        print(f"\nSaved -> {path}")
        print(table.to_string(index=False))
        self.plots.task_summary(table, self.summary_dir)
        return table
