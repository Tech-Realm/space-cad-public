#!/usr/bin/env python3
"""Offline check: the files in examples/ are exactly what a fresh build writes today (byte for byte)."""
import sys
import os
import tempfile

sys.dont_write_bytecode = True

from _common import EXAMPLES, FIXTURES, VALID, cli

same = 0
with tempfile.TemporaryDirectory() as tmp:
    for name in VALID:
        p = cli("build", os.path.join(FIXTURES, name + ".json"), "--out-dir", tmp)
        assert p.returncode == 0, p.stdout + p.stderr
        for ext in (".dxf", ".svg", ".report.json"):
            with open(os.path.join(tmp, name + ext), "rb") as f:
                fresh = f.read()
            with open(os.path.join(EXAMPLES, name + ext), "rb") as f:
                kept = f.read()
            assert fresh == kept, "%s%s differs from a fresh build" % (name, ext)
            same += 1
print("examples ok: %d files identical to a fresh build" % same)
