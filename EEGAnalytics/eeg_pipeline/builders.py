"""Builds trial-level datasets (cleaned and uncleaned) from the recordings."""
from __future__ import annotations

import numpy as np

from .cache import CleanedDataCache
from .config import Config, TaskSpec
from .data import Dataset, DatasetBundle, ExperimentRepository, ParticipantRegistry
from .signal_processing import IcaCleaner, PowerBandExtractor


class DatasetBuilder:
    """Turns experiment ids into :class:`DatasetBundle` objects.

    Three paths: ICA from scratch, ICA from the cache, and no ICA at all.
    """

    def __init__(self, config: Config, repository: ExperimentRepository,
                 registry: ParticipantRegistry, extractor: PowerBandExtractor,
                 cleaner: IcaCleaner, cache: CleanedDataCache):
        self.config = config
        self.repository = repository
        self.registry = registry
        self.extractor = extractor
        self.cleaner = cleaner
        self.cache = cache

    # ---- public ----------------------------------------------------------
    def build_with_ica(self, task: TaskSpec, ids: list) -> DatasetBundle:
        """Cleaned + uncleaned datasets. A cached cleaned dataset skips ICA."""
        cached = self.cache.load_dataset(task.kind)
        if cached is not None:
            return self._from_cache(task, cached)
        return self._run_ica(task, ids)

    def build_without_ica(self, task: TaskSpec, ids: list) -> DatasetBundle:
        """Uncleaned power bands only (``cleaned`` and ``uncleaned`` are the same)."""
        print(f"\n{'#' * 70}\nSTEP 2: ICA cleaning SKIPPED -- using the uncleaned power bands\n{'#' * 70}")
        data = self.build_uncleaned(task, ids)
        return DatasetBundle(cleaned=data, uncleaned=data, ica_diagnostics=None)

    # ---- uncleaned (cheap, no ICA) --------------------------------------
    def build_uncleaned(self, task: TaskSpec, ids: list) -> Dataset:
        parts = []
        for exp_id in ids:
            if not self.repository.has_labels_and_pb(task, exp_id):
                continue
            try:
                detect_success = np.array(self.repository.load_events(task, exp_id).detect_success)
                subject = self.registry.label(task.kind, exp_id)
                n_trials = len(detect_success)
                pb_df = self.repository.load_power_bands(task, exp_id)
                feature_cols = [c for c in pb_df.columns if c not in ("subindex", "timestamp")]
                avg = self.extractor.block_average(pb_df[feature_cols + ["subindex"]], n_trials)
                if avg is None or len(avg) != n_trials:
                    continue
            except Exception:
                continue
            parts.append(Dataset(avg, detect_success, np.full(n_trials, subject), np.full(n_trials, exp_id)))
        return Dataset.concat(parts)

    # ---- cached path -----------------------------------------------------
    def _from_cache(self, task: TaskSpec, cleaned: Dataset) -> DatasetBundle:
        print(f"\n{'#' * 70}\nSTEP 2: Cached cleaned dataset found for {task.kind.upper()} -- "
              f"SKIPPING ICA entirely\n{'#' * 70}")
        print(f"Loaded {len(cleaned)} cached rows from {task.clean_data_dir}/cleaned_power_bands.csv")

        # The uncleaned set must cover the SAME experiments, in the SAME order,
        # as the cache -- not whatever is in the data folder now -- or the two
        # would differ in length and break the leave-one-group-out indexing.
        cached_ids = list(dict.fromkeys(cleaned.exp_ids.tolist()))
        uncleaned = self.build_uncleaned(task, cached_ids)

        mismatch = len(uncleaned) != len(cleaned)
        if mismatch:
            print(f"  [warn] uncleaned dataset has {len(uncleaned)} rows vs. {len(cleaned)} cleaned rows "
                  f"even after restricting to the cache's own experiment IDs -- some of those experiments' "
                  f"raw power-band files may be missing or short. The clean-vs-uncleaned comparison for "
                  f"{task.kind} will use the uncleaned data's own labels and groups, so the two are no "
                  f"longer guaranteed to be row-for-row the same trials.")
        return DatasetBundle(cleaned=cleaned, uncleaned=uncleaned,
                             ica_diagnostics=self.cache.load_ica_diagnostics(task.kind),
                             uncleaned_mismatch=mismatch)

    # ---- ICA from scratch ------------------------------------------------
    def _run_ica(self, task: TaskSpec, ids: list) -> DatasetBundle:
        print(f"\n{'#' * 70}\nSTEP 2: ICA cleaning -- {task.kind.upper()}\n{'#' * 70}")
        cleaned_parts, uncleaned_parts, diagnostics = [], [], []

        for exp_id in ids:
            if not self.repository.has_all_files(task, exp_id):
                continue
            try:
                detect_success = np.array(self.repository.load_events(task, exp_id).detect_success)
                subject = self.registry.label(task.kind, exp_id)
                n_trials = len(detect_success)

                uncleaned_pb = self.repository.load_power_bands(task, exp_id)
                feature_cols = [c for c in uncleaned_pb.columns if c not in ("subindex", "timestamp")]
                uncleaned_avg = self.extractor.block_average(uncleaned_pb[feature_cols + ["subindex"]], n_trials)

                raw = self.repository.load_raw_eeg(task, exp_id)
                ica = self.cleaner.clean(raw)
                self.cache.save_cleaned_eeg(ica.raw_clean, exp_id, task.kind)
                cleaned_pb = self.extractor.from_raw(ica.raw_clean)
                self.cache.save_full_resolution_pb(cleaned_pb, exp_id, task.kind)
                cleaned_avg = self.extractor.block_average(cleaned_pb, n_trials)

                if (uncleaned_avg is None or cleaned_avg is None
                        or len(uncleaned_avg) != n_trials or len(cleaned_avg) != n_trials):
                    print(f"  [skip] experiment {exp_id}: block-averaging mismatch (recording too short)")
                    continue

                before = self.extractor.welch_band_power(ica.raw_filtered)
                after = self.extractor.welch_band_power(ica.raw_clean)
                diagnostics.append({"exp_id": exp_id, "excluded_labels": ica.excluded_labels,
                                    **self.extractor.channel_pct_change(before, after)})
            except Exception as e:
                print(f"  [error] experiment {exp_id}: {e}")
                continue

            ids_col, subj_col = np.full(n_trials, exp_id), np.full(n_trials, subject)
            cleaned_parts.append(Dataset(cleaned_avg, detect_success, subj_col, ids_col))
            uncleaned_parts.append(Dataset(uncleaned_avg, detect_success, subj_col, ids_col))
            print(f"  exp {exp_id} ({subject}): {n_trials} trials, "
                  f"{len(ica.excluded_labels)} ICA component(s) removed")

        if not cleaned_parts:
            return DatasetBundle(cleaned=Dataset.empty(), uncleaned=Dataset.empty(), ica_diagnostics=[])

        self.cache.save_ica_diagnostics(diagnostics, task.kind)
        return DatasetBundle(cleaned=Dataset.concat(cleaned_parts),
                             uncleaned=Dataset.concat(uncleaned_parts),
                             ica_diagnostics=diagnostics)
