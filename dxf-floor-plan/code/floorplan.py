#!/usr/bin/env python3
"""floorplan.py: a JSON brief of rooms, doors and windows becomes a DXF floor plan, an SVG preview and a
verification report made by reading the DXF back.

  python3 floorplan.py build   brief.json --out-dir out/     writes <name>.dxf, <name>.svg, <name>.report.json
  python3 floorplan.py verify  brief.json plan.dxf           re-reads the DXF and checks it against the brief
  python3 floorplan.py preview brief.json|plan.dxf --out p.svg

Python 3.9+, standard library only. The DXF is ASCII, AutoCAD 2000 structure (AC1015). Walls run along x or y.
Exit codes: 0 ok, 1 verification failed, 2 the brief was rejected.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys

MICRO = 1000000                      # all geometry is kept as whole micrometres until it is written
DXF_VERSION = "AC1015"
LAYERS = [("WALLS", 7, 50), ("DOORS", 30, 25), ("WINDOWS", 5, 25), ("TEXT", 7, 25), ("DIMENSIONS", 8, 18), ("ROOMS", 9, 13)]
REQUIRED_LAYERS = ("WALLS", "DOORS", "WINDOWS", "TEXT", "DIMENSIONS")
COMPASS = ("south", "east", "north", "west")
AREA_TOL = 0.005                     # 0.5 %
TOP_KEYS = {"name", "units", "wall_thickness", "text_height", "rooms", "doors", "windows"}
ROOM_KEYS = {"id", "name", "rect", "polygon", "area_m2"}
DOOR_KEYS = {"id", "room", "wall", "offset", "width", "swing", "hinge"}
WINDOW_KEYS = {"id", "room", "wall", "offset", "width"}


class BriefError(Exception):
    def __init__(self, errors):
        Exception.__init__(self, "; ".join(errors))
        self.errors = list(errors)


class DxfError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def um(v):
    return int(round(float(v) * MICRO))


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fmt(v):
    s = ("%.6f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def real(v):
    s = fmt(v)
    return s if "." in s else s + ".0"


def sgn(v):
    return (v > 0) - (v < 0)


def clean_text(s):
    return " ".join(str(s).replace("%%", "%").split())[:200]


def shoelace(pts):
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def point_in_polygon(pts, x, y):
    inside = False
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        if (y1 > y) != (y2 > y) and x < x1 + (x2 - x1) * (y - y1) / float(y2 - y1):
            inside = not inside
    return inside


def in_any(rects, x2, y2):
    """Is the point (x2/2, y2/2) strictly inside any rectangle? Doubled coordinates keep it in whole numbers."""
    for r in rects:
        if 2 * r[0] < x2 < 2 * r[2] and 2 * r[1] < y2 < 2 * r[3]:
            return True
    return False


def decompose(pts):
    """Split an axis-aligned polygon into rectangles (x0, y0, x1, y1)."""
    xs = sorted(set(p[0] for p in pts))
    ys = sorted(set(p[1] for p in pts))
    strips = []
    for j in range(len(ys) - 1):
        run = None
        for i in range(len(xs) - 1):
            if point_in_polygon(pts, (xs[i] + xs[i + 1]) / 2.0, (ys[j] + ys[j + 1]) / 2.0):
                if run is None:
                    run = [xs[i], ys[j], xs[i + 1], ys[j + 1]]
                else:
                    run[2] = xs[i + 1]
            elif run is not None:
                strips.append(run)
                run = None
        if run is not None:
            strips.append(run)
    merged = []
    for r in strips:
        for m in merged:
            if m[0] == r[0] and m[2] == r[2] and m[3] == r[1]:
                m[3] = r[3]
                break
        else:
            merged.append(list(r))
    return [tuple(m) for m in merged]


def union_area(rects):
    xs = sorted(set(v for r in rects for v in (r[0], r[2])))
    ys = sorted(set(v for r in rects for v in (r[1], r[3])))
    total = 0
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            if in_any(rects, xs[i] + xs[i + 1], ys[j] + ys[j + 1]):
                total += (xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j])
    return total


# ---------------------------------------------------------------- brief -> plan

def _m(v):
    return "%.3f m" % (v / float(MICRO))


def _room_points(r, where, err):
    has_rect, has_poly = "rect" in r, "polygon" in r
    if has_rect == has_poly:
        err("%s: give exactly one of 'rect' or 'polygon'" % where)
        return None
    if has_rect:
        q = r["rect"]
        if not isinstance(q, dict) or not all(is_num(q.get(k)) for k in ("x", "y", "w", "h")) or set(q) - {"x", "y", "w", "h"}:
            err("%s: 'rect' must be {\"x\":..,\"y\":..,\"w\":..,\"h\":..} with numbers in metres" % where)
            return None
        if q["w"] <= 0 or q["h"] <= 0:
            err("%s: rect width and height must be above zero (got w=%s, h=%s)" % (where, q["w"], q["h"]))
            return None
        raw = [(q["x"], q["y"]), (q["x"] + q["w"], q["y"]), (q["x"] + q["w"], q["y"] + q["h"]), (q["x"], q["y"] + q["h"])]
        x, y, w, h = um(q["x"]), um(q["y"]), um(q["w"]), um(q["h"])
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        barea = float(q["w"]) * float(q["h"])
    else:
        q = r["polygon"]
        if not isinstance(q, list) or len(q) < 4 or not all(
                isinstance(p, list) and len(p) == 2 and is_num(p[0]) and is_num(p[1]) for p in q):
            err("%s: 'polygon' must be a list of at least 4 [x, y] points in metres" % where)
            return None
        raw = [(p[0], p[1]) for p in q]
        pts = [(um(p[0]), um(p[1])) for p in q]
        barea = abs(shoelace(raw))
    if any(abs(v) > 10000 for p in raw for v in p):
        err("%s: coordinates must be within 10000 m of the origin" % where)
        return None
    n = len(pts)
    dirs = []
    for i in range(n):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
        if (x1, y1) == (x2, y2):
            err("%s: points %d and %d are the same" % (where, i + 1, (i + 1) % n + 1))
            return None
        if x1 != x2 and y1 != y2:
            err("%s: wall w%d from %s to %s is not along x or y; only straight walls at right angles are supported"
                % (where, i + 1, list(raw[i]), list(raw[(i + 1) % n])))
            return None
        dirs.append((sgn(x2 - x1), sgn(y2 - y1)))
    for i in range(n):
        if dirs[i] == (-dirs[(i + 1) % n][0], -dirs[(i + 1) % n][1]):
            err("%s: the outline doubles back on itself at point %d" % (where, (i + 1) % n + 1))
            return None
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            a, b, c, d = pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n]
            if (min(a[0], b[0]) <= max(c[0], d[0]) and min(c[0], d[0]) <= max(a[0], b[0])
                    and min(a[1], b[1]) <= max(c[1], d[1]) and min(c[1], d[1]) <= max(a[1], b[1])):
                err("%s: walls w%d and w%d cross or touch; the outline must not cross itself" % (where, i + 1, j + 1))
                return None
    return pts, barea, has_rect


def _walls(pts, is_rect):
    n = len(pts)
    ccw = shoelace(pts) > 0
    out = {}
    for i in range(n):
        p0, p1 = pts[i], pts[(i + 1) % n]
        d = (sgn(p1[0] - p0[0]), sgn(p1[1] - p0[1]))
        nrm = (d[1], -d[0]) if ccw else (-d[1], d[0])
        length = abs(p1[0] - p0[0]) + abs(p1[1] - p0[1])
        if is_rect:
            name = COMPASS[i]
            if i >= 2:                      # north is measured from the west end, west from the south end
                p0, p1, d = p1, p0, (-d[0], -d[1])
        else:
            name = "w%d" % (i + 1)
        out[name] = {"p0": p0, "d": d, "n": nrm, "len": length, "edge": i}
    return out


def parse_brief(b):
    """Validate the brief. Returns the plan (whole micrometres) or raises BriefError with every problem found."""
    errs = []
    err = errs.append
    if not isinstance(b, dict):
        raise BriefError(["the brief must be a JSON object"])
    for k in sorted(set(b) - TOP_KEYS):
        err("unknown key '%s' (allowed: %s)" % (k, ", ".join(sorted(TOP_KEYS))))
    name = b.get("name", "Floor plan")
    if not isinstance(name, str) or not name.strip():
        err("'name' must be text")
        name = "Floor plan"
    units = b.get("units", "m")
    if units not in ("m", "mm"):
        err("'units' must be \"m\" or \"mm\" (got %r); the brief itself is always in metres" % (units,))
        units = "m"
    t = b.get("wall_thickness")
    if not is_num(t) or not 0.05 <= t <= 1.0:
        err("'wall_thickness' must be a number of metres from 0.05 to 1.0 (got %r)" % (t,))
        t = None
    th = b.get("text_height", 0.2)
    if not is_num(th) or not 0.05 <= th <= 1.0:
        err("'text_height' must be a number of metres from 0.05 to 1.0 (got %r)" % (th,))
        th = 0.2
    rooms_in = b.get("rooms")
    if not isinstance(rooms_in, list) or not rooms_in:
        err("'rooms' must be a list with at least one room")
        rooms_in = []
    if len(rooms_in) > 200:
        err("at most 200 rooms")
        rooms_in = []
    rooms, by_id, rooms_ok = [], {}, True
    for i, r in enumerate(rooms_in):
        where = "room #%d" % (i + 1)
        if not isinstance(r, dict):
            err("%s: must be an object" % where)
            rooms_ok = False
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not re.match(r"^[A-Za-z0-9_-]{1,40}$", rid):
            err("%s: 'id' must be a short name made of letters, digits, - or _" % where)
            rooms_ok = False
            continue
        where = "room '%s'" % rid
        if rid in by_id:
            err("%s: this id is used twice" % where)
            rooms_ok = False
            continue
        for k in sorted(set(r) - ROOM_KEYS):
            err("%s: unknown key '%s'" % (where, k))
        rname = r.get("name", rid)
        if not isinstance(rname, str) or not clean_text(rname):
            err("%s: 'name' must be text" % where)
            rname = rid
        got = _room_points(r, where, err)
        if got is None:
            rooms_ok = False
            continue
        pts, barea, is_rect = got
        if "area_m2" in r:
            want = r["area_m2"]
            if not is_num(want) or want <= 0:
                err("%s: 'area_m2' must be a number above zero" % where)
            elif abs(want - barea) > AREA_TOL * barea:
                err("%s: 'area_m2' says %.2f m2 but the outline measures %.2f m2" % (where, want, barea))
        room = {"id": rid, "name": clean_text(rname), "pts": pts, "is_rect": is_rect, "brief_area_m2": barea,
                "area_um2": int(round(abs(shoelace(pts)))), "rects": decompose(pts), "walls": _walls(pts, is_rect)}
        by_id[rid] = room
        rooms.append(room)
    if t is not None:
        tu = um(t)
        for i in range(len(rooms)):
            for j in range(i + 1, len(rooms)):
                gap = None
                for a in rooms[i]["rects"]:
                    for c in rooms[j]["rects"]:
                        g = max(max(c[0] - a[2], a[0] - c[2]), max(c[1] - a[3], a[1] - c[3]))
                        gap = g if gap is None else min(gap, g)
                if gap < 0:
                    err("rooms '%s' and '%s' overlap" % (rooms[i]["id"], rooms[j]["id"]))
                elif gap < tu:
                    err("rooms '%s' and '%s' are %s apart; rooms are clear inside sizes, so leave a gap of wall_thickness (%s) for the wall between them"
                        % (rooms[i]["id"], rooms[j]["id"], _m(gap), _m(tu)))
    openings = {"doors": [], "windows": []}
    seen_ids = set()
    for kind, keys in (("doors", DOOR_KEYS), ("windows", WINDOW_KEYS)):
        items = b.get(kind, [])
        if not isinstance(items, list):
            err("'%s' must be a list" % kind)
            continue
        for i, o in enumerate(items):
            one = kind[:-1]
            if not isinstance(o, dict):
                err("%s #%d: must be an object" % (one, i + 1))
                continue
            oid = o.get("id", "%s%d" % (one[0], i + 1))
            where = "%s '%s'" % (one, oid)
            if not isinstance(oid, str) or oid in seen_ids:
                err("%s #%d: 'id' must be text and not used twice" % (one, i + 1))
                continue
            seen_ids.add(oid)
            for k in sorted(set(o) - keys):
                err("%s: unknown key '%s'" % (where, k))
            room = by_id.get(o.get("room")) if isinstance(o.get("room"), str) else None
            if room is None:
                if o.get("room") not in [r.get("id") for r in rooms_in if isinstance(r, dict)]:
                    err("%s: room %r does not exist (rooms: %s)" % (where, o.get("room"), ", ".join(sorted(by_id)) or "none"))
                continue
            wall = room["walls"].get(o.get("wall")) if isinstance(o.get("wall"), str) else None
            if wall is None:
                err("%s: room '%s' has no wall %r (walls: %s)" % (where, room["id"], o.get("wall"), ", ".join(room["walls"])))
                continue
            if not is_num(o.get("offset")) or o["offset"] < 0:
                err("%s: 'offset' must be a number of metres, zero or more" % where)
                continue
            if not is_num(o.get("width")) or o["width"] <= 0:
                err("%s: 'width' must be a number of metres above zero" % where)
                continue
            off, wid = um(o["offset"]), um(o["width"])
            if wid > wall["len"]:
                err("%s: it is %s wide but wall '%s' of room '%s' is only %s long"
                    % (where, _m(wid), o["wall"], room["id"], _m(wall["len"])))
                continue
            if off + wid > wall["len"]:
                err("%s: offset %s plus width %s runs past the end of wall '%s' of room '%s' (%s long)"
                    % (where, _m(off), _m(wid), o["wall"], room["id"], _m(wall["len"])))
                continue
            swing, hinge = o.get("swing", "in"), o.get("hinge", "start")
            if kind == "doors" and (swing not in ("in", "out") or hinge not in ("start", "end")):
                err("%s: 'swing' must be \"in\" or \"out\" and 'hinge' must be \"start\" or \"end\"" % where)
                continue
            d, p0 = wall["d"], wall["p0"]
            s0 = (p0[0] + d[0] * off, p0[1] + d[1] * off)
            s1 = (s0[0] + d[0] * wid, s0[1] + d[1] * wid)
            openings[kind].append({"id": oid, "kind": one, "room": room["id"], "wall": o["wall"], "edge": wall["edge"],
                                   "off": off, "width": wid, "s0": s0, "s1": s1, "d": d, "n": wall["n"],
                                   "wall_len": wall["len"], "swing": swing, "hinge": hinge})
    both = openings["doors"] + openings["windows"]
    for i in range(len(both)):
        for j in range(i + 1, len(both)):
            a, c = both[i], both[j]
            if a["room"] == c["room"] and a["wall"] == c["wall"] and a["off"] < c["off"] + c["width"] and c["off"] < a["off"] + a["width"]:
                err("%s '%s' and %s '%s' overlap on wall '%s' of room '%s'" % (a["kind"], a["id"], c["kind"], c["id"], a["wall"], a["room"]))
    if errs:
        raise BriefError(errs)
    tu = um(t)
    thu = max(2, um(th) // 2 * 2)
    room_rects = [r for room in rooms for r in room["rects"]]
    env = [(r[0] - tu, r[1] - tu, r[2] + tu, r[3] + tu) for r in room_rects]
    cuts = sorted(set(v for r in room_rects + env for v in r))
    for o in both:                         # the opening must pass through one wall, not into a junction or a thicker wall
        axis = 0 if o["d"][0] else 1
        lo, hi = sorted((o["s0"][axis], o["s1"][axis]))
        stops = [lo] + [v for v in cuts if lo < v < hi] + [hi]
        fixed, nn = o["s0"][1 - axis], o["n"][1 - axis]
        for k in range(len(stops) - 1):
            along2 = stops[k] + stops[k + 1]
            for depth2, want_wall in ((tu, True), (2 * tu + 1, False)):
                across2 = 2 * fixed + nn * depth2
                x2, y2 = (along2, across2) if axis == 0 else (across2, along2)
                is_wall = in_any(env, x2, y2) and not in_any(room_rects, x2, y2)
                if is_wall != want_wall:
                    err("%s '%s': wall '%s' of room '%s' is not one wall_thickness (%s) deep along the whole opening; it meets a wall junction or a thicker wall there, so move it"
                        % (o["kind"], o["id"], o["wall"], o["room"], _m(tu)))
                    break
            else:
                continue
            break
    if errs:
        raise BriefError(errs)
    return {"name": clean_text(name), "units": units, "t": tu, "th": thu, "rooms": rooms,
            "doors": openings["doors"], "windows": openings["windows"], "env": env, "room_rects": room_rects}


def load_brief(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as ex:
        raise BriefError(["cannot read %s: %s" % (os.path.basename(path), ex.strerror or ex)])
    except ValueError as ex:
        raise BriefError(["%s is not valid JSON: %s" % (os.path.basename(path), ex)])
    return parse_brief(data)


# ---------------------------------------------------------------- plan -> geometry

def door_rect(o, t):
    xs = (o["s0"][0], o["s1"][0], o["s0"][0] + o["n"][0] * t, o["s1"][0] + o["n"][0] * t)
    ys = (o["s0"][1], o["s1"][1], o["s0"][1] + o["n"][1] * t, o["s1"][1] + o["n"][1] * t)
    return (min(xs), min(ys), max(xs), max(ys))


def wall_loops(plan):
    """Wall material = rooms grown by the wall thickness, minus the rooms, minus the door openings.
    Returns its outline as closed loops (material on the left: outer loops anticlockwise, holes clockwise)."""
    env = plan["env"]
    holes = plan["room_rects"] + [door_rect(o, plan["t"]) for o in plan["doors"]]
    xs = sorted(set(v for r in env + holes for v in (r[0], r[2])))
    ys = sorted(set(v for r in env + holes for v in (r[1], r[3])))
    nx, ny = len(xs) - 1, len(ys) - 1
    mat = [[in_any(env, xs[i] + xs[i + 1], ys[j] + ys[j + 1]) and not in_any(holes, xs[i] + xs[i + 1], ys[j] + ys[j + 1])
            for j in range(ny)] for i in range(nx)]

    def m(i, j):
        return 0 <= i < nx and 0 <= j < ny and mat[i][j]

    edges = {}
    for i in range(nx):
        for j in range(ny):
            if not mat[i][j]:
                continue
            x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            if not m(i, j - 1):
                edges.setdefault((x0, y0), []).append((x1, y0))
            if not m(i + 1, j):
                edges.setdefault((x1, y0), []).append((x1, y1))
            if not m(i, j + 1):
                edges.setdefault((x1, y1), []).append((x0, y1))
            if not m(i - 1, j):
                edges.setdefault((x0, y1), []).append((x0, y0))
    loops = []
    while edges:
        start = min(edges)
        cur, pd, loop = start, None, []
        while True:
            ends = edges[cur]
            if pd is None or len(ends) == 1:
                nxt = min(ends)
            else:                          # where two loops touch at a point, turn left to stay on this piece of wall
                nxt = max(ends, key=lambda q: pd[0] * sgn(q[1] - cur[1]) - pd[1] * sgn(q[0] - cur[0]))
            ends.remove(nxt)
            if not ends:
                del edges[cur]
            loop.append(cur)
            pd = (sgn(nxt[0] - cur[0]), sgn(nxt[1] - cur[1]))
            cur = nxt
            if cur == start:
                break
        n = len(loop)
        keep = []
        for k in range(n):
            a, p, c = loop[k - 1], loop[k], loop[(k + 1) % n]
            if (sgn(p[0] - a[0]), sgn(p[1] - a[1])) != (sgn(c[0] - p[0]), sgn(c[1] - p[1])):
                keep.append(p)
        loops.append(keep)
    return loops


def label_spot(room, th):
    r = max(room["rects"], key=lambda q: ((q[2] - q[0]) * (q[3] - q[1]), -q[1], -q[0]))
    width = r[2] - r[0]
    h = min(th, int(width / (0.7 * max(len(room["name"]), 8))))
    return (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, max(h, 20000)


def envelope_box(plan):
    env = plan["env"]
    return min(r[0] for r in env), min(r[1] for r in env), max(r[2] for r in env), max(r[3] for r in env)


def dim_text(plan, length_um):
    return "%d" % round(length_um / 1000.0) if plan["units"] == "mm" else "%.2f m" % (length_um / float(MICRO))


def area_text(area_um2):
    return "%.2f m2" % (area_um2 / float(MICRO) ** 2)


def build_prims(plan):
    """The single list of shapes that both the DXF and the SVG are written from, in drawing units."""
    div = 1000.0 if plan["units"] == "mm" else float(MICRO)
    t, th = plan["t"], plan["th"]
    P = []

    def c(v):
        return v / div

    def line(layer, a, b):
        P.append({"t": "line", "layer": layer, "p": (c(a[0]), c(a[1]), c(b[0]), c(b[1]))})

    def text(layer, x, y, h, s, rot=0):
        P.append({"t": "text", "layer": layer, "at": (c(x), c(y)), "h": c(h), "s": s, "rot": rot})

    for room in plan["rooms"]:
        P.append({"t": "poly", "layer": "ROOMS", "pts": [(c(x), c(y)) for x, y in room["pts"]], "closed": True})
    for loop in wall_loops(plan):
        P.append({"t": "poly", "layer": "WALLS", "pts": [(c(x), c(y)) for x, y in loop], "closed": True})
    for o in plan["doors"]:
        hb, other = (o["s0"], o["s1"]) if o["hinge"] == "start" else (o["s1"], o["s0"])
        n = o["n"]
        if o["swing"] == "out":
            hinge, leaf = (hb[0] + n[0] * t, hb[1] + n[1] * t), n
        else:
            hinge, leaf = hb, (-n[0], -n[1])
        shut = (sgn(other[0] - hb[0]), sgn(other[1] - hb[1]))
        ang = {(1, 0): 0, (0, 1): 90, (-1, 0): 180, (0, -1): 270}
        a_shut, a_open = ang[shut], ang[leaf]
        a0, a1 = (a_shut, a_open) if (a_open - a_shut) % 360 == 90 else (a_open, a_shut)
        line("DOORS", hinge, (hinge[0] + leaf[0] * o["width"], hinge[1] + leaf[1] * o["width"]))
        P.append({"t": "arc", "layer": "DOORS", "c": (c(hinge[0]), c(hinge[1])), "r": c(o["width"]), "a0": float(a0), "a1": float(a1)})
    for o in plan["windows"]:
        n, s0, s1 = o["n"], o["s0"], o["s1"]
        line("WINDOWS", s0, (s0[0] + n[0] * t, s0[1] + n[1] * t))
        line("WINDOWS", s1, (s1[0] + n[0] * t, s1[1] + n[1] * t))
        line("WINDOWS", (s0[0] + n[0] * t // 2, s0[1] + n[1] * t // 2), (s1[0] + n[0] * t // 2, s1[1] + n[1] * t // 2))
    for room in plan["rooms"]:
        x, y, h = label_spot(room, th)
        text("TEXT", x, y + h * 3 // 4, h, room["name"])
        text("TEXT", x, y - h * 3 // 4, h * 4 // 5, area_text(room["area_um2"]))
    x0, y0, x1, y1 = envelope_box(plan)
    g, half = 3 * th, th // 2
    yd, xd = y0 - g, x0 - g
    text("TEXT", (x0 + x1) // 2, yd - 3 * th, th * 5 // 4, plan["name"])
    text("TEXT", (x0 + x1) // 2, yd - 5 * th, th, "Total room area: " + area_text(sum(r["area_um2"] for r in plan["rooms"])))
    line("DIMENSIONS", (x0, yd), (x1, yd))
    line("DIMENSIONS", (xd, y0), (xd, y1))
    for x in (x0, x1):
        line("DIMENSIONS", (x, y0 - half), (x, yd - half))
        line("DIMENSIONS", (x - half, yd - half), (x + half, yd + half))
    for y in (y0, y1):
        line("DIMENSIONS", (x0 - half, y), (xd - half, y))
        line("DIMENSIONS", (xd - half, y - half), (xd + half, y + half))
    text("DIMENSIONS", (x0 + x1) // 2, yd + th, th, dim_text(plan, x1 - x0))
    text("DIMENSIONS", xd - th, (y0 + y1) // 2, th, dim_text(plan, y1 - y0), 90)
    return P


def bbox(prims):
    xs, ys = [], []
    for p in prims:
        if p["t"] == "poly":
            xs += [q[0] for q in p["pts"]]
            ys += [q[1] for q in p["pts"]]
        elif p["t"] == "line":
            xs += [p["p"][0], p["p"][2]]
            ys += [p["p"][1], p["p"][3]]
        elif p["t"] == "arc":
            xs += [p["c"][0] - p["r"], p["c"][0] + p["r"]]
            ys += [p["c"][1] - p["r"], p["c"][1] + p["r"]]
        elif p["t"] == "text":
            w, h = 0.35 * p["h"] * max(len(p["s"]), 1), 0.6 * p["h"]
            if p["rot"]:
                w, h = h, w
            xs += [p["at"][0] - w, p["at"][0] + w]
            ys += [p["at"][1] - h, p["at"][1] + h]
    if not xs:
        return 0.0, 0.0, 1.0, 1.0
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------- DXF writer (AutoCAD 2000, AC1015, ASCII)

def dxf_escape(s):
    out = []
    for ch in s:
        o = ord(ch)
        if 32 <= o < 127:
            out.append(ch)
        elif 160 <= o <= 0xFFFF:
            out.append("\\U+%04X" % o)
        else:
            out.append("?")
    return "".join(out)


def dxf_unescape(s):
    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)


def write_dxf(prims, units):
    """Return the DXF text. Every section and table that AutoCAD 2000 and later expect is present, every object
    has a unique handle and an owner, and every entity carries its subclass markers."""
    out = []

    def g(code, value):
        out.append("%3d" % code)
        out.append(value if isinstance(value, str) else (real(value) if isinstance(value, float) else str(value)))

    seed = [0x10]

    def new_handle():
        seed[0] += 1
        return "%X" % seed[0]

    x0, y0, x1, y1 = bbox(prims)
    span = max(x1 - x0, y1 - y0, 1e-6)
    text_h = max([p["h"] for p in prims if p["t"] == "text"] or [span / 50.0])
    T = {"VPORT": "8", "LTYPE": "5", "LAYER": "2", "STYLE": "3", "VIEW": "6", "UCS": "7", "APPID": "9", "DIMSTYLE": "A", "BLOCK_RECORD": "1"}
    ROOT, GROUPS = "C", "D"
    h_vport, h_ltypes = new_handle(), [new_handle() for _ in range(3)]
    h_layers = [new_handle() for _ in range(len(LAYERS) + 1)]
    h_style, h_appid, h_dimstyle = new_handle(), new_handle(), new_handle()
    h_msp, h_psp = new_handle(), new_handle()
    h_blocks = [new_handle() for _ in range(4)]
    body = []                               # entities first, so the handle seed in the header is known

    def e(code, value):
        body.append("%3d" % code)
        body.append(value if isinstance(value, str) else (real(value) if isinstance(value, float) else str(value)))

    def common(kind, layer):
        e(0, kind)
        e(5, new_handle())
        e(330, h_msp)
        e(100, "AcDbEntity")
        e(8, layer)

    for p in prims:
        if p["t"] == "line":
            common("LINE", p["layer"])
            e(100, "AcDbLine")
            for code, v in zip((10, 20, 30, 11, 21, 31), (p["p"][0], p["p"][1], 0.0, p["p"][2], p["p"][3], 0.0)):
                e(code, float(v))
        elif p["t"] == "arc":
            common("ARC", p["layer"])
            e(100, "AcDbCircle")
            e(10, float(p["c"][0]))
            e(20, float(p["c"][1]))
            e(30, 0.0)
            e(40, float(p["r"]))
            e(100, "AcDbArc")
            e(50, float(p["a0"]))
            e(51, float(p["a1"]))
        elif p["t"] == "poly":
            common("LWPOLYLINE", p["layer"])
            e(100, "AcDbPolyline")
            e(90, len(p["pts"]))
            e(70, 1 if p["closed"] else 0)
            e(43, 0.0)
            for x, y in p["pts"]:
                e(10, float(x))
                e(20, float(y))
        elif p["t"] == "text":
            common("TEXT", p["layer"])
            e(100, "AcDbText")
            e(10, float(p["at"][0]))
            e(20, float(p["at"][1]))
            e(30, 0.0)
            e(40, float(p["h"]))
            e(1, dxf_escape(p["s"]))
            if p["rot"]:
                e(50, float(p["rot"]))
            e(7, "Standard")
            e(72, 1)                        # centred left to right
            e(11, float(p["at"][0]))
            e(21, float(p["at"][1]))
            e(31, 0.0)
            e(100, "AcDbText")
            e(73, 2)                        # centred top to bottom
    handseed = "%X" % (seed[0] + 1)

    g(0, "SECTION")
    g(2, "HEADER")
    for var, pairs in (
            ("$ACADVER", [(1, DXF_VERSION)]), ("$DWGCODEPAGE", [(3, "ANSI_1252")]),
            ("$INSBASE", [(10, 0.0), (20, 0.0), (30, 0.0)]),
            ("$EXTMIN", [(10, float(x0)), (20, float(y0)), (30, 0.0)]), ("$EXTMAX", [(10, float(x1)), (20, float(y1)), (30, 0.0)]),
            ("$LIMMIN", [(10, float(x0)), (20, float(y0))]), ("$LIMMAX", [(10, float(x1)), (20, float(y1))]),
            ("$LTSCALE", [(40, 1.0)]), ("$TEXTSIZE", [(40, float(text_h))]), ("$TEXTSTYLE", [(7, "Standard")]),
            ("$CLAYER", [(8, "0")]), ("$CELTYPE", [(6, "ByLayer")]), ("$CECOLOR", [(62, 256)]),
            ("$LUNITS", [(70, 2)]), ("$LUPREC", [(70, 3)]), ("$AUNITS", [(70, 0)]),
            ("$MEASUREMENT", [(70, 1)]), ("$INSUNITS", [(70, 4 if units == "mm" else 6)]),
            ("$HANDSEED", [(5, handseed)])):
        g(9, var)
        for code, v in pairs:
            g(code, v)
    g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "CLASSES")
    g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "TABLES")

    def table(name, count):
        g(0, "TABLE")
        g(2, name)
        g(5, T[name])
        g(330, "0")
        g(100, "AcDbSymbolTable")
        g(70, count)

    def record(kind, handle, table_name, sub):
        g(0, kind)
        g(105 if kind == "DIMSTYLE" else 5, handle)
        g(330, T[table_name])
        g(100, "AcDbSymbolTableRecord")
        g(100, sub)

    table("VPORT", 1)
    record("VPORT", h_vport, "VPORT", "AcDbViewportTableRecord")
    g(2, "*Active")
    g(70, 0)
    for code, v in ((10, 0.0), (20, 0.0), (11, 1.0), (21, 1.0), (12, (x0 + x1) / 2.0), (22, (y0 + y1) / 2.0), (13, 0.0), (23, 0.0),
                    (14, 0.5), (24, 0.5), (15, 0.5), (25, 0.5), (16, 0.0), (26, 0.0), (36, 1.0), (17, 0.0), (27, 0.0), (37, 0.0),
                    (40, span * 1.1), (41, 1.5), (42, 50.0), (43, 0.0), (44, 0.0), (50, 0.0), (51, 0.0)):
        g(code, float(v))
    for code, v in ((71, 0), (72, 100), (73, 1), (74, 3), (75, 0), (76, 0), (77, 0), (78, 0)):
        g(code, v)
    g(0, "ENDTAB")
    table("LTYPE", 3)
    for handle, (name, desc) in zip(h_ltypes, (("ByBlock", ""), ("ByLayer", ""), ("Continuous", "Solid line"))):
        record("LTYPE", handle, "LTYPE", "AcDbLinetypeTableRecord")
        g(2, name)
        g(70, 0)
        g(3, desc)
        g(72, 65)
        g(73, 0)
        g(40, 0.0)
    g(0, "ENDTAB")
    table("LAYER", len(LAYERS) + 1)
    for handle, (name, colour, weight) in zip(h_layers, [("0", 7, -3)] + LAYERS):
        record("LAYER", handle, "LAYER", "AcDbLayerTableRecord")
        g(2, name)
        g(70, 0)
        g(62, colour)
        g(6, "Continuous")
        if name == "ROOMS":
            g(290, 0)                       # area outlines: kept for measuring, not plotted
        g(370, weight)
    g(0, "ENDTAB")
    table("STYLE", 1)
    record("STYLE", h_style, "STYLE", "AcDbTextStyleTableRecord")
    g(2, "Standard")
    g(70, 0)
    g(40, 0.0)
    g(41, 1.0)
    g(50, 0.0)
    g(71, 0)
    g(42, float(text_h))
    g(3, "txt")
    g(4, "")
    g(0, "ENDTAB")
    table("VIEW", 0)
    g(0, "ENDTAB")
    table("UCS", 0)
    g(0, "ENDTAB")
    table("APPID", 1)
    record("APPID", h_appid, "APPID", "AcDbRegAppTableRecord")
    g(2, "ACAD")
    g(70, 0)
    g(0, "ENDTAB")
    table("DIMSTYLE", 1)
    g(100, "AcDbDimStyleTable")
    g(71, 1)
    g(340, h_dimstyle)
    record("DIMSTYLE", h_dimstyle, "DIMSTYLE", "AcDbDimStyleTableRecord")
    g(2, "Standard")
    g(70, 0)
    g(340, h_style)
    g(0, "ENDTAB")
    table("BLOCK_RECORD", 2)
    for handle, name in ((h_msp, "*Model_Space"), (h_psp, "*Paper_Space")):
        record("BLOCK_RECORD", handle, "BLOCK_RECORD", "AcDbBlockTableRecord")
        g(2, name)
    g(0, "ENDTAB")
    g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "BLOCKS")
    for k, (owner, name) in enumerate(((h_msp, "*Model_Space"), (h_psp, "*Paper_Space"))):
        g(0, "BLOCK")
        g(5, h_blocks[2 * k])
        g(330, owner)
        g(100, "AcDbEntity")
        if k:
            g(67, 1)
        g(8, "0")
        g(100, "AcDbBlockBegin")
        g(2, name)
        g(70, 0)
        g(10, 0.0)
        g(20, 0.0)
        g(30, 0.0)
        g(3, name)
        g(1, "")
        g(0, "ENDBLK")
        g(5, h_blocks[2 * k + 1])
        g(330, owner)
        g(100, "AcDbEntity")
        if k:
            g(67, 1)
        g(8, "0")
        g(100, "AcDbBlockEnd")
    g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "ENTITIES")
    out.extend(body)
    g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "OBJECTS")
    g(0, "DICTIONARY")
    g(5, ROOT)
    g(330, "0")
    g(100, "AcDbDictionary")
    g(281, 1)
    g(3, "ACAD_GROUP")
    g(350, GROUPS)
    g(0, "DICTIONARY")
    g(5, GROUPS)
    g(330, ROOT)
    g(100, "AcDbDictionary")
    g(281, 1)
    g(0, "ENDSEC")
    g(0, "EOF")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- DXF reader (minimal, for the round trip)

SECTION_ORDER = ["HEADER", "CLASSES", "TABLES", "BLOCKS", "ENTITIES", "OBJECTS"]
TABLE_NAMES = ["VPORT", "LTYPE", "LAYER", "STYLE", "VIEW", "UCS", "APPID", "DIMSTYLE", "BLOCK_RECORD"]


def _first(pairs, code, default=None):
    for c, v in pairs:
        if c == code:
            return v
    return default


def _f(pairs, code, default=0.0):
    v = _first(pairs, code)
    return default if v is None else float(v)


def read_dxf(path):
    """Parse an ASCII DXF into sections, tables, handles and drawable shapes. Raises DxfError when the file is not
    a well-formed tagged DXF at all; softer problems are listed in doc['problems']."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as ex:
        raise DxfError("cannot read the DXF: %s" % (ex.strerror or ex))
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise DxfError("the DXF has bytes outside ASCII")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) % 2:
        raise DxfError("odd number of lines: a group code has no value (file cut short?)")
    pairs = []
    for i in range(0, len(lines), 2):
        try:
            pairs.append((int(lines[i].strip()), lines[i + 1].strip()))
        except ValueError:
            raise DxfError("line %d: %r is not a group code" % (i + 1, lines[i][:30]))
    if not pairs or pairs[-1] != (0, "EOF"):
        raise DxfError("the file does not end with 0/EOF")
    doc = {"sections": [], "header": {}, "tables": {}, "table_handles": {}, "blocks": [], "entities": [], "prims": [],
           "handles": [], "owners": [], "problems": [], "objects": []}
    i, n = 0, len(pairs) - 1
    sections = {}
    while i < n:
        if pairs[i] != (0, "SECTION") or i + 1 >= n or pairs[i + 1][0] != 2:
            raise DxfError("expected 0/SECTION then 2/<name> at pair %d, found %r" % (i + 1, pairs[i]))
        name = pairs[i + 1][1]
        j = i + 2
        while j < n and pairs[j] != (0, "ENDSEC"):
            if pairs[j] == (0, "SECTION"):
                raise DxfError("section %s has no ENDSEC" % name)
            j += 1
        if j >= n:
            raise DxfError("section %s has no ENDSEC" % name)
        doc["sections"].append(name)
        sections[name] = pairs[i + 2:j]
        i = j + 1

    def groups(ps):
        out, cur = [], None
        for c, v in ps:
            if c == 0:
                cur = [v, []]
                out.append(cur)
            elif cur is None:
                doc["problems"].append("data before the first 0 group in a section")
            else:
                cur[1].append((c, v))
        return out

    var = None
    for c, v in sections.get("HEADER", []):
        if c == 9:
            var = v
            doc["header"][var] = []
        elif var is not None:
            doc["header"][var].append((c, v))

    def note_handles(kind, ps):
        h = _first(ps, 105 if kind == "DIMSTYLE" else 5)
        if kind in ("ENDTAB", "ENDSEC"):
            return None
        if h is None:
            doc["problems"].append("%s without a handle" % kind)
        else:
            doc["handles"].append(h)
        owner = _first(ps, 330)
        if owner is None:
            doc["problems"].append("%s %s without an owner (330)" % (kind, h))
        else:
            doc["owners"].append(owner)
        return h

    table = None
    for kind, ps in groups(sections.get("TABLES", [])):
        if kind == "TABLE":
            table = _first(ps, 2)
            doc["tables"][table] = []
            doc["table_handles"][table] = note_handles(kind, ps)
        elif kind == "ENDTAB":
            table = None
        elif table is None:
            doc["problems"].append("%s record outside a table" % kind)
        else:
            if kind != table:
                doc["problems"].append("%s record inside table %s" % (kind, table))
            h = note_handles(kind, ps)
            doc["tables"][table].append({"name": _first(ps, 2), "handle": h, "pairs": ps})
    for kind, ps in groups(sections.get("BLOCKS", [])):
        note_handles(kind, ps)
        if kind == "BLOCK":
            doc["blocks"].append(_first(ps, 2))
    for kind, ps in groups(sections.get("OBJECTS", [])):
        note_handles(kind, ps)
        doc["objects"].append(kind)
    for kind, ps in groups(sections.get("ENTITIES", [])):
        h = note_handles(kind, ps)
        layer = _first(ps, 8)
        ent = {"type": kind, "handle": h, "owner": _first(ps, 330), "layer": layer, "subclasses": [v for c, v in ps if c == 100]}
        doc["entities"].append(ent)
        try:
            if kind == "LINE":
                prim = {"t": "line", "layer": layer, "p": (_f(ps, 10), _f(ps, 20), _f(ps, 11), _f(ps, 21))}
            elif kind == "ARC":
                prim = {"t": "arc", "layer": layer, "c": (_f(ps, 10), _f(ps, 20)), "r": _f(ps, 40), "a0": _f(ps, 50), "a1": _f(ps, 51)}
            elif kind == "LWPOLYLINE":
                xs = [float(v) for c, v in ps if c == 10]
                ys = [float(v) for c, v in ps if c == 20]
                count = int(_first(ps, 90, "-1"))
                if count != len(xs) or len(xs) != len(ys):
                    doc["problems"].append("LWPOLYLINE %s says %d vertices but has %d" % (h, count, len(xs)))
                prim = {"t": "poly", "layer": layer, "pts": list(zip(xs, ys)), "closed": bool(int(_first(ps, 70, "0")) & 1)}
            elif kind == "TEXT":
                aligned = int(_first(ps, 72, "0")) or int(_first(ps, 73, "0"))
                at = (_f(ps, 11), _f(ps, 21)) if aligned else (_f(ps, 10), _f(ps, 20))
                prim = {"t": "text", "layer": layer, "at": at, "h": _f(ps, 40), "s": dxf_unescape(_first(ps, 1, "")),
                        "rot": int(round(_f(ps, 50)))}
            else:
                doc["problems"].append("entity type %s is not one this tool writes" % kind)
                continue
        except ValueError as ex:
            doc["problems"].append("%s %s has a bad number: %s" % (kind, h, ex))
            continue
        ent["prim"] = prim
        doc["prims"].append(prim)
    return doc


# ---------------------------------------------------------------- SVG preview

SVG_STROKE = {"DOORS": "#b45309", "WINDOWS": "#38bdf8", "DIMENSIONS": "#6b7280", "TEXT": "#111827", "ROOMS": "#d6d3d1", "WALLS": "#1f2937"}


def xml_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def render_svg(prims):
    x0, y0, x1, y1 = bbox(prims)
    pad = 0.04 * max(x1 - x0, y1 - y0)
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    w, h = x1 - x0, y1 - y0

    def X(v):
        return fmt(v - x0)

    def Y(v):
        return fmt(y1 - v)

    px_w = 1000
    px_h = max(1, int(round(px_w * h / w)))
    o = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %s %s" width="%d" height="%d" font-family="Helvetica, Arial, sans-serif">'
         % (fmt(w), fmt(h), px_w, px_h),
         '<rect width="%s" height="%s" fill="#ffffff"/>' % (fmt(w), fmt(h))]

    def path(pts, closed):
        return "M" + " L".join("%s %s" % (X(x), Y(y)) for x, y in pts) + (" Z" if closed else "")

    for p in prims:
        if p["t"] == "poly" and p["layer"] == "ROOMS":
            o.append('<path d="%s" fill="#f5f1e8" stroke="none"/>' % path(p["pts"], p["closed"]))
    walls = [path(p["pts"], p["closed"]) for p in prims if p["t"] == "poly" and p["layer"] == "WALLS"]
    if walls:
        o.append('<path d="%s" fill="#1f2937" fill-rule="evenodd" stroke="none"/>' % " ".join(walls))
    for p in prims:
        col = SVG_STROKE.get(p["layer"], "#111827")
        stroke = 'fill="none" stroke="%s" stroke-width="%s" vector-effect="non-scaling-stroke"' % (col, "2" if p["layer"] in ("DOORS", "WINDOWS") else "1")
        if p["t"] == "poly" and p["layer"] not in ("ROOMS", "WALLS"):
            o.append('<path d="%s" %s/>' % (path(p["pts"], p["closed"]), stroke))
        elif p["t"] == "line":
            o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" %s/>' % (X(p["p"][0]), Y(p["p"][1]), X(p["p"][2]), Y(p["p"][3]), stroke))
        elif p["t"] == "arc":
            cx, cy, r = p["c"][0], p["c"][1], p["r"]
            a0, a1 = math.radians(p["a0"]), math.radians(p["a1"])
            big = 1 if (p["a1"] - p["a0"]) % 360 > 180 else 0
            o.append('<path d="M%s %s A%s %s 0 %d 0 %s %s" %s/>' % (
                X(cx + r * math.cos(a0)), Y(cy + r * math.sin(a0)), fmt(r), fmt(r), big,
                X(cx + r * math.cos(a1)), Y(cy + r * math.sin(a1)), stroke))
        elif p["t"] == "text":
            tx, ty = X(p["at"][0]), Y(p["at"][1])
            rot = ' transform="rotate(%d %s %s)"' % (-p["rot"], tx, ty) if p["rot"] else ""
            o.append('<text x="%s" y="%s" font-size="%s" text-anchor="middle" dominant-baseline="central" fill="%s"%s>%s</text>'
                     % (tx, ty, fmt(p["h"]), col, rot, xml_escape(p["s"])))
    o.append("</svg>")
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- verification by round trip

def _close(a, b, tol):
    return abs(a - b) <= tol


def verify(plan, dxf_path):
    """Read the DXF back with read_dxf and check it against the brief. Returns the report (a dict)."""
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    k = 0.001 if plan["units"] == "mm" else 1.0           # drawing units -> metres
    tol = 2e-6 / k                                        # two micrometres, in drawing units
    t_m = plan["t"] / float(MICRO)
    report = {"plan": plan["name"], "dxf": os.path.basename(dxf_path), "dxf_version": None, "units": plan["units"],
              "wall_thickness_m": t_m, "rooms": [], "total_room_area_m2": None, "layers": {}, "checks": checks, "passed": False}
    try:
        with open(dxf_path, "rb") as f:
            report["sha256"] = hashlib.sha256(f.read()).hexdigest()
        doc = read_dxf(dxf_path)
    except (OSError, DxfError) as ex:
        add("file-structure", False, str(ex))
        report["summary"] = "0 of 1 checks passed"
        return report
    add("file-structure", doc["sections"] == SECTION_ORDER and not doc["problems"],
        "sections %s, ends with EOF" % ", ".join(doc["sections"]) + ("; problems: " + "; ".join(doc["problems"][:5]) if doc["problems"] else ""))
    ver = _first(doc["header"].get("$ACADVER", []), 1)
    ins = _first(doc["header"].get("$INSUNITS", []), 70)
    report["dxf_version"] = ver
    want_ins = "4" if plan["units"] == "mm" else "6"
    add("header-version-units", ver == DXF_VERSION and ins == want_ins and _first(doc["header"].get("$MEASUREMENT", []), 70) == "1",
        "$ACADVER %s, $INSUNITS %s (%s), metric" % (ver, ins, {"4": "millimetres", "6": "metres"}.get(ins, "?")))
    names = {tb: [r["name"] for r in recs] for tb, recs in doc["tables"].items()}
    missing = [tb for tb in TABLE_NAMES if tb not in doc["tables"]]
    for tb, need in (("LTYPE", ("ByBlock", "ByLayer", "Continuous")), ("STYLE", ("Standard",)), ("APPID", ("ACAD",)),
                     ("DIMSTYLE", ("Standard",)), ("BLOCK_RECORD", ("*Model_Space", "*Paper_Space"))):
        missing += ["%s/%s" % (tb, x) for x in need if x not in names.get(tb, [])]
    missing += ["BLOCKS/%s" % x for x in ("*Model_Space", "*Paper_Space") if x not in doc["blocks"]]
    if doc["objects"][:1] != ["DICTIONARY"]:
        missing.append("OBJECTS/root dictionary")
    add("required-tables", not missing, "all 9 tables, both layout blocks and the root dictionary are present" if not missing
        else "missing: " + ", ".join(missing))
    try:
        seed = int(_first(doc["header"].get("$HANDSEED", []), 5, "0"), 16)
        nums = [int(h, 16) for h in doc["handles"]]
    except ValueError:
        seed, nums = 0, []
    known = set(doc["handles"]) | {"0"}
    msp = [r["handle"] for r in doc["tables"].get("BLOCK_RECORD", []) if r["name"] == "*Model_Space"]
    bad_owner = [o for o in doc["owners"] if o not in known]
    strays = [e["handle"] for e in doc["entities"] if not msp or e["owner"] != msp[0]]
    add("handles", nums and len(set(nums)) == len(nums) and min(nums) > 0 and max(nums) < seed and not bad_owner and not strays,
        "%d handles, all unique and below $HANDSEED; every owner exists; all %d entities belong to model space"
        % (len(nums), len(doc["entities"])) if nums and len(set(nums)) == len(nums) and max(nums) < seed and not bad_owner and not strays
        else "duplicate, missing or dangling handles (owners not found: %s; entities outside model space: %s)" % (bad_owner[:3], strays[:3]))
    layer_names = names.get("LAYER", [])
    used = sorted(set(e["layer"] or "" for e in doc["entities"]))
    lost = [x for x in REQUIRED_LAYERS if x not in layer_names]
    undefined = [x for x in used if x not in layer_names]
    add("layers-exist", not lost and not undefined, "layer table has %s; every entity sits on a defined layer" % ", ".join(layer_names)
        if not lost and not undefined else "missing layers: %s; used but not defined: %s" % (lost, undefined))
    found = {}
    for e in doc["entities"]:
        found.setdefault(e["layer"], {}).setdefault(e["type"], 0)
        found[e["layer"]][e["type"]] += 1
    nr, nd, nw = len(plan["rooms"]), len(plan["doors"]), len(plan["windows"])
    expected = {"ROOMS": {"LWPOLYLINE": nr}, "WALLS": {"LWPOLYLINE": len(wall_loops(plan))}, "DOORS": {"LINE": nd, "ARC": nd},
                "WINDOWS": {"LINE": 3 * nw}, "TEXT": {"TEXT": 2 * nr + 2}, "DIMENSIONS": {"LINE": 10, "TEXT": 2}}
    expected = {layer: {tp: c for tp, c in d.items() if c} for layer, d in expected.items()}
    expected = {layer: d for layer, d in expected.items() if d}
    report["layers"] = {layer: found.get(layer, {}) for layer in [x[0] for x in LAYERS]}
    add("entity-counts", found == expected, "%d entities: %s" % (len(doc["entities"]), "; ".join(
        "%s %s" % (layer, "+".join("%d %s" % (c, tp) for tp, c in sorted(d.items()))) for layer, d in sorted(found.items())))
        if found == expected else "expected %s but the file has %s" % (json.dumps(expected, sort_keys=True), json.dumps(found, sort_keys=True)))

    prims = doc["prims"]
    room_polys = [p for p in prims if p["t"] == "poly" and p["layer"] == "ROOMS"]
    labels = [p for p in prims if p["t"] == "text" and p["layer"] == "TEXT"]
    total_brief = total_dxf = 0.0
    for i, room in enumerate(plan["rooms"]):
        brief_a = room["brief_area_m2"]
        total_brief += brief_a
        row = {"id": room["id"], "name": room["name"], "brief_area_m2": round(brief_a, 4), "dxf_area_m2": None, "label_area_m2": None,
               "diff_percent": None, "ok": False}
        report["rooms"].append(row)
        if i >= len(room_polys) or not room_polys[i]["closed"]:
            add("room-area %s" % room["id"], False, "no closed outline for this room on layer ROOMS")
            continue
        pts = room_polys[i]["pts"]
        dxf_a = abs(shoelace(pts)) * k * k
        total_dxf += dxf_a
        inside = [p for p in labels if point_in_polygon(pts, p["at"][0], p["at"][1])]
        has_name = any(p["s"] == room["name"] for p in inside)
        label_a = None
        for p in inside:
            mt = re.match(r"^([0-9]+(?:\.[0-9]+)?) m2$", p["s"])
            if mt:
                label_a = float(mt.group(1))
        diff = abs(dxf_a - brief_a) / brief_a * 100.0
        ok = diff <= AREA_TOL * 100 and has_name and label_a is not None and abs(label_a - brief_a) <= max(AREA_TOL * brief_a, 0.0051)
        row.update({"dxf_area_m2": round(dxf_a, 4), "label_area_m2": label_a, "diff_percent": round(diff, 4), "ok": ok})
        add("room-area %s" % room["id"], ok, "brief %.3f m2, DXF outline %.3f m2 (%.3f%% apart), label %s"
            % (brief_a, dxf_a, diff, ("'%s' reads %.2f m2" % (room["name"], label_a)) if has_name and label_a is not None
               else "missing or outside the room"))
    total_label = None
    for p in labels:
        mt = re.match(r"^Total room area: ([0-9.]+) m2$", p["s"])
        if mt:
            total_label = float(mt.group(1))
    report["total_room_area_m2"] = {"brief": round(total_brief, 4), "dxf": round(total_dxf, 4), "label": total_label}
    add("total-area", abs(total_dxf - total_brief) <= AREA_TOL * total_brief and total_label is not None
        and abs(total_label - total_brief) <= max(AREA_TOL * total_brief, 0.0051),
        "brief %.3f m2, DXF outlines %.3f m2, label %s" % (total_brief, total_dxf, "missing" if total_label is None else "%.2f m2" % total_label))

    walls = [p for p in prims if p["t"] == "poly" and p["layer"] == "WALLS"]
    wall_ents = [e for e in doc["entities"] if e["layer"] == "WALLS"]
    open_loops = sum(1 for p in walls if not p["closed"])
    crooked = sum(1 for p in walls for a, b in zip(p["pts"], p["pts"][1:] + p["pts"][:1])
                  if (abs(a[0] - b[0]) > tol) == (abs(a[1] - b[1]) > tol))
    wall_area = sum(shoelace(p["pts"]) for p in walls) * k * k
    um2 = float(MICRO) ** 2
    want_area = (union_area(plan["env"]) - sum(r["area_um2"] for r in plan["rooms"]) - sum(o["width"] * plan["t"] for o in plan["doors"])) / um2
    ok = bool(walls) and len(walls) == len(wall_ents) and not open_loops and not crooked and all(len(p["pts"]) >= 4 for p in walls) \
        and abs(wall_area - want_area) <= 1e-4 * want_area
    report["wall_footprint_m2"] = round(wall_area, 4)
    add("walls-close", ok, "%d wall outlines, all closed polylines with square corners; wall footprint %.3f m2, expected %.3f m2 from the brief"
        % (len(walls), wall_area, want_area) if ok else
        "%d outlines, %d not closed, %d bad segments, footprint %.3f m2 against %.3f m2 expected" % (len(walls), open_loops, crooked, wall_area, want_area))

    div = 1000.0 if plan["units"] == "mm" else float(MICRO)
    arcs = [p for p in prims if p["t"] == "arc" and p["layer"] == "DOORS"]
    leaves = [p for p in prims if p["t"] == "line" and p["layer"] == "DOORS"]
    edges = []
    for p in room_polys:
        for a, b in zip(p["pts"], p["pts"][1:] + p["pts"][:1]):
            edges.append((a, b))

    def host_wall(pt, depths):
        """Length of the room wall (from the DXF outlines) that a point sits on, at one of the given depths behind it."""
        best = None
        for a, b in edges:
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length <= tol:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            along = (pt[0] - a[0]) * ux + (pt[1] - a[1]) * uy
            off = abs((pt[0] - a[0]) * uy - (pt[1] - a[1]) * ux)
            if -tol <= along <= length + tol and any(abs(off - d) <= tol for d in depths):
                best = length if best is None else max(best, length)
        return best

    bad = []
    for o in plan["doors"]:
        hb = o["s0"] if o["hinge"] == "start" else o["s1"]
        hinge = (hb[0] + o["n"][0] * plan["t"], hb[1] + o["n"][1] * plan["t"]) if o["swing"] == "out" else hb
        cx, cy, r = hinge[0] / div, hinge[1] / div, o["width"] / div
        arc = [a for a in arcs if _close(a["c"][0], cx, tol) and _close(a["c"][1], cy, tol) and _close(a["r"], r, tol)]
        leaf = [ln for ln in leaves if _close(ln["p"][0], cx, tol) and _close(ln["p"][1], cy, tol)
                and _close(math.hypot(ln["p"][2] - cx, ln["p"][3] - cy), r, tol)]
        if len(arc) != 1 or len(leaf) != 1 or not _close((arc[0]["a1"] - arc[0]["a0"]) % 360, 90.0, 1e-6):
            bad.append("%s: no 90 degree swing arc plus leaf of radius %.3f m at its hinge" % (o["id"], r * k))
    for a in arcs:
        length = host_wall(a["c"], (0.0, t_m / k))
        if length is None:
            bad.append("an arc at (%s, %s) is not hinged on any room wall" % (fmt(a["c"][0]), fmt(a["c"][1])))
        elif a["r"] > length + tol:
            bad.append("a door %.3f m wide sits on a wall only %.3f m long" % (a["r"] * k, length * k))
    add("doors", not bad and len(arcs) == nd, "%d doors: each has a leaf and a 90 degree swing arc at its hinge, none wider than its wall" % nd
        if not bad and len(arcs) == nd else "; ".join(bad) or "door count differs")
    bad = []
    win_lines = [p for p in prims if p["t"] == "line" and p["layer"] == "WINDOWS"]
    for o in plan["windows"]:
        half = plan["t"] // 2
        gx0, gy0 = (o["s0"][0] + o["n"][0] * half) / div, (o["s0"][1] + o["n"][1] * half) / div
        gx1, gy1 = (o["s1"][0] + o["n"][0] * half) / div, (o["s1"][1] + o["n"][1] * half) / div
        glass = [ln for ln in win_lines if _close(ln["p"][0], gx0, tol) and _close(ln["p"][1], gy0, tol)
                 and _close(ln["p"][2], gx1, tol) and _close(ln["p"][3], gy1, tol)]
        length = host_wall((gx0, gy0), (t_m / k / 2.0,))
        if len(glass) != 1:
            bad.append("%s: glass line not found in the middle of its wall" % o["id"])
        elif length is None or o["width"] / div > length + tol:
            bad.append("%s: wider than its wall" % o["id"])
    add("windows", not bad, "%d windows: each has two jamb lines and a glass line in the middle of its wall, none wider than its wall" % nw
        if not bad else "; ".join(bad))

    dim_texts = [p for p in prims if p["t"] == "text" and p["layer"] == "DIMENSIONS"]
    ok, detail = False, "no wall outlines or dimension texts to compare"
    if walls and len(dim_texts) == 2:
        wx = [q[0] for p in walls for q in p["pts"]]
        wy = [q[1] for p in walls for q in p["pts"]]
        ex0, ey0, ex1, ey1 = envelope_box(plan)
        got = []
        for p in dim_texts:
            mt = re.match(r"^([0-9]+(?:\.[0-9]+)?)( m)?$", p["s"])
            got.append(None if not mt else float(mt.group(1)) * (1.0 if mt.group(2) else 0.001))
        w_m, h_m = (max(wx) - min(wx)) * k, (max(wy) - min(wy)) * k
        if None not in got:
            horiz = got[0] if not dim_texts[0]["rot"] else got[1]
            vert = got[1] if not dim_texts[0]["rot"] else got[0]
            ok = (abs(horiz - w_m) <= 0.0051 and abs(vert - h_m) <= 0.0051 and abs(w_m - (ex1 - ex0) / float(MICRO)) <= 2e-6
                  and abs(h_m - (ey1 - ey0) / float(MICRO)) <= 2e-6)
            detail = "overall %.3f x %.3f m measured from the wall outlines; dimension texts read %.3f x %.3f m" % (w_m, h_m, horiz, vert)
            report["overall_size_m"] = [round(w_m, 4), round(h_m, 4)]
    add("dimensions", ok, detail)
    try:
        lo = (_f(doc["header"]["$EXTMIN"], 10), _f(doc["header"]["$EXTMIN"], 20))
        hi = (_f(doc["header"]["$EXTMAX"], 10), _f(doc["header"]["$EXTMAX"], 20))
        bx0, by0, bx1, by1 = bbox(prims)
        ok = lo[0] <= bx0 + tol and lo[1] <= by0 + tol and hi[0] >= bx1 - tol and hi[1] >= by1 - tol
        add("extents", ok, "$EXTMIN (%s, %s) and $EXTMAX (%s, %s) contain every entity" % (fmt(lo[0]), fmt(lo[1]), fmt(hi[0]), fmt(hi[1])))
    except (KeyError, ValueError):
        add("extents", False, "$EXTMIN or $EXTMAX is missing")
    add("preview-same-geometry", render_svg(prims) == render_svg(build_prims(plan)),
        "the SVG drawn from the parsed DXF is identical to the SVG drawn from the brief")
    passed = sum(1 for c in checks if c["ok"])
    report["passed"] = passed == len(checks)
    report["summary"] = "%d of %d checks passed" % (passed, len(checks))
    return report


def print_report(report, stream=None):
    stream = stream or sys.stdout
    for c in report["checks"]:
        stream.write("%s  %s: %s\n" % ("PASS" if c["ok"] else "FAIL", c["check"], c["detail"]))
    stream.write("verify: %s\n" % report["summary"])


# ---------------------------------------------------------------- command line

def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "plan"


def _write(path, text):
    with open(path, "w", encoding="ascii" if path.endswith(".dxf") else "utf-8", newline="\n") as f:
        f.write(text)


def cmd_build(a):
    plan = load_brief(a.brief)
    name = a.name or _slug(os.path.splitext(os.path.basename(a.brief))[0])
    os.makedirs(a.out_dir, exist_ok=True)
    base = os.path.join(a.out_dir, name)
    prims = build_prims(plan)
    _write(base + ".dxf", write_dxf(prims, plan["units"]))
    _write(base + ".svg", render_svg(prims))
    report = verify(plan, base + ".dxf")
    _write(base + ".report.json", json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    print_report(report)
    total = sum(r["area_um2"] for r in plan["rooms"]) / float(MICRO) ** 2
    print("built %s.dxf, %s.svg, %s.report.json: %d rooms, %.2f m2, %d doors, %d windows, units %s"
          % (name, name, name, len(plan["rooms"]), total, len(plan["doors"]), len(plan["windows"]), plan["units"]))
    return 0 if report["passed"] else 1


def cmd_verify(a):
    report = verify(load_brief(a.brief), a.dxf)
    if a.report:
        _write(a.report, json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    print_report(report)
    return 0 if report["passed"] else 1


def cmd_preview(a):
    if a.input.lower().endswith(".dxf"):
        try:
            prims = read_dxf(a.input)["prims"]
        except DxfError as ex:
            sys.stderr.write("error: %s\n" % ex)
            return 1
    else:
        prims = build_prims(load_brief(a.input))
    svg = render_svg(prims)
    if a.out in (None, "-"):
        sys.stdout.write(svg)
    else:
        _write(a.out, svg)
        print("wrote %s" % a.out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="JSON brief -> DXF floor plan + SVG preview + round-trip verification report")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build", help="brief.json -> <name>.dxf, <name>.svg, <name>.report.json")
    b.add_argument("brief")
    b.add_argument("--out-dir", default=".")
    b.add_argument("--name", help="base name of the output files (default: the brief's file name)")
    v = sub.add_parser("verify", help="check an existing DXF against the brief by reading it back")
    v.add_argument("brief")
    v.add_argument("dxf")
    v.add_argument("--report", help="also write the report as JSON here")
    p = sub.add_parser("preview", help="draw an SVG from a brief or from a DXF this tool wrote")
    p.add_argument("input")
    p.add_argument("--out", help="output file (default: stdout)")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    try:
        return {"build": cmd_build, "verify": cmd_verify, "preview": cmd_preview}[a.cmd](a)
    except BriefError as ex:
        for msg in ex.errors:
            sys.stderr.write("error: %s\n" % msg)
        sys.stderr.write("brief rejected: %d problem%s, nothing written\n" % (len(ex.errors), "" if len(ex.errors) == 1 else "s"))
        return 2


if __name__ == "__main__":
    sys.exit(main())
