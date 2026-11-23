# standard libraries
import io
import subprocess
import unittest
from unittest.mock import mock_open, patch

# rubiks cube libraries
import rubikscubennnsolver.RubiksCube555 as cube555
import rubikscubennnsolver.RubiksCube666 as cube666
from rubikscubennnsolver.RubiksCube555 import RubiksCube555, solved_555
from rubikscubennnsolver.RubiksCube666 import (
    DAISY_INNER_X_SPINE_TABLES_666,
    RubiksCube666,
    UFBD_outer_x_centers_666,
    solved_666,
)
from rubikscubennnsolver.RubiksCube777 import (
    DAISY_LR_INNER_TABLE_777,
    PHASE56_ADMISSIBLE_CAP,
    PHASE56_MATRIX_CAP,
    PHASE56_PAIR_COST_MATRIX_777,
    PHASE8_INNER_INTERACTION_TABLE_777,
    PHASE8_INNER_OBLIQUE_TABLES_777,
    PHASE8_PAIRED_TABLES_777,
    PHASE9_TABLES_777,
    RubiksCube777,
    UD_OBLIQUE_ONLY_TABLES_777,
    UD_PHASE56_TABLES_777,
    UFBD_inner_t_centers_777,
    UFBD_inner_x_centers_777,
    UFBD_left_oblique_777,
    UFBD_middle_oblique_777,
    UFBD_outer_x_centers_777,
    UFBD_right_oblique_777,
    oblique_edges_777,
    solved_777,
)
from rubikscubennnsolver.RubiksCubeNNNEven import RubiksCubeNNNEven, solved_888
from rubikscubennnsolver.RubiksCubeNNNOdd import RubiksCube777ForNNNOdd, RubiksCubeNNNOdd, solved_999


class CenterStagingTablesTest(unittest.TestCase):
    def test_555_uses_dedicated_ranked_center_staging(self):
        cube = RubiksCube555(solved_555, "URFDLB")
        with (
            patch("rubikscubennnsolver.LookupTable.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube555.download_file_if_needed"),
        ):
            cube.lt_init()

        self.assertEqual(cube.lt_LR_centers_stage.__class__.__name__, "LookupTableIDA555LRCenterStage")
        self.assertEqual(cube.lt_FB_centers_stage.__class__.__name__, "LookupTableIDA555FBCentersStage")
        self.assertEqual(cube.lt_phase3.__class__.__name__, "LookupTableIDA555LRCenterStageEOBothOrbits")
        self.assertEqual(cube.lt_phase4.__class__.__name__, "LookupTable555Phase4")

    def lt_init_666(self, cube, use_pair_table=True):
        with (
            patch("rubikscubennnsolver.LookupTable.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube666.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube666.use_lr_oblique_pair_table", return_value=use_pair_table),
        ):
            cube.lt_init()

    def test_666_stages_inner_x_then_lr_then_ranked_ud(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        self.lt_init_666(cube)

        self.assertEqual(cube.lt_inner_x_centers_stage.__class__.__name__, "LookupTableIDA666InnerXCentersStage")
        self.assertEqual(cube.lt_LR_centers_stage.__class__.__name__, "LookupTableIDA666LRCentersStage")
        self.assertEqual(cube.lt_UD_centers_stage.avoid_oll, 0)
        self.assertEqual(cube.lt_daisy_centers.__class__.__name__, "LookupTableIDA666DaisyCenters")
        self.assertEqual(len(DAISY_INNER_X_SPINE_TABLES_666), 3)
        self.assertIsNone(cube.lt_daisy_centers.multiplier)

    def test_666_phase2_searches_every_distinct_phase1_ending(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        self.lt_init_666(cube)
        captured = {}

        def fake_phase2(roots):
            captured["roots"] = roots
            return roots[1][0], [("Fw",), ("Bw",)]

        with (
            patch.object(cube, "inner_x_centers_staged", side_effect=[False, True]),
            patch.object(cube, "center_solution_leads_to_oll_parity", return_value=[]),
            patch.object(
                cube.lt_inner_x_centers_stage,
                "solutions_via_c",
                return_value=[("Rw",), ("Rw",), ("Lw",)],
            ),
            patch.object(cube.lt_LR_centers_stage, "solutions_via_c", side_effect=fake_phase2),
        ):
            phase2_solutions = cube.stage_inner_x_centers()

        expected_states = []
        for move in ("Lw", "Rw"):
            expected = RubiksCube666(solved_666, "URFDLB")
            expected.rotate(move)
            expected_states.append(expected.get_kociemba_string(True))
        self.assertEqual(captured["roots"], [(0, expected_states[0]), (1, expected_states[1])])
        self.assertEqual(phase2_solutions, [("Fw",), ("Bw",)])
        self.assertEqual(cube.solution[0], "Rw")
        self.assertTrue(any(step.startswith("COMMENT_inner_x_centers_staged_") for step in cube.solution))
        self.assertEqual(cube.get_kociemba_string(True), expected_states[1])

    def test_666_low_memory_stages_lr_inner_x_then_pairs_lr_obliques(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        self.lt_init_666(cube, use_pair_table=False)

        self.assertFalse(hasattr(cube, "lt_inner_x_centers_stage"))
        self.assertFalse(hasattr(cube, "lt_LR_centers_stage"))
        self.assertEqual(
            cube.lt_LR_inner_x_centers_stage.__class__.__name__,
            "LookupTableIDA666LRInnerXCentersStage",
        )
        self.assertEqual(
            cube.lt_UD_inner_x_centers_stage_LR_oblique_pairing.__class__.__name__,
            "LookupTableIDA666UDInnerXCentersStageLRObliquePairing",
        )
        self.assertEqual(cube.lt_UD_centers_stage.avoid_oll, 0)
        self.assertEqual(cube.lt_daisy_centers.__class__.__name__, "LookupTableIDA666DaisyCenters")

    def test_666_low_memory_phase2_searches_every_distinct_phase1_ending(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        self.lt_init_666(cube, use_pair_table=False)
        captured = {}
        finished = {"value": False}

        def phase2_is_done():
            return finished["value"]

        def fake_phase2(roots):
            captured["roots"] = roots
            captured["states"] = [root[1] for root in roots]
            finished["value"] = True
            chosen_index = roots[1][0]
            captured["chosen"] = ("Rw",) if chosen_index == 0 else ("Lw",)
            return chosen_index, ("Fw",)

        with (
            patch.object(cube, "LR_inner_x_centers_staged", return_value=False),
            patch.object(cube, "inner_x_centers_staged", side_effect=phase2_is_done),
            patch.object(cube, "LR_obliques_paired", side_effect=phase2_is_done),
            patch.object(cube, "center_solution_leads_to_oll_parity", return_value=[]),
            patch.object(
                cube.lt_LR_inner_x_centers_stage,
                "solutions_via_c",
                return_value=[("Rw",), ("Rw",), ("Lw",)],
            ),
            patch.object(
                cube.lt_UD_inner_x_centers_stage_LR_oblique_pairing,
                "solution_via_c",
                side_effect=fake_phase2,
            ),
        ):
            cube.stage_inner_x_and_pair_LR_obliques()

        self.assertEqual(len(captured["roots"]), 2)
        self.assertEqual(len(set(captured["states"])), 2)
        self.assertEqual([root[2] for root in captured["roots"]], [frozenset(), frozenset()])
        self.assertGreaterEqual(captured["roots"][0][3], captured["roots"][1][3])
        self.assertEqual(cube.solution[0], captured["chosen"][0])
        self.assertEqual(cube.solution[2], "Fw")
        self.assertTrue(any(step.startswith("COMMENT_LR_inner_x_centers_staged_") for step in cube.solution))
        self.assertTrue(any("LR_oblique_edges_paired_" in step for step in cube.solution))

    def test_666_stage_centers_follows_the_lt_init_choice(self):
        for use_pair_table, expected in (
            (True, ["inner x", ("P2",)]),
            (False, ["inner x and LR obliques", "fake 555", ("F3",)]),
        ):
            with self.subTest(use_pair_table=use_pair_table):
                cube = RubiksCube666(solved_666, "URFDLB")
                self.lt_init_666(cube, use_pair_table)
                events = []
                with (
                    patch.object(cube, "LR_centers_staged", return_value=False),
                    patch.object(
                        cube, "stage_inner_x_centers", side_effect=lambda: events.append("inner x") or [("P2",)]
                    ),
                    patch.object(
                        cube,
                        "stage_inner_x_and_pair_LR_obliques",
                        side_effect=lambda: events.append("inner x and LR obliques"),
                    ),
                    patch.object(
                        cube, "LR_centers_solutions_via_555", side_effect=lambda: events.append("fake 555") or [("F3",)]
                    ),
                    patch.object(
                        cube, "stage_LR_and_UD_centers", side_effect=lambda solutions: events.extend(solutions)
                    ),
                ):
                    cube.stage_centers()
                self.assertEqual(events, expected)

    def test_666_low_memory_phase3_returns_64_fake_555_solutions(self):
        cube = RubiksCube666(solved_666, "URFDLB")

        class FakeLRCentersStage:
            def solutions_via_c(self, solution_count):
                self.solution_count = solution_count
                return [(("A",), ()), (("B",), ())]

        class Fake555:
            lt_LR_centers_stage = FakeLRCentersStage()

        with (
            patch.object(cube, "get_fake_555", return_value=Fake555()),
            patch.object(cube, "populate_fake_555_for_ULFRBD_solve"),
        ):
            self.assertEqual(cube.LR_centers_solutions_via_555(), [("A",), ("B",)])
        self.assertEqual(Fake555.lt_LR_centers_stage.solution_count, 64)

    def test_666_has_no_eo_phase_of_its_own(self):
        """The fake 4x4x4 that pairs the inside wings EOes them along the way."""
        cube = RubiksCube666(solved_666, "URFDLB")
        self.lt_init_666(cube)

        self.assertFalse(hasattr(cube, "lt_EO_inside_wings"))
        self.assertFalse(hasattr(cube, "lt_LR_highlow_edges"))
        self.assertFalse(hasattr(cube, "lt_UD_solve_inner_x_centers_and_oblique_edges"))

    def group_edges_calls(self, cube):
        calls = []
        with (
            patch.object(
                cube,
                "pair_edge_orbit_via_555",
                side_effect=lambda orbit, consider_solve_333: calls.append((orbit, consider_solve_333)),
            ),
            patch.object(cube, "print_cube"),
        ):
            cube.group_edges()
        return calls

    def test_666_outer_wings_are_paired_by_their_3x3x3(self):
        self.assertEqual(self.group_edges_calls(RubiksCube666(solved_666, "URFDLB")), [(0, True)])

    def test_777_pairs_only_its_last_orbit_by_its_3x3x3(self):
        self.assertEqual(self.group_edges_calls(RubiksCube777(solved_777, "URFDLB")), [(1, False), (0, True)])

    def test_999_pairs_only_its_last_orbit_by_its_3x3x3(self):
        self.assertEqual(
            self.group_edges_calls(RubiksCubeNNNOdd(solved_999, "URFDLB")), [(2, False), (1, False), (0, True)]
        )

    def test_even_and_odd_cubes_pass_the_3x3x3_choice_to_the_fake_555(self):
        for cube in (RubiksCube666(solved_666, "URFDLB"), RubiksCube777(solved_777, "URFDLB")):
            with self.subTest(cube=cube.size):
                fake_555 = RubiksCube555(solved_555, "URFDLB")
                with (
                    patch.object(cube, "get_fake_555", return_value=fake_555),
                    patch.object(fake_555, "reduce_333") as reduce_333,
                ):
                    cube.pair_edge_orbit_via_555(0, consider_solve_333=True)
                reduce_333.assert_called_once_with(consider_solve_333=True)

    def test_even_plus_sign_daisy_solves_every_center_orbit(self):
        events = []

        class Fake666:
            def __init__(self):
                self.state = ["x"] * 217
                self.solution = []

            def stage_centers(self):
                events.append("stage")

            def daisy_solve_centers(self):
                events.append("daisy")

        cube = RubiksCubeNNNEven(solved_888, "URFDLB")
        fake_666 = Fake666()
        cube.get_fake_666 = lambda: fake_666

        cube.make_plus_sign()

        self.assertEqual(events, ["stage", "daisy", "stage", "daisy"])

    def test_777_combined_phase_recolors_both_coordinates(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        combined = cube.lt_LR_oblique_edges_UD_inner_centers_stage

        self.assertFalse(hasattr(cube, "stage_UD_inner_centers_in_phase2"))
        self.assertFalse(hasattr(cube, "lt_LR_oblique_edge_pairing"))
        self.assertFalse(hasattr(cube, "lt_UD_oblique_edge_pairing"))
        self.assertEqual(combined.avoid_oll, 1)
        self.assertEqual(
            combined.filename,
            "lookup-tables/lookup-table-7x7x7-step20-UD-inner-centers-stage.cost-only.bin",
        )

        combined.recolor()

        inner_centers = UFBD_inner_t_centers_777 + UFBD_inner_x_centers_777
        for square in inner_centers:
            expected = "U" if square < 50 or square > 245 else "x"
            self.assertEqual(cube.state[square], expected)

        for square in oblique_edges_777:
            expected = "L" if 49 < square < 99 or 147 < square < 197 else "x"
            self.assertEqual(cube.state[square], expected)

    def test_777_phase_one_keeps_the_shortest_solution_with_the_most_lr_pairs(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        self.assertEqual(cube.LR_oblique_pair_count(), 16)

        seen = {}

        def fake_solutions(solution_count):
            seen["solution_count"] = solution_count
            return [(("Uw",), ()), ((), ())]

        cube.lt_init()
        with patch("rubikscubennnsolver.RubiksCube555.download_file_if_needed"):
            cube.get_fake_555()
        with (
            patch.object(cube, "LR_inside_centers_staged", return_value=False),
            patch.object(cube, "create_fake_555_from_inside_centers"),
            patch.object(cube.fake_555.lt_LR_centers_stage, "solutions_via_c", side_effect=fake_solutions),
        ):
            cube.group_inside_LR_centers()

        self.assertEqual(seen["solution_count"], 0)
        self.assertEqual(cube.solution, [])
        self.assertEqual(cube.LR_oblique_pair_count(), 16)

    def test_777_phase1_portfolio_drops_duplicate_phase2_states(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        with patch("rubikscubennnsolver.RubiksCube555.download_file_if_needed"):
            cube.get_fake_555()

        def fake_solutions(solution_count):
            self.assertEqual(solution_count, 0)
            return [((), ()), ((), ())]

        with (
            patch.object(cube, "LR_inside_centers_staged", return_value=False),
            patch.object(cube, "create_fake_555_from_inside_centers"),
            patch.object(cube.fake_555.lt_LR_centers_stage, "solutions_via_c", side_effect=fake_solutions),
        ):
            portfolio = cube._inside_lr_center_solutions()

        self.assertEqual(len(portfolio), 1)
        self.assertEqual(portfolio[0][0], ())
        self.assertEqual(cube.solution, [])

    def test_777_phase2_applies_the_phase1_root_that_solves(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        uw_cube = RubiksCube777(solved_777, "URFDLB")
        uw_cube.rotate("3Uw")
        uw_state = uw_cube.get_kociemba_string(True)
        captured = {}

        class FakeProc:
            def __init__(self, lines):
                self.stdout = lines
                self.returncode = 0

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                captured["timeout"] = timeout
                return ("".join(self.stdout), None)

        def fake_solutions(solution_count):
            self.assertEqual(solution_count, 0)
            return [(("U",), ()), (("Uw",), ())]

        def fake_popen(cmd, **_kwargs):
            captured["cmd"] = cmd
            roots_path = cmd[cmd.index("--kociemba-file") + 1]
            with open(roots_path) as fh:
                captured["roots"] = fh.read().splitlines()
            return FakeProc(["ROOT_INDEX 1\n", "SOLUTION (1 steps): F\n"])

        with patch("rubikscubennnsolver.RubiksCube555.download_file_if_needed"):
            cube.get_fake_555()
        with (
            patch.object(cube, "LR_inside_centers_staged", return_value=False),
            patch.object(cube, "UD_inside_centers_staged", return_value=False),
            patch.object(cube, "LR_obliques_staged", return_value=False),
            patch.object(cube, "create_fake_555_from_inside_centers"),
            patch.object(cube.fake_555.lt_LR_centers_stage, "solutions_via_c", side_effect=fake_solutions),
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
            patch.object(cube, "_phase3_solutions"),
        ):
            cube.stage_LR_centers()

        self.assertIn("--kociemba-file", captured["cmd"])
        self.assertNotIn("--kociemba", captured["cmd"])
        self.assertEqual(captured["cmd"][captured["cmd"].index("--root-cap") + 1], "16")
        self.assertEqual(captured["cmd"][captured["cmd"].index("--multiplier") + 1], "1.05")
        self.assertEqual(captured["timeout"], 25.0)
        self.assertEqual(len(captured["roots"]), 2)
        self.assertTrue(captured["roots"][1].startswith("1,0,"))
        self.assertIn(uw_state, captured["roots"][1])
        self.assertEqual(cube.solution[0], "3Uw")
        self.assertIn("F", cube.solution)

    def test_777_phase2_retries_at_1_10_when_1_05_times_out(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        calls = []

        class FakeProc:
            def __init__(self, cmd):
                self.cmd = cmd
                self.returncode = 0
                self.timed_out = False

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def kill(self):
                calls.append("kill")

            def communicate(self, timeout=None):
                if self.timed_out:
                    return ("", None)
                multiplier = self.cmd[self.cmd.index("--multiplier") + 1]
                if timeout is not None:
                    self.timed_out = True
                    calls.append((multiplier, timeout))
                    raise subprocess.TimeoutExpired(self.cmd, timeout)
                calls.append((multiplier, timeout))
                return ("ROOT_INDEX 1\nSOLUTION (2 steps): U F\n", None)

        def fake_popen(cmd, **_kwargs):
            return FakeProc(cmd)

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
        ):
            root_index, steps = cube.lt_LR_oblique_edges_UD_inner_centers_stage.solution_via_c(
                roots=[(1, "STATE", set())],
                root_cap=16,
            )

        self.assertEqual(calls, [("1.05", 25.0), "kill", ("1.10", None)])
        self.assertEqual(root_index, 1)
        self.assertEqual(steps, ("U", "F"))

    def test_larger_odd_cubes_use_combined_phase_two_only_on_full_mapping_slices(self):
        """Partial rings pair obliques only; a real 7x7 of that orbit uses phase 2."""
        cube = RubiksCubeNNNOdd(solved_999, "URFDLB")
        fake_777 = cube.get_fake_777()

        self.assertIsInstance(fake_777, RubiksCube777ForNNNOdd)
        self.assertIs(RubiksCube777ForNNNOdd.stage_LR_centers, RubiksCube777.stage_LR_centers)
        self.assertEqual(fake_777.lt_LR_oblique_edges_UD_inner_centers_stage.avoid_oll, 1)
        self.assertEqual(
            fake_777.lt_LR_oblique_edge_pairing.__class__.__name__,
            "LookupTableIDA777LRObliqueEdgePairing",
        )
        self.assertEqual(fake_777.lt_UD_obliques_outer_x_stage.avoid_oll, 0)
        self.assertEqual(
            fake_777.lt_UD_oblique_edge_pairing.__class__.__name__,
            "LookupTableIDA777UDObliqueEdgePairing",
        )

        calls = []
        with (
            patch.object(cube, "populate_fake_777"),
            patch.object(fake_777, "stage_LR_centers", side_effect=lambda: calls.append("stage")),
            patch.object(fake_777, "stage_LR_t_centers", side_effect=lambda: calls.append("t")),
            patch.object(
                fake_777.lt_LR_oblique_edge_pairing,
                "solve_via_c",
                side_effect=lambda **_kwargs: calls.append("pair"),
            ),
        ):
            cube.stage_or_solve_inside_777(0, 1, 7, 0, 1, "stage_LR_centers")
            cube.stage_or_solve_inside_777(1, 1, 7, 0, 1, "stage_LR_centers")
            cube.stage_or_solve_inside_777(1, 1, 7, 1, 1, "stage_LR_centers")
            cube.stage_or_solve_inside_777(0, 1, 7, 1, 1, "stage_LR_centers")

        self.assertEqual(calls, ["stage", "pair", "stage", "t"])

    def test_larger_odd_cubes_dispatch_ud_staging_like_lr(self):
        cube = RubiksCubeNNNOdd(solved_999, "URFDLB")
        fake_777 = cube.get_fake_777()
        calls = []
        with (
            patch.object(cube, "populate_fake_777"),
            patch.object(fake_777, "stage_UD_centers", side_effect=lambda: calls.append("stage")),
            patch.object(fake_777, "stage_UD_t_centers", side_effect=lambda: calls.append("t")),
            patch.object(
                fake_777.lt_UD_oblique_edge_pairing,
                "solve_via_c",
                side_effect=lambda **_kwargs: calls.append("pair"),
            ),
        ):
            cube.stage_or_solve_inside_777(0, 1, 7, 0, 1, "stage_UD_centers")
            cube.stage_or_solve_inside_777(1, 1, 7, 0, 1, "stage_UD_centers")
            cube.stage_or_solve_inside_777(1, 1, 7, 1, 1, "stage_UD_centers")
            cube.stage_or_solve_inside_777(0, 1, 7, 1, 1, "stage_UD_centers")

        self.assertEqual(calls, ["stage", "pair", "stage", "t"])

    def test_group_inside_ud_centers_skips_when_already_staged(self):
        fake_777 = RubiksCubeNNNOdd(solved_999, "URFDLB").get_fake_777()
        with (
            patch.object(fake_777, "UD_inside_centers_staged", return_value=True),
            patch.object(fake_777, "create_fake_555_from_inside_centers") as create,
        ):
            fake_777.group_inside_UD_centers()
        create.assert_not_called()

    def test_odd_ud_t_centers_do_not_use_fake_555_t_center_ida(self):
        fake_777 = RubiksCubeNNNOdd(solved_999, "URFDLB").get_fake_777()
        calls = []
        with (
            patch.object(fake_777, "UD_centers_staged", return_value=False),
            patch.object(fake_777, "UD_inside_centers_staged", return_value=True),
            patch.object(
                fake_777,
                "create_fake_555_from_outside_centers",
                side_effect=AssertionError("5x5 t-center IDA should not run"),
            ),
            patch.object(
                fake_777.lt_UD_oblique_edge_pairing,
                "solve_via_c",
                side_effect=lambda **_kwargs: calls.append("pair"),
            ),
        ):
            fake_777.stage_UD_t_centers()
        self.assertEqual(calls, ["pair"])

    def test_odd_ud_oblique_pairing_invokes_obliques_only_binary(self):
        fake_777 = RubiksCubeNNNOdd(solved_999, "URFDLB").get_fake_777()
        captured = {}

        class FakeProc:
            def __init__(self):
                self.stdout = iter(["SOLUTION (0 steps):\n"])

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def wait(self):
                return 0

        def fake_popen(cmd, **_kwargs):
            captured["cmd"] = cmd
            return FakeProc()

        with (
            patch("rubikscubennnsolver.RubiksCubeNNNOdd.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCubeNNNOdd.subprocess.Popen", side_effect=fake_popen),
        ):
            fake_777.lt_UD_oblique_edge_pairing.solve_via_c()

        self.assertEqual(captured["cmd"][0], "./ida_search_777_UD_centers_stage")
        self.assertIn("--obliques-only", captured["cmd"])
        self.assertEqual(captured["cmd"][captured["cmd"].index("--multiplier") + 1], "1.3")
        self.assertNotIn("--left-oblique-outer-x-cost", captured["cmd"])
        self.assertEqual(len(UD_OBLIQUE_ONLY_TABLES_777), 3)
        for flag, filename in UD_OBLIQUE_ONLY_TABLES_777:
            self.assertIn(flag, captured["cmd"])
            self.assertIn(filename, captured["cmd"])
            self.assertNotIn("outer-x", flag)

    def test_777_combined_ud_phase_can_try_admissible_search_first(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        captured = {}

        class FakeProc:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                captured["timeout"] = timeout
                return ("SOLUTION (0 steps):\n", None)

        def fake_popen(cmd, **_kwargs):
            captured["cmd"] = cmd
            return FakeProc()

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
        ):
            cube.lt_UD_obliques_outer_x_stage.solve_via_c(admissible_seconds=0.5)

        self.assertEqual(captured["cmd"][0], "./ida_search_777_UD_centers_stage")
        self.assertNotIn("--obliques-only", captured["cmd"])
        self.assertNotIn("--multiplier", captured["cmd"])
        self.assertNotIn("--pair-cost-matrix", captured["cmd"])
        self.assertEqual(captured["timeout"], 0.5)
        for flag, filename in UD_PHASE56_TABLES_777:
            self.assertIn(flag, captured["cmd"])
            self.assertIn(filename, captured["cmd"])

    def test_777_combined_ud_phase_falls_back_to_pair_cost_matrix(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        commands = []

        class TimeoutProc:
            def __init__(self):
                self.killed = False

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                if not self.killed:
                    raise subprocess.TimeoutExpired(cmd="ida", timeout=timeout)
                return ("", None)

            def kill(self):
                self.killed = True

        class SolvedProc:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                commands.append(("timeout", timeout))
                return ("SOLUTION (2 steps): U U'\n", None)

        procs = [TimeoutProc(), SolvedProc()]

        def fake_popen(cmd, **_kwargs):
            commands.append(cmd)
            return procs.pop(0)

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
        ):
            cube.lt_UD_obliques_outer_x_stage.solve_via_c(admissible_seconds=0.5)

        self.assertTrue(procs == [])
        self.assertNotIn("--multiplier", commands[0])
        self.assertNotIn("--pair-cost-matrix", commands[0])
        self.assertEqual(commands[1][commands[1].index("--pair-cost-matrix") + 1], PHASE56_PAIR_COST_MATRIX_777)
        self.assertNotIn("--multiplier", commands[1])
        self.assertEqual(commands[2], ("timeout", None))
        self.assertEqual(cube.solution, ["U", "U'"])

    def test_777_combined_ud_phase_can_start_with_matrix(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        commands = []

        class SolvedProc:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                return ("SOLUTION (1 steps): U\n", None)

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch(
                "rubikscubennnsolver.RubiksCube777.subprocess.Popen",
                side_effect=lambda cmd, **_kwargs: commands.append(cmd) or SolvedProc(),
            ),
        ):
            _root, steps = cube.lt_UD_obliques_outer_x_stage.solution_via_c(admissible_seconds=0)

        self.assertEqual(steps, ("U",))
        self.assertEqual(len(commands), 1)
        self.assertIn("--pair-cost-matrix", commands[0])

    def test_777_combined_ud_phase_recolors_four_coordinates(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        combined = cube.lt_UD_obliques_outer_x_stage

        self.assertEqual(combined.avoid_oll, 0)
        combined.recolor()

        tracked = UFBD_left_oblique_777 + UFBD_middle_oblique_777 + UFBD_right_oblique_777 + UFBD_outer_x_centers_777
        for square in tracked:
            expected = "U" if square < 50 or square > 245 else "x"
            self.assertEqual(cube.state[square], expected)

    def test_777_ud_phase_stages_obliques_without_outer_x(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        captured = {}

        class FakeProc:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                captured["timeout"] = timeout
                return ("SOLUTION (0 steps):\n", None)

        def fake_popen(cmd, **_kwargs):
            captured["cmd"] = cmd
            return FakeProc()

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
        ):
            cube.lt_UD_obliques_outer_x_stage.solve_via_c(obliques_only=True)

        self.assertIn("--obliques-only", captured["cmd"])
        self.assertNotIn("--multiplier", captured["cmd"])
        self.assertNotIn("--pair-cost-matrix", captured["cmd"])
        self.assertNotIn("--left-oblique-outer-x-cost", captured["cmd"])
        self.assertIsNone(captured["timeout"])
        for flag, filename in UD_OBLIQUE_ONLY_TABLES_777:
            self.assertIn(flag, captured["cmd"])
            self.assertIn(filename, captured["cmd"])

    def test_777_stage_ud_centers_falls_back_when_combined_search_times_out(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        seen = {}

        def fake_combined(roots=None, **kwargs):
            seen["roots"] = roots
            seen["caps"] = (kwargs["admissible_seconds"], kwargs["matrix_seconds"])
            return None

        def fake_pair(roots=None):
            seen["pair_roots"] = roots
            return (0, ("U",))

        def fake_phase6():
            cube.rotate("D")

        with (
            patch.object(cube, "UD_centers_staged", side_effect=(False, True)),
            patch.object(cube, "UD_obliques_staged", side_effect=(False, True)),
            patch.object(cube, "UD_obliques_paired", return_value=True),
            patch.object(cube.lt_UD_obliques_outer_x_stage, "solution_via_c", side_effect=fake_combined),
            patch.object(cube.lt_UD_obliques_outer_x_stage, "stage_obliques_via_c", side_effect=fake_pair),
            patch.object(cube, "_stage_outside_centers_via_555", side_effect=fake_phase6),
        ):
            cube.stage_UD_centers()

        self.assertIsNone(seen["roots"])
        self.assertIsNone(seen["pair_roots"])
        self.assertEqual(seen["caps"], (PHASE56_ADMISSIBLE_CAP, PHASE56_MATRIX_CAP))
        self.assertIn("U", cube.solution)
        self.assertTrue(any(step.startswith("COMMENT_UD_obliques_staged") for step in cube.solution))
        self.assertTrue(any(step.startswith("COMMENT_UD_centers_staged") for step in cube.solution))

    def test_777_stage_ud_centers_keeps_the_combined_phase5_solution(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        cube._phase3_portfolio = [("U",), ("Uw",)]
        seen = {}

        def fake_combined(roots=None, **kwargs):
            seen["indexes"] = [index for index, _kociemba, _orbits in roots]
            seen["caps"] = (kwargs["admissible_seconds"], kwargs["matrix_seconds"])
            return (1, ("F",))

        with (
            patch.object(cube.lt_UD_obliques_outer_x_stage, "solution_via_c", side_effect=fake_combined),
            patch.object(cube.lt_UD_obliques_outer_x_stage, "stage_obliques_via_c") as oblique_search,
            patch.object(cube, "_stage_outside_centers_via_555") as phase6,
        ):
            cube.stage_UD_centers()

        self.assertEqual(seen["indexes"], [0, 1])
        self.assertEqual(seen["caps"], (PHASE56_ADMISSIBLE_CAP, PHASE56_MATRIX_CAP))
        oblique_search.assert_not_called()
        phase6.assert_not_called()
        self.assertEqual(cube.solution[0], "Uw")
        self.assertIn("F", cube.solution)
        self.assertTrue(any(step.startswith("COMMENT_LR_obliques_and_outer_x_staged") for step in cube.solution))
        self.assertTrue(any(step.startswith("COMMENT_UD_centers_staged") for step in cube.solution))
        self.assertFalse(any(step.startswith("COMMENT_UD_obliques_staged") for step in cube.solution))
        self.assertIsNone(cube._phase3_portfolio)

    def test_777_stage_ud_centers_applies_the_phase3_root_when_phase5_times_out(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        cube._phase3_portfolio = [("U",), ("Uw",)]

        def fake_pair(roots=None):
            self.assertEqual([index for index, _kociemba, _orbits in roots], [0, 1])
            return (1, ("F",))

        def fake_phase6():
            cube.rotate("D")

        with (
            patch.object(cube.lt_UD_obliques_outer_x_stage, "solution_via_c", return_value=None),
            patch.object(cube.lt_UD_obliques_outer_x_stage, "stage_obliques_via_c", side_effect=fake_pair),
            patch.object(cube, "_stage_outside_centers_via_555", side_effect=fake_phase6),
            patch.object(cube, "UD_obliques_staged", return_value=True),
            patch.object(cube, "UD_obliques_paired", return_value=True),
            patch.object(cube, "UD_centers_staged", return_value=True),
        ):
            cube.stage_UD_centers()

        self.assertEqual(cube.solution[0], "Uw")
        self.assertIn("F", cube.solution)
        self.assertTrue(any(step.startswith("COMMENT_LR_obliques_and_outer_x_staged") for step in cube.solution))
        self.assertTrue(any(step.startswith("COMMENT_UD_obliques_staged") for step in cube.solution))
        self.assertTrue(any(step.startswith("COMMENT_UD_centers_staged") for step in cube.solution))
        self.assertIsNone(cube._phase3_portfolio)

    def test_777_phase3_stages_lr_obliques(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        captured = {}

        class FakeProc:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def communicate(self, timeout=None):
                captured["timeout"] = timeout
                return ("SOLUTION (1 steps): U\n", None)

        def fake_popen(cmd, **_kwargs):
            captured["cmd"] = cmd
            return FakeProc()

        with (
            patch.object(cube, "LR_inside_centers_staged", return_value=False),
            patch.object(cube, "UD_inside_centers_staged", return_value=False),
            patch.object(cube, "LR_obliques_staged", return_value=False),
            patch.object(cube, "LR_outer_x_staged", return_value=False),
            patch.object(cube, "_inside_lr_center_solutions", return_value=[((), "STATE", set())]),
            patch.object(
                cube.lt_LR_oblique_edges_UD_inner_centers_stage,
                "solution_via_c",
                return_value=(0, ()),
            ),
            patch.object(cube, "center_solution_leads_to_oll_parity", return_value={0}),
            patch("rubikscubennnsolver.RubiksCube777.subprocess.Popen", side_effect=fake_popen),
        ):
            cube.stage_LR_centers()

        self.assertEqual(captured["cmd"][0], "./ida_search_777_centers_stage")
        self.assertIn("--stage-lr-obliques", captured["cmd"])
        self.assertIn("--initial-orbit0-odd", captured["cmd"])
        self.assertEqual(captured["cmd"][captured["cmd"].index("--solution-count") + 1], "8")
        self.assertIsNone(captured["timeout"])
        self.assertEqual(cube._phase3_portfolio, [("U",)])
        self.assertNotIn("U", cube.solution)

    def test_nnnodd_keeps_outer_x_center_staging(self):
        cube = RubiksCube777ForNNNOdd(solved_777, "URFDLB")
        cube.lt_init()
        seen = {}

        def fake_finish(roots=None, phase3_steps=None):
            seen["roots"] = roots
            seen["phase3_steps"] = phase3_steps

        self.assertTrue(cube.stage_outer_x_centers)
        with (
            patch.object(cube, "UD_centers_staged", return_value=False),
            patch.object(cube, "group_inside_UD_centers"),
            patch.object(cube.lt_UD_obliques_outer_x_stage, "solution_via_c", return_value=None),
            patch.object(cube, "_pair_ud_obliques_and_stage", side_effect=fake_finish),
        ):
            cube.stage_UD_centers()

        self.assertIsNone(seen["roots"])
        self.assertIsNone(seen["phase3_steps"])

    def test_777_combined_daisy_replaces_serial_bar_phases(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        daisy = cube.lt_daisy_centers

        self.assertIsNone(daisy.multiplier)

    def test_larger_odd_cubes_use_native_only_daisy_without_step_tables(self):
        cube = RubiksCubeNNNOdd(solved_999, "URFDLB")
        fake_777 = cube.get_fake_777()
        calls = []

        with (
            patch.object(cube, "populate_fake_777"),
            patch.object(
                fake_777,
                "centers_combined_daisy_solve",
                side_effect=lambda **kwargs: calls.append(kwargs),
            ),
        ):
            cube.stage_or_solve_inside_777(0, 0, 7, 0, 0, "solve_centers")
            cube.stage_or_solve_inside_777(1, 1, 7, 0, 1, "solve_centers")

        self.assertEqual(
            calls,
            [
                {"native_only": True, "do_phase9": True},
                {"native_only": True, "do_phase9": False},
            ],
        )
        for step in (70, 71, 72, 75, 76):
            self.assertFalse(hasattr(fake_777, f"lt_step{step}"))
        self.assertIsNotNone(fake_777.lt_daisy_centers)

    def test_phase8_starts_without_old_center_tables(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        daisy = cube.lt_daisy_centers
        commands = []

        def fake_run(cmd):
            commands.append(cmd)
            return "SOLUTION (0 steps):"

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch.object(daisy, "_run", side_effect=fake_run),
        ):
            daisy.solve_via_c(native_only=True)
            daisy.solve_via_c()

        self.assertEqual(len(commands), 6)
        self.assertNotIn(
            "--allow-duplicate-solutions",
            daisy._command(8, native_only=False, solution_count=16),
        )
        self.assertIn(
            "--allow-duplicate-solutions",
            daisy._command(8, native_only=False, solution_count=16, distinct=False),
        )
        retired = (
            "lookup-tables/lookup-table-7x7x7-solve-perfect-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-solve-perfect-centers.cost-only.bin.symmetry-index.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-perfect-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-perfect-centers.cost-only.bin.symmetry-index.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-inner-x-spine-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-inner-x-plus-two-inner-t-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-inner-t-plus-two-inner-x-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-middle-plus-two-inner-t-centers.cost-only.bin",
            "lookup-tables/lookup-table-7x7x7-daisy-oblique-weave-centers.cost-only.bin",
        )
        for index in (0, 3):
            self.assertIn("--phase7", commands[index])
            self.assertNotIn("--phase8", commands[index])
            self.assertNotIn("--phase9", commands[index])
            self.assertNotIn("--native-only", commands[index])
            self.assertIn(DAISY_LR_INNER_TABLE_777[1], commands[index])
            self.assertIn("--lr-inner-cost", commands[index])
            self.assertNotIn("--multiplier", commands[index])
            self.assertEqual(commands[index][commands[index].index("--solution-count") + 1], "16")
        for index in (1, 4):
            self.assertIn("--phase8", commands[index])
            self.assertNotIn("--phase9", commands[index])
            self.assertNotIn("--native-only", commands[index])
            self.assertEqual(commands[index][commands[index].index("--multiplier") + 1], "1.2")
            self.assertEqual(commands[index][commands[index].index("--solution-count") + 1], "16")
            for flag, filename in PHASE8_PAIRED_TABLES_777 + PHASE8_INNER_OBLIQUE_TABLES_777:
                self.assertIn(flag, commands[index])
                self.assertIn(filename, commands[index])
            self.assertIn("--inner-interaction-cost", commands[index])
            self.assertIn(PHASE8_INNER_INTERACTION_TABLE_777[1], commands[index])
            for flag, filename in PHASE9_TABLES_777:
                phase8_filename = filename.replace("phase9-", "phase8-")
                self.assertNotIn(filename, commands[index])
                if flag == "--inner-interaction-cost":
                    continue
                self.assertNotIn(flag, commands[index])
                self.assertNotIn(phase8_filename, commands[index])
        self.assertIn("--phase9", commands[2])
        self.assertIn("--phase9", commands[5])
        self.assertNotIn("--multiplier", commands[2])
        self.assertNotIn("--multiplier", commands[5])
        self.assertIn("--native-only", commands[2])
        self.assertNotIn("--native-only", commands[5])
        for flag, filename in PHASE9_TABLES_777:
            self.assertIn(flag, commands[2])
            self.assertIn(filename, commands[2])
            self.assertIn(flag, commands[5])
            self.assertIn(filename, commands[5])
        for _flag, filename in PHASE9_TABLES_777:
            phase8_filename = filename.replace("phase9-", "phase8-")
            self.assertNotIn(phase8_filename, commands[2])
            self.assertNotIn(phase8_filename, commands[5])
        for filename in retired:
            for index in (1, 2, 4, 5):
                self.assertNotIn(filename, commands[index])
                self.assertNotIn("--perfect-cost", commands[index])
                self.assertNotIn("--inner-x-spine-cost", commands[index])

    def test_do_phase9_false_stops_after_phase8(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        daisy = cube.lt_daisy_centers
        commands = []

        def fake_run(cmd):
            commands.append(cmd)
            return "SOLUTION (0 steps):"

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch.object(daisy, "_run", side_effect=fake_run),
        ):
            daisy.solve_via_c(do_phase9=False)

        self.assertEqual(commands, [])
        self.assertNotIn("centers daisy solved", " ".join(cube.solution))

    def test_partial_daisy_skips_a_met_phase_and_requests_one_root(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        daisy = cube.lt_daisy_centers
        cube.state[67] = "U"
        commands = []

        def fake_run(cmd):
            commands.append(cmd)
            return "SOLUTION (0 steps):"

        with (
            patch("rubikscubennnsolver.RubiksCube777.download_file_if_needed"),
            patch.object(daisy, "_run", side_effect=fake_run),
        ):
            daisy.solve_via_c(do_phase9=False)

        self.assertEqual([cmd[1] for cmd in commands], ["--phase7"])
        self.assertEqual(commands[0][commands[0].index("--solution-count") + 1], "0")

    def test_partial_daisy_keeps_the_shorter_phase7_phase8_chain(self):
        cube = RubiksCube777(solved_777, "URFDLB")
        cube.lt_init()
        daisy = cube.lt_daisy_centers
        calls = []

        def fake_solutions(phase, states, solution_count=None, **_kwargs):
            calls.append((phase, solution_count, len(states)))
            if phase == 7:
                return [(0, ("L",)), (0, ("R", "R"))]
            return [(0, ("U", "U", "U")), (1, ())]

        with (
            patch("rubikscubennnsolver.RubiksCube777._phase7_goal_reached", return_value=False),
            patch("rubikscubennnsolver.RubiksCube777._phase8_goal_reached", return_value=False),
            patch.object(
                daisy,
                "_distinct_centers",
                side_effect=lambda move_lists: [(tuple(moves), "STATE") for moves in move_lists],
            ),
            patch.object(daisy, "_solutions", side_effect=fake_solutions),
        ):
            daisy.solve_via_c(do_phase9=False)

        self.assertEqual(calls, [(7, 0, 1), (8, 1, 2)])
        self.assertEqual([step for step in cube.solution if not step.startswith("COMMENT")], ["R", "R"])


class PhaseOnePortfolioTest(unittest.TestCase):
    class FakeStage:
        def __init__(self, parent):
            self.parent = parent

        def solutions_via_c(self, solution_count):
            self.parent.calls += 1
            self.parent.solution_counts.append(solution_count)
            return [(self.parent.phase1_steps, (None,) * 5)]

    class FakeCube:
        def __init__(self, staged=False, oll=False, phase1_steps=("Uw",)):
            self.state = ["staged" if staged else "open"]
            self.solution = []
            self.calls = 0
            self.solution_counts = []
            self.phase1_steps = phase1_steps
            self.oll = oll
            self.comments = []
            self.lt_centers_stage = PhaseOnePortfolioTest.FakeStage(self)

        def rotate_U_to_U(self):
            pass

        def rotate_F_to_F(self):
            pass

        def centers_staged(self):
            return self.state[0] == "staged"

        def center_solution_leads_to_oll_parity(self):
            return [0] if self.oll else []

        def rotate(self, move):
            self.solution.append(move)
            if move == "Uw":
                self.state[0] = "staged"
                self.oll = False

        def print_cube_add_comment(self, comment, start):
            self.comments.append((comment, start))

        stage_centers_joint = RubiksCube555.stage_centers_joint
        _best_phase1_ending = RubiksCube555._best_phase1_ending

    def setUp(self):
        joint = patch("rubikscubennnsolver.RubiksCube555.use_joint_centers_stage", return_value=True)
        joint.start()
        self.addCleanup(joint.stop)

    def test_stages_centers_in_one_search(self):
        cube = self.FakeCube()

        RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.calls, 2)
        self.assertEqual(cube.solution_counts, [1, cube555.PHASE1_SOLUTION_COUNT])
        self.assertEqual(cube555.PHASE1_SOLUTION_COUNT, 16)
        self.assertEqual(cube.solution, ["Uw"])
        self.assertEqual(cube.comments, [("Phase 1: centers staged", 0)])

    def test_collects_many_solutions_when_the_shortest_is_at_the_portfolio_limit(self):
        limit = cube555.PHASE1_PORTFOLIO_MAX_MOVES
        cube = self.FakeCube(phase1_steps=("R",) * (limit - 1) + ("Uw",))

        RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.solution_counts, [1, cube555.PHASE1_SOLUTION_COUNT])
        self.assertEqual(cube.solution, ["R"] * (limit - 1) + ["Uw"])

    def test_keeps_the_single_solution_just_past_the_portfolio_limit(self):
        limit = cube555.PHASE1_PORTFOLIO_MAX_MOVES
        cube = self.FakeCube(phase1_steps=("R",) * limit + ("Uw",))

        RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.calls, 1)
        self.assertEqual(cube.solution_counts, [1])
        self.assertEqual(cube.solution, ["R"] * limit + ["Uw"])
        self.assertEqual(cube.comments, [("Phase 1: centers staged", 0)])

    def test_skips_search_when_centers_are_staged_without_oll(self):
        cube = self.FakeCube(staged=True)

        RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.calls, 0)
        self.assertEqual(cube.solution, [])

    def test_searches_when_staged_centers_still_have_oll(self):
        cube = self.FakeCube(staged=True, oll=True)

        RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.calls, 2)
        self.assertEqual(cube.solution, ["Uw"])


class PhaseOneBestEndingTest(unittest.TestCase):
    """Phase 1 keeps the shortest solution whose ending has the cheapest phase 3."""

    class FakeCube:
        # ending -> (phase-3 solution length, phase-4 lower bound); "D" has only odd endpoints
        scores = {"A": (9, 1), "B": (8, 3), "C": (8, 2), "D": (7, 0)}

        def __init__(self):
            self.state = ["root"]
            self.solution = []
            self.phase3_calls = []

        def rotate(self, move):
            self.state = [move]
            self.solution.append(move)

        def _phase3_solutions(self):
            ending = self.state[0]
            self.phase3_calls.append(ending)
            return None, [("m",) * self.scores[ending][0]] * 2

        def _apply_phase3_solution(self, _solution, _wing_strs, pre_state, _pre_solution):
            self.state = [pre_state[0] + "-eo"]

        def edge_swaps_odd(self, *_args):
            return self.state[0].startswith("D")

        def _min_phase4_distance(self):
            return self.scores[self.state[0][0]][1]

        _best_phase1_ending = RubiksCube555._best_phase1_ending

    def test_keeps_the_ending_with_the_shortest_phase3_then_the_best_phase4_bound(self):
        cube = self.FakeCube()
        solutions = [
            (("A",), None),
            (("B",), None),
            (("B",), None),
            (("C",), None),
            (("D",), None),
        ]

        steps = cube._best_phase1_ending(solutions)

        self.assertEqual(steps, ("C",))
        # the repeated ending is only searched once
        self.assertEqual(cube.phase3_calls, ["A", "B", "C", "D"])
        self.assertEqual(cube.state, ["root"])
        self.assertEqual(cube.solution, [])

    def test_a_single_solution_skips_the_phase3_search(self):
        cube = self.FakeCube()

        self.assertEqual(cube._best_phase1_ending([(("A",), None)]), ("A",))
        self.assertEqual(cube.phase3_calls, [])

    def test_falls_back_to_the_first_solution_when_no_ending_is_even(self):
        cube = self.FakeCube()
        cube.scores = {"D": (7, 0)}

        self.assertEqual(cube._best_phase1_ending([(("D",), None), (("D",), None)]), ("D",))


class PhaseOneLRThenFBPortfolioTest(unittest.TestCase):
    """Without the joint table, a machine too small to build it stages LR, then FB."""

    class FakePruneTable:
        def __init__(self, parent, coordinate):
            self.parent = parent
            self.coordinate = coordinate

        def rank(self):
            roots = {
                "A": (10, 20),
                "B": (11, 21),
                "C": (11, 21),
            }
            return roots[self.parent.state[0]][self.coordinate]

    class FakePhaseOne:
        def solutions_via_c(self, solution_count):
            assert solution_count == 64
            return [
                (("A",), (0, 0, 0, 0, 0)),
                (("B",), (0, 0, 0, 0, 0)),
                (("C",), (0, 0, 0, 0, 0)),
            ]

    class FakePhaseTwo:
        def __init__(self, parent):
            self.parent = parent
            self.prune_tables = [
                PhaseOneLRThenFBPortfolioTest.FakePruneTable(parent, 0),
                PhaseOneLRThenFBPortfolioTest.FakePruneTable(parent, 1),
            ]
            self.calls = []

        def solutions_via_c(self, pt_states):
            parity = 0 in self.parent.center_solution_leads_to_oll_parity()
            self.calls.append((parity, tuple(pt_states)))

            if parity:
                return [(("PA1", "PA2", "PA3"), (10, 20, 0, 0, 0))]
            return [(("PB1", "PB2"), (11, 21, 0, 0, 0))]

    class FakeCube:
        def __init__(self):
            self.state = ["root"]
            self.solution = []
            self.lt_LR_centers_stage = PhaseOneLRThenFBPortfolioTest.FakePhaseOne()
            self.lt_FB_centers_stage = PhaseOneLRThenFBPortfolioTest.FakePhaseTwo(self)

        def rotate_U_to_U(self):
            pass

        def rotate_F_to_F(self):
            pass

        def centers_staged(self):
            return self.state[0] == "done"

        def LR_centers_staged(self):
            return self.state[0] in {"A", "B", "C", "done"}

        def FB_centers_staged(self):
            return self.state[0] == "done"

        def center_solution_leads_to_oll_parity(self):
            return [0] if self.state[0] == "A" else []

        def rotate(self, move):
            self.solution.append(move)
            if move in {"A", "B", "C"}:
                self.state[0] = move
            elif move.startswith("P"):
                self.state[0] = "done"

        def print_cube_add_comment(self, comment, start):
            pass

        stage_centers_LR_then_FB = RubiksCube555.stage_centers_LR_then_FB

    def test_portfolio_deduplicates_roots_groups_parity_and_picks_shortest_phase_two(self):
        cube = self.FakeCube()

        with patch("rubikscubennnsolver.RubiksCube555.use_joint_centers_stage", return_value=False):
            RubiksCube555.group_centers_phase1_and_2(cube)

        self.assertEqual(cube.solution, ["B", "PB1", "PB2"])
        self.assertEqual(
            set(cube.lt_FB_centers_stage.calls),
            {
                (True, ((10, 20),)),
                (False, ((11, 21),)),
            },
        )


class JointCentersStageChoiceTest(unittest.TestCase):
    """The joint table needs RAM to hold it; a missing table is built only where it can be."""

    def choose(self, present, available):
        with (
            patch("rubikscubennnsolver.RubiksCube555.os.path.exists", return_value=present),
            patch("rubikscubennnsolver.RubiksCube555.available_ram_bytes", return_value=available),
        ):
            return cube555.use_joint_centers_stage()

    def test_present_table_is_used_when_it_fits(self):
        self.assertTrue(self.choose(True, cube555.PHASE12_LR_JOINT_RAM_BYTES))
        self.assertTrue(self.choose(True, None))

    def test_present_table_is_skipped_when_it_does_not_fit(self):
        with self.assertLogs(cube555.logger, level="WARNING") as logs:
            self.assertFalse(self.choose(True, cube555.PHASE12_LR_JOINT_RAM_BYTES - 1))
        self.assertIn("needed to hold", logs.output[0])

    def test_missing_table_on_a_big_machine_exits_with_the_make_target(self):
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as raised:
                self.choose(False, cube555.PHASE12_LR_JOINT_BUILD_RAM_BYTES)
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("make 555-lr-joint", stderr.getvalue())
        self.assertIn("36 GB", stderr.getvalue())

    def test_missing_table_on_a_small_machine_stages_lr_then_fb(self):
        with self.assertLogs(cube555.logger, level="WARNING"):
            self.assertFalse(self.choose(False, cube555.PHASE12_LR_JOINT_BUILD_RAM_BYTES - 1))

    def test_unknown_ram_stages_lr_then_fb(self):
        with self.assertLogs(cube555.logger, level="WARNING"):
            self.assertFalse(self.choose(False, None))

    def test_available_ram_reads_memavailable(self):
        meminfo = "MemTotal:       65000000 kB\nMemAvailable:   40000000 kB\n"
        with patch("builtins.open", mock_open(read_data=meminfo)):
            self.assertEqual(cube555.available_ram_bytes(), 40000000 * 1024)
        with patch("builtins.open", side_effect=OSError):
            self.assertIsNone(cube555.available_ram_bytes())

    def test_max_ram_caps_available_ram(self):
        meminfo = "MemTotal:       65000000 kB\nMemAvailable:   40000000 kB\n"
        with patch.object(cube555, "max_ram_bytes", 8 * 10**9):
            with patch("builtins.open", mock_open(read_data=meminfo)):
                self.assertEqual(cube555.available_ram_bytes(), 8 * 10**9)
            with patch("builtins.open", side_effect=OSError):
                self.assertEqual(cube555.available_ram_bytes(), 8 * 10**9)
        with patch.object(cube555, "max_ram_bytes", 100 * 10**9):
            with patch("builtins.open", mock_open(read_data=meminfo)):
                self.assertEqual(cube555.available_ram_bytes(), 40000000 * 1024)


class LRObliquePairTableChoiceTest(unittest.TestCase):
    """The 6x6x6 pair table needs RAM to hold it; a missing table is built only where it can be."""

    def choose(self, present, available):
        with (
            patch("rubikscubennnsolver.RubiksCube666.os.path.exists", return_value=present),
            patch("rubikscubennnsolver.RubiksCube666.available_ram_bytes", return_value=available),
        ):
            return cube666.use_lr_oblique_pair_table()

    def test_present_table_is_used_when_it_fits(self):
        self.assertTrue(self.choose(True, cube666.LR_OBLIQUE_PAIR_RAM_BYTES_666))
        self.assertTrue(self.choose(True, None))

    def test_present_table_that_does_not_fit_uses_the_low_memory_phases(self):
        with self.assertLogs(cube666.logger, level="WARNING") as logs:
            self.assertFalse(self.choose(True, cube666.LR_OBLIQUE_PAIR_RAM_BYTES_666 - 1))
        self.assertIn("needed to hold", logs.output[0])

    def test_missing_table_on_a_big_machine_exits_with_the_make_target(self):
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as raised:
                self.choose(False, cube666.LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666)
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("make 666-lr-oblique-pair", stderr.getvalue())
        self.assertIn("36 GB", stderr.getvalue())

    def test_missing_table_on_a_machine_that_cannot_build_it_uses_the_low_memory_phases(self):
        for available in (cube666.LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666 - 1, None):
            with self.subTest(available=available):
                with self.assertLogs(cube666.logger, level="WARNING") as logs:
                    self.assertFalse(self.choose(False, available))
                self.assertIn("needed to build it", logs.output[0])


class PhaseOne444Test(unittest.TestCase):
    def test_reduce_333_runs_phase1_then_phase2(self):
        from rubikscubennnsolver.RubiksCube444 import RubiksCube444, solved_444

        cube = RubiksCube444(solved_444, "URFDLB")
        calls = []
        with (
            patch.object(cube, "reduced_to_333", return_value=False),
            patch.object(cube, "phase1", side_effect=lambda: calls.append("1")),
            patch.object(cube, "phase2", side_effect=lambda **_kwargs: calls.append("2")),
        ):
            cube.reduce_333()
        self.assertEqual(calls, ["1", "2"])


class InnerXFake444MappingTest(unittest.TestCase):
    def test_444_wide_turns_map_to_666_three_layer_turns(self):
        from rubikscubennnsolver.RubiksCube444 import centers_444, moves_444, rotate_444, solved_444
        from rubikscubennnsolver.RubiksCube666 import inner_x_centers_666, rotate_666, solved_666

        state_444 = ["x", *solved_444]
        state_666 = ["x", *solved_666]
        for label, (square_444, square_666) in enumerate(zip(centers_444, inner_x_centers_666)):
            marker = chr(65 + label)
            state_444[square_444] = marker
            state_666[square_666] = marker

        for move_444 in moves_444:
            with self.subTest(move=move_444):
                move_666 = f"3{move_444}" if "w" in move_444 else move_444
                moved_444 = rotate_444(state_444, move_444)
                moved_666 = rotate_666(state_666, move_666)
                self.assertEqual(
                    [moved_444[square] for square in centers_444],
                    [moved_666[square] for square in inner_x_centers_666],
                )

    def test_phase_one_and_two_goal_helpers_recognize_solved_cube(self):
        cube = RubiksCube666(solved_666, "URFDLB")
        self.assertTrue(cube.inner_x_centers_staged())
        self.assertTrue(cube.LR_centers_staged())
        self.assertTrue(cube.LR_inner_x_centers_staged())
        self.assertTrue(cube.LR_obliques_paired())


class PhaseTwo444Test(unittest.TestCase):
    class FakeCube:
        def __init__(self):
            self.state = ["start"]
            self.solution = []
            self.solve_via_c_output = ""

        def get_kociemba_string(self, all_squares):
            if all_squares:
                return "U" * 96
            # the reduced 3x3x3 is keyed by the reduction's moves, or by ``same_333`` when listed there
            return self.same_333.get(self.state[0], self.state[0])

        def rotate(self, move):
            self.solution.append(move)
            self.state[0] = " ".join(self.solution)

        def reduced_to_333(self):
            return True

        def edge_solution_leads_to_pll_parity(self):
            return self.state[0] == "A B"

        def solve_333(self, log_cube):
            # the 3x3x3 solve that follows each reduction, keyed by the reduction's moves; with
            # log_cube=False the real solve_333 adds no comment step
            assert not log_cube
            self.solution.extend(["x"] * self.solve_333_lengths[self.state[0]])

        def print_cube_add_comment(self, comment, start):
            self.solution.append(f"COMMENT_{comment}")

    class FakeProc:
        def __init__(self, lines):
            self.stdout = iter(lines)
            self.terminated = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def terminate(self):
            self.terminated = True

        def wait(self):
            return 0

    def run_phase2(self, lines, consider_solve_333, solve_333_lengths=None, same_333=None):
        from rubikscubennnsolver.RubiksCube444 import RubiksCube444

        cube = self.FakeCube()
        cube.solve_333_lengths = solve_333_lengths or {}
        cube.same_333 = same_333 or {}
        proc = self.FakeProc(lines)
        with (
            patch("rubikscubennnsolver.RubiksCube444.download_file_if_needed"),
            patch("rubikscubennnsolver.RubiksCube444.subprocess.Popen", return_value=proc) as popen,
        ):
            RubiksCube444.phase2(cube, consider_solve_333=consider_solve_333)
        return cube, proc, popen.call_args.args[0]

    def test_fake_444_phase2_requests_one_pll_free_solution(self):
        cube, _proc, command = self.run_phase2(["SOLUTION (3 steps): C D E\n"], consider_solve_333=False)

        self.assertIn("--avoid-pll", command)
        self.assertNotIn("--solution-count", command)
        self.assertEqual(cube.solution, ["C", "D", "E", "COMMENT_all edges paired, centers solved"])

    def test_scoring_asks_for_every_pll_free_solution_at_the_shortest_and_some_longer_lengths(self):
        from rubikscubennnsolver.RubiksCube444 import PHASE2_EXTRA_LENGTHS

        _cube, _proc, command = self.run_phase2(
            ["SOLUTION (3 steps): C D E\n"], consider_solve_333=True, solve_333_lengths={"C D E": 30}
        )

        self.assertIn("--avoid-pll", command)
        self.assertEqual(command[command.index("--solution-count") + 1], "0")
        self.assertGreater(PHASE2_EXTRA_LENGTHS, 0)
        self.assertEqual(command[command.index("--extra-thresholds") + 1], str(PHASE2_EXTRA_LENGTHS))

    def test_scoring_without_extra_lengths_stays_at_the_shortest_length(self):
        with patch("rubikscubennnsolver.RubiksCube444.PHASE2_EXTRA_LENGTHS", 0):
            _cube, _proc, command = self.run_phase2(
                ["SOLUTION (3 steps): C D E\n"], consider_solve_333=True, solve_333_lengths={"C D E": 30}
            )

        self.assertNotIn("--extra-thresholds", command)

    def test_not_scoring_never_asks_for_longer_lengths(self):
        _cube, _proc, command = self.run_phase2(["SOLUTION (3 steps): C D E\n"], consider_solve_333=False)

        self.assertNotIn("--extra-thresholds", command)

    def test_scoring_keeps_the_lowest_total_and_stops_at_a_good_enough_solve(self):
        from rubikscubennnsolver.RubiksCube444 import SOLVE_333_GOOD_ENOUGH

        # "A B" has PLL parity and is skipped. Totals: 3 + good + 7, 3 + good + 1 (new min), 2 + good (good enough).
        cube, proc, _command = self.run_phase2(
            [
                "SOLUTION (2 steps): A B\n",
                "SOLUTION (3 steps): C D E\n",
                "SOLUTION (3 steps): F G H\n",
                "SOLUTION (2 steps): I J\n",
                "SOLUTION (2 steps): K L\n",
            ],
            consider_solve_333=True,
            solve_333_lengths={
                "C D E": SOLVE_333_GOOD_ENOUGH + 7,
                "F G H": SOLVE_333_GOOD_ENOUGH + 1,
                "I J": SOLVE_333_GOOD_ENOUGH,
            },
        )

        self.assertEqual(cube.solution, ["I", "J", "COMMENT_all edges paired, centers solved"])
        self.assertTrue(proc.terminated)

    def test_scoring_stops_after_the_evaluation_limit(self):
        from rubikscubennnsolver.RubiksCube444 import SOLVE_333_GOOD_ENOUGH

        too_long = SOLVE_333_GOOD_ENOUGH + 10
        with patch("rubikscubennnsolver.RubiksCube444.PHASE2_SOLUTIONS_TO_EVALUATE", 2):
            cube, proc, _command = self.run_phase2(
                [
                    "SOLUTION (3 steps): C D E\n",
                    "SOLUTION (2 steps): F G\n",
                    "SOLUTION (1 steps): H\n",
                ],
                consider_solve_333=True,
                solve_333_lengths={"C D E": too_long, "F G": too_long, "H": 0},
            )

        # the third solution would have been the shortest, but only two are scored
        self.assertEqual(cube.solution, ["F", "G", "COMMENT_all edges paired, centers solved"])
        self.assertTrue(proc.terminated)

    def test_scoring_scores_each_distinct_3x3x3_once_and_does_not_count_repeats(self):
        from rubikscubennnsolver.RubiksCube444 import SOLVE_333_GOOD_ENOUGH

        too_long = SOLVE_333_GOOD_ENOUGH + 10
        # "F G" reaches the same 3x3x3 as "C D E": it has no entry in solve_333_lengths, so scoring it
        # would raise KeyError. It must not use up one of the two evaluations either.
        with patch("rubikscubennnsolver.RubiksCube444.PHASE2_SOLUTIONS_TO_EVALUATE", 2):
            cube, _proc, _command = self.run_phase2(
                [
                    "SOLUTION (3 steps): C D E\n",
                    "SOLUTION (2 steps): F G\n",
                    "SOLUTION (2 steps): H I\n",
                    "SOLUTION (1 steps): J\n",
                ],
                consider_solve_333=True,
                solve_333_lengths={"C D E": too_long, "H I": too_long - 5, "J": 0},
                same_333={"F G": "C D E"},
            )

        self.assertEqual(cube.solution, ["H", "I", "COMMENT_all edges paired, centers solved"])

    def test_scoring_counts_every_3x3x3_move_and_stops_only_at_the_good_enough_length(self):
        from rubikscubennnsolver.RubiksCube444 import SOLVE_333_GOOD_ENOUGH

        # one move over the limit must not stop the search, so the shorter total after it is found
        cube, _proc, _command = self.run_phase2(
            ["SOLUTION (3 steps): C D E\n", "SOLUTION (2 steps): F G\n"],
            consider_solve_333=True,
            solve_333_lengths={"C D E": SOLVE_333_GOOD_ENOUGH + 1, "F G": SOLVE_333_GOOD_ENOUGH + 1},
        )

        self.assertEqual(cube.solution, ["F", "G", "COMMENT_all edges paired, centers solved"])


class PhaseTwoPortfolioTest(unittest.TestCase):
    class FakePhaseThree:
        def __init__(self):
            self.roots = None

        def solution_via_c(self, roots):
            self.roots = roots
            return 1, ("P1", "P2")

    class FakeCube:
        def __init__(self):
            self.state = ["x"] * 217
            self.solution = []
            self.lt_UD_centers_stage = PhaseTwoPortfolioTest.FakePhaseThree()

        def LR_centers_staged(self):
            return True

        def rotate(self, move):
            self.solution.append(move)
            if move == "A":
                self.state[UFBD_outer_x_centers_666[0]] = "A"
            elif move in ("B", "C"):
                self.state[UFBD_outer_x_centers_666[0]] = "B"

        def center_solution_leads_to_oll_parity(self):
            return {0} if self.state[UFBD_outer_x_centers_666[0]] == "A" else set()

        def get_kociemba_string(self, _all_squares):
            return self.state[UFBD_outer_x_centers_666[0]] * 216

        def print_cube_add_comment(self, _comment, _start):
            pass

    def test_phase_two_portfolio_deduplicates_roots_and_applies_selected_prefix(self):
        cube = self.FakeCube()

        RubiksCube666.stage_LR_and_UD_centers(cube, [("A",), ("B",), ("C",)])

        self.assertEqual(cube.solution, ["B", "P1", "P2"])
        self.assertEqual(
            cube.lt_UD_centers_stage.roots,
            [
                (0, "A" * 216, frozenset({0})),
                (1, "B" * 216, frozenset()),
            ],
        )


class Reduce555Test(unittest.TestCase):
    def test_reduce_555_daisies_the_centers_then_hands_the_wings_to_the_444(self):
        events = []

        class FakeDaisy:
            def solve_via_c(self):
                events.append("daisy")

        class FakeCube:
            solution = []
            lt_daisy_centers = FakeDaisy()
            daisy_solve_centers = RubiksCube666.daisy_solve_centers

            def reduced_to_555(self):
                return False

            def lt_init(self):
                events.append("lt_init")

            def stage_centers(self):
                events.append("stage")

            def pair_inside_edges_via_444(self):
                events.append("pair-444")

            def print_cube_add_comment(self, _comment, _start):
                pass

        RubiksCube666.reduce_555(FakeCube())

        self.assertEqual(events, ["lt_init", "stage", "daisy", "pair-444"])


if __name__ == "__main__":
    unittest.main()
