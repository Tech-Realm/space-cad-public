#!/usr/bin/env python3
"""Offline check: the verifier is not a rubber stamp. Damage a good DXF in nine ways (the usual hand-written
mistakes among them) and require verify to fail on the right check each time."""
import sys
import os
import tempfile

sys.dont_write_bytecode = True

from _common import FIXTURES, cli, floorplan

brief = os.path.join(FIXTURES, "two-room-flat.json")
plan = floorplan.load_brief(brief)


def find(pairs, kind, layer, start=0):
    for i in range(start, len(pairs) - 1):
        if pairs[i] == (0, kind) and any(p == (8, layer) for p in pairs[i + 1:i + 6]):
            return i
    raise AssertionError("no %s on %s" % (kind, layer))


def code_after(pairs, i, code, nth=1):
    for j in range(i + 1, len(pairs)):
        if pairs[j][0] == 0:
            break
        if pairs[j][0] == code:
            nth -= 1
            if nth == 0:
                return j
    raise AssertionError("no code %d" % code)


def set_value(pairs, j, value):
    pairs[j] = (pairs[j][0], value)


def move_room_corner(p):
    set_value(p, code_after(p, find(p, "LWPOLYLINE", "ROOMS"), 10, 2), "5.5")


def rename_layer(p):
    j = next(i for i in range(len(p)) if p[i] == (2, "DOORS") and p[i - 1] == (100, "AcDbLayerTableRecord"))
    set_value(p, j, "DOORZ")


def open_wall(p):
    set_value(p, code_after(p, find(p, "LWPOLYLINE", "WALLS"), 70), "0")


def same_handle_twice(p):
    a = find(p, "LINE", "DOORS")
    b = find(p, "ARC", "DOORS")
    set_value(p, code_after(p, b, 5), p[code_after(p, a, 5)][1])


def door_wider_than_wall(p):
    set_value(p, code_after(p, find(p, "ARC", "DOORS"), 40), "6.0")


def drop_block_records(p):
    a = next(i for i in range(len(p) - 1) if p[i] == (0, "TABLE") and p[i + 1] == (2, "BLOCK_RECORD"))
    b = next(i for i in range(a, len(p)) if p[i] == (0, "ENDTAB"))
    del p[a:b + 1]


def drop_a_window_line(p):
    a = find(p, "LINE", "WINDOWS")
    b = next(i for i in range(a + 1, len(p)) if p[i][0] == 0)
    del p[a:b]


def wrong_units(p):
    j = next(i for i in range(len(p)) if p[i] == (9, "$INSUNITS"))
    set_value(p, j + 1, "1")


def no_objects_section(p):
    a = next(i for i in range(len(p) - 1) if p[i] == (0, "SECTION") and p[i + 1] == (2, "OBJECTS"))
    b = next(i for i in range(a, len(p)) if p[i] == (0, "ENDSEC"))
    del p[a:b + 1]


CASES = [(move_room_corner, "room-area living"), (rename_layer, "layers-exist"), (open_wall, "walls-close"),
         (same_handle_twice, "handles"), (door_wider_than_wall, "doors"), (drop_block_records, "required-tables"),
         (drop_a_window_line, "entity-counts"), (wrong_units, "header-version-units"), (no_objects_section, "file-structure")]

caught = 0
with tempfile.TemporaryDirectory() as tmp:
    good = os.path.join(tmp, "good.dxf")
    with open(good, "w", encoding="ascii", newline="\n") as f:
        f.write(floorplan.write_dxf(floorplan.build_prims(plan), plan["units"]))
    assert floorplan.verify(plan, good)["passed"] is True
    with open(good, encoding="ascii") as f:
        lines = f.read().split("\n")[:-1]
    base = [(int(lines[i]), lines[i + 1]) for i in range(0, len(lines), 2)]
    for damage, expect in CASES:
        pairs = list(base)
        damage(pairs)
        bad = os.path.join(tmp, "bad.dxf")
        with open(bad, "w", encoding="ascii", newline="\n") as f:
            f.write("".join("%3d\n%s\n" % pv for pv in pairs))
        rep = floorplan.verify(plan, bad)
        failed = [c["check"] for c in rep["checks"] if not c["ok"]]
        assert not rep["passed"] and expect in failed, (damage.__name__, expect, failed)
        caught += 1
    cut = os.path.join(tmp, "cut.dxf")                      # a file cut short, checked through the CLI for the exit code
    with open(cut, "w", encoding="ascii", newline="\n") as f:
        f.write("\n".join(lines[:len(lines) // 2]) + "\n")
    q = cli("verify", brief, cut)
    assert q.returncode == 1 and "FAIL  file-structure" in q.stdout, (q.returncode, q.stdout, q.stderr)
    caught += 1
print("tamper ok: %d damaged files caught by verify" % caught)
