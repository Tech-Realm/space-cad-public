#!/bin/sh
# Offline check through the shell, the way a person runs it: build, verify and preview on the L-shaped fixture.
# The SVG drawn from the DXF alone must be the same file as the SVG drawn from the brief.
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail() { echo "cli failed: $1"; exit 1; }
brief="$here/../outcome/fixtures/l-shaped-studio.json"
PYTHONDONTWRITEBYTECODE=1
export PYTHONDONTWRITEBYTECODE

if ! python3 "$here/floorplan.py" build "$brief" --out-dir "$tmp" --name plan >"$tmp/build.log" 2>&1 </dev/null; then fail "build"; fi
for f in plan.dxf plan.svg plan.report.json; do
  if [ ! -s "$tmp/$f" ]; then fail "missing $f"; fi
done
if ! grep -q "AC1015" "$tmp/plan.dxf"; then fail "no AC1015 version"; fi
if [ "$(tail -n 1 "$tmp/plan.dxf")" != "EOF" ]; then fail "no EOF"; fi
for layer in WALLS DOORS WINDOWS TEXT DIMENSIONS; do
  if ! grep -qx "$layer" "$tmp/plan.dxf"; then fail "layer $layer"; fi
done
if ! python3 "$here/floorplan.py" verify "$brief" "$tmp/plan.dxf" >"$tmp/verify.log" 2>&1 </dev/null; then fail "verify"; fi
if ! grep -q "^verify: 15 of 15 checks passed$" "$tmp/verify.log"; then fail "verify summary"; fi
if ! python3 "$here/floorplan.py" preview "$tmp/plan.dxf" --out "$tmp/from-dxf.svg" >/dev/null 2>&1 </dev/null; then fail "preview"; fi
if ! cmp -s "$tmp/plan.svg" "$tmp/from-dxf.svg"; then fail "preview from the DXF differs from the build preview"; fi
python3 "$here/floorplan.py" build "$here/../outcome/fixtures/invalid-brief.json" --out-dir "$tmp/bad" >/dev/null 2>&1 </dev/null
if [ "$?" != "2" ]; then fail "invalid brief was not refused with exit 2"; fi
if [ -e "$tmp/bad" ]; then fail "invalid brief wrote files"; fi
echo "cli ok: build, verify and preview agree; invalid brief refused"
