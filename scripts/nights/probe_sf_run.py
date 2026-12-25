"""python tests/probe_sf_run.py <pytest arguments>: runs the probes named, with their prints."""
import sys

import pytest

WHERE = ["src", "scripts", "tests", "tests/unit"]
if __name__ == "__main__":
    sys.path[:0] = WHERE
    sys.exit(pytest.main(["-q", "-s", "--tb=short", "-o", "pythonpath=" + " ".join(WHERE), *sys.argv[1:]]))
