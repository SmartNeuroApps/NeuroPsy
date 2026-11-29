"""Leave-one-group-out evaluation.

Each distinct group (here: one ``BrainSoft Participant N`` label) is held out
in turn. The scaler and every model are fitted on the remaining groups only,
and a fresh model is built per fold. Metrics are computed on the pooled
held-out predictions, so every row is predicted exactly once by a model that
never saw its group.

Note: a group is one *recording*. Several recordings can come from the same
person, so this is leave-one-recording-out, not strictly subject-independent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

import numpy as np
from sklearn.metrics import accuracy_score, balanced_accuracy_score
from sklearn.preprocessing import StandardScaler

from .models import Classifier

# Models drawn in the per-experiment accuracy figure, in CSV column order.
EXPERIMENT_ACCURACY_MODELS = ("Neural Network", "Logistic Regression", "Linear Regression", "HMM")
MIN_TRIALS_PER_EXPERIMENT = 6


@dataclass
class FoldPredictions:
    """Out-of-group predictions aligned to the input rows (-1 = not predicted)."""

    y_pred: np.ndarray

    @property
    def evaluated(self) -> np.ndarray:
        return self.y_pred >= 0


@dataclass
class ModelScore:
    accuracy: float = np.nan
    balanced_accuracy: float = np.nan
    mean_group_accuracy: float = np.nan   # unweighted mean over held-out groups
    n_groups: int = 0


@dataclass
class ExperimentAccuracy:
    """One accuracy per model per experiment (for the per-experiment figure)."""

    exp_ids: List = field(default_factory=list)
    series: Dict[str, List[float]] = field(default_factory=dict)

    def has_data(self) -> bool:
        return bool(self.exp_ids)


class LeaveOneGroupOutEvaluator:
    def __init__(self, classifiers: Sequence[Classifier]):
        self.classifiers = list(classifiers)

    # ---- core loop -------------------------------------------------------
    def predict(self, X, y, groups) -> Dict[str, FoldPredictions]:
        """{model name: pooled out-of-group predictions}. Empty if there are
        fewer than two groups or no model to run."""
        X = np.asarray(X, dtype=float)
        y = np.asarray(y).astype(int)
        groups = np.asarray(groups)
        group_ids = sorted(set(groups.tolist()), key=str)
        if len(group_ids) < 2 or not self.classifiers:
            return {}

        preds = {c.display_name: np.full(len(y), -1, dtype=int) for c in self.classifiers}
        skipped_folds = 0
        for group in group_ids:
            test_mask = groups == group
            train_mask = ~test_mask
            if len(np.unique(y[train_mask])) < 2:
                skipped_folds += 1
                continue
            scaler = StandardScaler()
            X_train = scaler.fit_transform(X[train_mask])
            X_test = scaler.transform(X[test_mask])
            for clf in self.classifiers:
                try:
                    y_pred = clf.fit_predict(X_train, X_test, y[train_mask])
                except Exception as e:
                    print(f"  [error] {clf.display_name} (held-out group {group}): {e}")
                    continue
                if y_pred is not None:
                    preds[clf.display_name][test_mask] = np.asarray(y_pred).astype(int)
        if skipped_folds:
            print(f"  [note] {skipped_folds} held-out group(s) skipped: "
                  f"training groups had one outcome class only")
        return {name: FoldPredictions(p) for name, p in preds.items()}

    # ---- summaries -------------------------------------------------------
    def score(self, X, y, groups) -> Dict[str, ModelScore]:
        """Pooled accuracy and balanced accuracy per model."""
        y = np.asarray(y).astype(int)
        groups = np.asarray(groups)
        predictions = self.predict(X, y, groups)
        if not predictions:
            print("  [skip] leave-one-group-out needs at least 2 groups and at least one model.")
            return {}
        scores: Dict[str, ModelScore] = {}
        for name, fp in predictions.items():
            mask = fp.evaluated
            if mask.sum() == 0:
                scores[name] = ModelScore(n_groups=0)
                continue
            yt, yp = y[mask], fp.y_pred[mask]
            per_group = [accuracy_score(yt[groups[mask] == g], yp[groups[mask] == g])
                         for g in sorted(set(groups[mask].tolist()), key=str)]
            scores[name] = ModelScore(
                accuracy=accuracy_score(yt, yp),
                balanced_accuracy=balanced_accuracy_score(yt, yp) if len(np.unique(yt)) > 1 else np.nan,
                mean_group_accuracy=float(np.mean(per_group)),
                n_groups=len(per_group))
        return scores

    def accuracy_by_experiment(self, X, y, exp_ids, groups) -> ExperimentAccuracy:
        """Each experiment's accuracy when its own group was held out.

        Experiments with fewer than 6 trials or a single outcome class are skipped."""
        y = np.asarray(y).astype(int)
        exp_ids = np.asarray(exp_ids)
        predictions = self.predict(X, y, groups)
        result = ExperimentAccuracy(series={m: [] for m in EXPERIMENT_ACCURACY_MODELS})
        if not predictions:
            return result
        for exp_id in sorted(set(exp_ids.tolist())):
            mask = exp_ids == exp_id
            if len(np.unique(y[mask])) < 2 or mask.sum() < MIN_TRIALS_PER_EXPERIMENT:
                continue
            for model in EXPERIMENT_ACCURACY_MODELS:
                fp = predictions.get(model)
                if fp is None:
                    result.series[model].append(np.nan)
                    continue
                m = mask & fp.evaluated
                result.series[model].append(accuracy_score(y[m], fp.y_pred[m]) if m.sum() else np.nan)
            result.exp_ids.append(exp_id)
        return result
