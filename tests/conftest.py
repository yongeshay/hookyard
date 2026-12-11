import os
import time
import uuid
from contextlib import contextmanager

import pytest

from hookyard_engine.config import load_settings


def pytest_configure(config):
    config.addinivalue_line("markers", "render: needs ffmpeg and whisper.cpp; runs only in m4-render.yml (HOOKYARD_RENDER_TESTS=1)")
    config.addinivalue_line("markers", "slow: real speech synthesis (model weights, minutes of CPU); never in ci.yml (HOOKYARD_SLOW_TESTS=1)")


def pytest_collection_modifyitems(config, items):
    """Render tests are slow and need tools: skipped everywhere except the m4-render workflow."""
    if os.environ.get("HOOKYARD_SLOW_TESTS") != "1":
        skip_slow = pytest.mark.skip(reason="slow synthesis test: set HOOKYARD_SLOW_TESTS=1 and install the model packages")
        for item in items:
            if "slow" in item.keywords:
                item.add_marker(skip_slow)
    if os.environ.get("HOOKYARD_RENDER_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="render test: set HOOKYARD_RENDER_TESTS=1 (runs in m4-render.yml)")
    for item in items:
        if "render" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def settings():
    return load_settings({})  # all defaults: stubs, sandbox on, cap 0


@pytest.fixture
def conn():
    """Fresh throwaway schema per test, so a real DATABASE_URL is never touched. Skips without DATABASE_URL."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set")
    from hookyard_engine.db import apply_migrations, connect

    c = connect(url)
    schema = "t_" + uuid.uuid4().hex[:10]
    c.execute(f"create schema {schema}")
    c.execute(f"set search_path to {schema}")
    apply_migrations(c)
    yield c
    c.execute(f"drop schema {schema} cascade")
    c.close()


@pytest.fixture
def frozen_clock():
    """`with frozen_clock("2026-12-10T23:59:30+00:00"):` holds the engine clock (hookyard_engine.clock) at that instant.
    Always restored, so a test never leaks a frozen clock."""
    from hookyard_engine import clock
    yield clock.freeze
    clock.set_clock(None)


@pytest.fixture
def process_tz():
    """`with process_tz("Etc/GMT+5"):` sets the process time zone (TZ + time.tzset) and restores it afterwards.
    Etc/GMT+5 is UTC-05:00 and Etc/GMT-13 is UTC+13:00 (POSIX sign convention)."""
    saved = os.environ.get("TZ")

    @contextmanager
    def use(name):
        os.environ["TZ"] = name
        time.tzset()
        try:
            yield
        finally:
            restore()

    def restore():
        if saved is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = saved
        time.tzset()

    yield use
    restore()
