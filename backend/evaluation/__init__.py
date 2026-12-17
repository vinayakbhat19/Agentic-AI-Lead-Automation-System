"""Agent and workflow evaluation harness."""

from backend.evaluation.dataset import (
    SyntheticLeadCase,
    build_synthetic_dataset,
    compute_dataset_bucket_counts,
)
from backend.evaluation.metrics import compute_variant_metrics


def __getattr__(name: str):
    if name == "run_evaluation":
        from backend.evaluation.runner import run_evaluation

        return run_evaluation
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "SyntheticLeadCase",
    "build_synthetic_dataset",
    "compute_dataset_bucket_counts",
    "compute_variant_metrics",
    "run_evaluation",
]
