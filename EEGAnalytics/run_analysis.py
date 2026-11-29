"""Entry point.  python run_analysis.py [--help]

All logic lives in the ``eeg_pipeline`` package; see its __init__.py for a map.
"""
import os

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")  # quiet TensorFlow info/warning spam

from eeg_pipeline.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
