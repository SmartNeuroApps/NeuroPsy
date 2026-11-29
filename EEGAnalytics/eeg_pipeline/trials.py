"""Trial timing: rescaling task-clock times to EEG time and windowed features.

The click-locked windows follow the reviewer's request:

* thinking window  [stimulus onset, click - buffer)
* motor window     [click - buffer, click + buffer)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

import numpy as np
import pandas as pd

from .cache import CleanedDataCache
from .config import Config, SignalSpec, TaskSpec
from .data import ExperimentRepository, TaskEvents

MISS_FALLBACK_RT_MS = 300.0  # used when an experiment has no hits at all


# --------------------------------------------------------------------------
# Timeline reconstruction
# --------------------------------------------------------------------------
@dataclass
class Trial:
    trial_idx: int
    outcome: int                       # 1 = hit, 0 = miss
    stimulus_onset_ms: float
    click_time_ms: Optional[float]     # None for a miss (no click happened)

    @property
    def is_estimated(self) -> bool:
        return self.click_time_ms is None


class TrialReconstructor:
    """Maps the task software's clock onto the EEG clock and rebuilds trials."""

    @staticmethod
    def rescale(events: TaskEvents, eeg_duration_ms: float) -> dict:
        """The task log and the EEG recording share neither a zero point nor
        necessarily a rate. Stretch the task timeline to the EEG's measured
        duration, which preserves event order and relative spacing."""
        match_times, latency_times = events.match_times, events.latency_times
        detect_success = events.detect_success
        all_raw = list(match_times) + list(events.false_positives)
        hit_click_raw, hit_counter = [], 0
        for i, t in enumerate(match_times):
            if i < len(detect_success) and detect_success[i] == 1 and hit_counter < len(latency_times):
                hit_click_raw.append(t + latency_times[hit_counter])
                hit_counter += 1
        all_raw += hit_click_raw

        task_duration_ms = max(all_raw) if all_raw else eeg_duration_ms
        scale = eeg_duration_ms / task_duration_ms if task_duration_ms > 0 else 1.0
        return {
            "match_times": [t * scale for t in match_times],
            "hit_click_times": [t * scale for t in hit_click_raw],
            "false_positives": [t * scale for t in events.false_positives],
            "scale_factor": scale,
            "task_duration_ms": task_duration_ms,
            "eeg_duration_ms": eeg_duration_ms,
        }

    @staticmethod
    def reconstruct(rescaled: dict, events: TaskEvents) -> List[Trial]:
        """Every trial (hits and misses). Misses carry no click time."""
        trials, hit_idx = [], 0
        for i in range(len(events.match_times)):
            is_hit = i < len(events.detect_success) and events.detect_success[i] == 1
            onset = rescaled["match_times"][i]
            if is_hit and hit_idx < len(rescaled["hit_click_times"]):
                trials.append(Trial(i, 1, onset, rescaled["hit_click_times"][hit_idx]))
                hit_idx += 1
            else:
                trials.append(Trial(i, 0, onset, None))
        return trials

    @classmethod
    def build(cls, events: TaskEvents, eeg_duration_ms: float) -> List[Trial]:
        return cls.reconstruct(cls.rescale(events, eeg_duration_ms), events)

    @staticmethod
    def fallback_rt(trials: List[Trial]) -> float:
        """Median hit reaction time, used to estimate a miss's click time."""
        hit_rts = [t.click_time_ms - t.stimulus_onset_ms for t in trials if t.outcome == 1]
        return float(np.median(hit_rts)) if hit_rts else MISS_FALLBACK_RT_MS

    @staticmethod
    def effective_click(trial: Trial, fallback_rt: float) -> float:
        return trial.click_time_ms if not trial.is_estimated else trial.stimulus_onset_ms + fallback_rt


# --------------------------------------------------------------------------
# Windowed features
# --------------------------------------------------------------------------
class WindowFeatureExtractor:
    """Averages sliding-window power-band rows over a time range."""

    def __init__(self, signal: SignalSpec):
        self.signal = signal

    def _ms_to_index(self, time_ms: float, stride: int) -> int:
        step_ms = stride / self.signal.sfreq * 1000
        return int(round(time_ms / step_ms))

    def extract(self, pb_table: pd.DataFrame, start_ms: float, end_ms: float,
                stride: Optional[int] = None) -> pd.Series:
        """Mean of the rows whose window falls in [start_ms, end_ms); the
        nearest row if that range holds none. ``pb_table`` needs ``subindex``."""
        stride = stride or self.signal.stride
        w_lo = self._ms_to_index(start_ms, stride)
        w_hi = self._ms_to_index(end_ms, stride)
        feature_cols = [c for c in pb_table.columns if c not in ("subindex", "center_ms")]
        subset = pb_table[(pb_table["subindex"] - 1 >= w_lo) & (pb_table["subindex"] - 1 < w_hi)]
        if len(subset) == 0:
            nearest = (pb_table["subindex"] - 1 - w_lo).abs().idxmin()
            return pb_table.loc[nearest, feature_cols]
        return subset[feature_cols].mean()


@dataclass
class ThinkingDataset:
    X: pd.DataFrame
    y: np.ndarray
    exp_ids: np.ndarray
    is_estimated: np.ndarray

    @classmethod
    def empty(cls) -> "ThinkingDataset":
        return cls(pd.DataFrame(), np.array([]), np.array([]), np.array([]))

    def __len__(self) -> int:
        return len(self.X)


class ThinkingWindowBuilder:
    """Features from the thinking window only, for every trial.

    Misses have no click, so their window end is estimated as stimulus onset
    plus the experiment's median hit reaction time (flagged in
    ``is_estimated``). Needs the cleaned power bands that ICA wrote to disk.
    """

    def __init__(self, config: Config, repository: ExperimentRepository,
                 cache: CleanedDataCache, window_features: WindowFeatureExtractor):
        self.config = config
        self.repository = repository
        self.cache = cache
        self.window_features = window_features

    def build(self, task: TaskSpec, ids: list, buffer_ms: Optional[float] = None) -> ThinkingDataset:
        s = self.config.signal
        buffer_ms = s.buffer_ms if buffer_ms is None else buffer_ms
        rows, ys, exp_id_list, estimated = [], [], [], []
        for exp_id in ids:
            pb_path = self.cache.cleaned_pb_path(task.kind, exp_id)
            if not (os.path.exists(task.label_file(exp_id)) and os.path.exists(pb_path)):
                continue
            try:
                events = self.repository.load_events(task, exp_id)
                cleaned_pb = pd.read_csv(pb_path)
                eeg_duration_ms = cleaned_pb["subindex"].max() * s.window_step_ms + s.window_ms
                trials = TrialReconstructor.build(events, eeg_duration_ms)
                fallback = TrialReconstructor.fallback_rt(trials)
                for t in trials:
                    click = TrialReconstructor.effective_click(t, fallback)
                    feats = self.window_features.extract(
                        cleaned_pb, t.stimulus_onset_ms, max(click - buffer_ms, t.stimulus_onset_ms + 1))
                    rows.append(feats)
                    ys.append(t.outcome)
                    exp_id_list.append(exp_id)
                    estimated.append(t.is_estimated)
            except Exception as e:
                print(f"  [error] thinking-only window, experiment {exp_id}: {e}")
                continue
        if not rows:
            return ThinkingDataset.empty()
        return ThinkingDataset(pd.DataFrame(rows).reset_index(drop=True), np.array(ys),
                               np.array(exp_id_list), np.array(estimated))
