"""Tests for the core counts in `engine/tools/cores.py` and for the root conftest's `-n auto` hook, which resolves to them."""

import os
from pathlib import Path
from types import ModuleType

import pytest

from engine.tools import cores

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def root_hook(pytestconfig: pytest.Config) -> ModuleType:
    """The conftest module pytest loaded from the repository root, looked up on the plugin manager, which registers each conftest under its absolute path. It cannot be imported by name in a run collected under engine/, where the plain `conftest` in `sys.modules` is engine/'s own."""
    plugin = pytestconfig.pluginmanager.get_plugin(str(REPO_ROOT / "conftest.py"))
    assert isinstance(plugin, ModuleType)
    return plugin


def test_usable_cores_is_at_least_one_and_never_more_than_the_machine_offers():
    assert 1 <= cores.usable_cores() <= (os.cpu_count() or 1)


@pytest.mark.parametrize(
    "count, shares", [(18, (9, 9)), (12, (6, 6)), (10, (5, 5)), (9, (5, 4)), (1, (1, 1))]
)
def test_the_lanes_split_the_cores_with_the_odd_one_to_the_build_and_one_each_at_least(
    count: int, shares: tuple[int, int]
):
    """`split_cores` gives the build lane the odd core, and gives each lane at least one, so a one-core machine still starts both."""
    assert cores.split_cores(count) == shares


def test_dash_n_auto_takes_every_usable_core(
    root_hook: ModuleType, pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
    monkeypatch.setattr(cores, "usable_cores", lambda: 7)
    assert root_hook.pytest_xdist_auto_num_workers(pytestconfig) == 7


@pytest.mark.parametrize("width", ["3", "0"])
def test_the_environment_override_outranks_the_core_count_and_keeps_one_worker(
    root_hook: ModuleType, pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch, width: str
):
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", width)
    monkeypatch.setattr(cores, "usable_cores", lambda: pytest.fail("override probed cores"))
    assert root_hook.pytest_xdist_auto_num_workers(pytestconfig) == max(1, int(width))
