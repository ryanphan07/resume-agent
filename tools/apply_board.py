"""Starts the Apply board (resume_tools/board.py). The desktop icon and `applyboard` run this file.

It exists because of its name: an update of the agent waits until no `python -m resume_tools` is running, and the
board is open all day. The board notices the new version by itself and offers a restart.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from resume_tools.cli import main  # noqa: E402

main(["board", *sys.argv[1:]])
