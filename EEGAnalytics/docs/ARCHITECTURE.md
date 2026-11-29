# Architecture

The code is a pipeline of small classes. Each class does one job, and dependencies point downward only: a lower layer never imports a higher one.

```mermaid
flowchart TD
    CLI["cli.py<br/>Menu, OptionsCollector"] --> RUN["pipeline.py<br/>AnalysisRunner, TaskPipeline"]
    RUN --> BUILD["builders.py<br/>DatasetBuilder"]
    RUN --> EVAL["evaluation.py<br/>LeaveOneGroupOutEvaluator"]
    RUN --> REP["reports.py, correlation.py<br/>reports and Pearson analysis"]
    RUN --> PH["trials.py, phases.py<br/>thinking window, phases"]
    EVAL --> MOD["models.py<br/>Classifier + 5 models"]
    REP --> PLOT["plotting.py<br/>all figures"]
    BUILD --> SIG["signal_processing.py<br/>IcaCleaner, PowerBandExtractor"]
    BUILD --> CACHE["cache.py<br/>CleanedDataCache"]
    BUILD --> DATA["data.py<br/>ExperimentRepository, Dataset"]
    PH --> CACHE
    SIG --> CFG["config.py<br/>Config, TaskSpec, SignalSpec"]
    DATA --> CFG
```

## Data flow

```
data/*.json
   |  ExperimentRepository            read labels, power bands, raw EEG
   v
IcaCleaner  ->  PowerBandExtractor    filter, ICA, FFT band power per window
   |  CleanedDataCache                cache so later runs skip ICA
   v
DatasetBuilder                        block-average to one row per trial -> Dataset
   v
LeaveOneGroupOutEvaluator             hold out each group, fit on the rest
   |        + Classifier models
   v
plotting / reports                    CSVs and PNGs in *_results/
```

## Modules

| Module | Main classes | Responsibility |
|---|---|---|
| `config.py` | `Config`, `TaskSpec`, `SignalSpec` | Every path and constant. Nothing else hard-codes either. |
| `data.py` | `Dataset`, `TaskEvents`, `ParticipantRegistry`, `ExperimentRepository` | Data entities and reading the recordings. |
| `signal_processing.py` | `IcaCleaner`, `PowerBandExtractor` | Band-pass, infomax ICA with ICLabel, FFT band power. |
| `cache.py` | `CleanedDataCache` | Reads and writes what ICA produces. |
| `builders.py` | `DatasetBuilder` | Turns experiment ids into trial-level datasets (ICA, cached, or no ICA). |
| `trials.py` | `TrialReconstructor`, `WindowFeatureExtractor`, `ThinkingWindowBuilder` | Task clock to EEG clock, click-locked windows. |
| `phases.py` | `PhaseAnalyzer` | Splits each trial into thinking, decision and motor phases. |
| `models.py` | `Classifier`, `ModelCatalog`, `NetworkArchitecture` | The five models behind one interface. |
| `evaluation.py` | `LeaveOneGroupOutEvaluator` | Leave-one-group-out predictions and scores. |
| `correlation.py` | `CorrelationAnalyzer`, `CorrelationReporter` | Pearson tables and their figures. |
| `plotting.py` | `ExperimentPlots`, `CorrelationPlots`, `IcaPlots`, `ModelPlots`, `PhasePlots` | All figures. No in-figure titles. |
| `reports.py` | `SingleExperimentReport`, `ModelSummaryReport` | Reports built from the layers above. |
| `pipeline.py` | `RunOptions`, `Services`, `TaskPipeline`, `AnalysisRunner` | Wires everything and runs the chosen stages. |
| `cli.py` | `Menu`, `OptionsCollector` | The only module that reads user input. |

## Design rules

- **One place for I/O prompts.** Only `cli.py` calls `input()`. Everything else takes plain arguments, so it can run from a notebook or a test.
- **Explicit options.** `RunOptions` holds everything the user chose. Menus and command-line flags both produce one.
- **Shared components are built once.** `Services` creates them and passes them in; classes never build their own dependencies.
- **Same interface for every model.** `fit_predict(X_train, X_test, y_train)` returns 0/1 predictions. A model that fails on a fold returns `None`, and the evaluation continues.
- **No leakage.** The scaler and each model are fitted on the training groups only, and a fresh model is built per fold.

## Extending

- **New model:** subclass `Classifier` in `models.py`, then add it to `ModelCatalog.ENTRIES`. The menu, `--models` and the evaluation pick it up.
- **New figure:** add a method to the matching class in `plotting.py` (inherit `FigureWriter` for saving and naming).
- **New task or data folder:** add a `TaskSpec` in `Config`.
