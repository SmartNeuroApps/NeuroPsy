"""On-disk cache of ICA results, so later runs can skip ICA."""
from __future__ import annotations

import json
import os
from typing import Optional

import pandas as pd

from .config import Config
from .data import Dataset


class CleanedDataCache:
    """Reads and writes everything ICA produces.

    * ``clean_data_<task>/cleaned_power_bands.csv``  trial-level dataset
    * ``clean_data_<task>/ica_diagnostics.json``     per-experiment ICA summary
    * ``Clean_Eeg_using_ICA/<id>_<task>_cleaned_eeg.csv``  cleaned signal
    * ``Clean_Eeg_using_ICA/<id>_<task>_cleaned_pb.csv``   full-resolution power bands
    """

    def __init__(self, config: Config):
        self.config = config

    # ---- per-experiment signal files ------------------------------------
    def cleaned_eeg_path(self, kind: str, exp_id) -> str:
        return os.path.join(self.config.clean_eeg_dir, f"{exp_id}_{kind}_cleaned_eeg.csv")

    def cleaned_pb_path(self, kind: str, exp_id) -> str:
        return os.path.join(self.config.clean_eeg_dir, f"{exp_id}_{kind}_cleaned_pb.csv")

    def save_cleaned_eeg(self, raw_clean, exp_id, kind: str) -> None:
        """The cleaned time series itself: one row per sample, microvolts."""
        os.makedirs(self.config.clean_eeg_dir, exist_ok=True)
        df = pd.DataFrame(raw_clean.get_data().T * 1e6, columns=raw_clean.ch_names)
        df.insert(0, "sample_index", range(len(df)))
        path = self.cleaned_eeg_path(kind, exp_id)
        df.to_csv(path, index=False)
        print(f"  Saved cleaned EEG signal -> {path}")

    def save_full_resolution_pb(self, cleaned_pb: pd.DataFrame, exp_id, kind: str) -> None:
        """One row per sliding window (not block-averaged)."""
        os.makedirs(self.config.clean_eeg_dir, exist_ok=True)
        path = self.cleaned_pb_path(kind, exp_id)
        cleaned_pb.to_csv(path, index=False)
        print(f"  Saved full-resolution cleaned power bands -> {path}")

    # ---- trial-level dataset --------------------------------------------
    def _dataset_path(self, kind: str) -> str:
        return os.path.join(self.config.task(kind).clean_data_dir, "cleaned_power_bands.csv")

    def load_dataset(self, kind: str) -> Optional[Dataset]:
        path = self._dataset_path(kind)
        if not os.path.exists(path):
            return None
        df = pd.read_csv(path)
        if "exp_id" not in df.columns:
            return None  # older format without exp_id: rebuild
        return Dataset(X=df.drop(columns=["Sucess", "subject", "exp_id"]),
                       y=df["Sucess"].to_numpy(),
                       subjects=df["subject"].to_numpy(),
                       exp_ids=df["exp_id"].to_numpy())

    def save_dataset(self, dataset: Dataset, kind: str) -> None:
        out_dir = self.config.task(kind).clean_data_dir
        os.makedirs(out_dir, exist_ok=True)
        df = dataset.X.copy()
        df["Sucess"] = dataset.y
        df["subject"] = dataset.subjects
        df["exp_id"] = dataset.exp_ids
        path = self._dataset_path(kind)
        df.to_csv(path, index=False)
        print(f"Saved cleaned data -> {path}  ({len(df)} rows)")

    # ---- ICA diagnostics -------------------------------------------------
    def _diagnostics_path(self, kind: str) -> str:
        return os.path.join(self.config.task(kind).clean_data_dir, "ica_diagnostics.json")

    def save_ica_diagnostics(self, diagnostics: list, kind: str) -> None:
        os.makedirs(self.config.task(kind).clean_data_dir, exist_ok=True)
        with open(self._diagnostics_path(kind), "w") as f:
            json.dump(diagnostics, f, default=lambda o: o.item() if hasattr(o, "item") else str(o))

    def load_ica_diagnostics(self, kind: str) -> Optional[list]:
        path = self._diagnostics_path(kind)
        if not os.path.exists(path):
            return None
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            return None
