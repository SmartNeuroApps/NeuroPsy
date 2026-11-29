"""Data-driven thinking / decision / motor phase classification."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from .cache import CleanedDataCache
from .config import Config, TaskSpec
from .data import ExperimentRepository
from .signal_processing import PowerBandExtractor
from .trials import TrialReconstructor, WindowFeatureExtractor

PHASES = ("thinking", "decision", "motor")


@dataclass
class PhaseExperiment:
    """Phase boundaries and per-phase features for one experiment."""

    trials: pd.DataFrame
    phase_features: pd.DataFrame

    @classmethod
    def empty(cls) -> "PhaseExperiment":
        return cls(pd.DataFrame(), pd.DataFrame())


@dataclass
class PhaseDataset:
    """Same-shaped feature sets for each phase, sharing one set of labels."""

    trial_boundaries: pd.DataFrame
    features: Dict[str, Tuple[pd.DataFrame, np.ndarray]]
    exp_ids: np.ndarray

    @classmethod
    def empty(cls) -> "PhaseDataset":
        blank = (pd.DataFrame(), np.array([]))
        return cls(pd.DataFrame(), {p: blank for p in PHASES}, np.array([]))


class PhaseAnalyzer:
    """Splits each trial's own power-band trajectory at its change point.

    Within [stimulus, click) a change-point search finds where that trial's
    PCA-reduced trajectory shifts most: before it is "thinking", after it
    "decision". The click-locked motor window follows. Power bands are
    recomputed at a finer stride straight from the cached cleaned EEG, so no
    new ICA run is needed.
    """

    def __init__(self, config: Config, repository: ExperimentRepository, cache: CleanedDataCache,
                 extractor: PowerBandExtractor, window_features: WindowFeatureExtractor):
        self.config = config
        self.repository = repository
        self.cache = cache
        self.extractor = extractor
        self.window_features = window_features

    # ---- change-point search -------------------------------------------
    @staticmethod
    def best_split_point(seq: np.ndarray) -> Optional[int]:
        """Single change point k (2 <= k <= L-2) minimizing the total
        within-segment sum of squares of [0,k) and [k,L), in O(L) via
        cumulative sums. None if the sequence has fewer than 4 rows."""
        L = seq.shape[0]
        if L < 4:
            return None
        cumsum = np.cumsum(seq, axis=0)
        cumsum2 = np.cumsum(seq ** 2, axis=0)
        total_sum, total_sum2 = cumsum[-1], cumsum2[-1]
        best_k, best_cost = None, np.inf
        for k in range(2, L - 1):
            s1, s2 = cumsum[k - 1], cumsum2[k - 1]
            var1 = (s2 - s1 ** 2 / k).sum()
            n2 = L - k
            s1b, s2b = total_sum - s1, total_sum2 - s2
            var2 = (s2b - s1b ** 2 / n2).sum()
            cost = var1 + var2
            if cost < best_cost:
                best_cost, best_k = cost, k
        return best_k

    # ---- one experiment --------------------------------------------------
    def classify_experiment(self, task: TaskSpec, exp_id, buffer_ms: Optional[float] = None,
                            fine_stride: Optional[int] = None) -> PhaseExperiment:
        """Misses are included using an estimated click time (flagged), since
        the method only needs *a* boundary to split, not a true one."""
        s = self.config.signal
        buffer_ms = s.buffer_ms if buffer_ms is None else buffer_ms
        fine_stride = fine_stride or s.fine_stride
        eeg_path = self.cache.cleaned_eeg_path(task.kind, exp_id)
        if not (os.path.exists(task.label_file(exp_id)) and os.path.exists(eeg_path)):
            return PhaseExperiment.empty()

        events = self.repository.load_events(task, exp_id)
        data = pd.read_csv(eeg_path)[s.channels].values.T
        eeg_duration_ms = data.shape[1] / s.sfreq * 1000
        fine_pb = self.extractor.fine_from_array(data, fine_stride)
        feature_cols = [c for c in fine_pb.columns if c not in ("subindex", "center_ms")]

        trials = TrialReconstructor.build(events, eeg_duration_ms)
        fallback = TrialReconstructor.fallback_rt(trials)

        # One PCA per experiment over every trial's rows, so all change points
        # are found in the same reduced space.
        kept_idx, kept_rows = [], []
        for t in trials:
            click = TrialReconstructor.effective_click(t, fallback)
            mask = (fine_pb["center_ms"] >= t.stimulus_onset_ms) & (fine_pb["center_ms"] < click)
            sub = fine_pb.loc[mask, feature_cols + ["center_ms"]]
            if len(sub) < 4:
                continue
            kept_idx.append(t.trial_idx)
            kept_rows.append(sub)
        if not kept_rows:
            return PhaseExperiment.empty()

        Xz = StandardScaler().fit_transform(np.vstack([r[feature_cols].values for r in kept_rows]))
        n_comp = min(8, Xz.shape[1], Xz.shape[0] - 1)
        Xp = PCA(n_components=n_comp, random_state=42).fit_transform(Xz)

        boundary_rows, feature_rows, offset = [], [], 0
        for ti, sub in zip(kept_idx, kept_rows):
            L = len(sub)
            seg = Xp[offset:offset + L]
            offset += L
            t = trials[ti]
            click = TrialReconstructor.effective_click(t, fallback)
            stim = t.stimulus_onset_ms

            k = self.best_split_point(seg)
            split_ms = stim + 0.5 * (click - stim) if k is None else float(sub["center_ms"].iloc[k - 1])

            boundary_rows.append({
                "trial_idx": ti, "outcome": t.outcome, "is_estimated_click": t.is_estimated,
                "stimulus_onset_ms": stim, "decision_split_ms": split_ms,
                "click_time_ms": click, "reaction_time_ms": click - stim,
                "decision_split_frac": (split_ms - stim) / max(click - stim, 1e-6)})

            wf = self.window_features
            feats = {
                "thinking": wf.extract(fine_pb, stim, split_ms, stride=fine_stride),
                "decision": wf.extract(fine_pb, split_ms, click, stride=fine_stride),
                "motor": wf.extract(fine_pb, click - buffer_ms, click + buffer_ms, stride=fine_stride)}
            row = {"trial_idx": ti, "outcome": t.outcome}
            for c in feature_cols:
                for phase in PHASES:
                    row[f"{phase}_{c}"] = feats[phase][c]
            feature_rows.append(row)

        return PhaseExperiment(pd.DataFrame(boundary_rows), pd.DataFrame(feature_rows))

    # ---- all experiments -------------------------------------------------
    def build_dataset(self, task: TaskSpec, ids: list) -> PhaseDataset:
        all_trials, all_features = [], []
        for exp_id in ids:
            result = self.classify_experiment(task, exp_id)
            if len(result.trials) == 0:
                continue
            result.trials["exp_id"] = exp_id
            result.phase_features["exp_id"] = exp_id
            all_trials.append(result.trials)
            all_features.append(result.phase_features)
        if not all_features:
            return PhaseDataset.empty()

        boundaries = pd.concat(all_trials, ignore_index=True)
        features = pd.concat(all_features, ignore_index=True)
        y = features["outcome"].to_numpy()

        def subset(prefix: str) -> Tuple[pd.DataFrame, np.ndarray]:
            cols = [c for c in features.columns if c.startswith(prefix + "_")]
            X = features[cols].copy()
            X.columns = [c[len(prefix) + 1:] for c in X.columns]
            return X, y

        return PhaseDataset(boundaries, {p: subset(p) for p in PHASES}, features["exp_id"].to_numpy())
