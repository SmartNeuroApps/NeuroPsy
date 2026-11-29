"""Paths and signal constants, gathered in one place.

Nothing else in the package hard-codes a path or a magic number: every class
receives a :class:`Config` and reads what it needs from it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SignalSpec:
    """EMOTIV EPOC recording and feature-extraction constants."""

    sfreq: float = 128.0          # sampling rate (Hz)
    window_size: int = 256        # FFT window, samples (2000 ms)
    stride: int = 16              # window step, samples (125 ms)
    fine_stride: int = 4          # finer step used only for phase analysis
    adc_to_uv: float = 0.51       # EMOTIV ADC counts -> microvolts
    buffer_ms: int = 200          # motor window is click +/- buffer_ms
    channels: List[str] = field(default_factory=lambda: [
        "AF3", "F7", "F3", "FC5", "T7", "P7", "O1", "O2",
        "P8", "T8", "FC6", "F4", "F8", "AF4"])
    bands: Dict[str, Tuple[float, float]] = field(default_factory=lambda: {
        "delta": (0.5, 4), "theta": (4, 7), "alpha": (7, 14),
        "beta": (14, 30), "gamma": (30, 45)})
    # Band-major ordering used for tables and bar plots.
    band_plot_order: List[str] = field(default_factory=lambda: [
        "alpha", "beta", "delta", "gamma", "theta"])
    electrodes: List[str] = field(default_factory=lambda: [
        "af3", "af4", "f3", "f4", "f7", "f8", "fc5", "fc6",
        "o1", "o2", "p7", "p8", "t7", "t8"])

    @property
    def window_step_ms(self) -> float:
        return self.stride / self.sfreq * 1000

    @property
    def window_ms(self) -> float:
        return self.window_size / self.sfreq * 1000


@dataclass(frozen=True)
class TaskSpec:
    """One experimental task and where its files live."""

    kind: str            # "attention" or "memory" (cognitive load)
    label: str           # short human label
    long_label: str      # label used in headings
    pb_dir: str          # labels + vendor power-band JSON
    eeg_dir: str         # raw EEG JSON
    results_dir: str     # plots and CSVs are written here
    clean_data_dir: str  # cleaned-data cache

    def label_file(self, exp_id) -> str:
        return os.path.join(self.pb_dir, f"{exp_id}-{self.kind}.json")

    def pb_file(self, exp_id) -> str:
        return os.path.join(self.pb_dir, f"{exp_id}-pb.json")

    def eeg_file(self, exp_id) -> str:
        return os.path.join(self.eeg_dir, f"{exp_id}-{self.kind}-eeg.json")


class Config:
    """Resolved paths for one run. ``base_dir`` is where outputs are written."""

    KINDS = ("attention", "memory")

    def __init__(self, base_dir: str, data_dir: Optional[str] = None):
        self.base_dir = os.path.abspath(base_dir)
        self.data_root = os.path.abspath(data_dir) if data_dir else self._find_data_root(self.base_dir)
        self.participants_csv = os.path.join(self.data_root, "participants.csv")
        self.clean_eeg_dir = os.path.join(self.base_dir, "Clean_Eeg_using_ICA")
        self.summary_dir = self.base_dir
        self.signal = SignalSpec()
        self.tasks: Dict[str, TaskSpec] = {
            "attention": TaskSpec(
                kind="attention", label="attention", long_label="attention",
                pb_dir=os.path.join(self.data_root, "pb_attention"),
                eeg_dir=os.path.join(self.data_root, "eeg_attention"),
                results_dir=os.path.join(self.base_dir, "attention_results"),
                clean_data_dir=os.path.join(self.base_dir, "clean_data_attention")),
            "memory": TaskSpec(
                kind="memory", label="cognitive load", long_label="cognitive load / memory",
                pb_dir=os.path.join(self.data_root, "pb_cognitive_load"),
                eeg_dir=os.path.join(self.data_root, "eeg_cognitive_load"),
                results_dir=os.path.join(self.base_dir, "cognitive_load_results"),
                clean_data_dir=os.path.join(self.base_dir, "clean_data_memory")),
        }

    @staticmethod
    def _find_data_root(base_dir: str) -> str:
        """``data/`` next to the code, or the data folders directly beside it."""
        for candidate in (os.path.join(base_dir, "data"), base_dir):
            if os.path.isdir(os.path.join(candidate, "pb_attention")):
                return candidate
        return os.path.join(base_dir, "data")

    def task(self, kind: str) -> TaskSpec:
        return self.tasks[kind]
