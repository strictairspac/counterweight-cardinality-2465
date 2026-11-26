"""Compatibility module for actual-count reconciliation."""

from .attribution import reconcile

reconcile_counts = reconcile

__all__ = ["reconcile", "reconcile_counts"]
