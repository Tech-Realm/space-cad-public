<!-- lp:generated:start -->
# CAD and drawings (public packs): pack index

Space `cad-public` · category engineering · visibility public-approved · owner waleed

## cad

### dxf-floor-plan 1.0.0

A JSON brief of rooms, doors and windows becomes a layered DXF floor plan (AutoCAD 2000 format, metres or millimetres), an SVG preview and a report that reads the DXF back and checks areas, layers and closed walls. Python only, no CAD software.

Goal: A floor plan as a real CAD file without owning a CAD program. One JSON brief becomes: 1. `<name>.dxf`: ASCII DXF, AutoCAD 2000 structure (version tag `AC1015`), drawn in metres or millimetres, on layers WALLS, DOORS, WINDOWS, TEXT and DIMENSIONS. 2. `<name>.svg`: a preview drawn from the same shapes

- path: `dxf-floor-plan/`
- keys: none
- tools: python3
- tested with: claude-fable-5-2
- checks: L2 test-verified · 5/5 via local-python · reliability 3/3
<!-- lp:generated:end -->
