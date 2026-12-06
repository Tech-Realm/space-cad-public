"""Shared bits for the check scripts: paths, a no-bytecode import of floorplan, and a runner for the CLI."""
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(HERE)
FIXTURES = os.path.join(PACK, "outcome", "fixtures")
EXAMPLES = os.path.join(PACK, "examples")
VALID = ["two-room-flat", "l-shaped-studio"]
sys.path.insert(0, HERE)
import floorplan  # noqa: E402


def cli(*args):
    """Run the CLI as a user would. stdin is closed so nothing can wait on it."""
    return subprocess.run([sys.executable, "-B", os.path.join(HERE, "floorplan.py")] + list(args),
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
