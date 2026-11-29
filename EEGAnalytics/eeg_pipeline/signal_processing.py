"""Signal processing: ICA cleaning and power-band extraction."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import mne
import numpy as np
import pandas as pd
from mne.preprocessing import ICA

from .config import SignalSpec


@dataclass
class IcaResult:
    raw_filtered: "mne.io.RawArray"   # band-passed + re-referenced, not cleaned
    raw_clean: "mne.io.RawArray"      # after removing artifact components
    excluded_labels: List[str]        # ICLabel class of each removed component


class IcaCleaner:
    """1-45 Hz band-pass, average reference, infomax ICA + ICLabel."""

    KEEP_LABELS = ("brain", "other")

    def __init__(self, n_components: int = 10, random_state: int = 42):
        self.n_components = n_components
        self.random_state = random_state

    @staticmethod
    def filter_only(raw: "mne.io.RawArray") -> "mne.io.RawArray":
        """Same band-pass and average reference as :meth:`clean`, without ICA."""
        raw_f = raw.copy().filter(l_freq=1.0, h_freq=45.0, fir_design="firwin")
        raw_f.set_eeg_reference("average")
        return raw_f

    def clean(self, raw: "mne.io.RawArray") -> IcaResult:
        from mne_icalabel import label_components  # heavy import, only needed here

        raw_f = self.filter_only(raw)
        ica = ICA(n_components=self.n_components, method="infomax", fit_params=dict(extended=True),
                  random_state=self.random_state, max_iter="auto")
        ica.fit(raw_f)
        labels = label_components(raw_f, ica, method="iclabel")["labels"]
        exclude_idx = [i for i, label in enumerate(labels) if label not in self.KEEP_LABELS]
        ica.exclude = exclude_idx
        raw_clean = raw_f.copy()
        ica.apply(raw_clean)
        return IcaResult(raw_filtered=raw_f, raw_clean=raw_clean,
                         excluded_labels=[labels[i] for i in exclude_idx])


class PowerBandExtractor:
    """Sliding-window FFT band power (Hann window, linear detrend per window)."""

    def __init__(self, signal: SignalSpec):
        self.signal = signal

    def _windows(self, data_uv: np.ndarray, stride: int, with_centers: bool) -> pd.DataFrame:
        s = self.signal
        n_total = data_uv.shape[1]
        n_windows = (n_total - s.window_size) // stride + 1
        freqs = np.fft.rfftfreq(s.window_size, d=1.0 / s.sfreq)
        hann = np.hanning(s.window_size)
        band_idx = {b: np.logical_and(freqs >= lo, freqs < hi) for b, (lo, hi) in s.bands.items()}
        rows, centers = [], []
        for w in range(n_windows):
            start = w * stride
            window = data_uv[:, start:start + s.window_size]
            row = {"subindex": w + 1}
            for ci, ch in enumerate(s.channels):
                x = window[ci]
                detrended = x - np.polyval(np.polyfit(np.arange(len(x)), x, 1), np.arange(len(x)))
                power = np.abs(np.fft.rfft(detrended * hann)) ** 2
                for band in s.bands:
                    row[f"{band}_{ch.lower()}"] = power[band_idx[band]].sum()
            rows.append(row)
            centers.append((start + s.window_size / 2) / s.sfreq * 1000)
        df = pd.DataFrame(rows)
        if with_centers:
            df["center_ms"] = centers
        return df

    def from_raw(self, raw: "mne.io.RawArray") -> pd.DataFrame:
        """Standard resolution (``stride`` samples) from an MNE object."""
        return self._windows(raw.get_data() * 1e6, self.signal.stride, with_centers=False)

    def fine_from_array(self, data_uv: np.ndarray, stride: int) -> pd.DataFrame:
        """Finer stride from a (channels x samples) microvolt array, plus ``center_ms``."""
        return self._windows(data_uv, stride, with_centers=True)

    def welch_band_power(self, raw: "mne.io.RawArray", window_sec: float = 2.0) -> dict:
        """One Welch PSD over the whole recording; used for the per-channel
        before/after-ICA comparison, not for the per-trial features."""
        spectrum = raw.compute_psd(method="welch", fmin=0.5, fmax=45,
                                   n_fft=int(window_sec * raw.info["sfreq"]))
        psds, freqs = spectrum.get_data(return_freqs=True)
        out = {}
        for band, (lo, hi) in self.signal.bands.items():
            idx = np.logical_and(freqs >= lo, freqs < hi)
            for ci, ch in enumerate(raw.ch_names):
                out[f"{band}_{ch.lower()}"] = psds[ci, idx].sum()
        return out

    @staticmethod
    def block_average(df: pd.DataFrame, n_blocks: int) -> Optional[pd.DataFrame]:
        """Average consecutive windows into ``n_blocks`` rows (one per trial)."""
        block_size = len(df) // n_blocks
        if block_size == 0:
            return None
        feature_cols = [c for c in df.columns if c != "subindex"]
        trimmed = df[feature_cols].iloc[:block_size * n_blocks]
        grouped = trimmed.groupby(np.arange(len(trimmed)) // block_size).mean()
        return grouped.iloc[:n_blocks].reset_index(drop=True)

    def channel_pct_change(self, before: dict, after: dict) -> dict:
        """Mean % change in band power per channel (after vs. before ICA)."""
        out = {}
        for ch in self.signal.channels:
            pcts = []
            for band in self.signal.bands:
                key = f"{band}_{ch.lower()}"
                b, a = before[key], after[key]
                pcts.append(100 * (a - b) / b if b != 0 else np.nan)
            out[ch] = float(np.nanmean(pcts))
        return out
