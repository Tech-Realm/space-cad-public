# Evidence: dxf-floor-plan

Recorded by `lp pack check` on the author machine (lp 1.0.7). Re-run it yourself: `logicpacks pack check dxf-floor-plan`.

## Checks

```yaml
checks:
  - name: roundtrip-areas-and-walls
    run: "python3 code/check_roundtrip.py"
    expect_stdout: "roundtrip ok: 2 plans, 4 rooms, every area within 0.5%, walls closed, 30 of 30 checks passed"
    expect_exit: 0
    timeout: 120
    network: false
  - name: examples-are-fresh
    run: "python3 code/check_examples.py"
    expect_stdout: "examples ok: 6 files identical to a fresh build"
    expect_exit: 0
    timeout: 120
    network: false
  - name: invalid-briefs-refused
    run: "python3 code/check_invalid.py"
    expect_stdout: "invalid ok: fixture rejected with 6 reasons, 9 more bad briefs rejected, nothing written"
    expect_exit: 0
    timeout: 120
    network: false
  - name: damaged-dxf-caught
    run: "python3 code/check_tamper.py"
    expect_stdout: "tamper ok: 10 damaged files caught by verify"
    expect_exit: 0
    timeout: 120
    network: false
  - name: cli-build-verify-preview
    run: "sh code/check_cli.sh"
    expect_stdout: "cli ok: build, verify and preview agree; invalid brief refused"
    expect_exit: 0
    timeout: 120
    network: false
rubric:
  - "The DXF opens in a CAD program or viewer and shows walls, doors with swing arcs, windows, labels and overall dimensions on their own layers."
  - "Every room area in the report matches the brief within 0.5% and the report ends with all checks passed."
```

## Version 1.0.0: 3 of 3 recorded runs passed

| when | route | inputs | env | result | secs |
|---|---|---|---|---|---|
| 2026-12-06T15:59:01 | local-python | default | darwin-a8f040c2 | PASS | 3.91 |
| 2026-12-06T15:59:04 | local-python | default | darwin-a8f040c2 | PASS | 3.05 |
| 2026-12-06T15:59:07 | local-python | default | darwin-a8f040c2 | PASS | 2.98 |

## Inputs (fixtures)

- `outcome/fixtures/invalid-brief.json`
- `outcome/fixtures/l-shaped-studio.json`
- `outcome/fixtures/two-room-flat.json`

