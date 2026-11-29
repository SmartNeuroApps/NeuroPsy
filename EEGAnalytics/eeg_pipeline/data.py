"""Data entities and read access to the recordings on disk."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

import mne
import numpy as np
import pandas as pd

from .config import Config, TaskSpec

mne.set_log_level("WARNING")


# --------------------------------------------------------------------------
# Entities
# --------------------------------------------------------------------------
@dataclass
class Dataset:
    """Trial-level table: one row per trial, aligned across all fields."""

    X: pd.DataFrame
    y: np.ndarray
    subjects: np.ndarray
    exp_ids: np.ndarray

    @classmethod
    def empty(cls) -> "Dataset":
        return cls(pd.DataFrame(), np.array([]), np.array([]), np.array([]))

    @classmethod
    def concat(cls, parts: List["Dataset"]) -> "Dataset":
        if not parts:
            return cls.empty()
        return cls(pd.concat([p.X for p in parts], ignore_index=True),
                   np.concatenate([p.y for p in parts]),
                   np.concatenate([p.subjects for p in parts]),
                   np.concatenate([p.exp_ids for p in parts]))

    def __len__(self) -> int:
        return len(self.X)


@dataclass
class DatasetBundle:
    """Cleaned and uncleaned versions of the same trials plus ICA diagnostics."""

    cleaned: Dataset
    uncleaned: Dataset
    ica_diagnostics: Optional[list] = None
    # True when the cache was built from a different experiment set than the
    # one on disk now, so the two datasets are not row-for-row comparable.
    uncleaned_mismatch: bool = False


@dataclass
class TaskEvents:
    """Event log of one experiment, on the task software's own clock."""

    match_times: list
    latency_times: list
    false_positives: list
    detect_success: list

    @classmethod
    def from_record(cls, rec: dict) -> "TaskEvents":
        return cls(match_times=rec["match_times"],
                   latency_times=rec.get("latency_times") or [],
                   false_positives=rec.get("false_positives") or [],
                   detect_success=rec["detectSuccess"])


# --------------------------------------------------------------------------
# Participants
# --------------------------------------------------------------------------
class ParticipantRegistry:
    """Maps (task, experiment id) to an anonymized "BrainSoft Participant N".

    The data files contain no names. ``participants.csv`` is the only place a
    recording is tied to a label, and that label is the grouping key for the
    leave-one-group-out evaluation.
    """

    def __init__(self, csv_path: str):
        self._csv_path = csv_path
        self._labels: Optional[Dict[tuple, str]] = None

    def label(self, kind: str, exp_id) -> str:
        if self._labels is None:
            if not os.path.exists(self._csv_path):
                raise SystemExit(f"\n{self._csv_path} not found -- it ships with the data (see README.md).")
            df = pd.read_csv(self._csv_path)
            self._labels = {
                (("memory" if t == "cognitive_load" else t), int(i)): p
                for p, t, i in zip(df["participant"], df["task"], df["experiment_id"])}
        return self._labels[(kind, int(exp_id))]


# --------------------------------------------------------------------------
# Repository
# --------------------------------------------------------------------------
class ExperimentRepository:
    """Finds and reads the recordings that ship in ``data/``."""

    def __init__(self, config: Config):
        self.config = config
        self.signal = config.signal

    def discover(self, kinds) -> Dict[str, List[int]]:
        """Experiment ids with a complete label + power-band + raw-EEG set."""
        print(f"\n{'#' * 70}\nLoading the local, anonymized dataset from {self.config.data_root}/\n{'#' * 70}")
        found: Dict[str, List[int]] = {}
        for kind in kinds:
            task = self.config.task(kind)
            if not os.path.isdir(task.pb_dir) or not os.path.isdir(task.eeg_dir):
                raise SystemExit(f"\nData folders {task.pb_dir}/ and {task.eeg_dir}/ not found.\n"
                                 f"Place the dataset in a 'data' folder next to this script (see README.md).")
            ids = []
            for fname in os.listdir(task.pb_dir):
                m = re.fullmatch(rf"(\d+)-{kind}\.json", fname)
                if m and self.is_complete(task, int(m.group(1))):
                    ids.append(int(m.group(1)))
            found[kind] = sorted(ids)
            print(f"{task.label}: {len(ids)} experiments found")
        return found

    @staticmethod
    def is_complete(task: TaskSpec, exp_id) -> bool:
        return all(os.path.exists(p) for p in (task.pb_file(exp_id), task.eeg_file(exp_id)))

    @staticmethod
    def has_labels_and_pb(task: TaskSpec, exp_id) -> bool:
        return os.path.exists(task.label_file(exp_id)) and os.path.exists(task.pb_file(exp_id))

    @staticmethod
    def has_all_files(task: TaskSpec, exp_id) -> bool:
        return (ExperimentRepository.has_labels_and_pb(task, exp_id)
                and os.path.exists(task.eeg_file(exp_id)))

    # ---- readers ---------------------------------------------------------
    @staticmethod
    def load_label_record(task: TaskSpec, exp_id) -> dict:
        with open(task.label_file(exp_id)) as f:
            data = json.load(f)
        return dict(zip(data[0], data[1]))

    def load_events(self, task: TaskSpec, exp_id) -> TaskEvents:
        return TaskEvents.from_record(self.load_label_record(task, exp_id))

    @staticmethod
    def load_power_bands(task: TaskSpec, exp_id) -> pd.DataFrame:
        """Vendor power-band export, one row per sliding window."""
        with open(task.pb_file(exp_id)) as f:
            data = json.load(f)
        df = pd.DataFrame(data[1:], columns=data[0])
        feature_cols = [c for c in df.columns if c not in ("subindex", "timestamp")]
        df[feature_cols] = df[feature_cols].apply(pd.to_numeric, errors="coerce")
        return df.sort_values("subindex").reset_index(drop=True)

    def load_raw_eeg(self, task: TaskSpec, exp_id) -> "mne.io.RawArray":
        """Raw EMOTIV export -> centred, microvolt-scaled MNE object."""
        s = self.signal
        with open(task.eeg_file(exp_id)) as f:
            data = json.load(f)
        header, rows = data[0], data[1:]
        rec = dict(zip(header, rows[0]))
        flat = np.array(rec["data"], dtype=float)
        n_channels = len(s.channels)
        n_timesteps = len(flat) // n_channels
        reshaped = flat[:n_timesteps * n_channels].reshape(n_timesteps, n_channels).T
        centred = (reshaped - reshaped.mean(axis=1, keepdims=True)) * s.adc_to_uv
        info = mne.create_info(ch_names=s.channels, sfreq=s.sfreq, ch_types="eeg")
        raw = mne.io.RawArray(centred * 1e-6, info)
        raw.set_montage("standard_1020", match_case=False, on_missing="warn")
        return raw
