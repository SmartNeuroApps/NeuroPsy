"""Command line and interactive menus. The only module that reads user input."""
from __future__ import annotations

import argparse
import os
from typing import List, Optional, Sequence

from .config import Config, TaskSpec
from .data import ExperimentRepository
from .models import ARCHITECTURES, DEFAULT_ARCHITECTURE, ModelCatalog, NetworkArchitecture, keras_available
from .pipeline import AnalysisRunner, RunOptions

KIND_FOR_DATA_FLAG = {"attention": ["attention"], "cognitive": ["memory"], "both": ["attention", "memory"]}


class Menu:
    """Interactive prompts."""

    @staticmethod
    def ask(question: str, valid: Sequence[str], default: Optional[str] = None) -> str:
        """Prompt until the answer is one of ``valid`` (case-insensitive)."""
        hint = f" [{default}]" if default else ""
        while True:
            answer = input(f"{question}{hint}: ").strip().lower()
            if not answer and default is not None:
                return default
            if answer in [v.lower() for v in valid]:
                return answer
            print(f"  Please enter one of: {', '.join(valid)}")

    def data(self) -> List[str]:
        print("\nWhich data do you want to load?")
        print("  1) Attention            (AX-CPT task)")
        print("  2) Cognitive load       (N-back task)")
        print("  3) Both")
        choice = self.ask("Pick 1, 2 or 3", ["1", "2", "3"], default="3")
        return {"1": ["attention"], "2": ["memory"], "3": ["attention", "memory"]}[choice]

    def ica(self) -> bool:
        print("\nICA artifact cleaning (removes eye-blink, muscle, heart and channel-noise components):")
        print("  1) Run ICA cleaning   (reuses the cached result from a previous run if one exists)")
        print("  2) Skip ICA           (analyse the uncleaned signal)")
        return self.ask("Pick 1 or 2", ["1", "2"], default="1") == "1"

    def correlation(self) -> str:
        print("\nCorrelation analysis (Pearson, each power-band feature vs. hit/miss):")
        print("  1) One experiment you choose  (plus its output / detection plots)")
        print("  2) All experiments pooled together")
        print("  3) Both of the above")
        print("  4) Skip correlation")
        choice = self.ask("Pick 1-4", ["1", "2", "3", "4"], default="4")
        return {"1": "single", "2": "pooled", "3": "both", "4": "none"}[choice]

    def models(self) -> List[str]:
        entries = ModelCatalog.menu()
        print("\nMachine-learning algorithms (all evaluated leave-one-group-out):")
        for i, (_, label) in enumerate(entries, start=1):
            print(f"  {i}) {label}")
        print("  A) Run ALL of the above")
        print("  N) None -- skip machine learning")
        while True:
            answer = input("Pick one or more numbers separated by commas (e.g. 1,3), A or N [A]: ").strip().lower() or "a"
            if answer == "a":
                return ModelCatalog.keys()
            if answer == "n":
                return []
            try:
                picks = [int(p) for p in answer.replace(" ", "").split(",") if p]
                if picks and all(1 <= p <= len(entries) for p in picks):
                    return [entries[p - 1][0] for p in dict.fromkeys(picks)]
            except ValueError:
                pass
            print(f"  Enter numbers between 1 and {len(entries)}, or A / N.")

    def architecture(self) -> NetworkArchitecture:
        print("\nChoose a neural network architecture:")
        for number, arch in ARCHITECTURES.items():
            print(f"  {number}. Architecture {number}   ({arch.description})")
        choice = self.ask("Enter 1, 2, or 3", [str(n) for n in ARCHITECTURES], default=str(DEFAULT_ARCHITECTURE))
        print(f"Selected: architecture {choice}")
        return ARCHITECTURES[int(choice)]

    def phases(self) -> bool:
        print("\nAlso evaluate the click-locked thinking-window and thinking/decision/motor phase analyses?")
        print("  (needs ICA cleaning; adds several more model runs)")
        return self.ask("y or n", ["y", "n"], default="y") == "y"

    @staticmethod
    def experiment(ids: List[int], task: TaskSpec) -> int:
        print(f"\nAvailable {task.label} experiment IDs:")
        print(", ".join(str(i) for i in ids))
        while True:
            choice = input(f"Pick an experiment number for {task.label}: ").strip()
            try:
                number = int(choice)
                if number in ids:
                    return number
                print(f"  {number} is not in the list above -- try again.")
            except ValueError:
                print("  Please enter a valid integer.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="EEG attention / cognitive-load analysis. Run with no arguments for interactive menus; "
                    "any option given here skips the corresponding menu.")
    p.add_argument("--data", choices=list(KIND_FOR_DATA_FLAG), help="which data to load")
    p.add_argument("--ica", choices=["run", "skip"], help="ICA artifact cleaning")
    p.add_argument("--correlation", choices=["single", "pooled", "both", "none"], help="correlation analysis")
    p.add_argument("--models", help=f"comma list of: {','.join(ModelCatalog.keys())}  | all | none")
    p.add_argument("--nn", choices=[str(n) for n in ARCHITECTURES], help="neural-network architecture")
    p.add_argument("--phases", choices=["yes", "no"], help="also run thinking-window / phase analyses")
    p.add_argument("--experiment", type=int, help="experiment id for the single-experiment correlation plots")
    p.add_argument("--data-dir", help="folder holding the data (default: ./data next to the code)")
    return p


class OptionsCollector:
    """Combines command-line flags with menu answers into :class:`RunOptions`."""

    def __init__(self, config: Config, args: argparse.Namespace, menu: Menu):
        self.config, self.args, self.menu = config, args, menu

    def collect(self) -> RunOptions:
        a = self.args
        kinds = KIND_FOR_DATA_FLAG[a.data] if a.data else self.menu.data()
        ids_by_kind = ExperimentRepository(self.config).discover(kinds)
        for kind in kinds:
            if not ids_by_kind[kind]:
                raise SystemExit(f"\nNo {kind} experiments found in {self.config.data_root}/ -- "
                                 f"see README.md for the data layout.")
        print("\nData loaded.")

        use_ica = (a.ica == "run") if a.ica else self.menu.ica()
        correlation = a.correlation if a.correlation else self.menu.correlation()
        models = self._models()

        architecture = None
        if "nn" in models:
            if not keras_available():
                print("\n[NOTE] tensorflow is not installed -- the neural network will be skipped.")
            else:
                architecture = ARCHITECTURES[int(a.nn)] if a.nn else self.menu.architecture()

        phases = False
        if models:
            phases = (a.phases == "yes") if a.phases else (self.menu.phases() if use_ica else False)

        interactive = not (a.data and a.ica and a.correlation and a.models)
        return RunOptions(kinds=kinds, ids_by_kind=ids_by_kind, use_ica=use_ica, correlation=correlation,
                          models=models, architecture=architecture, phases=phases,
                          experiment=a.experiment, interactive=interactive)

    def _models(self) -> List[str]:
        if not self.args.models:
            return self.menu.models()
        if self.args.models == "all":
            return ModelCatalog.keys()
        if self.args.models == "none":
            return []
        chosen = [m.strip() for m in self.args.models.split(",")]
        bad = [m for m in chosen if m not in ModelCatalog.keys()]
        if bad:
            raise SystemExit(f"Unknown model(s): {bad}. Choose from {ModelCatalog.keys()}, all, none.")
        return chosen


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = build_parser().parse_args(argv)
    # Outputs go next to run_analysis.py, i.e. the folder above this package.
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = Config(base_dir, data_dir=args.data_dir)
    menu = Menu()
    options = OptionsCollector(config, args, menu).collect()
    AnalysisRunner(config, options, menu.experiment).run()
