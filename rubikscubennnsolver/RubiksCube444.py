"""
4x4x4 solver: reduce the cube to a 3x3x3, then finish with the 3x3x3 solver.

A 4x4x4 has 24 centers (four per face), 24 wings (two per 3x3x3 edge), and 8
corners. Reduction pairs each wing with its partner and solves the centers so
the remaining puzzle is a 3x3x3. ``RubiksCube444.reduce_333`` runs two combined
C IDA searches; ``solve_333`` then solves the paired cube.

Phase 1 - stage all centers and EO the wings
    ``ida_search_444_phase1`` over the full 4x4x4 move set. Heuristic is
    the max of the 48-symmetry all-center table, the 51M LR-center table, and
    the high/low wing table (min over all 2048 even edge mappings). Orbit-0 OLL
    is required via ``--orbit0-need-even-w`` / ``--orbit0-need-odd-w``. The
    winning ``edge_mapping`` is recovered from the staged high/low state.

Phase 2 - pair all 12 edges and solve all centers
    ``ida_search_444_phase2`` over the phase-2 move set, using the dense
    all-edge pairing table and the ranked all-center cost table (70^3). Combined
    solutions that would cause PLL parity are skipped (``--avoid-pll``). When
    ``consider_solve_333`` is set, every PLL-free reduction at the shortest phase-2
    length and the next two lengths is requested (``--solution-count 0
    --extra-thresholds 2``) and scored with the 3x3x3 solver, shortest first.
    Reductions that reach the same 3x3x3 state are scored once. Scoring stops once an
    18-move 3x3x3 appears, or after 200 distinct 3x3x3 states, and the lowest total
    of phase 2 plus the 3x3x3 solve is kept.
"""

# standard libraries
import logging
import subprocess
from typing import List, Tuple

# rubiks cube libraries
from rubikscubennnsolver import RubiksCube, wing_str_map
from rubikscubennnsolver.LookupTable import download_file_if_needed
from rubikscubennnsolver.misc import SolveError
from rubikscubennnsolver.RubiksCube444Misc import highlow_edge_mapping_combinations
from rubikscubennnsolver.RubiksCubeHighLow import highlow_edge_values_444
from rubikscubennnsolver.swaps import swaps_444

logger = logging.getLogger(__name__)

# fmt: off
moves_444: Tuple[str] = (
    "U", "U'", "U2", "Uw", "Uw'", "Uw2",
    "L", "L'", "L2", "Lw", "Lw'", "Lw2",
    "F", "F'", "F2", "Fw", "Fw'", "Fw2",
    "R", "R'", "R2", "Rw", "Rw'", "Rw2",
    "B", "B'", "B2", "Bw", "Bw'", "Bw2",
    "D", "D'", "D2", "Dw", "Dw'", "Dw2",
    # slices...not used for now
    # "2U", "2U'", "2U2", "2D", "2D'", "2D2",
    # "2L", "2L'", "2L2", "2R", "2R'", "2R2",
    # "2F", "2F'", "2F2", "2B", "2B'", "2B2"
)

solved_444: str = "UUUUUUUUUUUUUUUURRRRRRRRRRRRRRRRFFFFFFFFFFFFFFFFDDDDDDDDDDDDDDDDLLLLLLLLLLLLLLLLBBBBBBBBBBBBBBBB"
ALL_EDGES_PAIRED_TABLE_444 = "lookup-tables/lookup-table-4x4x4-step33-all-edges-paired.cost-only.bin"
PHASE2_CENTERS_TABLE_444 = "lookup-tables/lookup-table-4x4x4-step31-all-centers.cost-only.bin"
PHASE1_ALL_CENTERS_TABLE_444 = (
    "lookup-tables/lookup-table-4x4x4-step12-all-centers-stage-symmetry.cost-only.bin"
)
PHASE1_ALL_CENTERS_INDEX_444 = f"{PHASE1_ALL_CENTERS_TABLE_444}.symmetry-index.bin"
PHASE1_LR_CENTERS_TABLE_444 = "lookup-tables/lookup-table-4x4x4-step14-LR-centers-stage.cost-only.bin"
PHASE1_HIGHLOW_EDGES_TABLE_444 = "lookup-tables/lookup-table-4x4x4-step23-highlow-edges-edges.cost-only.bin"
PHASE1_HIGHLOW_TARGET_444 = "UDDUUDDUDUDUUDUDDUUDDUUDDUDUUDUDDUUDDUUDUDDUUDDU"
# Phase 2 scores up to this many distinct 3x3x3 states, one per PLL-free reduction, with the 3x3x3
# solver and keeps the lowest total. Reductions that differ only by commuting moves reach the same
# 3x3x3, so they are scored once. On the first 40 cubes of utils/10k-444-cubes.json (same phase 1 for
# each) the mean total was 46.35 moves with no extra lengths, 45.62 for 50 states with 2 extra lengths,
# 45.45 for 200, and 45.42 for 1000 (or 4 extra lengths); phase 2 plus scoring took 1.05, 3.65, 5.51
# and 5.85 s on average (worst 7.9, 13.3, 16.6 and 24.2 s).
PHASE2_SOLUTIONS_TO_EVALUATE = 200
# After the shortest phase-2 length, also stream the reductions of this many longer lengths (a longer
# phase 2 can reach a 3x3x3 that kociemba solves in fewer moves). 0 scores only the shortest length.
PHASE2_EXTRA_LENGTHS = 2
# Stop scoring as soon as the 3x3x3 solve is this many moves or fewer.
SOLVE_333_GOOD_ENOUGH = 18

centers_444: Tuple[int] = (
    6, 7, 10, 11,  # Upper
    22, 23, 26, 27,  # Left
    38, 39, 42, 43,  # Front
    54, 55, 58, 59,  # Right
    70, 71, 74, 75,  # Back
    86, 87, 90, 91,  # Down
)

corners_444: Tuple[int] = (
    1, 4, 13, 16,  # Upper
    17, 20, 29, 32,  # Left
    33, 36, 45, 48,  # Front
    49, 52, 61, 64,  # Right
    65, 68, 77, 80,  # Back
    81, 84, 93, 96,  # Down
)

edges_444: Tuple[int] = (
    2, 3, 5, 8, 9, 12, 14, 15,  # Upper
    18, 19, 21, 24, 25, 28, 30, 31,  # Left
    34, 35, 37, 40, 41, 44, 46, 47,  # Front
    50, 51, 53, 56, 57, 60, 62, 63,  # Right
    66, 67, 69, 72, 73, 76, 78, 79,  # Back
    82, 83, 85, 88, 89, 92, 94, 95,  # Down
)

edge_orbit_0_444: Tuple[int] = (
    2, 3, 8, 12, 15, 14, 9, 5,  # Upper
    18, 19, 24, 28, 31, 30, 25, 21,  # Left
    34, 35, 40, 44, 47, 46, 41, 37,  # Front
    50, 51, 56, 60, 62, 63, 57, 53,  # Right
    66, 67, 72, 76, 79, 78, 73, 69,  # Back
    82, 83, 88, 92, 95, 94, 89, 85,  # Down
)

wings_444: Tuple[int] = (
    2, 3, 5, 9, 8, 12, 14, 15,  # Upper
    21, 25, 24, 28,  # Left
    53, 57, 56, 60,  # Right
    82, 83, 85, 89, 88, 92, 94, 95,  # Back
)

wings_for_edges_recolor_pattern_444: Tuple[Tuple[str, int, int]] = (
    ("0", 2, 67),  # Upper
    ("1", 3, 66),
    ("2", 5, 18),
    ("3", 8, 51),
    ("4", 9, 19),
    ("5", 12, 50),
    ("6", 14, 34),
    ("7", 15, 35),
    ("8", 21, 72),  # Left
    ("9", 24, 37),
    ("a", 25, 76),
    ("b", 28, 41),
    ("c", 53, 40),  # Right
    ("d", 56, 69),
    ("e", 57, 44),
    ("f", 60, 73),
    ("g", 82, 46),  # Down
    ("h", 83, 47),
    ("i", 85, 31),
    ("j", 88, 62),
    ("k", 89, 30),
    ("l", 92, 63),
    ("m", 94, 79),
    ("n", 95, 78),
)

reduce333_orient_edges_tuples: Tuple[Tuple[int, int]] = (
    (2, 67), (3, 66), (5, 18), (8, 51), (9, 19), (12, 50), (14, 34), (15, 35),  # Upper
    (18, 5), (19, 9), (21, 72), (24, 37), (25, 76), (28, 41), (30, 89), (31, 85),  # Left
    (34, 14), (35, 15), (37, 24), (40, 53), (41, 28), (44, 57), (46, 82), (47, 83),  # Front
    (50, 12), (51, 8), (53, 40), (56, 69), (57, 44), (60, 73), (62, 88), (63, 92),  # Right
    (66, 3), (67, 2), (69, 56), (72, 21), (73, 60), (76, 25), (78, 95), (79, 94),  # Back
    (82, 46), (83, 47), (85, 31), (88, 62), (89, 30), (92, 63), (94, 79), (95, 78),  # Down
)

paired_edges_444: Tuple[Tuple[int, int]] = (
    (2, 3), (8, 12), (15, 14), (9, 5),  # Upper
    (18, 19), (24, 28), (31, 30), (25, 21),  # Left
    (34, 35), (40, 44), (47, 46), (41, 37),  # Front
    (50, 51), (56, 60), (62, 63), (57, 53),  # Right
    (66, 67), (72, 76), (79, 78), (73, 69),  # Back
    (82, 83), (88, 92), (95, 94), (89, 85),  # Down
)
# fmt: on


def edges_recolor_pattern_444(state: List[int], only_colors: List[str] = None) -> str:
    """
    Args:
        state: the cube state
        only_colors: only re-color this subset of wings

    Returns:
        the re-colored cube
    """

    edge_map = {
        "UB": [],
        "UL": [],
        "UR": [],
        "UF": [],
        "LB": [],
        "LF": [],
        "RB": [],
        "RF": [],
        "DB": [],
        "DL": [],
        "DR": [],
        "DF": [],
        "--": [],
    }

    # Record the two edge_indexes for each of the 12 edges
    for edge_index, square_index, partner_index in wings_for_edges_recolor_pattern_444:
        square_value = state[square_index]
        partner_value = state[partner_index]
        wing_str = wing_str_map[square_value + partner_value]
        edge_map[wing_str].append(edge_index)

    # Where is the other wing_str like us?
    for edge_index, square_index, partner_index in wings_for_edges_recolor_pattern_444:
        square_value = state[square_index]
        partner_value = state[partner_index]
        wing_str = wing_str_map[square_value + partner_value]

        if only_colors and wing_str not in only_colors:
            state[square_index] = "-"
            state[partner_index] = "-"
        else:
            if wing_str == "--":
                state[square_index] = "-"
                state[partner_index] = "-"
            else:
                for tmp_index in edge_map[wing_str]:
                    if tmp_index != edge_index:
                        state[square_index] = tmp_index
                        state[partner_index] = tmp_index
                        break
                else:
                    raise Exception("could not find tmp_index")

    return "".join(state)


class RubiksCube444(RubiksCube):
    reduce333_orient_edges_tuples = reduce333_orient_edges_tuples

    def sanity_check(self) -> None:
        """
        Verify the cube is valid
        """
        self._sanity_check("corners", corners_444, 4)
        self._sanity_check("centers", centers_444, 4)
        self._sanity_check("edge-orbit-0", edge_orbit_0_444, 8)

    def highlow_edges_state(self, edges_to_flip: List[str]) -> str:
        """
        Args:
            edges_to_flip: a list of wings to flip

        Returns:
            the high/low state of the cube
        """
        state = self.state

        if edges_to_flip:
            result = []
            for x, y in self.reduce333_orient_edges_tuples:
                state_x = state[x]
                state_y = state[y]
                high_low = highlow_edge_values_444[(x, y, state_x, state_y)]
                wing_str = wing_str_map[state_x + state_y]

                if wing_str in edges_to_flip:
                    if high_low == "U":
                        high_low = "D"
                    else:
                        high_low = "U"

                result.append(high_low)
        else:
            result = [
                highlow_edge_values_444[(x, y, state[x], state[y])] for (x, y) in self.reduce333_orient_edges_tuples
            ]

        result = "".join(result)
        return result

    def highlow_edges_print(self) -> None:
        """
        Print the high/low state of the cube
        """

        # save cube state
        original_state = self.state[:]
        original_solution = self.solution[:]

        self.nuke_corners()
        self.nuke_centers()

        orient_edge_state = list(self.highlow_edges_state(self.edge_mapping))
        orient_edge_state_index = 0
        for side in list(self.sides.values()):
            for square_index in side.edge_pos:
                self.state[square_index] = orient_edge_state[orient_edge_state_index]
                orient_edge_state_index += 1
        self.print_cube("high/low edges")

        self.state = original_state[:]
        self.solution = original_solution[:]

    def lt_init(self) -> None:
        """
        Initialize all lookup tables
        """
        if self.lt_init_called:
            return
        self.lt_init_called = True

    def phase1(self, multiplier: float = None) -> None:
        """Stage all centers and EO the wings with ``ida_search_444_phase1``."""
        tmp_solution_len = len(self.solution)
        for filename in (
            PHASE1_ALL_CENTERS_TABLE_444,
            PHASE1_ALL_CENTERS_INDEX_444,
            PHASE1_LR_CENTERS_TABLE_444,
            PHASE1_HIGHLOW_EDGES_TABLE_444,
        ):
            download_file_if_needed(filename)

        highlow = ["."] * len(self.state)
        for (square, _), value in zip(
            self.reduce333_orient_edges_tuples,
            self.highlow_edges_state(None),
        ):
            highlow[square] = value
        cmd = [
            "./ida_search_444_phase1",
            "--kociemba",
            self.get_kociemba_string(True),
            "--highlow",
            "".join(highlow[1:]),
            "--all-center-cost",
            PHASE1_ALL_CENTERS_TABLE_444,
            "--all-center-index",
            PHASE1_ALL_CENTERS_INDEX_444,
            "--lr-cost",
            PHASE1_LR_CENTERS_TABLE_444,
            "--wing-cost",
            PHASE1_HIGHLOW_EDGES_TABLE_444,
        ]
        if multiplier:
            cmd.extend(("--multiplier", str(multiplier)))
        if 0 in self.center_solution_leads_to_oll_parity():
            cmd.append("--orbit0-need-odd-w")
        else:
            cmd.append("--orbit0-need-even-w")
        logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
        output = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True)
        self.solve_via_c_output = output
        solution = None
        for line in output.splitlines():
            logger.info("%s", line)
            if line.startswith("SOLUTION") and solution is None:
                solution = tuple(line.split(":", 1)[1].strip().split())
        if solution is None:
            raise SolveError(f"ida_search_444_phase1 returned no solution\n{output}")
        for step in solution:
            self.rotate(step)

        self.edge_mapping = None
        mappings = [None]
        for mapping_groups in highlow_edge_mapping_combinations.values():
            mappings.extend(mapping_groups)
        for mapping in mappings:
            if self.highlow_edges_state(mapping) == PHASE1_HIGHLOW_TARGET_444:
                self.edge_mapping = mapping or []
                break
        if self.edge_mapping is None:
            raise SolveError(
                "phase 1 solution did not produce a valid high/low edge mapping: "
                f"{solution}, {self.highlow_edges_state(None)}\n{output}"
            )
        if 0 in self.center_solution_leads_to_oll_parity():
            raise SolveError("phase 1 solution left orbit-0 OLL parity")
        self.highlow_edges_print()
        self.print_cube_add_comment("centers staged, edges EOed into high/low groups", tmp_solution_len)

    def phase2(self, consider_solve_333: bool) -> None:
        """Pair all 12 edges and solve the centers with ``ida_search_444_phase2``."""
        original_state = self.state[:]
        original_solution = self.solution[:]
        want = PHASE2_SOLUTIONS_TO_EVALUATE if consider_solve_333 else 1
        chosen = None
        best_total = None
        scored = 0
        scored_states = set()

        download_file_if_needed(ALL_EDGES_PAIRED_TABLE_444)
        download_file_if_needed(PHASE2_CENTERS_TABLE_444)
        cmd = [
            "./ida_search_444_phase2",
            "--kociemba",
            self.get_kociemba_string(True),
            "--edge-pairing-cost",
            ALL_EDGES_PAIRED_TABLE_444,
            "--center-cost",
            PHASE2_CENTERS_TABLE_444,
            "--avoid-pll",
        ]
        if consider_solve_333:
            # every PLL-free reduction at the shortest phase-2 length
            cmd.extend(("--solution-count", "0"))
            if PHASE2_EXTRA_LENGTHS:
                cmd.extend(("--extra-thresholds", str(PHASE2_EXTRA_LENGTHS)))
        logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
        lines = []
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        ) as proc:
            for line in proc.stdout:
                lines.append(line)
                logger.info("%s", line.rstrip("\n"))
                if not line.startswith("SOLUTION"):
                    continue
                solution = tuple(line.split(":", 1)[1].strip().split())
                self.state = original_state[:]
                self.solution = original_solution[:]
                for step in solution:
                    self.rotate(step)
                if not self.reduced_to_333():
                    proc.terminate()
                    proc.wait()
                    raise SolveError(f"ida_search_444_phase2 did not reduce to 3x3x3: {solution}")
                if self.edge_solution_leads_to_pll_parity():
                    continue
                if not consider_solve_333:
                    chosen = solution
                    proc.terminate()
                    proc.wait()
                    break
                # Reductions that differ only by commuting moves reach the same 3x3x3 and kociemba would
                # return the same answer, so each distinct 3x3x3 is scored once and counts once.
                reduced_333 = self.get_kociemba_string(False)
                if reduced_333 in scored_states:
                    continue
                scored_states.add(reduced_333)
                tmp_solution_len = len(self.solution)
                self.solve_333(log_cube=False)
                # log_cube=False adds no comment step, so every step after the reduction is a 3x3x3 move
                length_333 = len(self.solution[tmp_solution_len:])
                total = len(solution) + length_333
                desc = f"phase 2 is {len(solution)} steps, solve 333 in {length_333} steps, total {total}"
                if best_total is None or total < best_total:
                    logger.info("%s (NEW MIN)", desc)
                    best_total = total
                    chosen = solution
                else:
                    logger.info("%s", desc)
                scored += 1
                if length_333 <= SOLVE_333_GOOD_ENOUGH or scored >= want:
                    proc.terminate()
                    proc.wait()
                    break
            else:
                returncode = proc.wait()
                if chosen is None:
                    raise SolveError(f"ida_search_444_phase2 failed with exit {returncode}\n{''.join(lines)}")

        self.solve_via_c_output = "".join(lines)
        if chosen is None:
            raise SolveError(f"ida_search_444_phase2 returned no PLL-free solution\n{''.join(lines)}")

        self.state = original_state[:]
        self.solution = original_solution[:]
        tmp_solution_len = len(self.solution)
        for step in chosen:
            self.rotate(step)
        self.print_cube_add_comment("all edges paired, centers solved", tmp_solution_len)

    def reduced_to_333(self) -> bool:
        if "".join(self.state[x] for x in centers_444) != "UUUULLLLFFFFRRRRBBBBDDDD":
            return False

        # verify the edges are paired
        for x, y in paired_edges_444:
            if self.state[x] != self.state[y]:
                return False

        return True

    def reduce_333(self, consider_solve_333: bool = True) -> None:
        if self.reduced_to_333():
            return

        self.phase1()
        self.phase2(consider_solve_333=consider_solve_333)


def rotate_444(cube: List[str], step: str) -> List[str]:
    """
    Args:
        cube: the cube to manipulate
        step: the move to apply to the cube

    Returns:
        the cube state after applying ``step``
    """
    return [cube[x] for x in swaps_444[step]]
