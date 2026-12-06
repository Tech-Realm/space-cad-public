#!/usr/bin/env python3
"""Offline check: bad briefs are refused with a reason, exit code 2, and no files."""
import sys
import copy
import json
import os
import tempfile

sys.dont_write_bytecode = True

from _common import FIXTURES, cli

with open(os.path.join(FIXTURES, "two-room-flat.json"), encoding="utf-8") as f:
    good = json.load(f)


def variant(change):
    b = copy.deepcopy(good)
    change(b)
    return b


def door_at_junction(b):            # a door in the living room's north wall, right where nothing is behind it but more wall
    b["rooms"].append({"id": "store", "name": "Store", "rect": {"x": 0, "y": 4.4, "w": 2, "h": 2}})
    b["doors"].append({"id": "odd", "room": "living", "wall": "north", "offset": 0.2, "width": 0.9})
    b["windows"] = []


CASES = [
    ("rooms overlap", lambda b: b["rooms"][1]["rect"].update(x=4.0), "overlap"),
    ("units", lambda b: b.update(units="feet"), "'units' must be"),
    ("typo in a key", lambda b: b["doors"][0].update(widht=1), "unknown key 'widht'"),
    ("door past wall end", lambda b: b["doors"][0].update(offset=4.5), "runs past the end of wall"),
    ("two openings collide", lambda b: b["windows"][0].update(wall="south", offset=1.2), "overlap on wall"),
    ("wall too thin", lambda b: b.update(wall_thickness=0), "'wall_thickness' must be"),
    ("door into a thicker wall", door_at_junction, "is not one wall_thickness"),
    ("no rooms", lambda b: b.update(rooms=[]), "at least one room"),
]

with tempfile.TemporaryDirectory() as tmp:
    out = os.path.join(tmp, "out")
    p = cli("build", os.path.join(FIXTURES, "invalid-brief.json"), "--out-dir", out)
    assert p.returncode == 2, (p.returncode, p.stdout, p.stderr)
    reasons = [ln for ln in p.stderr.splitlines() if ln.startswith("error: ")]
    for needle in ("door 'wide': it is 3.500 m wide but wall 'west' of room 'hall' is only 3.000 m long",
                   "room 'attic': wall w2", "rooms 'hall' and 'store' are 0.100 m apart", "room 'cellar' does not exist",
                   "has no wall 'top'", "'area_m2' says 15.00 m2 but the outline measures 12.00 m2"):
        assert any(needle in r for r in reasons), (needle, reasons)
    assert "brief rejected: %d problems, nothing written" % len(reasons) in p.stderr, p.stderr
    for label, change, needle in CASES:
        path = os.path.join(tmp, "case.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(variant(change), f)
        q = cli("build", path, "--out-dir", out)
        assert q.returncode == 2 and needle in q.stderr, (label, q.returncode, q.stderr)
    path = os.path.join(tmp, "broken.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"rooms": [')
    q = cli("build", path, "--out-dir", out)
    assert q.returncode == 2 and "is not valid JSON" in q.stderr, q.stderr
    assert not os.path.exists(out), "a rejected brief must not write files"
print("invalid ok: fixture rejected with %d reasons, %d more bad briefs rejected, nothing written" % (len(reasons), len(CASES) + 1))
