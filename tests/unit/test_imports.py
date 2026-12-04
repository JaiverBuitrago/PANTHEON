"""Verify that every planned package boundary is importable."""

import importlib

import pytest

MODULES = (
    "pantheon",
    "pantheon.agents",
    "pantheon.common",
    "pantheon.memory",
    "pantheon.orchestration",
    "pantheon.providers",
    "pantheon.simulation",
    "pantheon.world",
)


@pytest.mark.parametrize("module_name", MODULES)
def test_package_imports(module_name: str) -> None:
    module = importlib.import_module(module_name)

    assert module.__name__ == module_name
