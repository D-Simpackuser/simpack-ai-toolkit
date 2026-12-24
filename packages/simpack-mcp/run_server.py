"""Source checkout launcher. No installation or working directory assumptions."""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from simpack_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
