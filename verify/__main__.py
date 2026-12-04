"""Run the verifier from the repository root: `python3 -I verify`.

`-I` keeps out PYTHONPATH, the user's site directory and the caller's
working directory. Python puts this file's own directory first on the
path; this is the one file that touches `sys.path`, and it replaces
that entry with the directory the package sits in, so `verify` resolves
as a package. Arguments are the verifier's own (`--repo`, `--base`).
"""

import sys
from pathlib import Path

sys.path.pop(0)
sys.path.insert(0, str(Path(__file__).absolute().parent.parent))

from verify.chain import main

sys.exit(main(sys.argv[1:]))
