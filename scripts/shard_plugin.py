"""Collect the full selection once, then enforce the same partition in every worker."""
import json
from pathlib import Path

import pytest

from scripts.sharding import partition


def pytest_addoption(parser):
    group = parser.getgroup('e2e shards')
    group.addoption('--shard-index', type=int, default=1)
    group.addoption('--shard-total', type=int, default=1)
    group.addoption('--shard-manifest', type=Path, required=True)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection_modifyitems(config, items):
    result = yield
    try:
        manifest = partition([item.nodeid for item in items], config.getoption('--shard-index'),
                             config.getoption('--shard-total'))
        path = config.getoption('--shard-manifest')
        if config.option.collectonly:
            path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        elif manifest != json.loads(path.read_text()):
            raise ValueError('collection changed after shard planning')
        selected = set(manifest['selected_nodeids'])
        removed = [item for item in items if item.nodeid not in selected]
        items[:] = sorted((item for item in items if item.nodeid in selected), key=lambda item: item.nodeid)
        config.hook.pytest_deselected(items=removed)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise pytest.UsageError(str(error)) from error
    return result
