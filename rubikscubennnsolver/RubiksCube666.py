"""
6x6x6 solver: reduce the cube to a 5x5x5, then finish with the 5x5x5 solver.

A 6x6x6 has 96 centers (16 per face: four inner x-centers, four outer x-centers,
and eight oblique edges), two orbits of wings, and 8 corners. Reduction solves
the inner x-centers, pairs every oblique pair, and pairs the inside orbit of
wings so the remaining puzzle is a 5x5x5. ``RubiksCube666.reduce_555`` does
that reduction; ``group_edges`` (via the 5x5x5 solver) then pairs the outer
wings and ``solve_333`` finishes the cube.

Each IDA phase is guided by prune tables. Phases 2 and 3 are searched as a
portfolio: many solutions of the earlier phase are collected, the next phase
is solved from those endpoints, and the shortest combined path is kept.

Phase 1 - stage the inner x-centers
    The inner x-centers move like 4x4x4 centers, so the 4x4x4 all-center
    staging table is the exact distance. Every shortest solution is kept.
    This phase owns orbit-1 OLL.

Phase 2 - stage the LR obliques and outer x-centers
    The 128 distinct phase-1 endings with the lowest phase-2 heuristic become
    roots of one search. A symmetry-reduced C(24,8)^2 table of the LR left and
    right obliques (depth mod 3) and a C(24,8) outer x-center table guide it.
    It preserves phase 1 by forbidding 3Xw quarter turns. The first root that
    solves at the shortest depth is kept with up to 32 of its solutions.

Phase 3 - stage UD left/right obliques and outer x-centers
    Ranked pairwise tables move the UD left/right obliques and outer x-centers
    onto UD, searched from all distinct phase-2 endpoints in one C process.
    This phase owns orbit-0 OLL. The search keeps the shortest phase-2 plus
    phase-3 pair.

Phase 4 - daisy-solve all centers
    Three 70^5 inner-x-spine tables guide a dedicated C IDA. Every table sees
    all three inner x-center orbits plus both obliques from one axis. That
    pairs every oblique and solves every inner x-center. Outer x-centers are
    left for the 5x5x5.

Phase 5 - EO the inside wings
    The inside wings are then paired by ``pair_inside_edges_via_444``, which maps
    the 6x6x6 slices a 4x4x4 can see onto a fake 4x4x4 and runs the whole 4x4x4
    reduction on it. That is where the inside wings get EOed, so the 6x6x6 needs
    no EO phase of its own. Those moves leave the daisy intact because the fake
    4x4x4 ends with its own centers solved.

Low-memory phases 1-3
    The phase-2 pair table is read at random, so it must fit in RAM. When
    MemAvailable is below LR_OBLIQUE_PAIR_RAM_BYTES_666, or the table is
    missing and the machine cannot build it, phases 1 and 2 are replaced by:

    - phase 1: stage the LR inner x-centers, keeping every shortest solution;
    - phase 2: stage the UD inner x-centers and pair the LR obliques, searched
      from the distinct phase-1 endings with the LR bar table. This phase owns
      orbit-1 OLL;
    - phase 3: stage the remaining LR centers on a fake 5x5x5, keeping 64
      solutions.

    The UD staging, daisy and inside-wing phases (3-5 above) then run
    unchanged from those endpoints.

Outer wings
    ``group_edges`` pairs the outer wings on a fake 5x5x5 whose midges are the
    paired inside wings. Its corners, centers and edges are this cube's, so the
    3x3x3 it leaves is the one ``solve_333`` solves. The fake 5x5x5 therefore
    scores its phase-6 candidates by their 3x3x3 solve, as a top-level 5x5x5
    does. Every larger cube does the same for its last wing orbit.
"""

# standard libraries
import logging
import os
import subprocess
import sys
import tempfile

# rubiks cube libraries
from rubikscubennnsolver import SolveError
from rubikscubennnsolver.LookupTable import download_file_if_needed
from rubikscubennnsolver.RubiksCube444 import RubiksCube444, solved_444
from rubikscubennnsolver.RubiksCube555 import RubiksCube555, available_ram_bytes, solved_555
from rubikscubennnsolver.RubiksCubeNNNEvenEdges import RubiksCubeNNNEvenEdges
from rubikscubennnsolver.swaps import swaps_666

logger = logging.getLogger(__name__)


# fmt: off
moves_666 = (
    "U", "U'", "U2", "Uw", "Uw'", "Uw2", "3Uw", "3Uw'", "3Uw2",
    "L", "L'", "L2", "Lw", "Lw'", "Lw2", "3Lw", "3Lw'", "3Lw2",
    "F", "F'", "F2", "Fw", "Fw'", "Fw2", "3Fw", "3Fw'", "3Fw2",
    "R", "R'", "R2", "Rw", "Rw'", "Rw2", "3Rw", "3Rw'", "3Rw2",
    "B", "B'", "B2", "Bw", "Bw'", "Bw2", "3Bw", "3Bw'", "3Bw2",
    "D", "D'", "D2", "Dw", "Dw'", "Dw2", "3Dw", "3Dw'", "3Dw2",
    # slices...not used for now
    # "2U", "2U'", "2U2", "2D", "2D'", "2D2",
    # "2L", "2L'", "2L2", "2R", "2R'", "2R2",
    # "2F", "2F'", "2F2", "2B", "2B'", "2B2",
    # "3U", "3U'", "3U2", "3D", "3D'", "3D2",
    # "3L", "3L'", "3L2", "3R", "3R'", "3R2",
    # "3F", "3F'", "3F2", "3B", "3B'", "3B2"
)
solved_666 = "UUUUUUUUUUUUUUUUUUUUUUUUUUUUUUUUUUUURRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"

# state squares in get_kociemba_string(True) order: U R F D L B
kociemba_order_666 = (
    tuple(range(1, 37)) + tuple(range(109, 145)) + tuple(range(73, 109))
    + tuple(range(181, 217)) + tuple(range(37, 73)) + tuple(range(145, 181))
)

corners_666 = (
    1, 6, 31, 36,
    37, 42, 67, 72,
    73, 78, 103, 108,
    109, 114, 139, 144,
    145, 150, 175, 180,
    181, 186, 211, 216,
)

inner_x_centers_666 = (
    15, 16, 21, 22,  # Upper
    51, 52, 57, 58,  # Left
    87, 88, 93, 94,  # Front
    123, 124, 129, 130,  # Right
    159, 160, 165, 166,  # Back
    195, 196, 201, 202,  # Down
)

outer_x_centers_666 = (
    8, 11, 26, 29,
    44, 47, 62, 65,
    80, 83, 98, 101,
    116, 119, 134, 137,
    152, 155, 170, 173,
    188, 191, 206, 209,
)

centers_666 = (
    8, 9, 10, 11, 14, 15, 16, 17, 20, 21, 22, 23, 26, 27, 28, 29,  # Upper
    44, 45, 46, 47, 50, 51, 52, 53, 56, 57, 58, 59, 62, 63, 64, 65,  # Left
    80, 81, 82, 83, 86, 87, 88, 89, 92, 93, 94, 95, 98, 99, 100, 101,  # Front
    116, 117, 118, 119, 122, 123, 124, 125, 128, 129, 130, 131, 134, 135, 136, 137,  # Right
    152, 153, 154, 155, 158, 159, 160, 161, 164, 165, 166, 167, 170, 171, 172, 173,  # Back
    188, 189, 190, 191, 194, 195, 196, 197, 200, 201, 202, 203, 206, 207, 208, 209,  # Down
)

oblique_edges_666 = (
    9, 10, 14, 17, 20, 23, 27, 28,  # Upper
    45, 46, 50, 53, 56, 59, 63, 64,  # Left
    81, 82, 86, 89, 92, 95, 99, 100,  # Front
    117, 118, 122, 125, 128, 131, 135, 136,  # Right
    153, 154, 158, 161, 164, 167, 171, 172,  # Back
    189, 190, 194, 197, 200, 203, 207, 208,  # Down
)

left_oblique_edges_666 = (
    9, 17, 28, 20,
    45, 53, 64, 56,
    81, 89, 100, 92,
    117, 125, 136, 128,
    153, 161, 172, 164,
    189, 197, 208, 200,
)

right_oblique_edges_666 = (
    10, 23, 27, 14,
    46, 59, 63, 50,
    82, 95, 99, 86,
    118, 131, 135, 122,
    154, 167, 171, 158,
    190, 203, 207, 194,
)

UFBD_left_oblique_edges_666 = (
    9, 17, 20, 28,  # Upper
    81, 89, 92, 100,  # Front
    153, 161, 164, 172,  # Back
    189, 197, 200, 208,  # Down
)

UFBD_right_oblique_edges_666 = (
    10, 14, 23, 27,  # Upper
    82, 86, 95, 99,  # Front
    154, 158, 167, 171,  # Back
    190, 194, 203, 207,  # Down
)

UFBD_outer_x_centers_666 = (
    8, 11, 26, 29,  # Upper
    80, 83, 98, 101,  # Front
    152, 155, 170, 173,  # Back
    188, 191, 206, 209,  # Down
)

UFBD_inner_x_centers_666 = (
    15, 16, 21, 22,  # Upper
    87, 88, 93, 94,  # Front
    159, 160, 165, 166,  # Back
    195, 196, 201, 202,  # Down
)

edge_orbit_0 = (
    2, 5, 12, 30, 35, 32, 25, 7,
    38, 41, 48, 66, 71, 68, 61, 43,
    74, 77, 84, 102, 107, 104, 97, 79,
    110, 113, 120, 138, 143, 140, 133, 115,
    146, 149, 156, 174, 179, 176, 169, 151,
    182, 185, 192, 210, 215, 212, 205, 187,
)

edge_orbit_1 = (
    3, 4, 18, 24, 34, 33, 19, 13,
    39, 40, 54, 60, 70, 69, 55, 49,
    75, 76, 90, 96, 106, 105, 91, 85,
    111, 112, 126, 132, 142, 141, 127, 121,
    147, 148, 162, 168, 178, 177, 163, 157,
    183, 184, 198, 204, 214, 213, 199, 193,
)

edges_partner_666 = {
    2: 149,
    3: 148,
    4: 147,
    5: 146,
    7: 38,
    12: 113,
    13: 39,
    18: 112,
    19: 40,
    24: 111,
    25: 41,
    30: 110,
    32: 74,
    33: 75,
    34: 76,
    35: 77,
    38: 7,
    39: 13,
    40: 19,
    41: 25,
    43: 156,
    48: 79,
    49: 162,
    54: 85,
    55: 168,
    60: 91,
    61: 174,
    66: 97,
    68: 205,
    69: 199,
    70: 193,
    71: 187,
    74: 32,
    75: 33,
    76: 34,
    77: 35,
    79: 48,
    84: 115,
    85: 54,
    90: 121,
    91: 60,
    96: 127,
    97: 66,
    102: 133,
    104: 182,
    105: 183,
    106: 184,
    107: 185,
    110: 30,
    111: 24,
    112: 18,
    113: 12,
    115: 84,
    120: 151,
    121: 90,
    126: 157,
    127: 96,
    132: 163,
    133: 102,
    138: 169,
    140: 192,
    141: 198,
    142: 204,
    143: 210,
    146: 5,
    147: 4,
    148: 3,
    149: 2,
    151: 120,
    156: 43,
    157: 126,
    162: 49,
    163: 132,
    168: 55,
    169: 138,
    174: 61,
    176: 215,
    177: 214,
    178: 213,
    179: 212,
    182: 104,
    183: 105,
    184: 106,
    185: 107,
    187: 71,
    192: 140,
    193: 70,
    198: 141,
    199: 69,
    204: 142,
    205: 68,
    210: 143,
    212: 179,
    213: 178,
    214: 177,
    215: 176,
}
# fmt: on


# fmt: off
PHASE5_ILLEGAL_MOVES = (
    "3Rw", "3Rw'",
    "3Lw", "3Lw'",
    "3Fw", "3Fw'",
    "3Bw", "3Bw'",
    "3Uw", "3Uw'",
    "3Dw", "3Dw'",
    "Rw", "Rw'",
    "Lw", "Lw'",
    "Fw", "Fw'",
    "Bw", "Bw'",
    "Uw", "Uw'",
    "Dw", "Dw'",
)

# fmt: on


# ==================================================
# phase 1
# stage the inner x-centers of all three axes
# ==================================================
INNER_X_ALL_CENTERS_TABLE_666 = "lookup-tables/lookup-table-4x4x4-step12-all-centers-stage-symmetry.cost-only.bin"
INNER_X_ALL_CENTERS_INDEX_666 = f"{INNER_X_ALL_CENTERS_TABLE_666}.symmetry-index.bin"
UD_INNER_X_STAGE_TABLE_666 = "lookup-tables/lookup-table-6x6x6-step11-UD-inner-x-centers-stage-binary.cost-only.bin"


class LookupTableIDA666InnerXCentersStage:
    """
    Stage the 24 inner x-centers: UD on U/D, LR on L/R and FB on F/B.

    Only 3Xw quarter turns move inner x-centers between faces, and they act on
    them exactly as 4x4x4 wide turns act on the 4x4x4 centers; every other move
    only spins a face. The 4x4x4 all-center staging table (48-symmetry reduced)
    is therefore the exact phase-1 distance. The C search reads the 6x6x6 UD
    inner-x table for each axis first: each axis alone is a lower bound and
    that table stays in cache, so most nodes never touch the larger table.

                 . . . . . .
                 . . . . . .
                 . . U U . .
                 . . U U . .
                 . . . . . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . L L . .  . . F F . .  . . L L . .  . . F F . .
    . . L L . .  . . F F . .  . . L L . .  . . F F . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . . . . .
                 . . U U . .
                 . . U U . .
                 . . . . . .
                 . . . . . .

    Every move is legal. This phase owns orbit-1 OLL: its 3Xw quarter-turn
    count fixes the inside-wing parity, and no later phase makes a 3Xw quarter
    turn. ``--solution-count 0`` collects every shortest solution so phase 2
    can search from each distinct ending.
    """

    def __init__(self, parent):
        self.parent = parent
        download_file_if_needed(INNER_X_ALL_CENTERS_TABLE_666)
        download_file_if_needed(INNER_X_ALL_CENTERS_INDEX_666)
        download_file_if_needed(UD_INNER_X_STAGE_TABLE_666)

    def solutions_via_c(self):
        """Return every shortest phase-1 solution as a tuple of moves."""
        orbits_with_oll = self.parent.center_solution_leads_to_oll_parity()
        cmd = [
            "./ida_search_666_centers_stage",
            "--kociemba",
            self.parent.get_kociemba_string(True),
            "--stage-inner-x",
            "--all-center-cost",
            INNER_X_ALL_CENTERS_TABLE_666,
            "--all-center-index",
            INNER_X_ALL_CENTERS_INDEX_666,
            "--inner-x-axis-cost",
            UD_INNER_X_STAGE_TABLE_666,
            "--orbit1-need-odd-w" if 1 in orbits_with_oll else "--orbit1-need-even-w",
            "--solution-count",
            "0",
        ]
        logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
        output = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True)
        self.parent.solve_via_c_output = output
        solutions = []
        for line in output.splitlines():
            logger.info("%s", line)
            if line.startswith("SOLUTION"):
                solutions.append(tuple(line.split(":", 1)[1].strip().split()))
        if not solutions:
            raise SolveError(f"ida_search_666_centers_stage returned no phase-1 solution\n{output}")
        return solutions


# ==================================================
# phase 2
# stage the LR obliques and outer x-centers
# ==================================================
# Built in rubiks-cube-lookup-tables by `make 666-lr-oblique-pair`.
LR_OBLIQUE_PAIR_TABLE_666 = "lookup-tables/lookup-table-6x6x6-phase2-LR-oblique-pair.sym-mod3.bin"
# The 8.5 GB table plus headroom. Phase 2 reads it at random, so a table that does not fit in RAM thrashes.
LR_OBLIQUE_PAIR_RAM_BYTES_666 = 10 * 10**9
# `make 666-lr-oblique-pair` peaks at about 33 GB while it runs.
LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666 = 36 * 10**9
PHASE2_ROOT_CAP_666 = 128
PHASE2_SOLUTION_COUNT_666 = 32


def use_lr_oblique_pair_table():
    """
    True when phases 1 and 2 can use the LR oblique pair table, False for the low-memory phases.

    A machine without the RAM to hold the table always uses the low-memory phases. A missing
    table falls back too, unless the machine has enough free RAM to run ``make 666-lr-oblique-pair``,
    in which case the solve stops with that command instead.
    """
    available = available_ram_bytes()
    if available is not None and available < LR_OBLIQUE_PAIR_RAM_BYTES_666:
        logger.warning(
            "%.1f GB of RAM is available, less than the %.0f GB needed to hold %s; "
            "using the low-memory 6x6x6 phases 1-3",
            available / 1e9,
            LR_OBLIQUE_PAIR_RAM_BYTES_666 / 1e9,
            LR_OBLIQUE_PAIR_TABLE_666,
        )
        return False
    if os.path.exists(LR_OBLIQUE_PAIR_TABLE_666):
        return True
    if available is not None and available >= LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666:
        print(
            f"{available / 1e9:.0f} GB of RAM is available, enough to build the 6x6x6 LR oblique pair table "
            f"(about {LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666 / 1e9:.0f} GB).",
            file=sys.stderr,
        )
        download_file_if_needed(LR_OBLIQUE_PAIR_TABLE_666)
    logger.warning(
        "%s is missing and this machine has %s of RAM available, less than the %.0f GB needed to build it; "
        "using the low-memory 6x6x6 phases 1-3",
        LR_OBLIQUE_PAIR_TABLE_666,
        "an unknown amount" if available is None else f"{available / 1e9:.1f} GB",
        LR_OBLIQUE_PAIR_BUILD_RAM_BYTES_666 / 1e9,
    )
    return False


class LookupTableIDA666LRCentersStage:
    """
    With the inner x-centers staged, move the LR left obliques, right obliques
    and outer x-centers onto L and R.

                 . . . . . .
                 . x x x x .
                 . x . . x .
                 . x . . x .
                 . x x x x .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . L L L L .  . x x x x .  . L L L L .  . x x x x .
    . L . . L .  . x . . x .  . L . . L .  . x . . x .
    . L . . L .  . x . . x .  . L . . L .  . x . . x .
    . L L L L .  . x x x x .  . L L L L .  . x x x x .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . x x x x .
                 . x . . x .
                 . x . . x .
                 . x x x x .
                 . . . . . .

    Every move except the 3Xw quarter turns is legal, so the inner x-centers
    stay staged and orbit-1 parity does not change. The cost is the max of:

    - the joint left + right oblique table. C(24,8)^2 states reduce under the
      16 LR-axis symmetries to 33,916,035,311 cells, stored as depth mod 3 in
      two bits each (8.5 GB). The search carries each node's exact depth and
      reads a child's from it, since the two differ by at most one.
    - the outer x-center distance, a C(24,8) breadth-first table the C search
      builds at startup.

    ``solutions_via_c(roots)`` searches the phase-1 endings with the lowest
    phase-2 heuristic in one process. It returns the first root that solves at
    the shortest depth with up to PHASE2_SOLUTION_COUNT_666 of its shortest
    solutions, which phase 3 then searches as a portfolio.
    """

    def __init__(self, parent):
        self.parent = parent
        download_file_if_needed(LR_OBLIQUE_PAIR_TABLE_666)

    def solutions_via_c(self, roots, root_cap=PHASE2_ROOT_CAP_666, solution_count=PHASE2_SOLUTION_COUNT_666):
        """
        Return ``(root_index, solutions)``.

        ``roots`` is ``(index, kociemba)`` for each distinct phase-1 ending.
        """
        with tempfile.NamedTemporaryFile(mode="w", prefix="666-phase2-roots-", suffix=".txt", delete=False) as fh:
            roots_filename = fh.name
            for root_index, kociemba in roots:
                fh.write(f"{root_index},0,0,{kociemba}\n")

        cmd = [
            "./ida_search_666_centers_stage",
            "--stage-lr-centers",
            "--lr-oblique-pair-cost",
            LR_OBLIQUE_PAIR_TABLE_666,
            "--kociemba-file",
            roots_filename,
            "--root-cap",
            str(root_cap),
            "--solution-count",
            str(solution_count),
        ]
        try:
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
                returncode = proc.wait()
        finally:
            os.unlink(roots_filename)

        output = "".join(lines)
        self.parent.solve_via_c_output = output
        root_index = None
        solutions = []
        for line in output.splitlines():
            if line.startswith("ROOT_INDEX "):
                root_index = int(line.split()[1])
            elif line.startswith("SOLUTION"):
                solutions.append(tuple(line.split(":", 1)[1].strip().split()))

        if root_index is None or not solutions:
            raise SolveError(f"ida_search_666_centers_stage failed with exit {returncode}\n{output}")
        return root_index, solutions


# ==================================================
# low-memory phase 1
# stage LR inner x-centers
# ==================================================
UD_INNER_X_ORBIT1_EVEN_TABLE_666 = (
    "lookup-tables/lookup-table-6x6x6-step11-UD-inner-x-centers-stage-orbit1-even.cost-only.bin"
)
UD_INNER_X_ORBIT1_ODD_TABLE_666 = (
    "lookup-tables/lookup-table-6x6x6-step11-UD-inner-x-centers-stage-orbit1-odd.cost-only.bin"
)
# Built with the other 6x6 tables by `make 666-tables`.
LR_BAR_TABLE_666 = "lookup-tables/lookup-table-6x6x6-phase2-LR-oblique-bars.sym-depth3.hash.bin"
LR_INNER_X_STAGE_TABLE_666 = "lookup-tables/lookup-table-6x6x6-step12-LR-inner-x-centers-stage-binary.cost-only.bin"
LOW_MEMORY_PHASE2_ROOT_CAP_666 = 8


class LookupTableIDA666LRInnerXCentersStage:
    """
    Stage the eight LR inner x-centers on a fixed axis.

    C(24, 8) = 735,471 states

                 . . . . . .
                 . . . . . .
                 . . x x . .
                 . . x x . .
                 . . . . . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . L L . .  . . x x . .  . . L L . .  . . x x . .
    . . L L . .  . . x x . .  . . L L . .  . . x x . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . . . . .
                 . . x x . .
                 . . x x . .
                 . . . . . .
                 . . . . . .

    lookup-table-6x6x6-step12-LR-inner-x-centers-stage-binary.cost-only.bin
    =======================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 82 entries (0 percent, 20.50x previous step)
    3 steps has 1,206 entries (0 percent, 14.71x previous step)
    4 steps has 14,116 entries (1 percent, 11.70x previous step)
    5 steps has 123,404 entries (16 percent, 8.74x previous step)
    6 steps has 422,508 entries (57 percent, 3.42x previous step)
    7 steps has 173,254 entries (23 percent, 0.41x previous step)
    8 steps has 896 entries (0 percent, 0.01x previous step)

    Total: 735,471 entries
    Average: 6.03 moves

    The table alone is the heuristic. ``--solution-count 0`` collects every
    solution at the shortest length. Phase 2 searches every distinct ending.
    """

    def __init__(self, parent):
        self.parent = parent
        download_file_if_needed(LR_INNER_X_STAGE_TABLE_666)

    def solutions_via_c(self):
        """Return every shortest phase-1 solution as a tuple of moves."""
        cmd = [
            "./ida_search_666_centers_stage",
            "--kociemba",
            self.parent.get_kociemba_string(True),
            "--stage-lr-inner-x",
            "--lr-inner-x-cost",
            LR_INNER_X_STAGE_TABLE_666,
            "--solution-count",
            "0",
        ]
        logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
        output = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True)
        self.parent.solve_via_c_output = output
        solutions = []
        for line in output.splitlines():
            logger.info("%s", line)
            if line.startswith("SOLUTION"):
                solutions.append(tuple(line.split(":", 1)[1].strip().split()))
        if not solutions:
            raise SolveError(f"ida_search_666_centers_stage returned no phase-1 solution\n{output}")
        return solutions


# ==================================================
# low-memory phase 2
# stage UD inner x-centers and pair LR obliques while preserving LR inner x
# ==================================================
class LookupTableIDA666UDInnerXCentersStageLRObliquePairing:
    """
    Stage the eight UD inner x-centers while pairing all eight LR obliques.

    C(24, 8) = 735,471 states

                 . . . . . .
                 . . . . . .
                 . . U U . .
                 . . U U . .
                 . . . . . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . x x . .  . . x x . .  . . x x . .  . . x x . .
    . . x x . .  . . x x . .  . . x x . .  . . x x . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . . . . .
                 . . U U . .
                 . . U U . .
                 . . . . . .
                 . . . . . .

    lookup-table-6x6x6-step11-UD-inner-x-centers-stage-binary.cost-only.bin
    =======================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 82 entries (0 percent, 20.50x previous step)
    3 steps has 1,206 entries (0 percent, 14.71x previous step)
    4 steps has 14,116 entries (1 percent, 11.70x previous step)
    5 steps has 123,404 entries (16 percent, 8.74x previous step)
    6 steps has 422,508 entries (57 percent, 3.42x previous step)
    7 steps has 173,254 entries (23 percent, 0.41x previous step)
    8 steps has 896 entries (0 percent, 0.01x previous step)

    Total: 735,471 entries
    Average: 6.03 moves

    The obliques use the LR bar table. Its key is 48 bits, one per oblique
    sticker, set when that sticker is L or R. Keys are canonicalized under the
    16 rotations and mirrors that preserve the LR axis. rubiks-cube-lookup-tables
    builds it (`make 666-tables`) breadth first from all C(24, 8)
    placements of eight paired LR bars through depth 3.
    On a miss the search checks all legal one-move children: a depth-3 child
    gives cost 4, and no child gives a lower bound of 5. Two more C(24, 8) files
    give the phase-2 distance to the staged centers with even or odd orbit-1
    parity. The search keeps both loaded and switches on each 3Lw or 3Rw
    quarter. The cost is the max of the UD inner-x table, the bar table, and
    that parity cost, with no multiplier. ``solution_via_c(roots)`` searches
    the eight phase-1 endings with the lowest phase-2 heuristic in one process.
    Each root carries its own orbit-1 requirement. Equal heuristic costs try
    the ending with more LR oblique pairs first. The first root that solves at
    the shortest depth is kept. This phase owns orbit-1 OLL.

    Symmetry-reduced LR bar table:

    0 steps has 46,935 entries
    1 step  has 216,908 entries
    2 steps has 3,462,009 entries
    3 steps has 49,169,518 entries
    Total: 52,895,370 entries
    """

    def __init__(self, parent):
        self.parent = parent
        download_file_if_needed(UD_INNER_X_STAGE_TABLE_666)
        download_file_if_needed(UD_INNER_X_ORBIT1_EVEN_TABLE_666)
        download_file_if_needed(UD_INNER_X_ORBIT1_ODD_TABLE_666)
        download_file_if_needed(LR_BAR_TABLE_666)

    def solution_via_c(self, roots, root_cap=LOW_MEMORY_PHASE2_ROOT_CAP_666):
        """
        Return ``(root_index, steps)`` for the first phase-1 root that solves at the shortest depth.

        ``roots`` is ``(index, kociemba, orbits_with_oll, paired_count)``.
        """
        with tempfile.NamedTemporaryFile(mode="w", prefix="666-phase2-roots-", suffix=".txt", delete=False) as fh:
            roots_filename = fh.name
            for root_index, kociemba, orbits_with_oll, _paired in roots:
                orbit1_requirement = 1 if 1 in orbits_with_oll else 2
                fh.write(f"{root_index},0,{orbit1_requirement},{kociemba}\n")

        cmd = [
            "./ida_search_666_centers_stage",
            "--stage-ud-inner-x-pair-lr-obliques",
            "--ud-inner-x-cost",
            UD_INNER_X_STAGE_TABLE_666,
            "--ud-inner-x-even-cost",
            UD_INNER_X_ORBIT1_EVEN_TABLE_666,
            "--ud-inner-x-odd-cost",
            UD_INNER_X_ORBIT1_ODD_TABLE_666,
            "--lr-bar-cost",
            LR_BAR_TABLE_666,
            "--kociemba-file",
            roots_filename,
            "--root-cap",
            str(root_cap),
        ]
        try:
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
                returncode = proc.wait()
        finally:
            os.unlink(roots_filename)

        output = "".join(lines)
        self.parent.solve_via_c_output = output
        root_index = roots[0][0]
        for line in output.splitlines():
            if line.startswith("ROOT_INDEX "):
                root_index = int(line.split()[1])
            if line.startswith("SOLUTION"):
                return root_index, tuple(line.split(":", 1)[1].strip().split())

        raise SolveError(f"ida_search_666_centers_stage failed with exit {returncode}\n{output}")


# ==================================================
# phase 3
# stage UD left/right obliques and outer x-centers
# ==================================================
class LookupTable666RankedPhase3:
    """
    One dense pairwise ranked-cost table used by the phase-3 IDA.

    Each subclass names a single table holding the exact joint distance for one
    pair of the three phase-3 UD orbits, so its diagram and histogram below are
    the whole story for that table. ``LookupTableIDA666UDCentersStage`` takes the
    max over all three.
                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .
    """

    def __init__(self, parent, filename):
        self.parent = parent
        self.filename = "lookup-tables/" + filename
        download_file_if_needed(self.filename)


class LookupTable666UDLeftRightObliqueStage(LookupTable666RankedPhase3):
    """
    Rank the UD left and right oblique coordinates.

    (16! / (8! * 8!))^2 = 165,636,900 states

                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .

    lookup-table-6x6x6-step31-UD-left-right-oblique-centers-stage.cost-only.bin
    ===========================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 286 entries (0 percent, 9.86x previous step)
    4 steps has 2,052 entries (0 percent, 7.17x previous step)
    5 steps has 16,348 entries (0 percent, 7.97x previous step)
    6 steps has 127,859 entries (0 percent, 7.82x previous step)
    7 steps has 844,248 entries (0 percent, 6.60x previous step)
    8 steps has 4,623,585 entries (2 percent, 5.48x previous step)
    9 steps has 19,019,322 entries (11 percent, 4.11x previous step)
    10 steps has 47,544,426 entries (28 percent, 2.50x previous step)
    11 steps has 61,805,656 entries (37 percent, 1.30x previous step)
    12 steps has 28,890,234 entries (17 percent, 0.47x previous step)
    13 steps has 2,722,462 entries (1 percent, 0.09x previous step)
    14 steps has 40,242 entries (0 percent, 0.01x previous step)
    15 steps has 148 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 10.58 moves
    """

    def __init__(self, parent):
        LookupTable666RankedPhase3.__init__(
            self,
            parent,
            "lookup-table-6x6x6-step31-UD-left-right-oblique-centers-stage.cost-only.bin",
        )


class LookupTable666UDLeftObliqueOuterXStage(LookupTable666RankedPhase3):
    """
    Rank the UD left oblique and outer-x coordinates.

    (16! / (8! * 8!))^2 = 165,636,900 states

                 . . . . . .
                 . U U . U .
                 . . . . U .
                 . U . . . .
                 . U . U U .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . x x . x .  . . . . . .  . x x . x .
    . . . . . .  . . . . x .  . . . . . .  . . . . x .
    . . . . . .  . x . . . .  . . . . . .  . x . . . .
    . . . . . .  . x . x x .  . . . . . .  . x . x x .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . U U . U .
                 . . . . U .
                 . U . . . .
                 . U . U U .
                 . . . . . .

    lookup-table-6x6x6-step32-UD-left-oblique-outer-x-centers-stage.cost-only.bin
    =============================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 37 entries (0 percent, 18.50x previous step)
    3 steps has 426 entries (0 percent, 11.51x previous step)
    4 steps has 4,552 entries (0 percent, 10.69x previous step)
    5 steps has 48,826 entries (0 percent, 10.73x previous step)
    6 steps has 497,305 entries (0 percent, 10.19x previous step)
    7 steps has 4,366,446 entries (2 percent, 8.78x previous step)
    8 steps has 25,800,644 entries (15 percent, 5.91x previous step)
    9 steps has 71,891,909 entries (43 percent, 2.79x previous step)
    10 steps has 57,817,231 entries (34 percent, 0.80x previous step)
    11 steps has 5,204,126 entries (3 percent, 0.09x previous step)
    12 steps has 5,395 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 9.19 moves
    """

    def __init__(self, parent):
        LookupTable666RankedPhase3.__init__(
            self,
            parent,
            "lookup-table-6x6x6-step32-UD-left-oblique-outer-x-centers-stage.cost-only.bin",
        )


class LookupTable666UDRightObliqueOuterXStage(LookupTable666RankedPhase3):
    """
    Rank the UD right oblique and outer-x coordinates.

    (16! / (8! * 8!))^2 = 165,636,900 states

                 . . . . . .
                 . U . U U .
                 . U . . . .
                 . . . . U .
                 . U U . U .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . x . x x .  . . . . . .  . x . x x .
    . . . . . .  . x . . . .  . . . . . .  . x . . . .
    . . . . . .  . . . . x .  . . . . . .  . . . . x .
    . . . . . .  . x x . x .  . . . . . .  . x x . x .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . U . U U .
                 . U . . . .
                 . . . . U .
                 . U U . U .
                 . . . . . .

    lookup-table-6x6x6-step33-UD-right-oblique-outer-x-centers-stage.cost-only.bin
    ==============================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 37 entries (0 percent, 18.50x previous step)
    3 steps has 426 entries (0 percent, 11.51x previous step)
    4 steps has 4,552 entries (0 percent, 10.69x previous step)
    5 steps has 48,826 entries (0 percent, 10.73x previous step)
    6 steps has 497,305 entries (0 percent, 10.19x previous step)
    7 steps has 4,366,446 entries (2 percent, 8.78x previous step)
    8 steps has 25,800,644 entries (15 percent, 5.91x previous step)
    9 steps has 71,891,909 entries (43 percent, 2.79x previous step)
    10 steps has 57,817,231 entries (34 percent, 0.80x previous step)
    11 steps has 5,204,126 entries (3 percent, 0.09x previous step)
    12 steps has 5,395 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 9.19 moves
    """

    def __init__(self, parent):
        LookupTable666RankedPhase3.__init__(
            self,
            parent,
            "lookup-table-6x6x6-step33-UD-right-oblique-outer-x-centers-stage.cost-only.bin",
        )


class LookupTableIDA666UDCentersStage:
    """
    Phase-3 IDA: stage the UD left/right obliques and outer x-centers.

    Component tables, each documented on its own class above:

    | Flag                          | Class                                  |
    | ----------------------------- | -------------------------------------- |
    | --left-right-oblique-cost     | LookupTable666UDLeftRightObliqueStage  |
    | --left-oblique-outer-x-cost   | LookupTable666UDLeftObliqueOuterXStage |
    | --right-oblique-outer-x-cost  | LookupTable666UDRightObliqueOuterXStage|

    Each table is the exact joint distance for one pair of the three orbits, so
    ``ida_search_666_centers_stage`` uses the max of the three as an admissible
    heuristic. Cost 0 means all three UD center orbits are staged.

    ``solution_via_c`` accepts a portfolio of phase-2 roots via ``--kociemba-file``
    and returns the root index that produced the shortest phase-3 solution, which
    is how ``stage_LR_and_UD_centers`` picks the best phase-2/phase-3 pair. This
    phase owns orbit-0 OLL; ``avoid_oll`` becomes the per-root parity requirement.
                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . x . . x .  . . . . . .  . x . . x .
    . . . . . .  . . x x . .  . . . . . .  . . x x . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . U U . .
                 . U . . U .
                 . U . . U .
                 . . U U . .
                 . . . . . .

    lookup-table-6x6x6-step31-UD-left-right-oblique-centers-stage.cost-only.bin
    ===========================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 286 entries (0 percent, 9.86x previous step)
    4 steps has 2,052 entries (0 percent, 7.17x previous step)
    5 steps has 16,348 entries (0 percent, 7.97x previous step)
    6 steps has 127,859 entries (0 percent, 7.82x previous step)
    7 steps has 844,248 entries (0 percent, 6.60x previous step)
    8 steps has 4,623,585 entries (2 percent, 5.48x previous step)
    9 steps has 19,019,322 entries (11 percent, 4.11x previous step)
    10 steps has 47,544,426 entries (28 percent, 2.50x previous step)
    11 steps has 61,805,656 entries (37 percent, 1.30x previous step)
    12 steps has 28,890,234 entries (17 percent, 0.47x previous step)
    13 steps has 2,722,462 entries (1 percent, 0.09x previous step)
    14 steps has 40,242 entries (0 percent, 0.01x previous step)
    15 steps has 148 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 10.58 moves

    lookup-table-6x6x6-step32-UD-left-oblique-outer-x-centers-stage.cost-only.bin
    =============================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 37 entries (0 percent, 18.50x previous step)
    3 steps has 426 entries (0 percent, 11.51x previous step)
    4 steps has 4,552 entries (0 percent, 10.69x previous step)
    5 steps has 48,826 entries (0 percent, 10.73x previous step)
    6 steps has 497,305 entries (0 percent, 10.19x previous step)
    7 steps has 4,366,446 entries (2 percent, 8.78x previous step)
    8 steps has 25,800,644 entries (15 percent, 5.91x previous step)
    9 steps has 71,891,909 entries (43 percent, 2.79x previous step)
    10 steps has 57,817,231 entries (34 percent, 0.80x previous step)
    11 steps has 5,204,126 entries (3 percent, 0.09x previous step)
    12 steps has 5,395 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 9.19 moves

    lookup-table-6x6x6-step33-UD-right-oblique-outer-x-centers-stage.cost-only.bin
    ==============================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 37 entries (0 percent, 18.50x previous step)
    3 steps has 426 entries (0 percent, 11.51x previous step)
    4 steps has 4,552 entries (0 percent, 10.69x previous step)
    5 steps has 48,826 entries (0 percent, 10.73x previous step)
    6 steps has 497,305 entries (0 percent, 10.19x previous step)
    7 steps has 4,366,446 entries (2 percent, 8.78x previous step)
    8 steps has 25,800,644 entries (15 percent, 5.91x previous step)
    9 steps has 71,891,909 entries (43 percent, 2.79x previous step)
    10 steps has 57,817,231 entries (34 percent, 0.80x previous step)
    11 steps has 5,204,126 entries (3 percent, 0.09x previous step)
    12 steps has 5,395 entries (0 percent, 0.00x previous step)

    Total: 165,636,900 entries
    Average: 9.19 moves
    """

    def __init__(self, parent):
        self.parent = parent
        self.avoid_oll = None

    def solution_via_c(self, roots=None):
        cmd = [
            "./ida_search_666_centers_stage",
            "--left-right-oblique-cost",
            self.parent.lt_UD_left_right_oblique_stage.filename,
            "--left-oblique-outer-x-cost",
            self.parent.lt_UD_left_oblique_outer_x_stage.filename,
            "--right-oblique-outer-x-cost",
            self.parent.lt_UD_right_oblique_outer_x_stage.filename,
        ]
        orbit0_pairs = (
            (
                "--left-right-oblique-even-cost",
                "--left-right-oblique-odd-cost",
                "lookup-tables/lookup-table-6x6x6-step31-UD-left-right-oblique-centers-stage-orbit0-even.cost-only.bin",
                "lookup-tables/lookup-table-6x6x6-step31-UD-left-right-oblique-centers-stage-orbit0-odd.cost-only.bin",
            ),
            (
                "--left-oblique-outer-x-even-cost",
                "--left-oblique-outer-x-odd-cost",
                "lookup-tables/lookup-table-6x6x6-step32-UD-left-oblique-outer-x-centers-stage-orbit0-even.cost-only.bin",
                "lookup-tables/lookup-table-6x6x6-step32-UD-left-oblique-outer-x-centers-stage-orbit0-odd.cost-only.bin",
            ),
            (
                "--right-oblique-outer-x-even-cost",
                "--right-oblique-outer-x-odd-cost",
                "lookup-tables/lookup-table-6x6x6-step33-UD-right-oblique-outer-x-centers-stage-orbit0-even.cost-only.bin",
                "lookup-tables/lookup-table-6x6x6-step33-UD-right-oblique-outer-x-centers-stage-orbit0-odd.cost-only.bin",
            ),
        )
        if all(os.path.exists(path) for pair in orbit0_pairs for path in pair[2:]):
            for even_flag, odd_flag, even_path, odd_path in orbit0_pairs:
                cmd.extend((even_flag, even_path, odd_flag, odd_path))

        roots_filename = None
        if roots:
            with tempfile.NamedTemporaryFile(mode="w", prefix="666-centers-roots-", suffix=".txt", delete=False) as fh:
                roots_filename = fh.name
                for root_index, kociemba, orbits_with_oll in roots:
                    orbit0_requirement = 0
                    orbit1_requirement = 0
                    if self.avoid_oll == 0 or self.avoid_oll == (0, 1):
                        orbit0_requirement = 1 if 0 in orbits_with_oll else 2
                    if self.avoid_oll == 1 or self.avoid_oll == (0, 1):
                        orbit1_requirement = 1 if 1 in orbits_with_oll else 2
                    fh.write(f"{root_index},{orbit0_requirement},{orbit1_requirement},{kociemba}\n")
            cmd.extend(("--kociemba-file", roots_filename))
        else:
            cmd.extend(("--kociemba", self.parent.get_kociemba_string(True)))

        if not roots and self.avoid_oll is not None:
            orbits_with_oll = self.parent.center_solution_leads_to_oll_parity()
            if self.avoid_oll == 0 or self.avoid_oll == (0, 1):
                cmd.append("--orbit0-need-odd-w" if 0 in orbits_with_oll else "--orbit0-need-even-w")
            if self.avoid_oll == 1 or self.avoid_oll == (0, 1):
                cmd.append("--orbit1-need-odd-w" if 1 in orbits_with_oll else "--orbit1-need-even-w")

        try:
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
                returncode = proc.wait()
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        output = "".join(lines)
        self.parent.solve_via_c_output = output
        root_index = 0
        for line in output.splitlines():
            if line.startswith("ROOT_INDEX "):
                root_index = int(line.split()[1])
            if line.startswith("SOLUTION"):
                return root_index, tuple(line.split(":", 1)[1].strip().split())

        raise SolveError(f"ida_search_666_centers_stage failed with exit {returncode}\n{output}")

    def solve_via_c(self) -> None:
        _, solution = self.solution_via_c()
        for step in solution:
            self.parent.rotate(step)


# ==================================================
# phase 4
# daisy-solve all centers with three 70^5 inner-x-spine tables
# ==================================================
DAISY_INNER_X_SPINE_TABLES_666 = tuple(
    (
        f"--all-inner-x-plus-{axis.lower()}-obliques-cost",
        f"lookup-tables/lookup-table-6x6x6-daisy-all-inner-x-plus-{axis}-obliques-centers.cost-only.bin",
    )
    for axis in ("UD", "LR", "FB")
)


class LookupTableIDA666DaisyCenters:
    """
    Phase-4 IDA: daisy-solve every remaining center.

    Three component tables, one per axis, named by
    ``DAISY_INNER_X_SPINE_TABLES_666`` and passed as
    ``--all-inner-x-plus-{ud,lr,fb}-obliques-cost``.

    Each table spans five C(8,4) orbits: all three inner-x orbits plus both
    oblique orbits from its own axis, so 70^5 = 1,680,700,000 entries. The three
    are the same cost function under a relabelling of axes and therefore share
    one histogram, recorded here once rather than three times. Each is built to
    both the native and the obliques-swapped goal, so a cost of 0 means the
    daisy is reached in either orientation.

    lookup-table-6x6x6-daisy-all-inner-x-plus-{UD,LR,FB}-obliques-centers.cost-only.bin
    ===================================================================================
    0 steps has 2 entries (0 percent, 0.00x previous step)
    1 steps has 20 entries (0 percent, 10.00x previous step)
    2 steps has 292 entries (0 percent, 14.60x previous step)
    3 steps has 3,614 entries (0 percent, 12.38x previous step)
    4 steps has 35,016 entries (0 percent, 9.69x previous step)
    5 steps has 262,910 entries (0 percent, 7.51x previous step)
    6 steps has 1,678,254 entries (0 percent, 6.38x previous step)
    7 steps has 9,314,920 entries (0 percent, 5.55x previous step)
    8 steps has 42,467,206 entries (2 percent, 4.56x previous step)
    9 steps has 142,043,698 entries (8 percent, 3.34x previous step)
    10 steps has 310,836,418 entries (18 percent, 2.19x previous step)
    11 steps has 436,034,242 entries (25 percent, 1.40x previous step)
    12 steps has 404,658,064 entries (24 percent, 0.93x previous step)
    13 steps has 242,558,432 entries (14 percent, 0.60x previous step)
    14 steps has 83,622,720 entries (4 percent, 0.34x previous step)
    15 steps has 7,153,472 entries (0 percent, 0.09x previous step)
    16 steps has 30,720 entries (0 percent, 0.00x previous step)

    Total: 1,680,700,000 entries
    Average: 11.24 moves

    max(UD, LR, FB) is too weak on its own, so ``ida_search_666_daisy_centers``
    feeds the three per-axis costs into the sampled ``daisy_spine_costs_666``
    matrix. Passing ``multiplier`` scales max(UD, LR, FB) instead; that is not
    admissible and exists to collect the samples that rebuild the matrix, see
    ``utils/build-666-daisy-cost-matrix.py``.
                 . . . . . .
                 . . U U . .
                 . U U U U .
                 . U U U U .
                 . . U U . .
                 . . . . . .

    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . L L . .  . . F F . .  . . R R . .  . . B B . .
    . . L L . .  . . F F . .  . . R R . .  . . B B . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .
    . . . . . .  . . . . . .  . . . . . .  . . . . . .

                 . . . . . .
                 . . D D . .
                 . D D D D .
                 . D D D D .
                 . . D D . .
                 . . . . . .
    """

    def __init__(self, parent, multiplier=None):
        self.parent = parent
        self.avoid_oll = None
        self.multiplier = multiplier

    def solve_via_c(self, **_kwargs):
        cmd = ["./ida_search_666_daisy_centers", "--kociemba", self.parent.get_kociemba_string(True)]
        for flag, filename in DAISY_INNER_X_SPINE_TABLES_666:
            download_file_if_needed(filename)
            cmd.extend((flag, filename))
        if self.multiplier:
            cmd.extend(("--multiplier", str(self.multiplier)))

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
            returncode = proc.wait()

        output = "".join(lines)
        self.parent.solve_via_c_output = output
        for line in output.splitlines():
            if line.startswith("SOLUTION"):
                for step in line.split(":", 1)[1].strip().split():
                    self.parent.rotate(step)
                return

        raise SolveError(f"ida_search_666_daisy_centers failed with exit {returncode}\n{output}")


class RubiksCube666(RubiksCubeNNNEvenEdges):
    """
    6x6x6 strategy
    - stage LR centers to sides L or R (use IDA)
    - stage UD centers to sides U or D...this in turn stages FB centers to sides F or B
    - solve all centers (use IDA)
    - pair edges
    - solve as 3x3x3

    Inheritance model
    -----------------
            RubiksCube
                |
        RubiksCubeNNNEvenEdges
           /            \
    RubiksCubeNNNEven RubiksCube666
    """

    reduce333_orient_edges_tuples = (
        (2, 149),
        (3, 148),
        (4, 147),
        (5, 146),
        (7, 38),
        (12, 113),
        (13, 39),
        (18, 112),
        (19, 40),
        (24, 111),
        (25, 41),
        (30, 110),
        (32, 74),
        (33, 75),
        (34, 76),
        (35, 77),
        (38, 7),
        (39, 13),
        (40, 19),
        (41, 25),
        (43, 156),
        (48, 79),
        (49, 162),
        (54, 85),
        (55, 168),
        (60, 91),
        (61, 174),
        (66, 97),
        (68, 205),
        (69, 199),
        (70, 193),
        (71, 187),
        (74, 32),
        (75, 33),
        (76, 34),
        (77, 35),
        (79, 48),
        (84, 115),
        (85, 54),
        (90, 121),
        (91, 60),
        (96, 127),
        (97, 66),
        (102, 133),
        (104, 182),
        (105, 183),
        (106, 184),
        (107, 185),
        (110, 30),
        (111, 24),
        (112, 18),
        (113, 12),
        (115, 84),
        (120, 151),
        (121, 90),
        (126, 157),
        (127, 96),
        (132, 163),
        (133, 102),
        (138, 169),
        (140, 192),
        (141, 198),
        (142, 204),
        (143, 210),
        (146, 5),
        (147, 4),
        (148, 3),
        (149, 2),
        (151, 120),
        (156, 43),
        (157, 126),
        (162, 49),
        (163, 132),
        (168, 55),
        (169, 138),
        (174, 61),
        (176, 215),
        (177, 214),
        (178, 213),
        (179, 212),
        (182, 104),
        (183, 105),
        (184, 106),
        (185, 107),
        (187, 71),
        (192, 140),
        (193, 70),
        (198, 141),
        (199, 69),
        (204, 142),
        (205, 68),
        (210, 143),
        (212, 179),
        (213, 178),
        (214, 177),
        (215, 176),
    )

    def get_fake_444(self):
        if self.fake_444 is None:
            self.fake_444 = RubiksCube444(solved_444, "URFDLB")
            self.fake_444.lt_init()
            self.fake_444.enable_print_cube = False
        else:
            self.fake_444.re_init()
        return self.fake_444

    def inner_x_centers_staged(self) -> bool:
        """Return whether each inner-x center is on its color axis."""
        expected_axes = ("UD", "LR", "FB", "LR", "FB", "UD")
        for face, expected in enumerate(expected_axes):
            for square in inner_x_centers_666[face * 4 : (face + 1) * 4]:
                if self.state[square] not in expected:
                    return False
        return True

    def stage_inner_x_centers(self) -> list:
        """
        Stage the inner x-centers and return the phase-2 solutions from there.

        Phase 2 searches every distinct shortest phase-1 ending in one process.
        The phase-1 solution whose ending solved phase 2 first is applied, and
        that ending's shortest phase-2 solutions are returned for phase 3.
        """
        phase1_comment_start = len(self.solution)
        if self.inner_x_centers_staged() and 1 not in self.center_solution_leads_to_oll_parity():
            phase1_solutions = [()]
        else:
            phase1_solutions = self.lt_inner_x_centers_stage.solutions_via_c()

        # A cube can have over 10,000 shortest solutions. Walking them in sorted
        # order replays only the moves after the prefix shared with the previous one.
        phase1_by_root = {}
        seen_states = set()
        roots = []
        path_steps = []
        path_states = [self.state[:]]
        for steps in sorted(phase1_solutions):
            common = 0
            while common < min(len(path_steps), len(steps)) and path_steps[common] == steps[common]:
                common += 1
            del path_steps[common:]
            del path_states[common + 1 :]
            for step in steps[common:]:
                path_states.append(rotate_666(path_states[-1], step))
                path_steps.append(step)
            state_key = "".join(path_states[-1][square] for square in kociemba_order_666)
            if state_key in seen_states:
                continue
            seen_states.add(state_key)
            root_index = len(roots)
            phase1_by_root[root_index] = steps
            roots.append((root_index, state_key))

        logger.info(
            "phase-1 portfolio has %d solutions and %d distinct phase-2 roots",
            len(phase1_solutions),
            len(roots),
        )
        root_index, phase2_solutions = self.lt_LR_centers_stage.solutions_via_c(roots)
        phase1_steps = phase1_by_root[root_index]
        for step in phase1_steps:
            self.rotate(step)
        self.print_cube_add_comment("inner x-centers staged", phase1_comment_start)
        if not self.inner_x_centers_staged():
            raise SolveError("phase 1 did not stage the inner x-centers")
        if 1 in self.center_solution_leads_to_oll_parity():
            raise SolveError("phase 1 did not clear orbit-1 OLL parity")
        return phase2_solutions

    def LR_inner_x_centers_staged(self) -> bool:
        """Return whether all eight LR inner x-centers are on LR."""
        return all(
            self.state[square] in ("L", "R")
            for face in (1, 3)
            for square in inner_x_centers_666[face * 4 : (face + 1) * 4]
        )

    def LR_oblique_pair_count(self) -> int:
        """Return how many of the eight LR oblique pairs occupy matching slots."""
        return sum(
            self.state[left] in ("L", "R") and self.state[right] in ("L", "R")
            for left, right in zip(left_oblique_edges_666, right_oblique_edges_666)
        )

    def LR_obliques_paired(self) -> bool:
        """Return whether the eight LR oblique pairs occupy matching slots."""
        return self.LR_oblique_pair_count() == 8

    def stage_inner_x_and_pair_LR_obliques(self) -> None:
        """Low-memory phases 1 and 2: search phase 2 from every distinct shortest phase-1 ending."""
        if self.inner_x_centers_staged() and self.LR_obliques_paired():
            return

        original_state = self.state[:]
        original_solution = self.solution[:]
        phase1_comment_start = len(self.solution)
        if self.LR_inner_x_centers_staged():
            phase1_solutions = [()]
        else:
            phase1_solutions = self.lt_LR_inner_x_centers_stage.solutions_via_c()

        phase1_by_root = {}
        seen_states = set()
        roots = []
        try:
            for steps in phase1_solutions:
                self.state = original_state[:]
                self.solution = original_solution[:]
                for step in steps:
                    self.rotate(step)
                state_key = self.get_kociemba_string(True)
                if state_key in seen_states:
                    continue
                seen_states.add(state_key)
                paired = self.LR_oblique_pair_count()
                root_index = len(phase1_by_root)
                phase1_by_root[root_index] = (steps, paired)
                roots.append(
                    (
                        root_index,
                        state_key,
                        frozenset(self.center_solution_leads_to_oll_parity()),
                        paired,
                    )
                )
        finally:
            self.state = original_state[:]
            self.solution = original_solution[:]

        roots.sort(key=lambda root: (-root[3], root[0]))
        logger.info(
            "phase-1 portfolio has %d solutions and %d distinct phase-2 roots",
            len(phase1_solutions),
            len(roots),
        )
        root_index, phase2_steps = self.lt_UD_inner_x_centers_stage_LR_oblique_pairing.solution_via_c(roots)
        phase1_steps, paired = phase1_by_root[root_index]

        for step in phase1_steps:
            self.rotate(step)
        self.print_cube_add_comment("LR inner x-centers staged", phase1_comment_start)
        phase2_comment_start = len(self.solution)
        for step in phase2_steps:
            self.rotate(step)
        self.print_cube_add_comment("UD inner x-centers staged, LR oblique edges paired", phase2_comment_start)
        logger.info(
            "selected phase-1 length %d (%d/8 LR oblique pairs) and phase-2 length %d",
            len(phase1_steps),
            paired,
            len(phase2_steps),
        )
        if not self.inner_x_centers_staged():
            raise SolveError("phase 2 did not finish staging the inner x-centers")
        if not self.LR_obliques_paired():
            raise SolveError("phase 2 did not pair the LR obliques")
        if 1 in self.center_solution_leads_to_oll_parity():
            raise SolveError("phase 2 did not clear orbit-1 OLL parity")

    def LR_centers_solutions_via_555(self) -> list:
        """Low-memory phase 3: return 64 fake 5x5x5 solutions that stage the remaining LR centers."""
        fake_555 = self.get_fake_555()
        self.populate_fake_555_for_ULFRBD_solve()
        return [steps for steps, _ in fake_555.lt_LR_centers_stage.solutions_via_c(solution_count=64)]

    def populate_fake_555_for_ULFRBD_solve(self):
        fake_555 = self.get_fake_555()
        fake_555.nuke_corners()
        fake_555.nuke_edges()
        fake_555.nuke_centers()
        side_names = ("U", "L", "F", "R", "B", "D")

        for side_index in range(6):
            offset_555 = side_index * 25
            offset_666 = side_index * 36
            side_name = side_names[side_index]

            # corners
            fake_555.state[1 + offset_555] = self.state[1 + offset_666]
            fake_555.state[5 + offset_555] = self.state[6 + offset_666]
            fake_555.state[21 + offset_555] = self.state[31 + offset_666]
            fake_555.state[25 + offset_555] = self.state[36 + offset_666]

            # centers
            fake_555.state[7 + offset_555] = self.state[8 + offset_666]
            fake_555.state[8 + offset_555] = self.state[9 + offset_666]
            fake_555.state[9 + offset_555] = self.state[11 + offset_666]
            fake_555.state[12 + offset_555] = self.state[14 + offset_666]
            fake_555.state[13 + offset_555] = side_name
            fake_555.state[14 + offset_555] = self.state[17 + offset_666]
            fake_555.state[17 + offset_555] = self.state[26 + offset_666]
            fake_555.state[18 + offset_555] = self.state[27 + offset_666]
            fake_555.state[19 + offset_555] = self.state[29 + offset_666]

            # edges
            fake_555.state[2 + offset_555] = self.state[2 + offset_666]
            fake_555.state[3 + offset_555] = side_name
            fake_555.state[4 + offset_555] = self.state[5 + offset_666]

            fake_555.state[6 + offset_555] = self.state[7 + offset_666]
            fake_555.state[10 + offset_555] = self.state[12 + offset_666]

            fake_555.state[11 + offset_555] = side_name
            fake_555.state[15 + offset_555] = side_name

            fake_555.state[16 + offset_555] = self.state[25 + offset_666]
            fake_555.state[20 + offset_555] = self.state[30 + offset_666]

            fake_555.state[22 + offset_555] = self.state[32 + offset_666]
            fake_555.state[23 + offset_555] = side_name
            fake_555.state[24 + offset_555] = self.state[35 + offset_666]

    def get_fake_555(self):
        if self.fake_555 is None:
            self.fake_555 = RubiksCube555(solved_555, "URFDLB")
            self.fake_555.lt_init()
            self.fake_555.enable_print_cube = False

        else:
            self.fake_555.re_init()
        return self.fake_555

    def print_edge_tuples(self):
        edge_indexes = list(edge_orbit_0) + list(edge_orbit_1)
        edge_indexes.sort()

        for count, square_index in enumerate(edge_indexes):
            if count % 16 == 0:
                print("")

            # Used to build edges_partner_666
            # side = self.index_to_side[square_index]
            # partner_index = side.get_wing_partner(square_index)
            # print("    %d: %d," % (square_index, partner_index))

            partner_index = edges_partner_666[square_index]
            sys.stdout.write("(%d, %d), " % (square_index, partner_index))

        print("")

    def sanity_check(self):
        self._sanity_check("edge-orbit-0", edge_orbit_0, 8)
        self._sanity_check("edge-orbit-1", edge_orbit_1, 8)
        self._sanity_check("corners", corners_666, 4)
        self._sanity_check("left-oblique", left_oblique_edges_666, 4)
        self._sanity_check("right-oblique", right_oblique_edges_666, 4)
        self._sanity_check("outside x-center", outer_x_centers_666, 4)
        self._sanity_check("inside x-center", inner_x_centers_666, 4)

    def lt_init(self):
        if self.lt_init_called:
            return
        self.lt_init_called = True

        self.use_lr_oblique_pair_table = use_lr_oblique_pair_table()
        if self.use_lr_oblique_pair_table:
            # phase 1 - stage the inner x-centers of all three axes
            self.lt_inner_x_centers_stage = LookupTableIDA666InnerXCentersStage(self)

            # phase 2 - stage the LR obliques and outer x-centers
            self.lt_LR_centers_stage = LookupTableIDA666LRCentersStage(self)
        else:
            # low-memory phase 1 - stage LR inner x-centers
            self.lt_LR_inner_x_centers_stage = LookupTableIDA666LRInnerXCentersStage(self)

            # low-memory phase 2 - stage UD inner x-centers and pair LR obliques anywhere
            self.lt_UD_inner_x_centers_stage_LR_oblique_pairing = LookupTableIDA666UDInnerXCentersStageLRObliquePairing(
                self
            )

        # phase 3 - ranked UD oblique + outer-x tables to finish staging UD
        self.lt_UD_left_right_oblique_stage = LookupTable666UDLeftRightObliqueStage(self)
        self.lt_UD_left_oblique_outer_x_stage = LookupTable666UDLeftObliqueOuterXStage(self)
        self.lt_UD_right_oblique_outer_x_stage = LookupTable666UDRightObliqueOuterXStage(self)
        self.lt_UD_centers_stage = LookupTableIDA666UDCentersStage(self)

        # Only orbit0 here; phase 1 (low-memory phase 2) owns orbit1.
        self.lt_UD_centers_stage.avoid_oll = 0

        # phase 4 - daisy-solve all centers with three overlapping 70^5 tables
        self.lt_daisy_centers = LookupTableIDA666DaisyCenters(self)

    def reduced_to_555(self) -> bool:
        if not all([self.state[x] == "U" for x in (15, 16, 21, 22)]):  # Upper
            return False

        if not all([self.state[x] == "L" for x in (51, 52, 57, 58)]):  # Left
            return False

        if not all([self.state[x] == "F" for x in (87, 88, 93, 94)]):  # Front
            return False

        if not all([self.state[x] == "R" for x in (123, 124, 129, 130)]):  # Right
            return False

        if not all([self.state[x] == "B" for x in (159, 160, 165, 166)]):  # Back
            return False

        if not all([self.state[x] == "D" for x in (195, 196, 201, 202)]):  # Down
            return False

        # verify all oblique edges are paired
        # fmt: off
        for (x, y) in (
            (9, 10), (20, 14), (17, 23), (28, 27),  # Upper
            (45, 46), (56, 50), (53, 59), (64, 63),  # Left
            (81, 82), (92, 86), (89, 95), (100, 99),  # Front
            (117, 118), (128, 122), (125, 131), (136, 135),  # Right
            (153, 154), (164, 158), (161, 167), (172, 171),  # Back
            (189, 190), (200, 194), (197, 203), (208, 207),  # Down
        ):
            if self.state[x] != self.state[y]:
                return False

        # verify the inside orbit of edges are paired
        for (x, y) in (
            (3, 4), (18, 24), (34, 33), (19, 13),  # Upper
            (39, 40), (54, 60), (70, 69), (55, 49),  # Left
            (75, 76), (90, 96), (106, 105), (91, 85),  # Front
            (111, 112), (126, 132), (142, 141), (127, 121),  # Right
            (147, 148), (162, 168), (178, 177), (163, 157),  # Back
            (183, 184), (198, 204), (214, 213), (199, 193),  # Down
        ):
            if self.state[x] != self.state[y]:
                return False
        # fmt: on

        return True

    def daisy_solve_centers(self) -> None:
        """Daisy-solve the staged centers with the ranked C search."""
        comment_start = len(self.solution)
        self.lt_daisy_centers.solve_via_c()
        self.print_cube_add_comment("centers reduced to 555", comment_start)

    def stage_LR_and_UD_centers(self, LR_solutions) -> None:
        """Select the LR-staging solution that gives the shortest ranked UD staging (phase 3)."""
        original_state = self.state[:]
        original_solution = self.solution[:]
        LR_comment_start = len(self.solution)

        LR_solution_by_root = {}
        root_keys = set()
        roots = []
        phase3_squares = (
            tuple(UFBD_outer_x_centers_666) + tuple(UFBD_left_oblique_edges_666) + tuple(UFBD_right_oblique_edges_666)
        )

        for LR_solution in LR_solutions:
            self.state = original_state[:]
            self.solution = original_solution[:]
            for step in LR_solution:
                self.rotate(step)

            orbits_with_oll = frozenset(self.center_solution_leads_to_oll_parity())
            root_key = (
                tuple(self.state[square] for square in phase3_squares),
                0 in orbits_with_oll,
            )
            if root_key in root_keys:
                continue

            root_index = len(roots)
            root_keys.add(root_key)
            LR_solution_by_root[root_index] = LR_solution
            roots.append((root_index, self.get_kociemba_string(True), orbits_with_oll))

        logger.info(
            "LR-staging portfolio has %d solutions and %d distinct phase-3 roots",
            len(LR_solutions),
            len(roots),
        )
        root_index, phase3_solution = self.lt_UD_centers_stage.solution_via_c(roots)
        LR_solution = LR_solution_by_root[root_index]

        self.state = original_state[:]
        self.solution = original_solution[:]
        for step in LR_solution:
            self.rotate(step)
        self.print_cube_add_comment("LR centers staged", LR_comment_start)
        if not self.LR_centers_staged():
            raise SolveError("the LR-staging solution did not stage the LR centers")

        phase3_comment_start = len(self.solution)
        for step in phase3_solution:
            self.rotate(step)
        self.print_cube_add_comment("UD centers staged", phase3_comment_start)
        logger.info(
            "selected LR-staging length %d and phase-3 length %d (%d total)",
            len(LR_solution),
            len(phase3_solution),
            len(LR_solution) + len(phase3_solution),
        )

    def stage_centers(self):
        """
        Stage the inner x-centers, then the rest of LR, then UD. Each LR-staging
        search runs from every distinct ending of the one before it, and phase 3
        from every distinct LR-staging ending. If LR is already staged, only run
        phase 3.
        """
        if not self.LR_centers_staged():
            if self.use_lr_oblique_pair_table:
                self.stage_LR_and_UD_centers(self.stage_inner_x_centers())
            else:
                self.stage_inner_x_and_pair_LR_obliques()
                self.stage_LR_and_UD_centers(self.LR_centers_solutions_via_555())
            return

        if not self.UD_centers_staged():
            tmp_solution_len = len(self.solution)
            self.lt_UD_centers_stage.solve_via_c()
            self.print_cube_add_comment("UD centers staged", tmp_solution_len)

    def reduce_555(self):
        if self.reduced_to_555():
            return

        self.lt_init()
        self.stage_centers()
        self.daisy_solve_centers()
        self.pair_inside_edges_via_444()


def rotate_666(cube, step):
    return [cube[x] for x in swaps_666[step]]
