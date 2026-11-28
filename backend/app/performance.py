"""Small per-page processing metrics collector, scoped to the worker thread."""

from contextvars import ContextVar
from time import perf_counter
from contextlib import contextmanager

_current = ContextVar("page_performance_metrics", default=None)


def current():
    return _current.get()


def attach(metrics):
    return _current.set(metrics)


def detach(token):
    _current.reset(token)


@contextmanager
def measure(name):
    """Time a stage when a worker collector is active; remain a no-op otherwise."""
    started = perf_counter()
    try:
        yield
    finally:
        metrics = current()
        if metrics is not None:
            metrics[name] = metrics.get(name, 0.0) + (perf_counter() - started)
