"""Compatibility alias for the attribution/allocation domain module."""

from .attribution import *  # noqa: F401,F403
from .attribution import (  # noqa: F401
    MAX_CONDITIONS_PER_QUERY,
    allocate,
    allocate_cells,
    allocate_counts,
    assign,
    attribution_sets,
    chunk_conditions,
    plan_conditions,
    reconcile,
    relevant_pairs,
)
