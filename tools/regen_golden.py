"""regen_golden.py: the golden digest regeneration of tests/conformance/README.md (BLOONSIM_REGEN_GOLDEN=1 pytest
tests/conformance/test_determinism.py -k golden_digest) for sessions that cannot set an environment variable."""
import os
import sys

import pytest

os.environ["BLOONSIM_REGEN_GOLDEN"] = "1"
sys.exit(pytest.main(["-q", "-p", "no:xdist", "tests/conformance/test_determinism.py", "-k", "golden_digest"]))
