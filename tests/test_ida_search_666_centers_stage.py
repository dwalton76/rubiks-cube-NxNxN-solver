# standard libraries
import math
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

# rubiks cube libraries
from rubikscubennnsolver.RubiksCube666 import (
    INNER_X_ALL_CENTERS_INDEX_666,
    INNER_X_ALL_CENTERS_TABLE_666,
    LR_BAR_TABLE_666,
    LR_INNER_X_STAGE_TABLE_666,
    LR_OBLIQUE_PAIR_TABLE_666,
    RubiksCube666,
    UD_INNER_X_ORBIT1_EVEN_TABLE_666,
    UD_INNER_X_ORBIT1_ODD_TABLE_666,
    UD_INNER_X_STAGE_TABLE_666,
    UFBD_left_oblique_edges_666,
    UFBD_outer_x_centers_666,
    UFBD_right_oblique_edges_666,
    moves_666,
    solved_666,
)

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "ida_search_666_centers_stage"
GROUP_UNIVERSE = math.comb(16, 8)
PRODUCT_UNIVERSE = GROUP_UNIVERSE * GROUP_UNIVERSE
INNER_X_TABLES = tuple(
    ROOT / path for path in (INNER_X_ALL_CENTERS_TABLE_666, INNER_X_ALL_CENTERS_INDEX_666, UD_INNER_X_STAGE_TABLE_666)
)
LR_OBLIQUE_PAIR = ROOT / LR_OBLIQUE_PAIR_TABLE_666
UD_INNER_X = ROOT / UD_INNER_X_STAGE_TABLE_666
UD_INNER_X_EVEN = ROOT / UD_INNER_X_ORBIT1_EVEN_TABLE_666
UD_INNER_X_ODD = ROOT / UD_INNER_X_ORBIT1_ODD_TABLE_666
LR_INNER_X = ROOT / LR_INNER_X_STAGE_TABLE_666
LR_BAR = ROOT / LR_BAR_TABLE_666

# lookup-table-6x6x6-phase2-LR-oblique-pair.sym-mod3.bin: a 4096-byte header, then 2 bits per cell
LR_OBLIQUE_PAIR_CLASSES = 92247
LR_OBLIQUE_PAIR_CELLS = 33916035311
LR_OBLIQUE_PAIR_BYTES = 4096 + (LR_OBLIQUE_PAIR_CELLS + 3) // 4

ORBIT_SQUARES = {
    "outer": UFBD_outer_x_centers_666,
    "left": UFBD_left_oblique_edges_666,
    "right": UFBD_right_oblique_edges_666,
}

# Label, CLI flag, and the two orbits in ranked-table order.
TABLES = (
    ("LROB", "--left-right-oblique-cost", ("left", "right"), True),
    ("LOOX", "--left-oblique-outer-x-cost", ("left", "outer"), True),
    ("ROOX", "--right-oblique-outer-x-cost", ("right", "outer"), True),
)
REQUIRED_LABELS = tuple(label for label, _, _, required in TABLES if required)

ILLEGAL_MOVES = frozenset(
    (
        "3Uw",
        "3Uw'",
        "3Dw",
        "3Dw'",
        "3Fw",
        "3Fw'",
        "3Lw",
        "3Lw'",
        "3Rw",
        "3Rw'",
        "3Bw",
        "3Bw'",
        "Uw",
        "Uw'",
        "Dw",
        "Dw'",
        "Fw",
        "Fw'",
        "Bw",
        "Bw'",
        "L",
        "L'",
        "L2",
        "R",
        "R'",
        "R2",
    )
)
PHASE2_ILLEGAL_MOVES = frozenset(
    (
        "3Uw",
        "3Uw'",
        "3Dw",
        "3Dw'",
        "3Fw",
        "3Fw'",
        "3Lw",
        "3Lw'",
        "3Rw",
        "3Rw'",
        "3Bw",
        "3Bw'",
    )
)

# The low-memory phase 2 keeps the 3Lw/3Rw quarter turns, which flip orbit-1 parity.
LOW_MEMORY_PHASE2_ILLEGAL_MOVES = PHASE2_ILLEGAL_MOVES - {"3Lw", "3Lw'", "3Rw", "3Rw'"}


def combination_rank(state):
    """Rank eight U values in the same lexicographic order as .state_index."""
    rank = 0
    u_remaining = 8
    for position, value in enumerate(state):
        positions_after = 15 - position
        if value in ("U", "D"):
            u_remaining -= 1
        elif u_remaining:
            rank += math.comb(positions_after, u_remaining - 1)
    if u_remaining:
        raise ValueError(f"expected eight UD stickers, found {8 - u_remaining}")
    return rank


def orbit_ranks(cube):
    return {
        orbit: combination_rank([cube.state[index] for index in squares]) for orbit, squares in ORBIT_SQUARES.items()
    }


def table_rank(ranks, orbits):
    first, second = orbits
    return ranks[first] * GROUP_UNIVERSE + ranks[second]


def encoded_cost_for(label, rank):
    """A per-table cost so that max() has a single unambiguous winner to find."""
    return rank % (5 + REQUIRED_LABELS.index(label) if label in REQUIRED_LABELS else 7) + 1


def make_sparse_table(path, entries):
    with open(path, "wb") as table:
        table.truncate(PRODUCT_UNIVERSE)
        for rank, encoded_cost in entries.items():
            table.seek(rank)
            table.write(bytes((encoded_cost,)))


def parse_ranks(stdout):
    """Turn the whitespace-delimited KEY VALUE pairs of --print-ranks into a dict."""
    for line in stdout.splitlines():
        if line.startswith("OUTER_RANK "):
            tokens = line.split()
            return {tokens[index]: int(tokens[index + 1]) for index in range(0, len(tokens), 2)}
    raise AssertionError(f"no --print-ranks line in:\n{stdout}")


@unittest.skipUnless(BINARY.is_file(), "ida_search_666_centers_stage has not been built")
class RankedCentersStage666Test(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.paths = {label: Path(self.tempdir.name) / f"{label.lower()}.cost-only.bin" for label, _, _, _ in TABLES}
        self.solved = RubiksCube666(solved_666, "URFDLB")

    def tearDown(self):
        self.tempdir.cleanup()

    def command(self, cube, *extra, labels=REQUIRED_LABELS):
        cmd = [str(BINARY), "--kociemba", cube.get_kociemba_string(True)]
        for label, flag, _, _ in TABLES:
            if label in labels:
                cmd.extend((flag, str(self.paths[label])))
        cmd.extend(extra)
        return tuple(cmd)

    def write_tables(self, cubes, labels=REQUIRED_LABELS):
        """Give every table an entry for each cube state the test will visit."""
        for label, _, orbits, _ in TABLES:
            if label not in labels:
                continue
            entries = {}
            for cube in cubes:
                rank = table_rank(orbit_ranks(cube), orbits)
                entries[rank] = encoded_cost_for(label, rank)
            make_sparse_table(self.paths[label], entries)
            self.assertEqual(self.paths[label].stat().st_size, PRODUCT_UNIVERSE)

    def run_rank(self, cube, *extra, labels=REQUIRED_LABELS):
        result = subprocess.run(
            self.command(cube, *extra, "--print-ranks", labels=labels), capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return parse_ranks(result.stdout)

    def cubes_for_every_legal_move(self):
        legal_moves = [move for move in moves_666 if move not in ILLEGAL_MOVES]
        cubes = [self.solved]
        for move in legal_moves:
            cube = RubiksCube666(solved_666, "URFDLB")
            cube.rotate(move)
            cubes.append(cube)
        return legal_moves, cubes

    def test_product_rank_and_encoded_cost_contract_for_every_legal_move(self):
        legal_moves, cubes = self.cubes_for_every_legal_move()
        self.write_tables(cubes)

        for move, cube in zip((None, *legal_moves), cubes):
            with self.subTest(move=move):
                actual = self.run_rank(self.solved, *(("--apply-move", move) if move else ()))
                ranks = orbit_ranks(cube)
                expected = {
                    "OUTER_RANK": ranks["outer"],
                    "LEFT_RANK": ranks["left"],
                    "RIGHT_RANK": ranks["right"],
                }
                costs = []
                for label, _, orbits, _ in TABLES:
                    rank = table_rank(ranks, orbits)
                    cost = encoded_cost_for(label, rank) - 1
                    costs.append(cost)
                    expected[f"{label}_RANK"] = rank
                    expected[f"{label}_COST"] = cost
                expected["COST"] = max(costs)

                self.assertEqual(actual, expected)

    def test_heuristic_is_the_max_over_the_three_pairings(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        cube.rotate("Lw")
        self.write_tables([cube])

        result = self.run_rank(cube)
        self.assertEqual(result["COST"], max(result[f"{label}_COST"] for label in REQUIRED_LABELS))

    def test_all_three_tables_are_required(self):
        self.write_tables([self.solved], labels=REQUIRED_LABELS)

        printed = self.run_rank(self.solved, labels=REQUIRED_LABELS)
        for label in REQUIRED_LABELS:
            self.assertIn(f"{label}_COST", printed)

        result = subprocess.run(
            self.command(self.solved, "--print-ranks", labels=REQUIRED_LABELS[:1]),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)

    def inner_x_command(self, cube, *extra):
        all_center, all_center_index, inner_x_axis = INNER_X_TABLES
        return [
            str(BINARY),
            "--kociemba",
            cube.get_kociemba_string(True),
            "--stage-inner-x",
            "--all-center-cost",
            str(all_center),
            "--all-center-index",
            str(all_center_index),
            "--inner-x-axis-cost",
            str(inner_x_axis),
            *extra,
        ]

    def run_ok(self, cmd):
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    @unittest.skipUnless(all(path.is_file() for path in INNER_X_TABLES), "phase-1 tables are not present")
    def test_phase_one_scores_the_inner_x_centers_of_all_three_axes(self):
        self.assertIn(
            "ALL_INNER_X_COST 0 UD_AXIS 0 LR_AXIS 0 FB_AXIS 0 COST 0",
            self.run_ok(self.inner_x_command(self.solved, "--print-ranks")),
        )

        scrambled = RubiksCube666(solved_666, "URFDLB")
        scrambled.rotate("3Uw")
        self.assertIn(
            "ALL_INNER_X_COST 1 UD_AXIS 0 LR_AXIS 1 FB_AXIS 1 COST 1",
            self.run_ok(self.inner_x_command(scrambled, "--print-ranks")),
        )

    @unittest.skipUnless(all(path.is_file() for path in INNER_X_TABLES), "phase-1 tables are not present")
    def test_phase_one_allows_every_move_and_owns_orbit1_parity(self):
        output = self.run_ok(self.inner_x_command(self.solved, "--print-legal-moves", "--print-ranks"))
        line = next(line for line in output.splitlines() if line.startswith("LEGAL_MOVES"))
        self.assertEqual(line.split()[1:], list(moves_666))

        output = self.run_ok(self.inner_x_command(self.solved, "--orbit1-need-odd-w"))
        solution = next(line for line in output.splitlines() if line.startswith("SOLUTION")).split(":", 1)[1].split()
        orbit1_quarter_turns = [move for move in solution if move.startswith("3") and not move.endswith("2")]
        self.assertTrue(solution)
        self.assertEqual(len(orbit1_quarter_turns) % 2, 1, solution)
        cube = RubiksCube666(solved_666, "URFDLB")
        for move in solution:
            cube.rotate(move)
        self.assertTrue(cube.inner_x_centers_staged())

    @unittest.skipUnless(all(path.is_file() for path in INNER_X_TABLES), "phase-1 tables are not present")
    def test_phase_one_solution_count_zero_lists_all_shortest_solutions(self):
        scrambled = RubiksCube666(solved_666, "URFDLB")
        scrambled.rotate("3Fw")
        one = self.run_ok(self.inner_x_command(scrambled, "--solution-count", "1"))
        self.assertEqual(sum(line.startswith("SOLUTION") for line in one.splitlines()), 1)

        every = self.run_ok(self.inner_x_command(scrambled, "--solution-count", "0"))
        lines = [line for line in every.splitlines() if line.startswith("SOLUTION")]
        self.assertGreater(len(lines), 1)
        self.assertEqual({line.split("(")[1].split()[0] for line in lines}, {"1"})

    def write_unseen_pair_table(self, path, unseen_cost):
        """A partial table in which every cell is unseen, so every pair cost is unseen_cost."""
        header = struct.pack(
            "<8sIIQII31Q", b"LROP6661", LR_OBLIQUE_PAIR_CLASSES, unseen_cost, LR_OBLIQUE_PAIR_CELLS, 0, 1, *([0] * 31)
        )
        with open(path, "wb") as table:
            table.write(header)
            table.truncate(LR_OBLIQUE_PAIR_BYTES)

    def lr_centers_command(self, cube, table, *extra):
        return [
            str(BINARY),
            "--kociemba",
            cube.get_kociemba_string(True),
            "--stage-lr-centers",
            "--lr-oblique-pair-cost",
            str(table),
            *extra,
        ]

    def test_phase_two_keeps_inner_x_and_reads_the_pair_table_header(self):
        table = Path(self.tempdir.name) / "pair.bin"
        self.write_unseen_pair_table(table, 3)
        output = self.run_ok(self.lr_centers_command(self.solved, table, "--print-legal-moves", "--print-ranks"))
        line = next(line for line in output.splitlines() if line.startswith("LEGAL_MOVES"))
        self.assertEqual(line.split()[1:], [move for move in moves_666 if move not in PHASE2_ILLEGAL_MOVES])
        self.assertIn("LR oblique pair table is partial: unseen cells cost 3", output)
        self.assertIn("LR_OBLIQUE_PAIR_COST 3 OUTER_X_COST 0 COST 3", output)

        moved = RubiksCube666(solved_666, "URFDLB")
        moved.rotate("Uw")
        self.assertIn("OUTER_X_COST 1 ", self.run_ok(self.lr_centers_command(moved, table, "--print-ranks")))

        with open(table, "r+b") as fh:
            fh.truncate(LR_OBLIQUE_PAIR_BYTES - 1)
        result = subprocess.run(self.lr_centers_command(self.solved, table, "--print-ranks"), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(LR_OBLIQUE_PAIR_BYTES).encode(), result.stderr)

        with open(table, "r+b") as fh:
            fh.truncate(LR_OBLIQUE_PAIR_BYTES)
            fh.write(b"NOTATABL")
        result = subprocess.run(self.lr_centers_command(self.solved, table, "--print-ranks"), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"is not a 6x6x6 LR oblique pair table", result.stderr)

    def test_phase_two_needs_its_table_and_only_one_mode(self):
        result = subprocess.run(
            [str(BINARY), "--kociemba", self.solved.get_kociemba_string(True), "--stage-lr-centers"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)

        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-inner-x",
                "--stage-lr-centers",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("select only one center-stage mode", result.stderr)

    @unittest.skipUnless(LR_OBLIQUE_PAIR.is_file(), "LR oblique pair table is not present")
    def test_phase_two_solves_a_short_scramble_optimally(self):
        self.assertIn(
            "LR_OBLIQUE_PAIR_COST 0 OUTER_X_COST 0 COST 0",
            self.run_ok(self.lr_centers_command(self.solved, LR_OBLIQUE_PAIR, "--print-ranks")),
        )
        scrambled = RubiksCube666(solved_666, "URFDLB")
        for move in ("Rw", "U", "Fw2", "3Lw2", "B"):
            scrambled.rotate(move)
        output = self.run_ok(self.lr_centers_command(scrambled, LR_OBLIQUE_PAIR))
        solution = next(line for line in output.splitlines() if line.startswith("SOLUTION")).split(":", 1)[1].split()
        self.assertLessEqual(len(solution), 5)
        for move in solution:
            scrambled.rotate(move)
        self.assertTrue(scrambled.LR_centers_staged())
        self.assertTrue(scrambled.inner_x_centers_staged())

    @unittest.skipUnless(UD_INNER_X.is_file() and LR_BAR.is_file(), "low-memory phase-2 tables are not present")
    def test_low_memory_phase_two_combines_ud_inner_x_and_lr_oblique_pairing(self):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--lr-bar-cost",
                str(LR_BAR),
                "--orbit1-need-even-w",
                "--max-ida-threshold",
                "0",
                "--print-ranks",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("UD_INNER_X_COST 0 LR_BAR_COST 0", result.stdout)

    @unittest.skipUnless(LR_INNER_X.is_file(), "LR inner-x table is not present")
    def test_low_memory_phase_one_stages_lr_inner_x_only(self):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-lr-inner-x",
                "--lr-inner-x-cost",
                str(LR_INNER_X),
                "--max-ida-threshold",
                "0",
                "--print-ranks",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("LR_INNER_X_COST 0 COST 0", result.stdout)

    @unittest.skipUnless(LR_INNER_X.is_file(), "LR inner-x table is not present")
    def test_low_memory_phase_one_solution_count_zero_lists_all_shortest_solutions(self):
        scrambled = RubiksCube666(solved_666, "URFDLB")
        scrambled.rotate("3Fw")
        cmd = [
            str(BINARY),
            "--kociemba",
            scrambled.get_kociemba_string(True),
            "--stage-lr-inner-x",
            "--lr-inner-x-cost",
            str(LR_INNER_X),
        ]
        one = subprocess.run(cmd + ["--solution-count", "1"], capture_output=True, text=True)
        self.assertEqual(one.returncode, 0, one.stdout + one.stderr)
        one_lines = [line for line in one.stdout.splitlines() if line.startswith("SOLUTION")]
        self.assertEqual(len(one_lines), 1)

        all_shortest = subprocess.run(cmd + ["--solution-count", "0"], capture_output=True, text=True)
        self.assertEqual(all_shortest.returncode, 0, all_shortest.stdout + all_shortest.stderr)
        all_lines = [line for line in all_shortest.stdout.splitlines() if line.startswith("SOLUTION")]
        self.assertGreater(len(all_lines), 1)
        lengths = {line.split("(")[1].split()[0] for line in all_lines}
        self.assertEqual(len(lengths), 1)

    @unittest.skipUnless(UD_INNER_X.is_file() and LR_BAR.is_file(), "low-memory phase-2 tables are not present")
    def test_low_memory_phase_two_preserves_lr_inner_x_but_keeps_three_lr_quarters(self):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--lr-bar-cost",
                str(LR_BAR),
                "--print-legal-moves",
                "--print-ranks",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("LEGAL_MOVES"))
        self.assertEqual(line.split()[1:], [move for move in moves_666 if move not in LOW_MEMORY_PHASE2_ILLEGAL_MOVES])
        self.assertIn("3Lw", line.split())
        self.assertIn("3Rw", line.split())

    def _low_memory_phase_two_ranks(self, cube, *extra):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                cube.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--lr-bar-cost",
                str(LR_BAR),
                "--print-ranks",
                *extra,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("UD_INNER_X_COST"))
        tokens = line.split()
        return {tokens[index]: int(tokens[index + 1]) for index in range(0, len(tokens), 2)}, result.stdout

    @unittest.skipUnless(UD_INNER_X.is_file(), "UD inner-x table is not present")
    def test_low_memory_phase_two_requires_lr_bar_table(self):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--max-ida-threshold",
                "0",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)

    def test_shallow_lr_bar_tables_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            bar = Path(directory) / "bars.bin"
            # A matching depth-1 header is still not the depth-3 file the searcher loads.
            header = struct.pack("<8sIIQ" + "Q" * 21, b"LRBAR662", 1, 1, 0, *([0] * 21))
            bar.write_bytes(header + bytes(16))

            result = subprocess.run(
                [
                    str(BINARY),
                    "--kociemba",
                    self.solved.get_kociemba_string(True),
                    "--stage-ud-inner-x-pair-lr-obliques",
                    "--ud-inner-x-cost",
                    str(UD_INNER_X),
                    "--lr-bar-cost",
                    str(bar),
                    "--print-ranks",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("is not an LR bar table", result.stderr)

    @unittest.skipUnless(UD_INNER_X.is_file() and LR_BAR.is_file(), "low-memory phase-2 tables are not present")
    def test_low_memory_phase_two_lr_bar_table_is_max_with_the_center_table(self):
        samples = (
            (0, ()),
            (1, ("Fw", "3Lw")),
            (2, ("Uw", "3Rw'", "Uw2", "F")),
            (3, ("Uw2", "3Rw2", "Bw", "3Rw", "3Dw2", "3Lw")),
            (4, ("D2", "Uw'", "3Rw", "B'", "Dw'", "F'")),
            (5, ("Uw", "3Rw2", "L'", "Dw", "3Lw", "3Rw", "Uw'", "Dw", "3Rw")),
            (5, ("Uw'", "3Rw", "L", "Bw", "Rw", "F'", "L2", "Uw'", "3Rw", "D2", "Uw'", "Fw'")),
        )
        for expected, sequence in samples:
            cube = RubiksCube666(solved_666, "URFDLB")
            for move in sequence:
                cube.rotate(move)
            ranks, output = self._low_memory_phase_two_ranks(
                cube,
                "--lr-bar-cost",
                str(LR_BAR),
                "--bar-lookup-stats",
            )
            self.assertEqual(ranks["LR_BAR_COST"], expected, sequence)
            self.assertEqual(ranks["LR_BAR_SYMMETRY_OK"], 1, sequence)
            self.assertEqual(ranks["COST"], max(ranks["UD_INNER_X_COST"], expected), sequence)
            if expected == 4:
                self.assertIn("cache_hits 1", output)
                self.assertIn("lookahead_hits 1", output)
            elif expected == 5:
                self.assertIn("cache_hits 1", output)
                self.assertIn("lookahead_misses 1", output)

        missed = RubiksCube666(solved_666, "URFDLB")
        for move in samples[-1][1]:
            missed.rotate(move)
        plain, _ = self._low_memory_phase_two_ranks(missed, "--lr-bar-cost", str(LR_BAR))
        self.assertGreater(plain["LR_BAR_COST"], 3)

        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                missed.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--lr-bar-cost",
                str(LR_BAR),
                "--multiplier",
                "1.1",
                "--print-ranks",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot be combined with --multiplier", result.stderr)

    def test_orbit1_cost_files_must_be_passed_together(self):
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                self.solved.get_kociemba_string(True),
                "--stage-ud-inner-x-pair-lr-obliques",
                "--ud-inner-x-cost",
                str(UD_INNER_X),
                "--lr-bar-cost",
                str(LR_BAR),
                "--ud-inner-x-even-cost",
                "even.bin",
                "--print-ranks",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("must be passed together", result.stderr)

    @unittest.skipUnless(
        UD_INNER_X.is_file() and UD_INNER_X_EVEN.is_file() and UD_INNER_X_ODD.is_file(),
        "orbit1 inner-x tables are not present",
    )
    def test_low_memory_phase_two_orbit1_tables_match_the_requirement(self):
        flags = (
            "--ud-inner-x-even-cost",
            str(UD_INNER_X_EVEN),
            "--ud-inner-x-odd-cost",
            str(UD_INNER_X_ODD),
        )
        even, _ = self._low_memory_phase_two_ranks(self.solved, "--orbit1-need-even-w", *flags)
        self.assertEqual(even["ORBIT1_COST"], 0)
        self.assertEqual(even["COST"], 0)

        odd, _ = self._low_memory_phase_two_ranks(self.solved, "--orbit1-need-odd-w", *flags)
        self.assertEqual(odd["UD_INNER_X_COST"], 0)
        self.assertEqual(odd["LR_BAR_COST"], 0)
        self.assertEqual(odd["ORBIT1_COST"], 7)
        self.assertEqual(odd["COST"], 7)

        moved = RubiksCube666(solved_666, "URFDLB")
        moved.rotate("3Lw")
        after, _ = self._low_memory_phase_two_ranks(moved, "--orbit1-need-odd-w", *flags)
        self.assertEqual(after["ORBIT1_COST"], 1)

    def test_zero_byte_is_absent_and_file_size_is_enforced(self):
        self.write_tables([], labels=REQUIRED_LABELS)
        result = subprocess.run(self.command(self.solved, "--print-ranks"), capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        printed = parse_ranks(result.stdout)
        self.assertEqual(printed["LROB_COST"], 255)
        self.assertEqual(printed["LOOX_COST"], 255)
        self.assertEqual(printed["ROOX_COST"], 255)
        self.assertEqual(printed["COST"], 255)

        self.paths["LROB"].write_bytes(b"\1")
        result = subprocess.run(self.command(self.solved, "--print-ranks"), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(PRODUCT_UNIVERSE), result.stderr)

    def test_legal_moves_match_phase_three(self):
        self.write_tables([self.solved])
        result = subprocess.run(
            self.command(self.solved, "--print-legal-moves", "--print-ranks"),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("LEGAL_MOVES"))
        self.assertEqual(line.split()[1:], [move for move in moves_666 if move not in ILLEGAL_MOVES])

    def test_shallow_solution_and_thread_determinism(self):
        scrambled = RubiksCube666(solved_666, "URFDLB")
        scrambled.rotate("Lw")
        for label, _, orbits, required in TABLES:
            if not required:
                continue
            entries = {
                table_rank(orbit_ranks(self.solved), orbits): 1,
                table_rank(orbit_ranks(scrambled), orbits): 2,
            }
            make_sparse_table(self.paths[label], entries)

        solutions = set()
        for threads in ("1", "4"):
            result = subprocess.run(
                self.command(
                    scrambled,
                    "--threads",
                    threads,
                    "--max-ida-threshold",
                    "2",
                    "--orbit0-need-odd-w",
                ),
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            solution = next(line for line in result.stdout.splitlines() if line.startswith("SOLUTION"))
            self.assertRegex(solution, r"\bLw'?\b")
            solutions.add(solution)
            # The summary gets one cost column per loaded table.
            self.assertRegex(result.stdout, r"LROB\s+LOOX\s+ROOX\s+CTG\s+TRU\s+IDX")
        self.assertEqual(len(solutions), 1)

    def test_multiple_starting_states_select_the_shortest_root(self):
        scrambled = RubiksCube666(solved_666, "URFDLB")
        scrambled.rotate("Lw")
        for label, _, orbits, required in TABLES:
            if not required:
                continue
            make_sparse_table(
                self.paths[label],
                {
                    table_rank(orbit_ranks(self.solved), orbits): 1,
                    table_rank(orbit_ranks(scrambled), orbits): 2,
                },
            )

        roots_path = Path(self.tempdir.name) / "roots.txt"
        roots_path.write_text(
            "\n".join(
                (
                    f"11,1,0,{scrambled.get_kociemba_string(True)}",
                    f"22,2,0,{self.solved.get_kociemba_string(True)}",
                )
            )
            + "\n"
        )
        cmd = [str(BINARY), "--kociemba-file", str(roots_path)]
        for label, flag, _, required in TABLES:
            if required:
                cmd.extend((flag, str(self.paths[label])))
        cmd.extend(("--threads", "1", "--max-ida-threshold", "1", "--root-cap", "1"))

        result = subprocess.run(cmd, capture_output=True, text=True)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("keeping 1 of 2 roots after heuristic ranking", result.stdout)
        self.assertIn("ROOT_INDEX 22", result.stdout)
        self.assertIn("SOLUTION (0 steps)", result.stdout)

    def test_orbit_parity_requirements_are_checked_at_goal(self):
        self.write_tables([])
        for label, _, orbits, required in TABLES:
            if required:
                make_sparse_table(self.paths[label], {table_rank(orbit_ranks(self.solved), orbits): 1})

        for orbit in (0, 1):
            with self.subTest(orbit=orbit, parity="even"):
                even = subprocess.run(
                    self.command(
                        self.solved,
                        f"--orbit{orbit}-need-even-w",
                        "--max-ida-threshold",
                        "0",
                    ),
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(even.returncode, 0, even.stdout + even.stderr)
                self.assertIn("SOLUTION (0 steps)", even.stdout)

            with self.subTest(orbit=orbit, parity="odd"):
                odd = subprocess.run(
                    self.command(
                        self.solved,
                        f"--orbit{orbit}-need-odd-w",
                        "--max-ida-threshold",
                        "0",
                    ),
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(odd.returncode, 0)

                # Lw/Rw can flip orbit0, but preserving the staged inner
                # x-centers rules out every orbit1 wide quarter turn, so that
                # request is rejected before the search starts.
                if orbit == 0:
                    self.assertIn("IDA failed", odd.stdout)
                else:
                    self.assertIn("no legal move is an orbit1 wide quarter turn", odd.stderr)

    def test_orbit1_parity_cannot_be_flipped_by_any_legal_move(self):
        self.write_tables([self.solved])
        result = subprocess.run(
            self.command(self.solved, "--print-legal-moves", "--print-ranks"),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("LEGAL_MOVES"))

        orbit1_quarter_turns = [move for move in line.split()[1:] if move.startswith("3") and not move.endswith("2")]
        self.assertEqual(orbit1_quarter_turns, [])


if __name__ == "__main__":
    unittest.main()
