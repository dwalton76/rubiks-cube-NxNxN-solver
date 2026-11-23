# standard libraries
import subprocess
import unittest
from pathlib import Path

# rubiks cube libraries
from rubikscubennnsolver.RubiksCube444 import PHASE2_CENTERS_TABLE_444, RubiksCube444, solved_444

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "ida_search_444_phase2"
EDGE_TABLE = ROOT / "lookup-tables" / "lookup-table-4x4x4-step33-all-edges-paired.cost-only.bin"
CENTER_TABLE = ROOT / PHASE2_CENTERS_TABLE_444
PLACEHOLDER = "/dev/null"
# a phase-1 staged cube that phase 2 can reduce
REDUCTION_STATE = "DLLUUUUULUURUDDBDFFRLLLDURRBLLBLFBRRFBBDFFFRLUFBFLDDFDDFDDDUFDUU" "FRBLLRRRBLLURBLDBBDRFFFURBBRBBRU"


@unittest.skipUnless(BINARY.is_file(), "ida_search_444_phase2 has not been built")
class Phase2Search444Test(unittest.TestCase):
    def setUp(self):
        self.cube = RubiksCube444(solved_444, "URFDLB")

    def command(self, *extra, edge=PLACEHOLDER, centers=PLACEHOLDER):
        return [
            str(BINARY),
            "--kociemba",
            self.cube.get_kociemba_string(True),
            "--edge-pairing-cost",
            str(edge),
            "--center-cost",
            str(centers),
            *extra,
        ]

    def test_missing_tables_print_usage(self):
        result = subprocess.run(
            [str(BINARY), "--kociemba", self.cube.get_kociemba_string(True)], capture_output=True, text=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("usage:", result.stdout)

    def test_invalid_argument_is_rejected(self):
        result = subprocess.run(self.command("--ud-cost", PLACEHOLDER), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid argument --ud-cost", result.stderr)

    @unittest.skipUnless(EDGE_TABLE.is_file() and CENTER_TABLE.is_file(), "phase 2 tables are not present")
    def test_solved_cube_is_a_zero_move_goal(self):
        result = subprocess.run(
            self.command(
                "--max-ida-threshold",
                "0",
                edge=EDGE_TABLE,
                centers=CENTER_TABLE,
            ),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("SOLUTION (0 steps)", result.stdout)

    @unittest.skipUnless(EDGE_TABLE.is_file() and CENTER_TABLE.is_file(), "phase 2 tables are not present")
    def test_print_rank_on_solved_cube(self):
        result = subprocess.run(
            self.command("--print-rank", "--max-ida-threshold", "0", edge=EDGE_TABLE, centers=CENTER_TABLE),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("EDGE_PAIRING_RANK 0", result.stdout)
        self.assertIn("CENTER_EXACT_COST 0", result.stdout)
        self.assertIn("HEURISTIC 0", result.stdout)

    def search(self, *extra):
        """Run the searcher on a staged cube and return (cube, every SOLUTION line as a tuple of moves)."""
        cube = RubiksCube444(REDUCTION_STATE, "URFDLB")
        result = subprocess.run(
            [
                str(BINARY),
                "--kociemba",
                cube.get_kociemba_string(True),
                "--edge-pairing-cost",
                str(EDGE_TABLE),
                "--center-cost",
                str(CENTER_TABLE),
                *extra,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        solutions = [
            tuple(line.split(":", 1)[1].split()) for line in result.stdout.splitlines() if line.startswith("SOLUTION")
        ]
        return cube, solutions

    @unittest.skipUnless(EDGE_TABLE.is_file() and CENTER_TABLE.is_file(), "phase 2 tables are not present")
    def test_avoid_pll_returns_first_pll_free_reduction(self):
        cube, solutions = self.search("--avoid-pll")

        self.assertEqual(len(solutions), 1)
        for step in solutions[0]:
            cube.rotate(step)
        self.assertTrue(cube.reduced_to_333())
        self.assertFalse(cube.edge_solution_leads_to_pll_parity())

    @unittest.skipUnless(EDGE_TABLE.is_file() and CENTER_TABLE.is_file(), "phase 2 tables are not present")
    def test_solution_count_zero_returns_every_pll_free_reduction_at_the_shortest_length(self):
        _cube, first = self.search("--avoid-pll")
        cube, every = self.search("--avoid-pll", "--solution-count", "0")

        self.assertEqual({len(solution) for solution in every}, {len(first[0])})
        self.assertEqual(len(set(every)), len(every))
        self.assertIn(first[0], every)
        original_state = cube.state[:]
        for solution in every:
            cube.state = original_state[:]
            for step in solution:
                cube.rotate(step)
            self.assertTrue(cube.reduced_to_333(), solution)
            self.assertFalse(cube.edge_solution_leads_to_pll_parity(), solution)

    @unittest.skipUnless(EDGE_TABLE.is_file() and CENTER_TABLE.is_file(), "phase 2 tables are not present")
    def test_extra_thresholds_also_returns_the_reductions_of_longer_lengths(self):
        _cube, shortest = self.search("--avoid-pll", "--solution-count", "0")
        length = len(shortest[0])

        # the longer length has a great many reductions, so stop reading once some have arrived
        cube = RubiksCube444(REDUCTION_STATE, "URFDLB")
        longer = []
        with subprocess.Popen(
            [
                str(BINARY),
                "--kociemba",
                cube.get_kociemba_string(True),
                "--edge-pairing-cost",
                str(EDGE_TABLE),
                "--center-cost",
                str(CENTER_TABLE),
                "--avoid-pll",
                "--solution-count",
                "0",
                "--extra-thresholds",
                "1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as proc:
            for line in proc.stdout:
                if line.startswith("SOLUTION"):
                    longer.append(tuple(line.split(":", 1)[1].split()))
                    if len(longer[-1]) > length and len(longer) >= len(shortest) + 50:
                        break
            proc.terminate()
            proc.wait()

        self.assertEqual(len(set(longer)), len(longer))
        self.assertEqual({len(solution) for solution in longer}, {length, length + 1})
        # the lengths come in increasing order and the shortest ones are the same set as without the flag
        lengths = [len(solution) for solution in longer]
        self.assertEqual(lengths, sorted(lengths))
        self.assertEqual({solution for solution in longer if len(solution) == length}, set(shortest))
        original_state = cube.state[:]
        for solution in longer:
            cube.state = original_state[:]
            for step in solution:
                cube.rotate(step)
            self.assertTrue(cube.reduced_to_333(), solution)
            self.assertFalse(cube.edge_solution_leads_to_pll_parity(), solution)


if __name__ == "__main__":
    unittest.main()
