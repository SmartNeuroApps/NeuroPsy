"""Unit tests for the pure logic (no recordings needed). Run: pytest"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from eeg_pipeline.config import Config  # noqa: E402
from eeg_pipeline.data import Dataset, ParticipantRegistry, TaskEvents  # noqa: E402
from eeg_pipeline.evaluation import LeaveOneGroupOutEvaluator  # noqa: E402
from eeg_pipeline.models import Classifier, ModelCatalog  # noqa: E402
from eeg_pipeline.phases import PhaseAnalyzer  # noqa: E402
from eeg_pipeline.signal_processing import PowerBandExtractor  # noqa: E402
from eeg_pipeline.trials import TrialReconstructor  # noqa: E402


def test_best_split_point_finds_mean_shift():
    rng = np.random.default_rng(0)
    seq = np.vstack([rng.normal(0, 0.1, (10, 3)), rng.normal(5, 0.1, (10, 3))])
    assert PhaseAnalyzer.best_split_point(seq) == 10


def test_best_split_point_too_short():
    assert PhaseAnalyzer.best_split_point(np.zeros((3, 2))) is None


def test_rescale_stretches_task_clock_to_eeg_duration():
    events = TaskEvents(match_times=[1000, 2000], latency_times=[300], false_positives=[], detect_success=[1, 0])
    out = TrialReconstructor.rescale(events, eeg_duration_ms=4000)
    assert out["scale_factor"] == 2.0                    # latest event is at 2000 ms -> 4000 ms
    assert out["match_times"] == [2000.0, 4000.0]
    assert len(out["hit_click_times"]) == 1


def test_reconstruct_marks_misses_without_click():
    events = TaskEvents([1000, 2000], [300], [], [1, 0])
    trials = TrialReconstructor.build(events, 2300)
    assert trials[0].outcome == 1 and trials[0].click_time_ms is not None
    assert trials[1].outcome == 0 and trials[1].is_estimated


def test_block_average_shape_and_too_short():
    df = pd.DataFrame({"subindex": range(1, 21), "a": np.arange(20.0)})
    out = PowerBandExtractor.block_average(df, 4)
    assert out.shape == (4, 1) and out["a"].tolist() == [2.0, 7.0, 12.0, 17.0]
    assert PowerBandExtractor.block_average(df, 40) is None


def test_dataset_concat_and_empty():
    a = Dataset(pd.DataFrame({"x": [1.0]}), np.array([1]), np.array(["p"]), np.array([1]))
    assert len(Dataset.concat([a, a])) == 2 and len(Dataset.concat([])) == 0


class _Recorder(Classifier):
    """Records what each fold trained on, and predicts the majority class."""
    key, display_name, menu_label = "rec", "Recorder", "Recorder"

    def __init__(self):
        self.train_sizes = []

    def fit_predict(self, X_train, X_test, y_train):
        self.train_sizes.append(len(X_train))
        return np.full(len(X_test), int(round(y_train.mean())))


def test_leave_one_group_out_holds_each_group_out():
    rng = np.random.default_rng(1)
    groups = np.repeat(["A", "B", "C", "D"], 10)
    y = np.tile([0, 1], 20)
    X = rng.normal(size=(40, 3))
    rec = _Recorder()
    preds = LeaveOneGroupOutEvaluator([rec]).predict(X, y, groups)
    assert rec.train_sizes == [30, 30, 30, 30]          # a group never trains its own fold
    assert preds["Recorder"].evaluated.all()


def test_evaluator_needs_two_groups():
    rec = _Recorder()
    ev = LeaveOneGroupOutEvaluator([rec])
    assert ev.predict(np.zeros((4, 2)), [0, 1, 0, 1], ["A"] * 4) == {}


def test_participant_registry(tmp_path):
    csv = tmp_path / "participants.csv"
    csv.write_text("participant,task,experiment_id\nBrainSoft Participant 1,attention,149\n"
                   "BrainSoft Participant 2,cognitive_load,152\n")
    reg = ParticipantRegistry(str(csv))
    assert reg.label("attention", 149) == "BrainSoft Participant 1"
    assert reg.label("memory", 152) == "BrainSoft Participant 2"   # cognitive_load maps to "memory"


def test_catalog_keys_and_order():
    assert ModelCatalog.keys() == ["logistic", "logistic_anova", "linear", "nn", "hmm"]
    built = ModelCatalog.build(["hmm", "logistic"])               # fixed display order, not request order
    assert [m.key for m in built][0] == "logistic"


def test_config_paths(tmp_path):
    cfg = Config(str(tmp_path))
    assert cfg.task("attention").label_file(5).endswith("pb_attention/5-attention.json")
    assert cfg.task("memory").eeg_file(7).endswith("eeg_cognitive_load/7-memory-eeg.json")
