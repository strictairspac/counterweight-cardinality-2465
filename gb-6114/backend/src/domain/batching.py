"""Compatibility module for query-condition batching."""

from .attribution import (
    BATCH_LIMIT,
    BATCH_SIZE,
    MAX_CONDITIONS,
    MAX_CONDITIONS_PER_QUERY,
    chunk,
    chunk_conditions,
    plan_query_batches,
)

MAX_BATCH_CONDITIONS = MAX_CONDITIONS_PER_QUERY

__all__ = [
    "BATCH_LIMIT",
    "BATCH_SIZE",
    "MAX_BATCH_CONDITIONS",
    "MAX_CONDITIONS",
    "MAX_CONDITIONS_PER_QUERY",
    "chunk",
    "chunk_conditions",
    "plan_query_batches",
]
