"""Classifiers behind one interface.

Every model exposes ``fit_predict(X_train, X_test, y_train)`` and returns hard
0/1 predictions for ``X_test`` (or ``None`` if it could not produce any).
To add a model: subclass :class:`Classifier` and list it in
:attr:`ModelCatalog.ENTRIES`.
"""
from __future__ import annotations

import functools
from abc import ABC, abstractmethod
from typing import List, Optional, Sequence, Tuple

import numpy as np
from scipy.special import expit
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import roc_curve


# --------------------------------------------------------------------------
# Optional dependencies
# --------------------------------------------------------------------------
@functools.lru_cache(maxsize=1)
def keras_available() -> bool:
    try:
        import tensorflow.keras  # noqa: F401  (import is the availability test)
        return True
    except ImportError:
        return False


@functools.lru_cache(maxsize=1)
def hmmlearn_available() -> bool:
    try:
        import hmmlearn.hmm  # noqa: F401
        return True
    except ImportError:
        return False


# --------------------------------------------------------------------------
# Neural-network architectures
# --------------------------------------------------------------------------
class NetworkArchitecture(ABC):
    """A Keras network recipe plus its training settings."""

    number: int
    description: str
    epochs: int
    batch_size: int

    @abstractmethod
    def _layers(self, input_dim: int) -> list: ...

    @abstractmethod
    def _optimizer(self): ...

    def build(self, input_dim: int):
        from tensorflow.keras.layers import Input
        from tensorflow.keras.models import Sequential

        model = Sequential([Input(shape=(input_dim,)), *self._layers(input_dim)])
        model.compile(loss="binary_crossentropy", optimizer=self._optimizer(), metrics=["accuracy"])
        return model


class Architecture1(NetworkArchitecture):
    number, epochs, batch_size = 1, 64, 16
    description = "Dense(2n) -> Dropout(0.1) -> Dense(n) -> Dropout(0.1) -> Dense(n/4) -> Dense(1)"

    def _layers(self, input_dim):
        from tensorflow.keras.layers import Dense, Dropout
        return [Dense(input_dim * 2, activation="relu"), Dropout(0.1),
                Dense(input_dim, activation="relu"), Dropout(0.1),
                Dense(max(1, input_dim // 4), activation="relu"),
                Dense(1, activation="sigmoid")]

    def _optimizer(self):
        from tensorflow.keras.optimizers import Adam
        return Adam(learning_rate=0.01)


class Architecture2(NetworkArchitecture):
    number, epochs, batch_size = 2, 64, 32
    description = "Dense(32) -> Dense(16) -> Dense(1)"

    def _layers(self, input_dim):
        from tensorflow.keras.layers import Dense
        return [Dense(32, activation="relu"), Dense(16, activation="relu"),
                Dense(1, activation="sigmoid")]

    def _optimizer(self):
        return "adam"


class Architecture3(NetworkArchitecture):
    number, epochs, batch_size = 3, 128, 32
    description = "Dense(32) -> Dropout(0.4) -> Dense(16) -> Dropout(0.3) -> Dense(8) -> Dropout(0.1) -> Dense(1)"

    def _layers(self, input_dim):
        from tensorflow.keras.layers import Dense, Dropout
        return [Dense(32, activation="relu"), Dropout(0.4),
                Dense(16, activation="relu"), Dropout(0.3),
                Dense(8, activation="relu"), Dropout(0.1),
                Dense(1, activation="sigmoid")]

    def _optimizer(self):
        return "adam"


ARCHITECTURES = {a.number: a for a in (Architecture1(), Architecture2(), Architecture3())}
DEFAULT_ARCHITECTURE = 2


# --------------------------------------------------------------------------
# Classifiers
# --------------------------------------------------------------------------
class Classifier(ABC):
    """One model family. Stateless between calls: each fold fits from scratch."""

    key: str            # command-line / menu key
    display_name: str   # name used in tables and plots
    menu_label: str     # longer text for the interactive menu

    @classmethod
    def unavailable_reason(cls) -> Optional[str]:
        """Why this model cannot run here (missing package), else None."""
        return None

    @abstractmethod
    def fit_predict(self, X_train: np.ndarray, X_test: np.ndarray, y_train: np.ndarray) -> Optional[np.ndarray]: ...


class LogisticModel(Classifier):
    key, display_name = "logistic", "Logistic Regression"
    menu_label = "Logistic Regression"

    def fit_predict(self, X_train, X_test, y_train):
        return LogisticRegression(max_iter=1000).fit(X_train, y_train).predict(X_test)


class LogisticAnovaModel(Classifier):
    key, display_name = "logistic_anova", "Logistic Regression + ANOVA"
    menu_label = "Logistic Regression + ANOVA feature selection"

    def __init__(self, k: int = 14):
        self.k = k

    def fit_predict(self, X_train, X_test, y_train):
        selector = SelectKBest(score_func=f_classif, k=min(self.k, X_train.shape[1]))
        X_train_sel = selector.fit_transform(X_train, y_train)
        model = LogisticRegression(max_iter=1000).fit(X_train_sel, y_train)
        return model.predict(selector.transform(X_test))


class LinearThresholdModel(Classifier):
    """Linear regression on 0/1 targets, squashed by a sigmoid and cut at the
    Youden's J threshold computed on the TRAINING predictions only."""

    key, display_name = "linear", "Linear Regression"
    menu_label = "Linear Regression (sigmoid + Youden threshold)"

    def fit_predict(self, X_train, X_test, y_train):
        model = LinearRegression().fit(X_train, y_train)
        fpr, tpr, thresholds = roc_curve(y_train, expit(model.predict(X_train)))
        threshold = thresholds[np.argmax(tpr - fpr)]
        return (expit(model.predict(X_test)) > threshold).astype(int)


class NeuralNetworkModel(Classifier):
    key, display_name = "nn", "Neural Network"
    menu_label = "Neural Network"

    def __init__(self, architecture: NetworkArchitecture):
        self.architecture = architecture

    @classmethod
    def unavailable_reason(cls):
        return None if keras_available() else "tensorflow/keras not installed"

    def fit_predict(self, X_train, X_test, y_train):
        from tensorflow.keras import backend as K

        try:
            model = self.architecture.build(X_train.shape[1])
            # No validation data: the held-out group must not be touched in training.
            model.fit(X_train, y_train, epochs=self.architecture.epochs,
                      batch_size=self.architecture.batch_size, verbose=0)
            return (model.predict(X_test, verbose=0) > 0.5).astype(int).ravel()
        finally:
            K.clear_session()  # one fresh network per fold; do not accumulate graphs


class HmmModel(Classifier):
    """Two-state Gaussian HMM. The model is unsupervised, so which state means
    which class is decided by majority vote on the TRAINING labels only
    (otherwise accuracy could come out inverted)."""

    key, display_name = "hmm", "HMM"
    menu_label = "Hidden Markov Model"

    @classmethod
    def unavailable_reason(cls):
        return None if hmmlearn_available() else "hmmlearn not installed"

    def fit_predict(self, X_train, X_test, y_train):
        import hmmlearn.hmm as hmm

        try:
            model = hmm.GaussianHMM(n_components=2, covariance_type="diag", random_state=42)
            model.fit(X_train)
            train_states = model.predict(X_train)
            state_to_label = {}
            for state in (0, 1):
                mask = train_states == state
                if mask.sum() == 0:
                    state_to_label[state] = 0
                    continue
                values, counts = np.unique(y_train[mask], return_counts=True)
                state_to_label[state] = values[np.argmax(counts)]
            return np.array([state_to_label[s] for s in model.predict(X_test)])
        except Exception:
            # EM can converge to a degenerate transition matrix on tiny folds.
            # Report "no prediction" instead of crashing the whole evaluation.
            return None


# --------------------------------------------------------------------------
# Catalog
# --------------------------------------------------------------------------
class ModelCatalog:
    """The models the user can pick from, in a fixed display order."""

    ENTRIES = (LogisticModel, LogisticAnovaModel, LinearThresholdModel, NeuralNetworkModel, HmmModel)

    @classmethod
    def keys(cls) -> List[str]:
        return [e.key for e in cls.ENTRIES]

    @classmethod
    def menu(cls) -> List[Tuple[str, str]]:
        return [(e.key, e.menu_label) for e in cls.ENTRIES]

    @classmethod
    def build(cls, keys: Sequence[str], architecture: Optional[NetworkArchitecture] = None) -> List[Classifier]:
        """Instances for the requested keys, skipping unavailable ones with a note."""
        wanted = set(keys)
        out: List[Classifier] = []
        for entry in cls.ENTRIES:
            if entry.key not in wanted:
                continue
            reason = entry.unavailable_reason()
            if reason:
                print(f"  [skip] {entry.display_name}: {reason}")
                continue
            if entry is NeuralNetworkModel:
                out.append(NeuralNetworkModel(architecture or ARCHITECTURES[DEFAULT_ARCHITECTURE]))
            else:
                out.append(entry())
        return out
