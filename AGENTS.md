# Agents: cad-public

Each folder is a pack: read spec/SPEC.md, pick the first ready route in pack.yaml, run outcome/checks.yaml.

<!-- lp:generated:start -->
## Using this space (for agents)

1. `lp pack find <words> --space cad-public` or pick from INDEX.md.
2. `lp pack use cad-public/<pack>`: prints SPEC.md and whether each needed key is ready (masked).
3. `lp keys --json`: check key availability before running. Never ask the user to paste a key value.
4. `lp run --pack <pack> -- <command>`: keys arrive as `lp_sealed_*` placeholders; keyd swaps them on the way out.
5. `lp pack check cad-public/<pack>`: the job is done only when every check passes.
6. Workflows: `lp workflow run cad-public/<pack>` runs each step and stops at the first failing check.
7. Changes: edit, `lp pack bump <pack> patch -m "why"`, then `lp space sync` (or `lp pack propose` if you can't push).

Packs: 1. Full list with goals: INDEX.md.
<!-- lp:generated:end -->
