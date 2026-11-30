import importlib.util
import pathlib
import sys

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture(scope="session")
def social_signals():
    sys.path.insert(0, str(SCRIPTS))
    sys.argv = ["social-signals.py"]
    spec = importlib.util.spec_from_file_location(
        "social_signals", SCRIPTS / "social-signals.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
