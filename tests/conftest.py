# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""pytest option --shard K/N: run part K of N of the selected tests.

CI runs the parts on separate machines. Every selected test is in exactly one
part, whether or not it is listed in SECONDS, which only balances the parts.
"""

from __future__ import annotations

import pytest

# Rough run times on a GitHub runner; a test not listed counts as DEFAULT.
SECONDS = {
    "test_board": 216,
    "test_openrmap[axil]": 90,
    "test_openrmap[burst16]": 90,
    "test_target[vb8]": 50,
    "test_target[vb16_a40]": 20,
    "test_target[burst16]": 34,
    "test_target[burst2_a40]": 26,
    "test_target[burst256]": 40,
    "test_interop[axil]": 46,
    "test_interop[burst16]": 38,
    "test_node_axil[default]": 42,
    "test_dma_node[default]": 23,
    "test_dma_node[small]": 15,
    "test_spw_pair": 12,
}
DEFAULT = 3


def parse_shard(text: str) -> tuple[int, int]:
    try:
        k, n = (int(x) for x in text.split("/"))
    except ValueError:
        k = n = 0
    if not 1 <= k <= n:
        raise pytest.UsageError(f"--shard {text}: expected K/N with 1 <= K <= N")
    return k, n


def split(names: list[str], n: int) -> list[int]:
    """The part (0 to n - 1) of each test: longest first, each to the part
    with the least work so far."""
    load, part = [0] * n, [0] * len(names)
    for i in sorted(range(len(names)), key=lambda i: (-SECONDS.get(names[i], DEFAULT), i)):
        part[i] = load.index(min(load))
        load[part[i]] += SECONDS.get(names[i], DEFAULT)
    return part


def pytest_addoption(parser):
    parser.addoption("--shard", metavar="K/N", help="run part K of N of the selected tests")


@pytest.hookimpl(trylast=True)      # after -k has made its selection
def pytest_collection_modifyitems(config, items):
    if not config.getoption("--shard"):
        return
    k, n = parse_shard(config.getoption("--shard"))
    part = split([i.name for i in items], n)
    config.hook.pytest_deselected(items=[i for i, p in zip(items, part) if p != k - 1])
    items[:] = [i for i, p in zip(items, part) if p == k - 1]
