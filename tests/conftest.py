import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from builders import document, issuer, write_zip  # noqa: E402

from ratings_history.build import build  # noqa: E402


@pytest.fixture
def run_agencies(tmp_path):
    """Build from bonds given per agency. The made-up files are dated 2026-10-01."""
    def go(**agencies):
        for agency, bonds in agencies.items():
            write_zip(tmp_path / "raw" / f"{agency}.zip", document(issuer(*bonds), agency=agency))
        build(tmp_path / "raw", tmp_path / "out", workers=1)
        return tmp_path / "out"
    return go
