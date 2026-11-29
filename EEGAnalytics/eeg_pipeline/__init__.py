"""EEG attention / cognitive-load analysis pipeline.

Layers, bottom to top:

    config            paths and signal constants
    data              entities (Dataset, TaskEvents) and read access to the recordings
    signal_processing ICA cleaning and power-band extraction
    cache             on-disk ICA results
    builders          recordings -> trial-level datasets
    trials, phases    click-locked windows and thinking/decision/motor phases
    models            classifiers behind one interface
    evaluation        leave-one-group-out evaluation
    correlation       Pearson analysis
    plotting          every figure
    reports, pipeline orchestration
    cli               menus and command-line flags
"""
