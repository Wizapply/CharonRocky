import os
import shutil
import tempfile

import pytest

from rocky.config import ROOT
from rocky.sandbox import Sandbox


@pytest.fixture(scope="session")
def sandbox():
    if os.name != "nt" and not shutil.which("bwrap"):
        pytest.skip("bubblewrap がない")
    (ROOT / "data").mkdir(exist_ok=True)  # 読み取りの許可は、プロジェクトの中にしか付けない
    with tempfile.TemporaryDirectory(dir=ROOT / "data", prefix="test-sandbox-", ignore_cleanup_errors=True) as folder:
        s = Sandbox(folder)
        yield s
        s.close()
