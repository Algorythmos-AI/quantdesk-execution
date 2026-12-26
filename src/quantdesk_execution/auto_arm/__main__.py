"""`python -m quantdesk_execution.auto_arm request|state`: the requester (see `requester.py`)."""

from __future__ import annotations

import os
import sys

from quantdesk_execution.auto_arm.requester import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ))
