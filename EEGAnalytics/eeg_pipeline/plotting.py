"""All figures. Plots carry no in-figure titles: the file name says what it is."""
from __future__ import annotations

import os
from typing import Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402

from .config import SignalSpec  # noqa: E402
from .evaluation import ExperimentAccuracy  # noqa: E402


class FigureWriter:
    """Shared saving and naming for every plot class."""

    @staticmethod
    def exp_tag(exp_id) -> str:
        """Numeric ids -> ``experiment_190``; strings (``all_experiments``) as is."""
        return f"experiment_{exp_id}" if str(exp_id).isdigit() else str(exp_id)

    @staticmethod
    def _save(fig, path: str, indent: str = "", **savefig_kwargs) -> None:
        fig.savefig(path, dpi=150, **savefig_kwargs)
        plt.close(fig)
        print(f"{indent}Saved -> {path}")

    @classmethod
    def _path(cls, out_dir: str, stem: str, tag, kind: str) -> str:
        return os.path.join(out_dir, f"{stem}_{cls.exp_tag(tag)}_{kind}.png")


# --------------------------------------------------------------------------
class ExperimentPlots(FigureWriter):
    """Plots for a single experiment."""

    def output(self, detect_success, exp_id, kind: str, out_dir: str) -> None:
        fig, ax = plt.subplots(figsize=(8, 5))
        ax.plot(range(len(detect_success)), detect_success)
        ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax.set_xlabel("Event ID")
        ax.set_ylabel("Detect Success")
        self._save(fig, self._path(out_dir, "output", exp_id, kind), bbox_inches="tight")

    def hit_miss(self, detect_success, exp_id, kind: str, out_dir: str) -> None:
        """Green/red marker per trial, plus a hit-vs-miss count bar."""
        detect_success = np.asarray(detect_success)
        event_ids = np.arange(len(detect_success))
        colors = ["#2ca02c" if v == 1 else "#d62728" for v in detect_success]

        fig, axes = plt.subplots(1, 2, figsize=(14, 5), gridspec_kw={"width_ratios": [3, 1]})
        axes[0].scatter(event_ids, detect_success, c=colors, s=60, zorder=3)
        axes[0].plot(event_ids, detect_success, color="gray", alpha=0.4, zorder=1)
        axes[0].xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        axes[0].set_yticks([0, 1])
        axes[0].set_yticklabels(["Miss", "Hit"])
        axes[0].set_xlabel("Event ID")
        axes[0].set_ylabel("Outcome")

        n_hit, n_miss = int((detect_success == 1).sum()), int((detect_success == 0).sum())
        axes[1].bar(["Hit", "Miss"], [n_hit, n_miss], color=["#2ca02c", "#d62728"])
        axes[1].set_ylabel("Trial count")
        for i, v in enumerate([n_hit, n_miss]):
            axes[1].text(i, v, str(v), ha="center", va="bottom")
        plt.tight_layout()
        self._save(fig, self._path(out_dir, "hit_miss", exp_id, kind), bbox_inches="tight")

    # ---- detection success vs. a power-band metric -----------------------
    def _detection_vs_metric(self, metric: pd.Series, label: str, stem: str, match_times,
                             detect_success, exp_id, kind: str, out_dir: str) -> None:
        """Dual-axis figure. Match times are rescaled onto the power-band
        index range so two differently sampled series share one x-axis."""
        z = np.divide(match_times, np.max(match_times) / len(metric))
        fig, ax1 = plt.subplots(figsize=(12, 5))
        ax1.plot(z, detect_success, "b-", marker="o", label="Detection success")
        ax1.set_xlabel("Match times")
        ax1.set_ylabel("Detection success", color="b")
        ax1.tick_params("y", colors="b")
        ax2 = ax1.twinx()
        ax2.plot(metric.values, "r-", label=label)
        ax2.set_ylabel(label, color="r")
        ax2.tick_params("y", colors="r")
        lines = ax1.get_lines() + ax2.get_lines()
        ax1.legend(lines, [ln.get_label() for ln in lines], loc="upper right")
        self._save(fig, self._path(out_dir, stem, exp_id, kind), bbox_inches="tight")

    def detection_vs_responsive_attention(self, pb: pd.DataFrame, *args) -> None:
        """Responsive Attention = beta_f7 / (alpha_f7 + theta_f7)."""
        metric = pb["beta_f7"] / (pb["alpha_f7"] + pb["theta_f7"])
        self._detection_vs_metric(metric, "Responsive Attention",
                                  "match_detection_vs_responsive_attention", *args)

    def detection_vs_cognitive_load(self, pb: pd.DataFrame, *args) -> None:
        """Cognitive Load = (theta_f3 + theta_f4) / (alpha_p7 + alpha_p8)."""
        metric = (pb["theta_f3"] + pb["theta_f4"]) / (pb["alpha_p7"] + pb["alpha_p8"])
        self._detection_vs_metric(metric, "Cognitive Load", "match_detection_vs_cognitive_load", *args)

    def detection_vs_attention(self, pb: pd.DataFrame, *args) -> None:
        """Attention = beta_p7 / (alpha_p7 + theta_p7)."""
        metric = pb["beta_p7"] / (pb["alpha_p7"] + pb["theta_p7"])
        self._detection_vs_metric(metric, "Attention", "match_detection_vs_attention", *args)

    def sensor_heatmap(self, features: pd.DataFrame, tag, kind: str, out_dir: str) -> None:
        """Full feature-by-feature correlation matrix."""
        fig = plt.figure(figsize=(20, 16))
        sns.heatmap(features.corr(), annot=False, cmap="coolwarm", fmt=".2f")
        self._save(fig, self._path(out_dir, "sensor_correlation_heatmap", tag, kind), bbox_inches="tight")


# --------------------------------------------------------------------------
class CorrelationPlots(FigureWriter):
    """Correlation-value and p-value bar charts (always separate figures)."""

    def __init__(self, signal: SignalSpec):
        self.signal = signal

    def band_colors(self, sensors) -> List[str]:
        """One colour per band, repeated for every electrode in that band."""
        cycle = plt.rcParams["axes.prop_cycle"].by_key()["color"]
        by_band = {b: cycle[i % len(cycle)] for i, b in enumerate(self.signal.band_plot_order)}
        return [by_band.get(str(s).split("_")[0], "#888888") for s in sensors]

    def _bars(self, table: pd.DataFrame, column: str, ylabel: str, stem: str, tag, kind: str,
              out_dir: str, reference_line: Optional[float] = None) -> None:
        fig, ax = plt.subplots(figsize=(16, 6))
        ax.bar(range(len(table)), table[column], color=self.band_colors(table["sensor"]))
        if reference_line is not None:
            ax.axhline(reference_line, color="red", linestyle="--", linewidth=1)
        ax.set_xticks(range(len(table)))
        ax.set_xticklabels(table["sensor"], rotation=45, ha="right", fontsize=7)
        ax.set_xlabel("Sensors")
        ax.set_ylabel(ylabel)
        plt.tight_layout()
        self._save(fig, self._path(out_dir, stem, tag, kind), bbox_inches="tight")

    def correlation(self, table: pd.DataFrame, tag, kind: str, out_dir: str) -> None:
        self._bars(table, "correlation", "Correlation (Pearson)", "pearson_correlation", tag, kind, out_dir)

    def p_values(self, table: pd.DataFrame, tag, kind: str, out_dir: str) -> None:
        """The dashed line marks p = 0.05. It is not a multiple-comparisons
        correction: 70 features are tested, so some will pass by chance."""
        self._bars(table, "p_value", "p-value (Pearson)", "pearson_pvalues", tag, kind, out_dir,
                   reference_line=0.05)


# --------------------------------------------------------------------------
class IcaPlots(FigureWriter):
    """Aggregate ICA diagnostics across experiments."""

    def component_exclusion(self, diagnostics: list, kind: str, out_dir: str) -> None:
        """Two separate figures: removals by artifact type, and components
        excluded per experiment."""
        all_labels = [label for d in diagnostics for label in d["excluded_labels"]]
        counts = pd.Series(all_labels).value_counts()

        fig, ax = plt.subplots(figsize=(11, 6.5))
        if len(counts) > 0:
            ax.bar(counts.index, counts.values, color="steelblue")
        ax.set_ylabel(f"Count across {len(diagnostics)} experiments", fontsize=18)
        ax.tick_params(axis="x", labelsize=20)
        ax.tick_params(axis="y", labelsize=16)
        plt.setp(ax.get_xticklabels(), rotation=25, ha="right")
        ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        plt.tight_layout()
        self._save(fig, os.path.join(out_dir, f"component_exclusion_by_artifact_type_{kind}.png"),
                   bbox_inches="tight")

        n_excluded = [len(d["excluded_labels"]) for d in diagnostics]
        fig, ax = plt.subplots(figsize=(9, 6.5))
        ax.hist(n_excluded, bins=range(0, max(n_excluded, default=0) + 2), color="steelblue",
                align="left", rwidth=0.8)
        ax.set_xlabel("Number of components excluded", fontsize=18)
        ax.set_ylabel("Number of experiments", fontsize=18)
        ax.tick_params(axis="both", labelsize=16)
        ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        plt.tight_layout()
        self._save(fig, os.path.join(out_dir, f"component_exclusion_count_per_experiment_{kind}.png"),
                   bbox_inches="tight")

    def channel_effect(self, diagnostics: list, channels: List[str], kind: str, out_dir: str) -> None:
        channel_df = pd.DataFrame([{k: v for k, v in d.items() if k in channels} for d in diagnostics])
        order = channel_df.median().sort_values().index
        fig, ax = plt.subplots(figsize=(10, 5))
        ax.boxplot([channel_df[ch].dropna() for ch in order], tick_labels=order)
        ax.axhline(0, color="gray", linestyle="--", linewidth=1)
        ax.set_ylabel("% change in power (after vs. before ICA cleaning)")
        plt.xticks(rotation=45)
        plt.tight_layout()
        self._save(fig, os.path.join(out_dir, f"channel_effect_distribution_{kind}.png"),
                   bbox_inches="tight")


# --------------------------------------------------------------------------
class ModelPlots(FigureWriter):
    """Model-comparison figures."""

    # (model, label in the legend) in drawing order
    EXPERIMENT_SERIES = (("Neural Network", "Neural Network accuracy"),
                         ("Logistic Regression", "Logistic regression accuracy"),
                         ("HMM", "HMM accuracy"),
                         ("Linear Regression", "Linear regression accuracy"))

    def accuracy_by_experiment(self, result: ExperimentAccuracy, kind: str, out_dir: str) -> None:
        """One point per experiment; x is the experiment's position in the
        sorted id list (not a trial index and not the raw id)."""
        positions = list(range(len(result.exp_ids)))
        fig, ax = plt.subplots(figsize=(10, 6))
        for model, label in self.EXPERIMENT_SERIES:
            values = result.series.get(model, [])
            if len(values) and not np.all(np.isnan(np.asarray(values, dtype=float))):
                ax.plot(positions, values, marker="o", label=label)
        ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax.set_xlabel("Block Number")
        ax.set_ylabel("Accuracy")
        ax.legend()
        self._save(fig, os.path.join(out_dir, f"accuracy_across_experiments_{kind}.png"), bbox_inches="tight")

    def clean_vs_uncleaned(self, combined: Dict[str, dict], kind: str, out_dir: str) -> None:
        names = list(combined.keys())
        fig, ax = plt.subplots(figsize=(max(9, len(names) * 2.2), 5.5))
        x, width = np.arange(len(names)), 0.35
        cleaned = [combined[m]["cleaned"].balanced_accuracy for m in names]
        uncleaned = [combined[m]["uncleaned"].balanced_accuracy for m in names]
        ax.bar(x - width / 2, uncleaned, width, label="Uncleaned", color="#d9776b")
        ax.bar(x + width / 2, cleaned, width, label="Cleaned", color="#5b9bd5")
        ax.axhline(0.5, color="gray", linestyle="--", linewidth=1)
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=15, ha="right")
        ax.set_ylabel("Balanced accuracy")
        ax.legend()
        plt.tight_layout()
        self._save(fig, os.path.join(out_dir, f"clean_vs_uncleaned_by_model_{kind}.png"), bbox_inches="tight")

    def task_summary(self, table: pd.DataFrame, out_dir: str) -> None:
        """Both tasks' accuracy per model in one grouped bar chart."""
        models = table["ML technique"]
        x, width = np.arange(len(models)), 0.35
        fig, ax = plt.subplots(figsize=(max(9, len(models) * 2.2), 5.5))
        ax.bar(x - width / 2, table["Accuracy of ident. of attention pattern"], width, label="Attention pattern")
        ax.bar(x + width / 2, table["Accuracy of ident. of cognitive load pattern"], width,
               label="Cognitive load pattern")
        ax.axhline(0.5, color="gray", linestyle="--", linewidth=1)
        ax.set_xticks(x)
        ax.set_xticklabels(models, rotation=15, ha="right")
        ax.set_ylabel("Accuracy")
        ax.legend(loc="upper right")
        plt.tight_layout()
        self._save(fig, os.path.join(out_dir, "model_accuracy_summary.png"), bbox_inches="tight")


# --------------------------------------------------------------------------
class PhasePlots(FigureWriter):
    COLORS = {"thinking": "#4C72B0", "decision": "#DD8452", "motor": "#C44E52"}

    def __init__(self, buffer_ms: float):
        self.buffer_ms = buffer_ms

    def timeline(self, trial_boundaries: pd.DataFrame, exp_id, kind: str, out_dir: str) -> None:
        """One bar per trial split into thinking / decision / motor (ms since
        stimulus onset): a visual check of what the change-point search found."""
        if "exp_id" in trial_boundaries.columns:
            df = trial_boundaries[trial_boundaries["exp_id"] == exp_id].sort_values("trial_idx")
        else:
            df = trial_boundaries.sort_values("trial_idx")
        if len(df) == 0:
            return
        fig, ax = plt.subplots(figsize=(10, max(3, 0.3 * len(df))))
        for row_i, (_, r) in enumerate(df.iterrows()):
            thinking = r["decision_split_ms"] - r["stimulus_onset_ms"]
            decision = r["click_time_ms"] - r["decision_split_ms"]
            ax.barh(row_i, thinking, left=0, color=self.COLORS["thinking"], label="thinking" if row_i == 0 else None)
            ax.barh(row_i, decision, left=thinking, color=self.COLORS["decision"],
                    label="decision" if row_i == 0 else None)
            ax.barh(row_i, self.buffer_ms, left=thinking + decision, color=self.COLORS["motor"],
                    label="motor" if row_i == 0 else None)
            if r["is_estimated_click"]:
                ax.text(thinking + decision + self.buffer_ms + 5, row_i, "(est. click, miss)",
                        va="center", fontsize=7, color="gray")
        ax.set_yticks(range(len(df)))
        ax.set_yticklabels(df["trial_idx"].tolist())
        ax.set_xlabel("Time since stimulus onset (ms)")
        ax.set_ylabel("Trial")
        ax.legend(loc="upper right")
        fig.tight_layout()
        self._save(fig, os.path.join(out_dir, f"phase_timeline_{self.exp_tag(exp_id)}_{kind}.png"), indent="  ")
