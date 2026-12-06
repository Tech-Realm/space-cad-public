# dxf-floor-plan

**Saves:** a CAD program and a drafting session for the first drawing of a floor plan. You describe the rooms in a short JSON file and get a DXF file, a preview picture and a checked area table. No CAD software, no account, no key.
**Insight:** A DXF in the AutoCAD 2000 format is not just a list of lines. Per the Autodesk DXF reference it needs a header, nine symbol tables, block records for model and paper space, an objects dictionary, a unique handle on every object and subclass markers on every entity. A hand-written file usually misses one of these, and then it does not open. This pack writes all of them the same way every time and proves the file by reading it back and measuring it.

## Goal

A floor plan as a real CAD file without owning a CAD program. One JSON brief becomes:

1. `<name>.dxf`: ASCII DXF, AutoCAD 2000 structure (version tag `AC1015`), drawn in metres or millimetres, on layers WALLS, DOORS, WINDOWS, TEXT and DIMENSIONS.
2. `<name>.svg`: a preview drawn from the same shapes.
3. `<name>.report.json`: the result of reading the DXF back and checking it against the brief.

## What you need

- `python3`, version 3.9 or newer. Standard library only. No CAD software and no extra Python package.
- A brief (format below). All sizes in the brief are metres.

## Routes

1. `local-python` (local, no cost): `python3 code/floorplan.py build brief.json --out-dir out/`. It works offline.

## Steps

1. Write the brief. Start from `outcome/fixtures/two-room-flat.json` (rectangles) or `outcome/fixtures/l-shaped-studio.json` (a polygon room, millimetre output).
2. Build: `python3 code/floorplan.py build brief.json --out-dir out/`. It prints one PASS or FAIL line per check and ends with `verify: 15 of 15 checks passed` (the number grows with the number of rooms).
3. If the brief is wrong, nothing is written. Each problem is printed as `error: ...` and the exit code is 2. Fix the brief and build again.
4. Look at `out/<name>.svg` in a browser. Walls are dark, rooms are shaded, doors are orange, windows are blue.
5. Read the area table in `out/<name>.report.json` (`rooms` and `total_room_area_m2`) before you pass the file on.
6. Open `out/<name>.dxf` in the CAD program or viewer of your choice.
7. To re-check a DXF later: `python3 code/floorplan.py verify brief.json out/<name>.dxf`. Exit code 0 means it still matches the brief, 1 means it does not.
8. To draw the preview from the DXF alone: `python3 code/floorplan.py preview out/<name>.dxf --out again.svg`.

## The brief (JSON)

```json
{
 "name": "Two-room flat",
 "units": "m",
 "wall_thickness": 0.2,
 "rooms": [
  {"id": "living", "name": "Living room", "rect": {"x": 0, "y": 0, "w": 5, "h": 4}, "area_m2": 20},
  {"id": "bedroom", "name": "Bedroom", "rect": {"x": 5.2, "y": 0, "w": 3.5, "h": 4}}
 ],
 "doors": [
  {"id": "front", "room": "living", "wall": "south", "offset": 1.0, "width": 0.9, "swing": "in", "hinge": "start"}
 ],
 "windows": [
  {"id": "w1", "room": "living", "wall": "north", "offset": 1.5, "width": 2.0}
 ]
}
```

| Key | Meaning |
|---|---|
| `name` | Title printed under the plan. |
| `units` | Units of the DXF: `"m"` (default) or `"mm"`. The brief itself is always in metres. |
| `wall_thickness` | One thickness for all walls, 0.05 to 1.0 m. Required. |
| `text_height` | Height of labels in metres, 0.05 to 1.0. Default 0.2. |
| `rooms[].id` | Short unique name (letters, digits, `-`, `_`). Doors and windows refer to it. |
| `rooms[].name` | Label drawn in the room. Defaults to the id. |
| `rooms[].rect` | `x`, `y` of the lower left inside corner, then `w` and `h`. |
| `rooms[].polygon` | Instead of `rect`: a list of `[x, y]` corners, 4 or more, in order around the room. |
| `rooms[].area_m2` | Optional. The area you expect. The build stops if the outline is more than 0.5% off. |
| `doors[]`, `windows[]` | `room`, `wall`, `offset` (metres from the start of the wall to the opening) and `width`. |
| `doors[].swing` | `"in"` (into the room named in `room`, default) or `"out"`. |
| `doors[].hinge` | `"start"` (default) or `"end"`: which end of the opening carries the hinge. |

Rules that matter:

- Room sizes are clear inside sizes: the faces of the walls. Rooms do not include the walls.
- Two rooms that share a wall must be exactly `wall_thickness` apart. In the example the bedroom starts at x = 5.2 because the living room ends at 5.0 and the wall is 0.2.
- Outside walls are added for you, `wall_thickness` thick, around everything.
- Walls of a `rect` room are named `south`, `east`, `north`, `west`. Offsets on `south` and `north` run from the west end; on `east` and `west` from the south end.
- Walls of a `polygon` room are named `w1`, `w2`, ...: `w1` runs from the first corner to the second, and so on. Offsets run from the wall's first corner.
- A door on a shared wall is written once, from either room.

## What is in the DXF

- WALLS: closed polylines around the wall material. Door openings are cut out of the walls, so a wall outline can be hatched or filled as it is.
- DOORS: one leaf line and one 90 degree swing arc per door.
- WINDOWS: two jamb lines and one glass line in the middle of the wall per window.
- TEXT: room name and area in each room, the plan title and the total room area.
- DIMENSIONS: overall width and height of the building, outside face to outside face.
- ROOMS: one closed polyline per room on its inside faces, marked as not plotted. Click one in a CAD program to read its area. The checker measures these.
- Units: `$INSUNITS` is 6 (metres) or 4 (millimetres) and `$MEASUREMENT` is 1 (metric).

Why the AutoCAD 2000 structure and not the older R12: R12 is simpler, but it has no `$INSUNITS` header variable and no LWPOLYLINE entity. A floor plan with no stated unit can be read 1000 times too large or too small, and a wall as one closed polyline is what lets a program hatch it and lets the checker prove it closes. So the pack takes the stricter format and checks its own structure.

## What the report checks

Made by a small reader in the same script that parses the DXF text again. It does not trust what the writer meant to write.

- Structure: six sections in order, `EOF` at the end, version `AC1015`, units as asked, all nine tables, both layout blocks, the root dictionary.
- Handles: every one unique and below `$HANDSEED`, every owner exists, every entity belongs to model space.
- Layers: all five required layers exist, and no entity sits on an undefined layer.
- Entity counts per layer match the brief.
- Each room: area of its outline in the DXF against the brief, within 0.5%, and the printed label agrees.
- Total room area.
- Walls close: every wall outline is a closed polyline with square corners, and the wall footprint equals the figure worked out from the brief.
- Doors and windows: each is at its place, with a 90 degree arc, and none is wider than the wall it sits on (wall length measured in the DXF).
- Overall dimensions: the texts agree with the measured size of the wall outlines.
- The SVG drawn from the parsed DXF is the same, byte for byte, as the SVG drawn from the brief.

## Edge cases

- Slanted or curved walls are refused with a message. Only walls along x or y are drawn. Use a polygon for L, T and U shapes.
- Rooms closer together than `wall_thickness`, or overlapping, are refused. Rooms further apart than twice the wall thickness get their own outside walls and an open gap between them (a courtyard or a shaft).
- A door or window must pass through exactly one wall thickness. If it lands on a wall junction or a thicker wall, the build says so and asks you to move it.
- A door wider than its wall, an opening that runs past the wall's end, two openings that overlap, an unknown room or wall name, and a misspelt key are all refused, each with its own line.
- Room names with accents or other non-ASCII letters are written as `\U+XXXX` codes, the DXF way, so the file stays plain ASCII. The preview shows the real letters.
- Long names in narrow rooms are drawn smaller so they stay inside.
- The same brief always gives the same bytes. There is no date in the files, so they are safe to compare and to keep in git.
- One wall thickness for the whole plan. Different inner and outer thicknesses are not supported.

## Don'ts

- Don't treat the result as a construction or permit drawing. It is a clean first plan: no wall build-up, no door schedules, no levels, no building-code checks.
- Don't expect the dimension lines to update when you stretch the plan in a CAD program. They are plain lines and text on the DIMENSIONS layer, not DIMENSION entities. This was chosen so that every viewer shows them.
- Don't edit the DXF by hand and assume it is still fine. Run `verify` again.
- Don't put wall thickness into the room sizes. Rooms are clear inside sizes.
- Don't use `verify` on DXF files from other programs. The reader only understands what this tool writes (LINE, ARC, TEXT, LWPOLYLINE).

## Evidence

- `examples/two-room-flat.dxf`, `.svg`, `.report.json` and `examples/l-shaped-studio.dxf`, `.svg`, `.report.json` were built on 2026-12-06 from the two valid fixtures. The check `examples-are-fresh` rebuilds them and compares bytes.
- `examples/ezdxf-check.txt`: both example DXF files were read once with ezdxf 1.4.5, a third-party DXF library, as an independent reader. It loaded both in strict mode and its audit reported 0 errors and 0 fixes; it saw the same layers, entity counts and room areas. ezdxf is not needed to use the pack.
- Not done: the files were not opened in AutoCAD, LibreCAD, FreeCAD or QCAD on the author machine, because none of them is installed there. The claim that they open in those programs rests on the format rules and the ezdxf read, not on a test in each program.
- `code/check_tamper.py` damages a good DXF in ten ways (a missing table, a missing section, a duplicate handle, an open wall, a moved corner, a door wider than its wall, wrong units, a renamed layer, a deleted entity, a file cut short) and requires the checker to fail on the right check each time.
- `outcome/fixtures/invalid-brief.json` holds six mistakes; the build lists all six and writes nothing.
