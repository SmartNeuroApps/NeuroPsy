"""Orchestration: wires the components together and runs the selected stages."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from .builders import DatasetBuilder
from .cache import CleanedDataCache
from .config import Config, TaskSpec
from .correlation import CorrelationAnalyzer, CorrelationReporter
from .data import Dataset, DatasetBundle, ExperimentRepository, ParticipantRegistry
from .evaluation import LeaveOneGroupOutEvaluator, ModelScore
from .models import ModelCatalog, NetworkArchitecture
from .phases import PHASES, PhaseAnalyzer
from .plotting import CorrelationPlots, ExperimentPlots, IcaPlots, ModelPlots, PhasePlots
from .reports import ModelSummaryReport, SingleExperimentReport
from .signal_processing import IcaCleaner, PowerBandExtractor
from .trials import ThinkingWindowBuilder, WindowFeatureExtractor

ExperimentChooser = Callable[[List[int], TaskSpec], int]


@dataclass
class RunOptions:
    """What the user asked for, however it was collected (menus or flags)."""

    kinds: List[str]                          # "attention" and/or "memory"
    ids_by_kind: Dict[str, List[int]]
    use_ica: bool
    correlation: str                          # "none" | "single" | "pooled" | "both"
    models: List[str]                         # keys from ModelCatalog
    architecture: Optional[NetworkArchitecture]
    phases: bool                              # thinking-window and phase analyses
    experiment: Optional[int] = None          # experiment for the single-experiment plots
    interactive: bool = True                  # may ask which experiment


class Services:
    """Builds and holds the shared components (a small dependency container)."""

    def __init__(self, config: Config):
        s = config.signal
        self.config = config
        self.registry = ParticipantRegistry(config.participants_csv)
        self.repository = ExperimentRepository(config)
        self.extractor = PowerBandExtractor(s)
        self.cleaner = IcaCleaner()
        self.cache = CleanedDataCache(config)
        self.builder = DatasetBuilder(config, self.repository, self.registry, self.extractor,
                                      self.cleaner, self.cache)
        window_features = WindowFeatureExtractor(s)
        self.thinking = ThinkingWindowBuilder(config, self.repository, self.cache, window_features)
        self.phase_analyzer = PhaseAnalyzer(config, self.repository, self.cache, self.extractor, window_features)

        self.analyzer = CorrelationAnalyzer(s)
        self.experiment_plots = ExperimentPlots()
        self.correlation_plots = CorrelationPlots(s)
        self.ica_plots = IcaPlots()
        self.model_plots = ModelPlots()
        self.phase_plots = PhasePlots(s.buffer_ms)
        self.correlation_reporter = CorrelationReporter(self.analyzer, self.correlation_plots,
                                                        self.experiment_plots)
        self.single_report = SingleExperimentReport(config, self.repository, self.extractor, self.cleaner,
                                                    self.experiment_plots, self.correlation_reporter,
                                                    self.analyzer)
        self.summary = ModelSummaryReport(self.model_plots, config.summary_dir)


class TaskPipeline:
    """The selected stages for ONE task (attention or cognitive load)."""

    def __init__(self, services: Services, options: RunOptions, evaluator: LeaveOneGroupOutEvaluator,
                 choose_experiment: ExperimentChooser):
        self.sv = services
        self.options = options
        self.evaluator = evaluator
        self.choose_experiment = choose_experiment

    def run(self, task: TaskSpec, ids: List[int]) -> Dict[str, float]:
        """Returns {model name: accuracy on the cleaned data}."""
        opts = self.options
        print(f"\n{'=' * 70}\n{task.long_label.upper()}\n{'=' * 70}")
        os.makedirs(task.results_dir, exist_ok=True)

        bundle = (self.sv.builder.build_with_ica(task, ids) if opts.use_ica
                  else self.sv.builder.build_without_ica(task, ids))
        data = bundle.cleaned
        if len(data) == 0:
            print(f"No usable data for {task.long_label}.")
            return {}

        chosen_exp = self._run_correlation(task, data)
        if opts.use_ica:
            self._plot_ica_diagnostics(task, bundle)

        scores: Dict[str, ModelScore] = {}
        if opts.models:
            scores = self._run_models(task, ids, bundle, chosen_exp)

        if opts.use_ica:  # also the next run's cache; never written when ICA is skipped
            self.sv.cache.save_dataset(data, task.kind)
        return {name: s.accuracy for name, s in scores.items()}

    # ---- correlation -----------------------------------------------------
    def _run_correlation(self, task: TaskSpec, data: Dataset) -> Optional[int]:
        opts, chosen = self.options, None
        if opts.correlation in ("single", "both"):
            available = sorted(set(data.exp_ids.tolist()))
            chosen = opts.experiment
            if chosen not in available:
                chosen = self.choose_experiment(available, task) if opts.interactive else available[0]
            self.sv.single_report.generate(task, chosen, data, opts.use_ica)
        if opts.correlation in ("pooled", "both"):
            print(f"\nPooled Pearson correlation across all {task.kind} experiments...")
            self.sv.correlation_reporter.report(data.X, data.y, "all_experiments", task.kind, task.results_dir)
        return chosen

    def _plot_ica_diagnostics(self, task: TaskSpec, bundle: DatasetBundle) -> None:
        if bundle.ica_diagnostics:
            self.sv.ica_plots.component_exclusion(bundle.ica_diagnostics, task.kind, task.results_dir)
            self.sv.ica_plots.channel_effect(bundle.ica_diagnostics, self.sv.config.signal.channels,
                                             task.kind, task.results_dir)
        else:
            print(f"\n[skip] ICA diagnostic plots: the cleaned data was loaded from its cache and no "
                  f"saved ICA diagnostics exist. Delete {task.clean_data_dir}/ and re-run to regenerate them.")

    # ---- machine learning ------------------------------------------------
    def _run_models(self, task: TaskSpec, ids: List[int], bundle: DatasetBundle,
                    chosen_exp: Optional[int]) -> Dict[str, ModelScore]:
        opts = self.options
        data = bundle.cleaned
        print(f"\n{'#' * 70}\nMODEL TRAINING (leave-one-group-out) -- {task.long_label.upper()}\n{'#' * 70}")

        if opts.use_ica:
            print("Running on CLEANED data...")
        cleaned_scores = self.evaluator.score(data.X, data.y, data.subjects)

        if opts.use_ica:
            self._compare_clean_vs_uncleaned(task, bundle, cleaned_scores)
        else:
            self._write_uncleaned_scores(task, cleaned_scores)

        self._accuracy_by_experiment(task, data)

        if opts.phases and not opts.use_ica:
            print("\n[skip] Thinking-window / phase analyses need the ICA-cleaned signal -- "
                  "run with ICA cleaning enabled.")
        elif opts.phases:
            group_of = dict(zip(data.exp_ids.tolist(), data.subjects.tolist()))
            self._thinking_window(task, ids, cleaned_scores, group_of)
            self._phases(task, ids, chosen_exp, group_of)
        return cleaned_scores

    def _compare_clean_vs_uncleaned(self, task: TaskSpec, bundle: DatasetBundle,
                                    cleaned_scores: Dict[str, ModelScore]) -> None:
        print("Running on UNCLEANED data...")
        un = bundle.uncleaned
        y_un = un.y if bundle.uncleaned_mismatch else bundle.cleaned.y
        groups_un = un.subjects if bundle.uncleaned_mismatch else bundle.cleaned.subjects
        uncleaned_scores = self.evaluator.score(un.X, y_un, groups_un)

        combined, rows = {}, []
        for name, cleaned in cleaned_scores.items():
            uncleaned = uncleaned_scores.get(name, ModelScore())
            combined[name] = {"cleaned": cleaned, "uncleaned": uncleaned}
            print(f"  {name}: cleaned balanced_acc={cleaned.balanced_accuracy:.3f}, "
                  f"uncleaned balanced_acc={uncleaned.balanced_accuracy:.3f}")
            for version, s in (("cleaned", cleaned), ("uncleaned", uncleaned)):
                rows.append({"model": name, "version": version, "accuracy": s.accuracy,
                             "balanced_accuracy": s.balanced_accuracy})
        path = os.path.join(task.results_dir, f"clean_vs_uncleaned_by_model_{task.kind}.csv")
        pd.DataFrame(rows).to_csv(path, index=False)
        print(f"Saved -> {path}")
        self.sv.model_plots.clean_vs_uncleaned(combined, task.kind, task.results_dir)

    def _write_uncleaned_scores(self, task: TaskSpec, scores: Dict[str, ModelScore]) -> None:
        rows = [{"model": m, "accuracy": s.accuracy, "balanced_accuracy": s.balanced_accuracy}
                for m, s in scores.items()]
        for r in rows:
            print(f"  {r['model']}: accuracy={r['accuracy']:.3f}, balanced_acc={r['balanced_accuracy']:.3f}")
        path = os.path.join(task.results_dir, f"model_accuracy_uncleaned_{task.kind}.csv")
        pd.DataFrame(rows).to_csv(path, index=False)
        print(f"Saved -> {path}")

    def _accuracy_by_experiment(self, task: TaskSpec, data: Dataset) -> None:
        print(f"\nComputing per-experiment accuracy -- {task.long_label.upper()}...")
        result = self.evaluator.accuracy_by_experiment(data.X, data.y, data.exp_ids, data.subjects)
        if not result.has_data():
            print("[skip] per-experiment accuracy: no experiments had enough data.")
            return
        n_total = len(set(data.exp_ids.tolist()))
        print(f"  {len(result.exp_ids)}/{n_total} {task.kind} experiments used (the rest had fewer than 6 "
              f"trials, or only one outcome class, and were skipped; each value = that experiment scored "
              f"by a model trained WITHOUT its participant)")
        columns = {"exp_id": result.exp_ids}
        csv_names = {"Neural Network": "Neural Network_accuracy", "Logistic Regression": "logistic_accuracy",
                     "Linear Regression": "linear_accuracy", "HMM": "hmm_accuracy"}
        for model, column in csv_names.items():
            values = result.series.get(model, [])
            if not np.all(np.isnan(np.asarray(values, dtype=float))):
                columns[column] = values
        path = os.path.join(task.results_dir, f"accuracy_across_experiments_{task.kind}.csv")
        pd.DataFrame(columns).to_csv(path, index=False)
        print(f"Saved -> {path}")
        self.sv.model_plots.accuracy_by_experiment(result, task.kind, task.results_dir)

    # ---- click-locked analyses ------------------------------------------
    @staticmethod
    def _groups_for(exp_ids, group_of: dict) -> np.ndarray:
        """Experiment-level rows -> the participant label they belong to."""
        return np.array([group_of.get(e, f"exp{e}") for e in np.asarray(exp_ids).tolist()])

    def _thinking_window(self, task: TaskSpec, ids: List[int], whole_trial: Dict[str, ModelScore],
                         group_of: dict) -> None:
        print(f"\n{'#' * 70}\nTHINKING-PERIOD-ONLY MODELS -- {task.long_label.upper()}\n{'#' * 70}")
        thinking = self.sv.thinking.build(task, ids)
        if len(thinking) == 0:
            print("  [skip] no usable trials (needs the cleaned power bands written by the ICA step).")
            return
        print(f"  {len(thinking)} trials ({int(thinking.is_estimated.sum())} with an estimated click time "
              f"for a miss)")
        scores = self.evaluator.score(thinking.X, thinking.y, self._groups_for(thinking.exp_ids, group_of))
        rows = []
        for name, s in scores.items():
            whole = whole_trial.get(name, ModelScore()).accuracy
            print(f"  {name}: thinking-only accuracy={s.accuracy:.3f} (whole-trial was {whole:.3f})")
            rows.append({"model": name, "whole_trial_accuracy": whole, "thinking_only_accuracy": s.accuracy,
                         "thinking_only_balanced_accuracy": s.balanced_accuracy})
        path = os.path.join(task.results_dir, f"thinking_period_models_{task.kind}.csv")
        pd.DataFrame(rows).to_csv(path, index=False)
        print(f"Saved -> {path}")

    def _phases(self, task: TaskSpec, ids: List[int], chosen_exp: Optional[int], group_of: dict) -> None:
        print(f"\n{'#' * 70}\nTHINKING / DECISION / MOTOR PHASES -- {task.long_label.upper()}\n{'#' * 70}")
        phase_data = self.sv.phase_analyzer.build_dataset(task, ids)
        boundaries = phase_data.trial_boundaries
        if len(boundaries) == 0:
            print("  [skip] no usable hit/miss trials with a cached cleaned EEG signal.")
            return
        path = os.path.join(task.results_dir, f"phase_boundaries_{task.kind}.csv")
        boundaries.to_csv(path, index=False)
        print(f"Saved -> {path}  ({len(boundaries)} trials; mean decision split at "
              f"{boundaries['decision_split_frac'].mean():.1%} of reaction time)")
        timeline_exp = chosen_exp if chosen_exp in set(boundaries["exp_id"].tolist()) \
            else int(boundaries["exp_id"].iloc[0])
        self.sv.phase_plots.timeline(boundaries, timeline_exp, task.kind, task.results_dir)

        groups = self._groups_for(phase_data.exp_ids, group_of)
        rows = []
        for phase in PHASES:
            X, y = phase_data.features[phase]
            if len(X) == 0:
                continue
            for name, s in self.evaluator.score(X, y, groups).items():
                rows.append({"model": name, "phase": phase, "accuracy": s.accuracy,
                             "balanced_accuracy": s.balanced_accuracy})
        if rows:
            table = pd.DataFrame(rows)
            path = os.path.join(task.results_dir, f"phase_model_accuracy_{task.kind}.csv")
            table.to_csv(path, index=False)
            print(f"Saved -> {path}")
            print(table.pivot(index="model", columns="phase", values="accuracy").to_string())


class AnalysisRunner:
    """Runs every selected task, then the cross-task summary."""

    def __init__(self, config: Config, options: RunOptions, choose_experiment: ExperimentChooser):
        self.config = config
        self.options = options
        self.services = Services(config)
        classifiers = ModelCatalog.build(options.models, options.architecture) if options.models else []
        self.pipeline = TaskPipeline(self.services, options, LeaveOneGroupOutEvaluator(classifiers),
                                     choose_experiment)

    def run(self) -> None:
        o = self.options
        print(f"\nRun settings: data={o.kinds}, ICA={'run' if o.use_ica else 'skip'}, "
              f"correlation={o.correlation}, models={o.models or 'none'}, "
              f"thinking/phase analyses={'yes' if o.phases else 'no'}")

        accuracies = {}
        for kind in o.kinds:
            accuracies[kind] = self.pipeline.run(self.config.task(kind), o.ids_by_kind[kind]) or {}

        if len(o.kinds) == 2 and o.models and accuracies["attention"] and accuracies["memory"]:
            self.services.summary.write(accuracies["attention"], accuracies["memory"])

        print(f"\n{'#' * 70}\nDONE\n{'#' * 70}")
        for kind in o.kinds:
            print(f"  {kind} results: {self.config.task(kind).results_dir}/")
