# EEG Attention & Cognitive-Load Analysis

Code and anonymized data for **"A Software Architecture for EEG-Enabled Business Applications"** (EMOTIV EPOC, 14 channels, 128 Hz).

The pipeline cleans the EEG with ICA, computes power-band features (5 bands x 14 channels = 70 features), correlates them with task performance, and predicts hit/miss with five models. It runs entirely on your machine: nothing is downloaded and no server is contacted.

## Quick start

```bash
git clone https://github.com/<your-username>/eeg-attention-cognitive-load.git
cd eeg-attention-cognitive-load
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run_analysis.py
```

Python 3.10 or newer. The data ships in `data/`; no extra setup.

## What it asks you

1. **Data**: attention, cognitive load, or both.
2. **ICA cleaning**: run it (infomax + ICLabel; cached in `clean_data_*/` and reused next time) or skip it.
3. **Correlation**: one experiment, all experiments pooled, both, or none.
4. **Models**: all at once, or any subset of Logistic Regression, Logistic + ANOVA, Linear Regression, Neural Network, HMM.
5. **Thinking-window and phase analyses**: only offered when ICA is run.

### Without the menus

```bash
python run_analysis.py --data both --ica run --correlation both --models all --nn 2 --phases no
python run_analysis.py --data attention --ica skip --correlation pooled --models logistic,hmm
python run_analysis.py --help
```

| Flag | Values |
|---|---|
| `--data` | `attention`, `cognitive`, `both` |
| `--ica` | `run`, `skip` |
| `--correlation` | `single`, `pooled`, `both`, `none` |
| `--models` | `all`, `none`, or a comma list of `logistic,logistic_anova,linear,nn,hmm` |
| `--nn` | `1`, `2`, `3` (neural-network architecture) |
| `--phases` | `yes`, `no` |
| `--experiment` | experiment id for the single-experiment plots |
| `--data-dir` | data folder, if not `./data` |

ICA and the neural network are the slow parts. The first ICA run on all 54 recordings takes a while; later runs reuse the cache.

## Repository layout

```
run_analysis.py                     entry point
eeg_pipeline/                       the code, one class per job (see docs/ARCHITECTURE.md)
tests/                              unit tests, no recordings needed
data/                               anonymized recordings (see data/README.md)
example_results/                    sample plots and CSVs
docs/ARCHITECTURE.md                diagram, data flow, how to extend
aggregate_correlation_analysis.py   pooled correlation across all experiments
window_size_explainer.py            FFT window length vs. resolution
```

Start with [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for how the pieces fit. Only `eeg_pipeline/cli.py` asks questions, so the rest can be used from a notebook:

```python
from eeg_pipeline.config import Config
from eeg_pipeline.pipeline import RunOptions, AnalysisRunner

config = Config(base_dir=".")
options = RunOptions(kinds=["attention"], ids_by_kind={"attention": [149, 150, 154, 158]},
                     use_ica=False, correlation="pooled", models=["logistic", "hmm"],
                     architecture=None, phases=False, interactive=False)
AnalysisRunner(config, options, choose_experiment=lambda ids, task: ids[0]).run()
```

Run the tests with `pip install -r requirements-dev.txt && pytest`.

## Outputs

Everything is written next to `run_analysis.py`:

| Folder or file | Contents |
|---|---|
| `attention_results/`, `cognitive_load_results/` | Per-experiment plots, correlation tables and figures, ICA diagnostics, clean-vs-uncleaned comparison, accuracy per experiment, thinking-window and phase CSVs |
| `model_accuracy_summary.csv/.png` | Cross-task summary, when both tasks ran with models |
| `clean_data_*/`, `Clean_Eeg_using_ICA/` | ICA cache (safe to delete to force a fresh ICA run) |

Figures have no in-figure titles; the title is in the file name. `example_results/` shows sample output for one experiment per task (attention 190, cognitive load 200). It comes from an earlier run that grouped participants by name, so treat it as illustrative; numbers from this release can differ.

## Extra scripts

Run these after `run_analysis.py` has run with ICA at least once. They read its caches.

- `python aggregate_correlation_analysis.py`: Pearson correlation of each feature with hit/miss, pooled over all experiments, for both tasks. Writes to `aggregate_correlation_output/`.
- `python window_size_explainer.py`: how FFT window length (2000 to 125 ms) trades frequency against time resolution on one example trial. Writes to `window_size_explainer_output/`.

## Evaluation: please read

Every model is evaluated leave-one-group-out. Each group is held out in turn; the scaler, ANOVA selector, linear threshold (Youden's J), HMM state mapping and neural network are fitted on the remaining groups only. Reported accuracy pools the held-out predictions.

In this release the group is the **recording** (`BrainSoft Participant N`). Several recordings come from the same person, so this is **leave-one-recording-out**: the same person's other recordings stay in the training set. The anonymization removed the identity link, so strict person-independent evaluation cannot be reproduced from the released data. Expect results to differ from the paper and treat them as more optimistic than a person-independent test.

## Models and preprocessing

| Key | Model |
|---|---|
| `logistic` | Logistic Regression |
| `logistic_anova` | Logistic Regression with ANOVA feature selection (k = 14) |
| `linear` | Linear Regression, sigmoid output, Youden's J threshold |
| `nn` | Neural Network (3 architectures) |
| `hmm` | 2-state Gaussian HMM, majority-vote state-to-label mapping |

- Band-pass 1-45 Hz and average reference.
- ICA: infomax, 10 components, ICLabel. Components not labelled "brain" or "other" are removed.
- Power bands from a 256-sample FFT window (stride 16), averaged per trial.
- Task times are rescaled to EEG time. The thinking window is [stimulus, click - 200 ms); the motor window is click +/- 200 ms.

## Data

27 attention and 27 cognitive-load recordings, with names removed and participants labelled `BrainSoft Participant 1` to `27` per task. Attention experiment 178 and cognitive-load experiment 181 are excluded so both tasks have 27. Format details are in [`data/README.md`](data/README.md).

## Citation

If you use this code or data, please cite the paper above.
