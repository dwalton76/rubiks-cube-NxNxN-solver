# Agent handbook: rubiks-cube-NxNxN-solve

Python reduction solver for any even/odd NxNxN cube, plus C IDA searchers. Sibling repo: `../rubiks-cube-lookup-tables` (installed as the `rubikscubelookuptables` module). `make 444-tables` (also 333, 555, 666, 777) builds that size's tables into `lookup-tables/`.

## Rules

- Do **not** commit unless the user asks.
- Do **not** start a full `make 333-tables`/`444-tables`/`555-tables`/`666-tables`/`777-tables` rebuild unless the user asks. A missing table is not built during a solve: `download_file_if_needed()` prints the matching target and exits 1.
- Do **not** force-push, amend pushed commits, or skip git hooks.
- Prefer editing existing phase code over inventing a parallel Python IDA. New ranked searches belong in a dedicated `ida_search_*.c`.
- Run C compiles and tests from **this repo root**. Python `Popen`s `./ida_search_*`.
- On the Windows workstation, compile and test inside WSL Ubuntu (`wsl -d Ubuntu-22.04`), not native PowerShell gcc.
- Project skills in `.cursor/skills/`: never CRLF (always LF); never keep unused lookup-table code in either repo; if a phase is slow, sample a heuristic matrix instead of shipping `--multiplier`.

## Layout

| Path | Role |
| --- | --- |
| `rubiks-cube-solver.py` | CLI: `--state` kociemba string, default order `URFDLB` |
| `rubikscubennnsolver/` | Cube classes, lookup-table loaders, C sources |
| `rubikscubennnsolver/ida_search_*.c` | Dedicated ranked IDA binaries |
| `rubikscubennnsolver/rotate_xxx.c`, `ida_search_core.c` | Shared rotate + IDA helpers |
| `lookup-tables/` | Tables built by `make NNN-tables`. |
| `tests/` | Unit tests; several skip if the matching binary is missing |
| `utils/` | Benchmarks, cost-matrix rebuilders, `test-cubes.json` |
| `Makefile` | `init` (compile + venv), `format`, `test` |

Cube state arrays are **1-indexed** (index 0 unused). Face order in kociemba strings is U, R, F, D, L, B unless a caller passes another `--order`.

## Environment

```bash
make init          # gcc -O3 all searchers, venv, pip install -e .
source venv/bin/activate
```

3x3x3 finish needs the external kociemba binary (`dwalton76/kociemba`). Missing kociemba breaks `solve_333`, not center staging.

Missing tables: `download_file_if_needed()` prints `make 444-tables` (or 333, 555, 666, 777) and exits 1. That target builds every table for the size into `lookup-tables/`. The two joint tables are left out because each build needs about 36 GB of RAM: 5x5 `make 555-lr-joint` and 6x6 `make 666-lr-oblique-pair` in the lookup-tables repo, and `download_file_if_needed()` prints that target instead. A machine with too little RAM to build one, or to hold one that is present, falls back to phases that `make NNN-tables` does build. `./rubiks-cube-solver.py --max-ram GB` caps the RAM these checks see, to exercise the fallbacks on a big machine. `make init` clones that package to `../rubiks-cube-lookup-tables` if the directory is missing, then installs it. Always run from repo root.

Recompile a single searcher after C edits (example):

```bash
gcc -O3 -o ida_search_777_UD_centers_stage \
  rubikscubennnsolver/ida_search_core.c \
  rubikscubennnsolver/rotate_xxx.c \
  rubikscubennnsolver/ida_search_777_UD_centers_stage.c -lm -lpthread
```

`make init` / `make clean` rebuilds or deletes every binary listed below. After C changes, rebuild the binary the tests invoke.

## Test and format

```bash
make format        # isort (limited dirs), black 120, flake8
make test          # pytest -vv tests
PYTHONPATH=. ./venv/bin/python3 -m unittest -v tests.test_ida_search_with_rotate.CenterStagingTablesTest
```

Focused C tests live next to each searcher (`tests/test_ida_search_777_UD_centers_stage.py`, …) and skip if the binary is absent. `tests/test_solve.py` solves one scramble per size from `utils/test-cubes.json` and needs tables plus kociemba.

`make format` isort only covers `rubikscubennnsolver usr utils` (not `tests/`). Black still formats the whole tree except venv.

## C searchers

| Binary | Source | Used for |
| --- | --- | --- |
| `ida_search_555_centers_stage` | `ida_search_555_centers_stage.c` | 5x5 native phase 1: ULF t-centers and x-centers, bound from the required `--lr-joint-cost` joint LR table read on three axes (shared geometry in `lr_joint_555.h`), owns orbit-0 OLL |
| `ida_search_555_phase1` | `ida_search_555_phase1.c` | 5x5 LR t/x center staging, still used by 6x6 and 7x7 |
| `ida_search_555_phase2` | `ida_search_555_phase2.c` | 5x5 FB t/x center staging, still used by 7x7 and NNNOdd |
| `ida_search_555_phase3` | `ida_search_555_phase3.c` | 5x5 EO + LR 1-of-432 |
| `ida_search_555_phase4` | `ida_search_555_phase4.c` | 5x5 park one four-edge group on x-plane |
| `ida_search_555_phase5` | `ida_search_555_phase5.c` | 5x5 pair four x-plane edges |
| `ida_search_555_phase6` | `ida_search_555_phase6.c` | 5x5 pair the last eight edges and solve centers |
| `ida_search_444_phase1` | `ida_search_444_phase1.c` | 4x4 combined center staging + EO |
| `ida_search_444_phase2` | `ida_search_444_phase2.c` | 4x4 combined edge pairing + centers |
| `ida_search_666_centers_stage` | `ida_search_666_centers_stage.c` | 6x6 phase 1 `--stage-inner-x` (inner x-centers, owns orbit-1 OLL), phase 2 `--stage-lr-centers` (LR obliques and outer x-centers, bound from `--lr-oblique-pair-cost`, shared geometry in `lr_oblique_pair_666.h`), the low-memory `--stage-lr-inner-x` and `--stage-ud-inner-x-pair-lr-obliques` (LR bar hash `--lr-bar-cost`) that replace them, ranked UD phase 3 |
| `ida_search_666_daisy_centers` | `ida_search_666_daisy_centers.c` | 6x6 daisy |
| `ida_search_777_centers_stage` | `ida_search_777_centers_stage.c` | 7x7 LR phase 2 (UD inner + LR obliques); `--obliques-only` for NNNOdd partial rings |
| `ida_search_777_UD_centers_stage` | `ida_search_777_UD_centers_stage.c` | 7x7 UD outer-x + obliques (6 tables) or `--obliques-only` (3 tables) |
| `ida_search_777_daisy_centers` | `ida_search_777_daisy_centers.c` | 7x7: phase 7 LR, phase 8 UD/FB pairing, phase 9 daisy. `--native-only` applies to phase 9 for 9x9+ |

Ranked searchers are pthread IDA. A `SOLUTION (N steps): …` line on stdout is the contract Python parses.

`ida_search_555_phase1`, `phase3`, `phase5`, and `phase6` split each threshold's first few moves into tasks with `ida_run_ordered_tasks` (`ida_search_core.c`, `--threads N`, default every CPU). Each task keeps its own solutions and they print in task order, so the output is identical to a single-threaded search. A task that alone fills `--solution-count` cancels every later task (`ida_stop_tasks_after`). Each child is checked against the cache-resident tables before the big ones, and the big-table bytes of every surviving child are prefetched before any is read.

The 6x6 and 7x7 searchers (`666_centers_stage`, `777_centers_stage`, `777_UD_centers_stage`, `777_daisy_centers`) also run through `ida_run_ordered_tasks`. Each threshold expands its first plies with the normal pruning until there are about 2048 surviving states (at most 3 or 4 plies), and each survivor becomes one task, cheapest first. Splitting only on the first move left a few heavy subtrees running alone. When one solution is wanted, the first task to find one calls `ida_stop_all_tasks`, so ties among equally short solutions can change from run to run, as they did before. Collect modes keep their own rules:
- `777_centers_stage --solution-count` merges per-task solutions in task order, so its output is deterministic.
- `666_centers_stage` streams solutions as they are found.
- `777_daisy_centers` sorts each root's kept solutions by their moves; which solutions fill a capped `--solution-count` still depends on timing.

The 7x7 centers searchers move bitmask node states (per-orbit masks, byte-chunk move tables, table-driven ranks) instead of cube arrays.

`ida_search_444_phase2` splits the same way, but runs its tasks in search order, because sorting them by cost delayed the first streamed solution. It scores each node's children together and prefetches their edge-table bytes, and takes `--threads N`. `ida_search_444_phase1` keeps its two-move prefix pool. Its wing cost still scans every even edge mapping in root-cost order and stops at the first mapping at or below the budget floor, but it ranks mappings in prefetched batches with byte-chunk tables. Its 48-symmetry center canonicalization moves 24-bit symbol masks through per-symmetry byte tables, and its multiset ranks come from per-position step tables.

### Ranked `cost-only.bin`

Dense byte array, one byte per mixed-radix rank.

| Byte | Meaning |
| --- | --- |
| `0` | unseen / unreachable |
| `n > 0` | cost `n - 1` |

Pairwise 7x7 UD tables are \(C(16,8)^2 = 165{,}636{,}900\) bytes. C mmap size checks must match the builder metadata (`*.cost-only.bin.json`).

Sampled **cost matrices** (when max-of-axis is too weak) live as C arrays in the searcher and are rebuilt from the **solver** tree:

- `utils/build-666-daisy-cost-matrix.py`
- `utils/build-777-UD-inner-centers-oblique-matrix.py`

Do not start those jobs unless asked; they sample long IDA runs.

## Cube classes and reduction

```mermaid
flowchart TD
  subgraph odd [Odd N]
    NNNOdd["N>=9 RubiksCubeNNNOdd"] --> fake777["fake 7x7 orbits"]
    fake777 --> R555["reduce to 5x5"]
    C777["7x7 RubiksCube777"] --> R555
    C555["5x5 RubiksCube555"] --> R333["reduce to 3x3"]
    R555 --> C555
  end
  subgraph even [Even N]
    NNNEven["N>=8 RubiksCubeNNNEven"] --> fake666["fake 6x6 plus-sign"]
    fake666 --> oddNminus1["RubiksCubeNNNOdd N-1"]
    C666["6x6 RubiksCube666"] --> C555
    C444["4x4 RubiksCube444"] --> R333
  end
  R333 --> Kociemba["kociemba 3x3"]
```

| Size | Class | Reduce to | Notes |
| --- | --- | --- | --- |
| 2 | `RubiksCube222` | solved | Tiny tables |
| 3 | `RubiksCube333` | solved | kociemba |
| 4 | `RubiksCube444` | 3x3 | Combined ranked-cost C IDA for phases 1 and 2 |
| 5 | `RubiksCube555` | 3x3 | One ULF center stage, then phases 3–6 orient wings, pair edges, and solve centers |
| 6 | `RubiksCube666` | 5x5 | Ranked center staging, three 70^5 inner-x-spine daisy tables, then fake-4x4 inside-edge pairing |
| 7 | `RubiksCube777` | 5x5 | Combined LR phase 2, 6-table UD, then phases 7, 8, and 9 |
| even ≥8 | `RubiksCubeNNNEven` | odd N−1 | Plus-sign via fake 6x6, pair inner wings via fake 4x4, then odd solver |
| odd ≥9 | `RubiksCubeNNNOdd` | 5x5 | Fake 7x7 per center orbit/cycle, then 5x5 edges |

Module docstrings on `RubiksCube444.py`, `555`, `666`, `777`, `NNNOdd.py`, `NNNEven.py` are the phase-level source of truth. Update them when you change a pipeline.

### 4x4 combined searches, 5x5 portfolios, and parity

- `--solution-count` is passed from Python when it is not 1. `0` means every solution at the shortest length. C default is 1.
- 4x4 phase 1 is one ranked IDA (``ida_search_444_phase1``) over the full move set. Heuristic is max of the 48-symmetry all-center table, the 51M LR-center table, and the high/low wing table (min over all 2048 even edge mappings). One of ``--orbit0-need-even-w`` / ``--orbit0-need-odd-w`` is required. Last-ply pruning skips a rotate if the next ply cannot meet that parity.
- 4x4 phase 2 is one ranked IDA (``ida_search_444_phase2``). It always passes `--avoid-pll`, so the shortest length it reports is the shortest PLL-free one. When ``consider_solve_333`` is set, `--solution-count 0 --extra-thresholds 2` (`PHASE2_EXTRA_LENGTHS`) is also passed: the C search keeps every PLL-free reduction at the first threshold that has one and at the next two thresholds, in increasing length, and streams them. Each is scored with kociemba until an 18-move (`SOLVE_333_GOOD_ENOUGH`) 3x3x3 appears or ``PHASE2_SOLUTIONS_TO_EVALUATE`` (200) distinct 3x3x3 states have been scored, so the Python side stops the process early. Reductions that differ only by commuting moves reach the same 3x3x3 (the README cube's 32 shortest reductions give 3 states), so each state is scored once and repeats do not count toward the 200. The 3x3x3 length is the number of moves kociemba returns (it used to be reported 1 too low). A phase 2 one or two moves longer can pay for itself because kociemba returns the first solution it finds (about 20.65 moves on random cubes), so a larger pool of distinct 3x3x3 states has a better best. On the first 40 cubes of `utils/10k-444-cubes.json` (same phase 1 for each), the mean total was 46.35 moves with no extra lengths (200 states, 1.05 s per phase 2 plus scoring, worst 7.9 s), 45.62 with 2 extra lengths and 50 states (3.65 s, worst 13.3 s), 45.45 with 2 extra and 200 (5.51 s, worst 16.6 s; 24 cubes shorter, none longer), and 45.42 with 4 extra and 200 or 2 extra and 1000 (5.9 s). Most of the added time is the kociemba process per state. The fake 4x4 used to pair a 6x6/even inside orbit (`consider_solve_333=False`) uses `--avoid-pll` with the C default solution count of 1, so the search stops at its first PLL-free reduction.
- `avoid_oll` on a lookup object becomes `--orbit0-need-odd-w` / `--orbit0-need-even-w` (and orbit1 when used). Last-ply pruning in C skips a rotate if the next ply cannot meet that parity.
- 6x6: phase 1 (`--stage-inner-x`) stages all 24 inner x-centers. They move like 4x4 centers, so the 4x4 48-symmetry all-center table is the exact cost; the 6x6 UD inner-x C(24,8) table, read for each axis, is an in-cache filter in front of it. Every move is legal, every shortest solution is kept, and phase 1 owns **orbit1** OLL (the shortest staged-to-staged orbit-1 flip is 7 moves, which is the parity floor). Phase 2 (`--stage-lr-centers`) ranks the distinct endings (about 2,300 on average) by its initial heuristic, keeps the best `PHASE2_ROOT_CAP_666` (128), and searches them in one process, returning up to 32 shortest solutions of the first root that solves (on 60 cubes with 8 roots, 64 saves 0.03 more phase-3 moves on average and 128 saves 0.13, for about 0.5–1 s more per cube). The heuristic is only a lower bound, so a wider root pool finds shorter phase-2 solutions. On the same 60 cubes, phase-2 plus phase-3 center moves were 35.35 with 8 roots, 35.13 with 32, 34.98 with 128, 35.00 with 512, and 34.98 with all of them. Phase 2 took 4.1, 3.1, 3.8, 4.9 and 7.0 s per cube (the worst cube took 46 s with all roots). More roots can be faster, because a shorter root skips a full pass at the next threshold. It forbids every 3Xw quarter and moves the LR obliques and outer x-centers onto L/R. Its cost is the max of a C(24,8) outer-x table built at startup and the joint left × right oblique table: the 16 LR-axis symmetries reduce C(24,8)^2 to 33,916,035,311 cells, stored as depth mod 3 in two bits (8.5 GB, `make 666-lr-oblique-pair` in lookup-tables, about 34 GB of RAM and 3 hours to build). The search carries each node's exact pair depth and decodes a child's from it. Ranked phase 3 stages UD from every distinct phase-2 ending and owns **orbit0**. Phase 4 uses three 70^5 tables; each combines all three inner-x orbits with both obliques from one axis.
- 6x6 low-memory phases: `use_lr_oblique_pair_table()` (called once from `lt_init`) picks phases 1–2. If `MemAvailable` is below `LR_OBLIQUE_PAIR_RAM_BYTES_666` (10 GB), the pair table cannot stay in RAM and the low-memory phases run. Otherwise a present table is used. A missing table stops the solve with `make 666-lr-oblique-pair` when `MemAvailable` is at least `LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666` (36 GB), and otherwise (or when RAM is unknown) falls back. The low-memory phase 1 (`--stage-lr-inner-x`) keeps every shortest LR inner-x staging. Phase 2 (`--stage-ud-inner-x-pair-lr-obliques`, 3Uw/3Dw/3Fw/3Bw quarters forbidden) searches the best `LOW_MEMORY_PHASE2_ROOT_CAP_666` (8) distinct endings, more LR oblique pairs first on ties, with the max of the UD inner-x table, the depth-3 LR bar hash (`--lr-bar-cost`), and the even/odd orbit-1 tables, and owns **orbit1**. A fake 5x5 (`LR_centers_solutions_via_555`) then returns 64 LR stagings, and the same `stage_LR_and_UD_centers` portfolio runs ranked phase 3 from them. Those tables come from `make 666-tables`.
- 7x7 phase 1 stages LR inner centers through a fake 5x5x5, then keeps the shortest solution with the most LR oblique pairs. Phase 2 uses `ida_search_777_centers_stage` (UD inner t/x plus LR obliques). Daisy forbids wide quarters, so it **cannot** flip OLL. Fix parity while staging.
- Native 5x5 phase 1 is one ranked IDA (`ida_search_555_centers_stage`). It recolors D to U, R to L, and B to F. Python passes `--lr-joint-cost lookup-tables/lookup-table-5x5x5-step13-LR-t-x-centers-joint.sym-nibble.bin` and the bound is the max of its L, U, and F axis lookups. A 0 from the table counts as 0 only when the centers are actually staged (otherwise 1), so a sparse test table stays admissible. That table (17 GB to load) comes from `make 555-lr-joint` in lookup-tables (about 36 GB of RAM to build), not from `make 555-tables`. `use_joint_centers_stage()` decides: if `/proc/meminfo` `MemAvailable` is below `PHASE12_LR_JOINT_RAM_BYTES` (19 GB), the solve stages LR then FB even when the table is present; otherwise a present table is used. When it is missing: if `MemAvailable` is at least `PHASE12_LR_JOINT_BUILD_RAM_BYTES` (36 GB), the solve exits 1 and `download_file_if_needed()` names that target; otherwise (or when RAM is unknown) `stage_centers_LR_then_FB()` runs the old portfolio: 64 optimal LR stagings from `ida_search_555_phase1`, then `ida_search_555_phase2` from every distinct endpoint, keeping the shortest pair, with phase 2 owning orbit-0 OLL. The searcher keeps each state as one 24-bit mask per FLU symbol for t and x (`struct centers`) and applies moves with `lr_joint_555.h`'s chunk tables. The joint table is mapped without `MAP_POPULATE` (`ida_map_cost_file_random`): at startup `mincore` finds the pages that are not in the page cache and `pread` reads them sequentially, because random 4 KB faults from disk run several times slower. Every 5x5 move is legal, and the search owns orbit-0 OLL. `stage_centers_joint` first runs with `--solution-count 1`. Only when that shortest phase 1 is at most `PHASE1_PORTFOLIO_MAX_MOVES` (16) moves does it rerun with `--solution-count PHASE1_SOLUTION_COUNT` (16), so the search stops at the first 16 shortest solutions (all of them when fewer exist). Longer phase 1s apply their single solution, because collecting 16 at 17+ moves is exponentially costlier (one 17-move cube took 101 s at threshold 17 for 16 solutions vs 11 s for one). `_best_phase1_ending` applies the ending with the cheapest phase 3: shortest phase-3 length first, then the best phase-4 lower bound among its even endpoints. On 20 cubes the best phase 3 over the first N endings averaged 8.40 moves for N=1, 7.90 for N=4, 7.55 for N=16, and 7.45 for every shortest solution; the cost is time, because collecting solutions means finishing the shortest-depth pass instead of stopping at the first. Through `reduce_333` on 12 cubes (README cube plus 11, with `PHASE1_PORTFOLIO_MAX_MOVES` = 16), the gated search took 54.25 against 54.83 moves for N=1 (phase 3 was 7.58 against 8.42, phases 4+5+6 were 0.25 longer), and the median time rose from 8.0 s to 36.7 s (worst 14.5 s to 47.4 s). Per cube, 5 got shorter by 1 to 3 moves, 5 were unchanged, and 2 got 1 longer. All 12 cubes have a 16-move or shorter phase 1, so the gate enumerated on every one of them; at 15 it would have skipped the 16-move phase 1s. `ida_search_555_phase1` and `ida_search_555_phase2` stay for the LR-only and FB-only staging that 6x6, 7x7, and NNNOdd still call. Phase 3 (`ida_search_555_phase3`) orients wings and midges while shrinking LR centers to 1-of-432, using a 70² LR table, a C(24,12) outer-EO table, and a 12-bit inner-EO table; `eo_edges` ranks all 2048 even mappings in one search. `reduce_333` ranks every shortest phase-3 endpoint by its phase-4 table lower bound and carries the best `PHASE3_ENDPOINT_CAP` (30) into phases 4+5+6. Phase 4 (`ida_search_555_phase4`) searches all 495 four-edge choices together against the C(12,4)³ table and returns every choice solved in fewer than three moves. Phase 5 (`ida_search_555_phase5`) searches the surviving roots against one 70⁴ center table and two 70²×1680×70 FB-center/edge/midge tables, returning up to 500 minimum-threshold solutions for phase 6. Phase 6 (`ida_search_555_phase6`) takes the max of the 812,851,200-state shared-parity edge cost and the 176,400-state grouped-center cost. The cheapest phase 3+4+5 prefix is kept for each root, and roots are searched one prefix-length group at a time. Later groups pass ``--max-ida-threshold`` of one less than the incumbent total minus their prefix length, so only a strictly shorter total is kept. A top-level 5x5x5 (`reduce_333()`, default `consider_solve_333=True`) also counts its 3x3x3 solve. So does the fake 5x5x5 that pairs a larger cube's last wing orbit (`group_edges` in `RubiksCubeNNNEvenEdges` and `RubiksCubeNNNOddEdges` passes `consider_solve_333` for the last orbit only), because its corners, centers and paired edges are the larger cube's, so its 3x3x3 is the one that cube solves. Earlier orbits skip it, because later orbits still change the 3x3x3. An 8x8 and larger even cube pairs its outer wings inside the fake `RubiksCubeNNNOdd` of size N-1 that `RubiksCubeNNNEven.reduce_555` solves, so the last orbit there is the one scored. On the cubes in `utils/test-cubes.json`, full solves averaged 128.7 moves with it against 130.2 without on the 10 6x6 cubes (all 10 shorter; outer-wing pairing took 2.2 s against 1.2 s), and 295.4 against 298.2 on the 5 8x8 cubes (every cube shorter, about 10 s per solve either way). Pairing the same reduced 7x7s both ways gave 178.9 against 179.9 on the 10 7x7 cubes (6 shorter, none longer; edge pairing took 3.1 s against 1.1 s), and 353.50 against 353.75 on the first 4 9x9 cubes (1 shorter). `_phase6_candidates` keeps every phase-6 solution (`--solution-count 0 --find-extra --extra-thresholds N`, so the C search keeps going N thresholds past its first solution) of each prefix group that is within `PHASE6_EXTRA_MOVES` of the best phases 3-6 total. `_choose_by_3x3x3` applies each candidate to its post-EO cube, rotates to U and F as `solve()` does, and runs kociemba once per distinct string (at most `PHASE6_SOLUTIONS_TO_EVALUATE` = 200). The lowest phases 3-6 plus 3x3x3 total wins, and a candidate kociemba cannot solve is skipped. `PHASE6_EXTRA_MOVES` is 1. On the first 20 cubes of `utils/10k-555-cubes.json`, full solves averaged 76.55 moves with 2 endpoints and no 3x3x3 choice. With 30 endpoints they averaged 74.50 with slack 0 (phases 3-6 took 1.2 s), 73.70 with slack 1 (3.9 s, at most 14 s), and 73.50 with slack 2 (18 s, at most 98 s). Without the 3x3x3 choice, 30 endpoints instead of 2 cut phases 1-6 from 55.70 to 54.70 moves for 0.5 s more. Only the first prefix per phase-6 rank is kept, so this scores a subset of all candidates. There is no separate 5x5 "solve staged centers" IDA; 6x6/7x7 daisy-solve remaining centers after they reuse `ida_search_555_phase1` / `ida_search_555_phase2` (including phase 1's t-center-only mode).

### 7x7 and NNNOdd centers

```mermaid
flowchart LR
  subgraph lr [LR staging]
    LRfull["full mapping: 7x7 stage_LR_centers"]
    LRpair["partial: --obliques-only"]
    LRt["last dummy cycle: pair + 5x5 t-centers"]
  end
  subgraph ud [UD staging]
    UDfull["full mapping: group inner UD if needed, then 5s admissible phase 5, 6s matrix, else oblique stage + 5x5 phase 2"]
    UDpair["partial: 3-table --obliques-only"]
    UDt["last dummy cycle: inner UD if needed + 3-table search"]
  end
  subgraph sol [Solve]
    native["phase 7, phase 8, then phase 9 --native-only"]
  end
  LRfull --> UDfull
  LRpair --> UDpair
  LRt --> UDt
  UDfull --> native
  UDpair --> native
  UDt --> native
```

Dispatch is `RubiksCubeNNNOdd.stage_or_solve_inside_777`. Outer-x of the fake 7x7 are real only when `(orbit == 0 and cycle == 0)` or `(orbit == max and cycle == max)`.

| Slice | LR | UD |
| --- | --- | --- |
| Full mapping | Inherit 7x7 phase 1–3 (inner LR 5x5, combined phase 2, outer LR 5x5) | `group_inside_UD_centers()` (no-op if already staged) + the 7x7 phase-5 cascade |
| Intermediate cycle | `ida_search_777_centers_stage --obliques-only` (unpaired-count heuristic, no tables) | 3 ranked oblique tables, **no** outer-x |
| Last dummy cycle | Pair obliques, then fake-5x5 `lt_LR_t_centers_stage_ida` | Same 3-table search (middle obliques **are** outer t-centers) |

The native 7x7 center pipeline keeps the 16 best phase-1 roots after the phase-2 heuristic ranking. Phase 2 scales its matrix cost by 1.05 for 25 seconds, then by 1.10. Phase 3 collects up to 8 distinct phase-5 endings; its C dedup key is the folded UFBD oblique/outer-x state plus orbit-0 parity. Phase 5 is the six-table UD oblique and outer-x search: 5 seconds admissible, then 6 seconds with the pair-cost matrix. If both time out, phase 5 stages UD obliques with the three oblique tables and phase 6 replays 5x5 phase 2 on the outside centers, using this cube's orbit-0 parity. Phases 7 and 8 each collect up to 16 distinct downstream center states. Phase 7's unpaired multiplier defaults to 0.40. Phase 8's unpaired multiplier defaults to 0.20, and its cost multiplier remains 1.2.

NNNOdd center **solve** runs phase 7, then phase 8, on every cycle, then phase 9 with `native_only=True` on the last cycle of each orbit. Phase 8 solves the UD/FB inners and pairs the UD/FB bars, keeping LR. Its cost is the max of the two `PHASE8_PAIRED_TABLES_777` files and the two `PHASE8_INNER_OBLIQUE_TABLES_777` files, scaled by `--multiplier 1.2`. Each file is 70^5 with 70 paired-bar goals. Phase 9 daisy-solves with no 3-wide move. It costs the max of the eight `PHASE9_TABLES_777` files, built for that smaller move set, with no multiplier. Phase 7 defaults to unpaired multiplier 0.40 (0.25 is the admissible lower bound). Phase 8 defaults to unpaired multiplier 0.20 (0.125 is the admissible lower bound). The C daisy blanks outer-x to `.`, so dummy painted outer-x do not constrain the search.

Walk orbits **inside-out**. On 9x9, inner-orbit `w` rewrites as `3w` and would smash an already-solved outer ring.

Do not:

- Run the 6-table UD search on dummy outer-x (placeholders are painted as the face color).
- Collapse LR t-center staging into `--obliques-only` (LR t-centers are not LR obliques).
- Let phase 9 accept the swapped daisy orientation on NNNOdd rings.
- Interleave LR and UD per orbit (tried; keep all-LR then all-UD then all-solve).

Optional leftover: partial LR/UD searches do not pass `--orbit0-need-*`. Staging OLL on those rings can dump parity onto the matching wings.

## Table file types the solver reads

| Suffix | Typical consumer |
| --- | --- |
| `.cost-only.bin` | Ranked C mmap |
| `.cost-only.bin.json` | Builder metadata (rank groups, universe size) |
| `.sym-nibble.bin` | Joint LR t+x table (`lookup-table-5x5x5-step13-LR-t-x-centers-joint.sym-nibble.bin`): one nibble per cell, depth + 1, 0 unseen. 17,259,665,693 bytes. Built by `make 555-lr-joint` in lookup-tables; read by `ida_search_555_centers_stage --lr-joint-cost` |
Python ranked drivers (`LookupTableIDA777UDObliquesOuterXStage`, daisy, 6x6 daisy, NNNOdd pairing) `Popen` the C binary with `--kociemba` plus `--*-cost FILE` flags.

## Adding or changing a ranked phase

1. Builder class + Makefile target in **lookup-tables** (user must ask before a real build).
2. C searcher: legal moves, rank function, mmap size, last-ply OLL if the phase can still flip an orbit.
3. Python: pass the table path to `download_file_if_needed()`, set `avoid_oll` if needed, and comment the cube module docstring. `make NNN-tables` builds that file; a solve does not.
4. Unit test that can run on sparse temp tables (see existing `tests/test_ida_search_*`).
5. Rebuild the binary; run the focused test with `PYTHONPATH=.`.

## Pitfalls

- CWD must be the solver root. Table builds and `./ida_search_*` both use paths relative to it.
- `make clean` deletes searcher binaries; tests then skip or fail.
- Lookup-table **builders** import `rubikscubennnsolver`; keep rotate tables and square-index tuples in sync across repos.
