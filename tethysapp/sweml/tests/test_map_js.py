"""Runs the real public/js/map.js color and legend logic under Node (skipped when Node is not installed)."""
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
MAP_JS = HERE.parent / "public" / "js" / "map.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_map_js_colors_and_legend():
    result = subprocess.run(["node", str(HERE / "map_style_check.js"), str(MAP_JS)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


DEV_JS = HERE.parent / "public" / "js" / "dev_samples.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dev_samples_js_logic_with_fake_map():
    """Logic only: the real dev_samples.js against fake map objects, not real OpenLayers or a browser."""
    result = subprocess.run(["node", str(HERE / "dev_samples_check.js"), str(DEV_JS)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
