#!/usr/bin/env python3
"""Offline check: build every valid fixture, read the DXF back, and require every check in the report to pass."""
import sys
import json
import os
import tempfile

sys.dont_write_bytecode = True

from _common import FIXTURES, VALID, cli

rooms = checks = 0
with tempfile.TemporaryDirectory() as tmp:
    for name in VALID:
        brief = os.path.join(FIXTURES, name + ".json")
        p = cli("build", brief, "--out-dir", tmp)
        assert p.returncode == 0, p.stdout + p.stderr
        for ext in (".dxf", ".svg", ".report.json"):
            assert os.path.getsize(os.path.join(tmp, name + ext)) > 0, ext
        with open(os.path.join(tmp, name + ".report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        assert rep["passed"] is True and rep["dxf_version"] == "AC1015", rep["summary"]
        for r in rep["rooms"]:
            assert r["ok"] and r["diff_percent"] <= 0.5, r
            rooms += 1
        failed = [c for c in rep["checks"] if not c["ok"]]
        assert not failed, failed
        checks += len(rep["checks"])
        want = {"file-structure", "layers-exist", "entity-counts", "walls-close", "doors", "total-area", "required-tables"}
        assert want <= set(c["check"] for c in rep["checks"]), rep["checks"]
        v = cli("verify", brief, os.path.join(tmp, name + ".dxf"))      # the stand-alone verify agrees with build
        assert v.returncode == 0 and ("verify: %s" % rep["summary"]) in v.stdout, v.stdout + v.stderr
print("roundtrip ok: %d plans, %d rooms, every area within 0.5%%, walls closed, %d of %d checks passed"
      % (len(VALID), rooms, checks, checks))
