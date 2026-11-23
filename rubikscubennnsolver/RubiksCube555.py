"""
5x5x5 solver: reduce the cube to a 3x3x3, then finish with the 3x3x3 solver.

A 5x5x5 has 54 centers (nine per face: four t-centers, four x-centers, and a
fixed middle), 24 wings (the outer edge orbit), 12 midges (the inner edge
orbit), and 8 corners. Reduction pairs each wing with its midge and solves the
centers so the remaining puzzle is a 3x3x3. ``RubiksCube555.reduce_333`` stages
the centers, orients the edges, pairs them, and solves the centers; ``solve_333``
then solves the paired cube.

Each IDA phase is guided by prune tables. Center staging, EO, and edge pairing
are dedicated C solvers over dense ranked costs. EO and the later edge phases
are searched as a portfolio: many solutions of the earlier phase are collected,
later phases are solved from those endpoints, and the shortest combined path
is kept. Phases 4+5+6 do the same.

Phase 1 - stage every center
    Recolor D to U, R to L, and B to F. The joint LR t+x table (46,935 t
    classes times C(24,8) x placements, 17 GB) is read once per axis, mapping
    the U and F axes onto LR by symmetry, and the search takes the max. An
    outer turn spins the centers on that face, and a wide turn carries centers
    onto the next face. This phase owns orbit-0 OLL: phase 3 has no wide
    quarter turn left, so a wrong parity here cannot be fixed later.

    The search first finds one shortest solution. When that is at most
    ``PHASE1_PORTFOLIO_MAX_MOVES`` (16) moves, it keeps up to
    ``PHASE1_SOLUTION_COUNT`` (16) shortest solutions. Each distinct ending is scored
    by the length of its shortest phase 3, then by the best phase-4 lower bound among
    its even endpoints, and the best ending is applied. Longer phase 1s apply their
    single solution. Phase 3 then runs on that ending as before.

    The joint table is built by ``make 555-lr-joint`` in rubiks-cube-lookup-tables,
    not by ``make 555-tables``, and the build needs about 36 GB of RAM. When the
    table is missing and the machine has that much available, the solve exits 1
    and names that target. A smaller machine falls back to the old two steps:
    a portfolio of 64 optimal LR-center stagings (``ida_search_555_phase1``),
    then FB centers from every distinct endpoint (``ida_search_555_phase2``),
    keeping the shortest pair. In that path phase 2 owns orbit-0 OLL.

Phase 3 - EO the wings and midges; LR centers to 1-of-432
    Split the 24 wings and 12 midges into high/low groups. Each of the 12
    edges can be in its final orientation or not, but only an even number may
    be flipped, so there are 2048 legal EO permutations. All of them are
    searched together. The ``PHASE3_ENDPOINT_CAP`` shortest-solution endpoints
    with the best phase-4 lower bound continue into phases 4+5+6. LR centers are reduced to
    one of 432 shapes along the way.

Phases 4 and 5 - pair four edges on the x-plane; LR/FB centers to vertical bars
    Phase 4 ranks the high wing, midge, and low wing locations as three
    C(12,4) coordinates. One C invocation searches all 495 four-edge choices;
    ``pair_edges`` only keeps choices that finish in fewer than three moves.
    Phase 5 then pairs the x-plane high wings, low wings, and midges and puts
    the LR and FB centers into vertical bars. Its ranked C solver uses a center
    table plus FB-center/high-edge/midge and FB-center/low-edge/midge tables.
    A large portfolio of phase-5 solutions (default 500) is passed to phase 6.

Phase 6 - pair the last eight edges and solve the centers
    Pair the remaining wings with their midges and fully solve all 54 centers.
    Dense shared-parity edge and grouped-center cost tables guide this phase.
    pairs whatever sits in the y-plane and z-plane, so it requires the four
    edges already paired to be the ones in the x-plane. Every shortest phase-3
    endpoint contributes its phase-6 states. The cheapest phase 3+4+5 prefix
    is kept for each state, and those prefixes are searched one length group
    at a time so the total, not just the phase-6 suffix, is minimized. A later
    group is capped one move below a tie with the incumbent. A top-level 5x5x5,
    and the fake 5x5x5 that pairs a larger cube's last wing orbit, also count
    the 3x3x3 solve: the phase-6 solutions within ``PHASE6_EXTRA_MOVES`` of the
    best total are kept, each distinct 3x3x3 they leave is solved with
    kociemba, and the lowest phases 3-6 plus 3x3x3 total wins. A fake 5x5x5
    that pairs an earlier orbit skips that scoring, because later orbits still
    change the 3x3x3.

Larger cubes that have already reduced to a 5x5x5 reuse the LR and FB ranked
solvers (``lt_LR_centers_stage``, ``lt_FB_centers_stage``, and
``lt_LR_t_centers_stage_ida``) without going through this reduction. Their
remaining centers are solved by the 6x6/7x7 daisy searches, not by a separate
5x5 center-solve IDA.
"""

# standard libraries
import itertools
import logging
import os
import re
import subprocess
import sys
import tempfile
from math import comb

# rubiks cube libraries
from rubikscubennnsolver import RubiksCube, wing_str_map, wing_strs_all
from rubikscubennnsolver.LookupTable import NoIDASolution, download_file_if_needed
from rubikscubennnsolver.misc import SolveError
from rubikscubennnsolver.RubiksCubeHighLow import highlow_edge_values_555
from rubikscubennnsolver.swaps import swaps_555

logger = logging.getLogger(__name__)

# Phases 4+5+6 start from this many phase-3 endpoints, best phase-4 lower bound first. On 20 cubes
# (utils/10k-555-cubes.json) without 3x3x3 scoring, phases 1-6 averaged 55.70 moves with 2 endpoints and
# 54.70 with 30, for 0.5 s more. 100 or every endpoint saved 0.10 more moves for up to 6 s more.
PHASE3_ENDPOINT_CAP = 30

# A top-level 5x5x5 keeps every phase-6 solution of each prefix group that is within this many moves of the
# best phases 3-6 total, solves each distinct 3x3x3 they leave with kociemba, and keeps the candidate with the
# shortest phases 3-6 plus 3x3x3. 0 keeps only the ties. On the same 20 cubes with 30 endpoints, full solves
# averaged 74.50 moves with 0 (phases 3-6 took 1.2 s), 73.70 with 1 (3.9 s, at most 14 s), and 73.50 with 2
# (18 s, at most 98 s). Without 3x3x3 scoring and with 2 endpoints they averaged 76.55.
PHASE6_EXTRA_MOVES = 1

# Stop solving 3x3x3 states after this many distinct ones.
PHASE6_SOLUTIONS_TO_EVALUATE = 200

# Joint phase 1 collects this many shortest solutions and keeps the one with the cheapest phase 3.
# On 20 cubes the best phase 3 over the first N endings averaged 8.40 moves for N=1, 7.90 for 4,
# 7.55 for 16, and 7.45 for all of them.
PHASE1_SOLUTION_COUNT = 16

# Collecting PHASE1_SOLUTION_COUNT solutions is only done when the shortest phase 1 is at most this
# many moves. Above it the enumeration is exponentially costlier (one 17-move cube took 101 s to
# collect 16 at threshold 17 vs 11 s for one solution), so those cubes keep their single solution.
PHASE1_PORTFOLIO_MAX_MOVES = 15


# rubiks-cube-solver.py --max-ram sets this to try the low-memory paths on a big machine.
max_ram_bytes = None


def available_ram_bytes():
    """
    MemAvailable from /proc/meminfo, capped at ``max_ram_bytes`` when that is set.

    None when this OS does not provide MemAvailable and no cap is set.
    """
    available = None
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
                    break
    except (OSError, ValueError, IndexError):
        pass
    if max_ram_bytes is None:
        return available
    return max_ram_bytes if available is None else min(available, max_ram_bytes)


def use_joint_centers_stage():
    """
    True when phase 1 can stage every center in one search with the joint LR table.

    A machine without the RAM to hold the table always stages LR then FB. A missing table falls
    back too, unless the machine has enough free RAM to run ``make 555-lr-joint``, in which case
    the solve stops with that command instead.
    """
    available = available_ram_bytes()
    if available is not None and available < PHASE12_LR_JOINT_RAM_BYTES:
        logger.warning(
            "%.1f GB of RAM is available, less than the %.0f GB needed to hold %s; "
            "staging LR centers, then FB centers",
            available / 1e9,
            PHASE12_LR_JOINT_RAM_BYTES / 1e9,
            PHASE12_LR_JOINT_TABLE_555,
        )
        return False
    if os.path.exists(PHASE12_LR_JOINT_TABLE_555):
        return True
    if available is not None and available >= PHASE12_LR_JOINT_BUILD_RAM_BYTES:
        print(
            f"{available / 1e9:.0f} GB of RAM is available, enough to build the joint LR center table "
            f"(about {PHASE12_LR_JOINT_BUILD_RAM_BYTES / 1e9:.0f} GB).",
            file=sys.stderr,
        )
        download_file_if_needed(PHASE12_LR_JOINT_TABLE_555)
    logger.warning(
        "%s is missing and this machine has %s of RAM available, less than the %.0f GB needed to build it; "
        "staging LR centers, then FB centers",
        PHASE12_LR_JOINT_TABLE_555,
        "an unknown amount" if available is None else f"{available / 1e9:.1f} GB",
        PHASE12_LR_JOINT_BUILD_RAM_BYTES / 1e9,
    )
    return False


# fmt: off
moves_555 = (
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
solved_555 = "UUUUUUUUUUUUUUUUUUUUUUUUURRRRRRRRRRRRRRRRRRRRRRRRRFFFFFFFFFFFFFFFFFFFFFFFFFDDDDDDDDDDDDDDDDDDDDDDDDDLLLLLLLLLLLLLLLLLLLLLLLLLBBBBBBBBBBBBBBBBBBBBBBBBB"
PHASE1_T_CENTERS_TABLE_555 = (
    "lookup-tables/lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin"
)
PHASE1_X_CENTERS_TABLE_555 = (
    "lookup-tables/lookup-table-5x5x5-step12-LR-centers-stage-x-center-only.cost-only.bin"
)
PHASE2_T_CENTERS_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step21-FB-t-centers-stage.cost-only.bin"
PHASE2_X_CENTERS_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step22-FB-x-centers-stage.cost-only.bin"
PHASE12_LR_JOINT_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step13-LR-t-x-centers-joint.sym-nibble.bin"
# The solve pulls the whole 17.3 GB joint table into the page cache at startup.
PHASE12_LR_JOINT_RAM_BYTES = 19 * 10**9
# `make 555-lr-joint` holds one byte per joint cell (34.5 GB) while it runs.
PHASE12_LR_JOINT_BUILD_RAM_BYTES = 36 * 10**9
PHASE3_LR_CENTERS_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step901-LR-center-stage.cost-only.bin"
PHASE3_EO_OUTER_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step902-EO-outer-orbit.cost-only.bin"
PHASE3_EO_INNER_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step903-EO-inner-orbit.cost-only.bin"
PHASE4_EDGES_TABLE_555 = "lookup-tables/lookup-table-5x5x5-step40-phase4.cost-only.bin"

centers_555 = (
    7, 8, 9, 12, 13, 14, 17, 18, 19,  # Upper
    32, 33, 34, 37, 38, 39, 42, 43, 44,  # Left
    57, 58, 59, 62, 63, 64, 67, 68, 69,  # Front
    82, 83, 84, 87, 88, 89, 92, 93, 94,  # Right
    107, 108, 109, 112, 113, 114, 117, 118, 119,  # Back
    132, 133, 134, 137, 138, 139, 142, 143, 144,  # Down
)

x_centers_555 = (
    7, 9, 13, 17, 19,  # Upper
    32, 34, 38, 42, 44,  # Left
    57, 59, 63, 67, 69,  # Front
    82, 84, 88, 92, 94,  # Right
    107, 109, 113, 117, 119,  # Back
    132, 134, 138, 142, 144,  # Down
)

t_centers_555 = (
    8, 12, 13, 14, 18,  # Upper
    33, 37, 38, 39, 43,  # Left
    58, 62, 63, 64, 68,  # Front
    83, 87, 88, 89, 93,  # Right
    108, 112, 113, 114, 118,  # Back
    133, 137, 138, 139, 143,  # Down
)

UFBD_t_centers_555 = (
    8, 12, 14, 18,  # Upper
    58, 62, 64, 68,  # Front
    108, 112, 114, 118,  # Back
    133, 137, 139, 143,  # Down
)

UFBD_x_centers_555 = (
    7, 9, 17, 19,  # Upper
    57, 59, 67, 69,  # Front
    107, 109, 117, 119,  # Back
    132, 134, 142, 144,  # Down
)

UD_centers_555 = (
    7, 8, 9, 12, 13, 14, 17, 18, 19,  # Upper
    132, 133, 134, 137, 138, 139, 142, 143, 144,  # Down
)

LR_centers_555 = (
    32, 33, 34, 37, 38, 39, 42, 43, 44,  # Left
    82, 83, 84, 87, 88, 89, 92, 93, 94,  # Right
)

LR_t_centers_555 = (
    33, 37, 39, 43,  # Left
    83, 87, 89, 93,  # Right
)

LR_x_centers_555 = (
    32, 34, 42, 44,  # Left
    82, 84, 92, 94,  # Right
)

FB_centers_555 = (
    57, 58, 59, 62, 63, 64, 67, 68, 69,  # Front
    107, 108, 109, 112, 113, 114, 117, 118, 119,  # Back
)

FB_t_centers_555 = (
    58, 62, 64, 68,  # Front
    108, 112, 114, 118,  # Back
)

FB_x_centers_555 = (
    57, 59, 67, 69,  # Front
    107, 109, 117, 119,  # Back
)

# x-plane union y-plane: the four parked edges stay in this 8-slot orbit under phase-5 moves.
PHASE5_XY_HIGH_SQUARES_555 = (2, 24, 35, 41, 85, 91, 127, 149)
PHASE5_XY_MIDGE_SQUARES_555 = (3, 23, 36, 40, 86, 90, 128, 148)
PHASE5_XY_LOW_SQUARES_555 = (4, 22, 31, 45, 81, 95, 129, 147)

UFBD_centers_555 = (
    7, 8, 9, 12, 13, 14, 17, 18, 19,  # Upper
    57, 58, 59, 62, 63, 64, 67, 68, 69,  # Front
    107, 108, 109, 112, 113, 114, 117, 118, 119,  # Back
    132, 133, 134, 137, 138, 139, 142, 143, 144,  # Down
)

ULRD_centers_555 = (
    7, 8, 9, 12, 13, 14, 17, 18, 19,  # Upper
    32, 33, 34, 37, 38, 39, 42, 43, 44,  # Left
    82, 83, 84, 87, 88, 89, 92, 93, 94,  # Right
    132, 133, 134, 137, 138, 139, 142, 143, 144,  # Down
)

LFRB_centers_555 = (
    32, 33, 34, 37, 38, 39, 42, 43, 44,  # Left
    57, 58, 59, 62, 63, 64, 67, 68, 69,  # Front
    82, 83, 84, 87, 88, 89, 92, 93, 94,  # Right
    107, 108, 109, 112, 113, 114, 117, 118, 119,  # Back
)

LFRB_x_centers_555 = (
    32, 34, 38, 42, 44,  # Left
    57, 59, 63, 67, 69,  # Front
    82, 84, 88, 92, 94,  # Right
    107, 109, 113, 117, 119,  # Back
)

LFRB_t_centers_555 = (
    33, 37, 38, 39, 43,  # Left
    58, 62, 63, 64, 68,  # Front
    83, 87, 88, 89, 93,  # Right
    108, 112, 113, 114, 118,  # Back
)

t_centers_without_middles_555 = (
    8, 12, 14, 18,  # Upper
    33, 37, 39, 43,  # Left
    58, 62, 64, 68,  # Front
    83, 87, 89, 93,  # Right
    108, 112, 114, 118,  # Back
    133, 137, 139, 143,  # Down
)

x_centers_without_middles_555 = (
    7, 9, 17, 19,  # Upper
    32, 34, 42, 44,  # Left
    57, 59, 67, 69,  # Front
    82, 84, 92, 94,  # Right
    107, 109, 117, 119,  # Back
    132, 134, 142, 144,  # Down
)

outer_orbit_indexes = (
    0, 2, 3, 4, 7, 8, 9,
    11, 12, 14, 15, 16, 19, 20,
    21, 23, 24, 26, 27, 28, 31,
    32, 33, 35, 36, 38, 39, 40,
    43, 44, 45, 47, 48, 50, 51,
    52, 55, 56, 57, 59, 60, 62,
    63, 64, 67, 68, 69, 71,
)

"""
000 000 000 011 111 111 112 222 222 222 333 333
012 345 678 901 234 567 890 123 456 789 012 345
OOo pPP QQq rRR sSS TTt uUU VVv WWw xXX YYy zZZ
 ^   ^   ^   ^   ^   ^   ^   ^   ^   ^   ^   ^
 UB  UL  UR  UD  LB  LF  RF  RB  DF  DL  DR  DB
"""
edge_orbit_0_555 = (
    2, 4, 10, 20, 24, 22, 16, 6,  # Upper
    27, 29, 35, 45, 49, 47, 41, 31,  # Left
    52, 54, 60, 70, 74, 72, 66, 56,  # Front
    77, 79, 85, 95, 99, 97, 91, 81,  # Right
    102, 104, 110, 120, 124, 122, 116, 106,  # Back
    127, 129, 135, 145, 149, 147, 141, 131,  # Down
)

edge_orbit_1_555 = (
    3, 15, 23, 11,  # Upper
    28, 40, 48, 36,  # Left
    53, 65, 73, 61,  # Front
    78, 90, 98, 86,  # Right
    103, 115, 123, 111,  # Back
    128, 140, 148, 136,  # Down
)

corners_555 = (
    1, 5, 21, 25,  # Upper
    26, 30, 46, 50,  # Left
    51, 55, 71, 75,  # Front
    76, 80, 96, 100,  # Right
    101, 105, 121, 125,  # Back
    126, 130, 146, 150,  # Down
)

edges_555 = (
    2, 3, 4, 6, 10, 11, 15, 16, 20, 22, 23, 24,  # Upper
    27, 28, 29, 31, 35, 36, 40, 41, 45, 47, 48, 49,  # Left
    52, 53, 54, 56, 60, 61, 65, 66, 70, 72, 73, 74,  # Front
    77, 78, 79, 81, 85, 86, 90, 91, 95, 97, 98, 99,  # Right
    102, 103, 104, 106, 110, 111, 115, 116, 120, 122, 123, 124,  # Back
    127, 128, 129, 131, 135, 136, 140, 141, 145, 147, 148, 149,  # Down
)

set_edges_555 = set(edges_555)

wings_555 = (
    2, 3, 4, 6, 11, 16, 10, 15, 20, 22, 23, 24,  # Upper
    31, 36, 41, 35, 40, 45,  # Left
    81, 86, 91, 85, 90, 95,  # Right
    127, 128, 129, 131, 136, 141, 135, 140, 145, 147, 148, 149,  # Down
)

l4e_wings_555 = (
    2, 3, 4, 6, 11, 16, 10, 15, 20, 22, 23, 24,  # Upper
    31, 36, 41, 35, 40, 45,  # Left
    81, 86, 91, 85, 90, 95,  # Right
    127, 128, 129, 131, 136, 141, 135, 140, 145, 147, 148, 149,  # Down
)

wings_for_edges_pattern_555 = (
    2, 3, 4, 6, 11, 16, 10, 15, 20, 22, 23, 24,  # Upper
    31, 36, 41, 35, 40, 45,  # Left
    81, 86, 91, 85, 90, 95,  # Right
    127, 128, 129, 131, 136, 141, 135, 140, 145, 147, 148, 149,  # Down
)

high_wings_and_midges_555 = (
    2, 3, 11, 16, 10, 15, 23, 24,  # Upper
    36, 41, 35, 40,  # Left
    86, 91, 85, 90,  # Right
    127, 128, 136, 141, 135, 140, 148, 149,  # Down
)

low_wings_and_midges_555 = (
    3, 4, 6, 11, 15, 20, 22, 23,  # Upper
    31, 36, 40, 45,  # Left
    81, 86, 90, 95,  # Right
    128, 129, 131, 136, 140, 145, 147, 148,  # Down
)

high_edges_555 = (
    (2, 104),  # Upper
    (10, 79),
    (24, 54),
    (16, 29),
    (35, 56),  # Left
    (41, 120),
    (85, 106),  # Right
    (91, 70),
    (127, 72),  # Down
    (135, 97),
    (149, 122),
    (141, 47),
)

low_edges_555 = (
    (4, 102),  # Upper
    (20, 77),
    (22, 52),
    (6, 27),
    (31, 110),  # Left
    (45, 66),
    (81, 60),  # Right
    (95, 116),
    (129, 74),  # Down
    (145, 99),
    (147, 124),
    (131, 49),
)


edges_partner_555 = {
    2: 104,  # Upper
    3: 103,
    4: 102,
    6: 27,
    10: 79,
    11: 28,
    15: 78,
    16: 29,
    20: 77,
    22: 52,
    23: 53,
    24: 54,
    27: 6,  # Left
    28: 11,
    29: 16,
    31: 110,
    35: 56,
    36: 115,
    40: 61,
    41: 120,
    45: 66,
    47: 141,
    48: 136,
    49: 131,
    52: 22,  # Front
    53: 23,
    54: 24,
    56: 35,
    60: 81,
    61: 40,
    65: 86,
    66: 45,
    70: 91,
    72: 127,
    73: 128,
    74: 129,
    77: 20,  # Right
    78: 15,
    79: 10,
    81: 60,
    85: 106,
    86: 65,
    90: 111,
    91: 70,
    95: 116,
    97: 135,
    98: 140,
    99: 145,
    102: 4,  # Back
    103: 3,
    104: 2,
    106: 85,
    110: 31,
    111: 90,
    115: 36,
    116: 95,
    120: 41,
    122: 149,
    123: 148,
    124: 147,
    127: 72,  # Down
    128: 73,
    129: 74,
    131: 49,
    135: 97,
    136: 48,
    140: 98,
    141: 47,
    145: 99,
    147: 124,
    148: 123,
    149: 122,
}


edges_recolor_tuples_555 = (
    ("0", 2, 104),  # Upper
    ("1", 4, 102),
    ("2", 6, 27),
    ("3", 10, 79),
    ("4", 16, 29),
    ("5", 20, 77),
    ("6", 22, 52),
    ("7", 24, 54),
    ("8", 31, 110),  # Left
    ("9", 35, 56),
    ("a", 41, 120),
    ("b", 45, 66),
    ("c", 81, 60),  # Right
    ("d", 85, 106),
    ("e", 91, 70),
    ("f", 95, 116),
    ("g", 127, 72),  # Down
    ("h", 129, 74),
    ("i", 131, 49),
    ("j", 135, 97),
    ("k", 141, 47),
    ("l", 145, 99),
    ("m", 147, 124),
    ("n", 149, 122),
)

midges_recolor_tuples_555 = (
    ("o", 3, 103),  # Upper
    ("p", 11, 28),
    ("q", 15, 78),
    ("r", 23, 53),
    ("s", 36, 115),  # Left
    ("t", 40, 61),
    ("u", 86, 65),  # Right
    ("v", 90, 111),
    ("w", 128, 73),  # Down
    ("x", 136, 48),
    ("y", 140, 98),
    ("z", 148, 123),
)

PHASE4_HIGH_EDGE_SQUARES_555 = tuple(square for square, _ in high_edges_555)
PHASE4_HIGH_EDGE_PARTNERS_555 = tuple(partner for _, partner in high_edges_555)
PHASE4_MIDGE_SQUARES_555 = tuple(square for _, square, _ in midges_recolor_tuples_555)
PHASE4_MIDGE_PARTNERS_555 = tuple(partner for _, _, partner in midges_recolor_tuples_555)
PHASE4_LOW_EDGE_SQUARES_555 = tuple(square for square, _ in low_edges_555)
PHASE4_LOW_EDGE_PARTNERS_555 = tuple(partner for _, partner in low_edges_555)

midge_indexes = (
    3, 11, 15, 23,  # Upper
    28, 36, 40, 48,  # Left
    53, 61, 65, 73,  # Front
    78, 86, 90, 98,  # Right
    103, 111, 115, 123,  # Back
    128, 136, 140, 148,  # Down
)

wings_for_recolor_555 = (
    ("0", 2, 104),  # Upper
    ("1", 4, 102),
    ("2", 6, 27),
    ("3", 10, 79),
    ("4", 16, 29),
    ("5", 20, 77),
    ("6", 22, 52),
    ("7", 24, 54),
    ("8", 31, 110),  # Left
    ("9", 35, 56),
    ("a", 41, 120),
    ("b", 45, 66),
    ("c", 81, 60),  # Right
    ("d", 85, 106),
    ("e", 91, 70),
    ("f", 95, 116),
    ("g", 127, 72),  # Down
    ("h", 129, 74),
    ("i", 131, 49),
    ("j", 135, 97),
    ("k", 141, 47),
    ("l", 145, 99),
    ("m", 147, 124),
    ("n", 149, 122),
)

PHASE3_OUTER_WING_SQUARES_555 = tuple(square for _, square, _ in wings_for_recolor_555)
PHASE3_OUTER_WING_PARTNERS_555 = tuple(partner for _, _, partner in wings_for_recolor_555)

MIDGE_TUPLES_555 = (
    ((3, 103), (103, 3)),  # Upper
    ((11, 28), (28, 11)),
    ((15, 78), (78, 15)),
    ((23, 53), (53, 23)),
    ((36, 115), (115, 36)),  # Left
    ((40, 61), (61, 40)),
    ((86, 65), (65, 86)),  # Right
    ((90, 111), (111, 90)),
    ((128, 73), (73, 128)),  # Down
    ((136, 48), (48, 136)),
    ((140, 98), (98, 140)),
    ((148, 123), (123, 148)),
)

PHASE3_INNER_MIDGE_SQUARES_555 = tuple(pair[0][0] for pair in MIDGE_TUPLES_555)
PHASE3_INNER_MIDGE_PARTNERS_555 = tuple(pair[0][1] for pair in MIDGE_TUPLES_555)

LR_centers_and_midges_555 = (
    3, 11, 15, 23,  # Upper
    28, 32, 33, 34, 36, 37, 38, 39, 40, 42, 43, 44, 48,  # Left
    53, 61, 65, 73,  # Front
    78, 82, 83, 84, 86, 87, 88, 89, 90, 92, 93, 94, 98,  # Right
    103, 111, 115, 123,  # Back
    128, 136, 140, 148,  # Down
)
# fmt: on


def edges_recolor_pattern_555(state, only_colors=[], uppercase_paired_edges=False):
    midges_map = {
        "UB": None,
        "UL": None,
        "UR": None,
        "UF": None,
        "LB": None,
        "LF": None,
        "RB": None,
        "RF": None,
        "DB": None,
        "DL": None,
        "DR": None,
        "DF": None,
        "--": None,
    }

    paired_edges_indexes = []

    if uppercase_paired_edges:
        for s1, s2, s3 in (
            (2, 3, 4),  # Upper
            (6, 11, 16),
            (10, 15, 20),
            (22, 23, 24),
            (31, 36, 41),  # Left
            (35, 40, 45),
            (81, 86, 91),  # Right
            (85, 90, 95),
            (127, 128, 129),  # Down
            (131, 136, 141),
            (135, 140, 145),
            (147, 148, 149),
        ):
            s1_value = state[s1]
            s2_value = state[s2]
            s3_value = state[s3]

            p1 = edges_partner_555[s1]
            p2 = edges_partner_555[s2]
            p3 = edges_partner_555[s3]

            p1_value = state[p1]
            p2_value = state[p2]
            p3_value = state[p3]

            if (
                s1_value != "-"
                and s1_value == s2_value
                and s2_value == s3_value
                and p1_value == p2_value
                and p2_value == p3_value
            ):
                paired_edges_indexes.extend([s1, s2, s3, p1, p2, p3])

    for edge_index, square_index, partner_index in midges_recolor_tuples_555:
        square_value = state[square_index]
        partner_value = state[partner_index]

        if square_value == "-" or partner_value == "-":
            pass
        elif square_value == "." and partner_value == ".":
            pass
        else:
            wing_str = wing_str_map[square_value + partner_value]
            midges_map[wing_str] = edge_index

            if only_colors and wing_str not in only_colors:
                state[square_index] = "-"
                state[partner_index] = "-"

            else:
                high_low = highlow_edge_values_555[(square_index, partner_index, square_value, partner_value)]

                # If the edge is paired always use an uppercase letter to represent this edge
                if uppercase_paired_edges and square_index in paired_edges_indexes:
                    state[square_index] = midges_map[wing_str].upper()
                    state[partner_index] = midges_map[wing_str].upper()

                # If this is a high wing use the uppercase of the midge edge_index
                elif high_low == "U":
                    state[square_index] = midges_map[wing_str].upper()
                    state[partner_index] = midges_map[wing_str].upper()

                # If this is a low wing use the lowercase of the midge edge_index
                # high_low will be 'D' here
                else:
                    state[square_index] = midges_map[wing_str]
                    state[partner_index] = midges_map[wing_str]

    # Where is the midge for each high/low wing?
    for _, square_index, partner_index in edges_recolor_tuples_555:
        square_value = state[square_index]
        partner_value = state[partner_index]

        if square_value == "-" or partner_value == "-":
            pass
        elif square_value == "." and partner_value == ".":
            pass
        else:
            wing_str = wing_str_map[square_value + partner_value]

            if only_colors and wing_str not in only_colors:
                state[square_index] = "-"
                state[partner_index] = "-"

            # If the edge is paired always use an uppercase letter to represent this edge
            elif uppercase_paired_edges and square_index in paired_edges_indexes:
                state[square_index] = midges_map[wing_str].upper()
                state[partner_index] = midges_map[wing_str].upper()

            else:
                high_low = highlow_edge_values_555[(square_index, partner_index, square_value, partner_value)]

                # If this is a high wing use the uppercase of the midge edge_index
                if high_low == "U":
                    state[square_index] = midges_map[wing_str].upper()
                    state[partner_index] = midges_map[wing_str].upper()

                # If this is a low wing use the lowercase of the midge edge_index
                # high_low will be 'D' here
                else:
                    state[square_index] = midges_map[wing_str]
                    state[partner_index] = midges_map[wing_str]

    return "".join(state)


# fmt: off
PHASE2_ILLEGAL_MOVES = (
    "Uw", "Uw'",
    "Fw", "Fw'",
    "Bw", "Bw'",
    "Dw", "Dw'",
)

PHASE3_ILLEGAL_MOVES = (
    "Uw", "Uw'",
    "Dw", "Dw'",
    "Fw", "Fw'",
    "Bw", "Bw'",
    "Lw", "Lw'",
    "Rw", "Rw'",
)

PHASE5_ILLEGAL_MOVES = (
    "Uw", "Uw'",
    "Dw", "Dw'",
    "Fw", "Fw'",
    "Bw", "Bw'",
    "Lw", "Lw'",
    "Rw", "Rw'",
    "L", "L'",
    "R", "R'",
    "U", "U'",
    "D", "D'",
)

PHASE6_ILLEGAL_MOVES = (
    "Uw", "Uw'", "Uw2",
    "Dw", "Dw'", "Dw2",
    "Fw", "Fw'",
    "Bw", "Bw'",
    "Lw", "Lw'",
    "Rw", "Rw'",
    "L", "L'",
    "R", "R'",
    "F", "F'",
    "B", "B'",
)

# fmt: on


class NoEdgeSolution(Exception):
    pass


class RankedCenterCoordinate555:
    """One dense binary center coordinate used by a dedicated 5x5 IDA."""

    def __init__(self, parent, filename, squares, selected_colors):
        self.parent = parent
        self.filename = filename
        self.squares = tuple(squares)
        self.selected_colors = tuple(selected_colors)

    def rank(self):
        selected_remaining = sum(self.parent.state[square] in self.selected_colors for square in self.squares)
        rank = 0

        if selected_remaining != 8:
            raise SolveError(f"{self}: expected 8 selected centers, found {selected_remaining}")
        for position, square in enumerate(self.squares):
            positions_after = len(self.squares) - position - 1
            if self.parent.state[square] in self.selected_colors:
                selected_remaining -= 1
            elif selected_remaining:
                rank += comb(positions_after, selected_remaining - 1)

        return rank


class LookupTableIDA555RankedCenters:
    """
    Shared process and output handling for the two dedicated center solvers.

    This base owns no cost file. The LR t-center goal is:

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . L . .  . . x . .  . . L . .  . . x . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . L . .  . . x . .  . . L . .  . . x . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .
    """

    avoid_oll = None

    def _parity_args(self):
        if self.avoid_oll is None:
            return []
        if self.avoid_oll != 0:
            raise SolveError(f"{self}: only orbit-0 parity is supported")
        if 0 in self.parent.center_solution_leads_to_oll_parity():
            return ["--orbit0-need-odd-w"]
        return ["--orbit0-need-even-w"]

    def _run(self, cmd):
        logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
        output = subprocess.check_output(cmd).decode("utf-8")
        self.parent.solve_via_c_output = f"\n{' '.join(cmd)}\n{output}\n"
        logger.info("\n%s\n", output)
        return output

    def solve_via_c(self, **kwargs):
        solution = self.solutions_via_c(**kwargs)[0][0]
        for step in solution:
            self.parent.rotate(step)


class LookupTableIDA555CentersStage(LookupTableIDA555RankedCenters):
    """
    Native phase 1 (``ida_search_555_centers_stage``): stage every t-center and x-center.

    D is recolored U, R is recolored L, and B is recolored F, so each orbit is eight
    F, eight L, and eight U (24!/(8!*8!*8!) = 9,465,511,770 states). Every 5x5 move is
    legal. Orbit-0 OLL is owned here because phase 3 has no wide quarter turn left.

    The heuristic is the max of the joint LR t+x table's L, U, and F axis lookups. The
    table is built by ``make 555-lr-joint`` in rubiks-cube-lookup-tables, which needs
    about 36 GB of RAM, so ``make 555-tables`` does not build it. ``use_joint_centers_stage``
    picks LR then FB staging on machines that cannot hold or build it.

        lookup-table-5x5x5-step13-LR-t-x-centers-joint.sym-nibble.bin
    """

    def __init__(self, parent):
        self.parent = parent
        self.avoid_oll = 0

    def solutions_via_c(
        self,
        min_ida_threshold=None,
        max_ida_threshold=None,
        solution_count=1,
        **_kwargs,
    ):
        download_file_if_needed(PHASE12_LR_JOINT_TABLE_555)
        cmd = [
            "./ida_search_555_centers_stage",
            "--kociemba",
            self.parent.get_kociemba_string(True),
            "--lr-joint-cost",
            PHASE12_LR_JOINT_TABLE_555,
            *self._parity_args(),
        ]
        if min_ida_threshold is not None:
            cmd.extend(("--min-ida-threshold", str(min_ida_threshold)))
        if max_ida_threshold is not None:
            cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))
        if solution_count != 1:
            cmd.extend(("--solution-count", str(solution_count)))
        output = self._run(cmd)
        solutions = []
        for line in output.splitlines():
            if line.startswith("SOLUTION"):
                solutions.append((tuple(line.split(":", 1)[1].strip().split()), (None,) * 5))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        return solutions


# ==================================================
# phase 1
# stage LR centers
# ==================================================
class LookupTable555LRTCenterStage(RankedCenterCoordinate555):
    """
    24! / (8! * 16!) = 735,471 states

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . L . .  . . x . .  . . L . .  . . x . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . L . .  . . x . .  . . L . .  . . x . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin
    =====================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 66 entries (0 percent, 16.50x previous step)
    3 steps has 900 entries (0 percent, 13.64x previous step)
    4 steps has 9,626 entries (1 percent, 10.70x previous step)
    5 steps has 80,202 entries (10 percent, 8.33x previous step)
    6 steps has 329,202 entries (44 percent, 4.10x previous step)
    7 steps has 302,146 entries (41 percent, 0.92x previous step)
    8 steps has 13,324 entries (1 percent, 0.04x previous step)

    Total: 735,471 entries
    Average: 6.31 moves
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        RankedCenterCoordinate555.__init__(
            self,
            parent,
            PHASE1_T_CENTERS_TABLE_555,
            t_centers_without_middles_555,
            ("L", "R"),
        )


class LookupTable555LRXCenterStage(RankedCenterCoordinate555):
    """
    24! / (8! * 16!) = 735,471 states

               . . . . .
               . x . x .
               . . . . .
               . x . x .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . . . .  . . . . .  . . . . .  . . . . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . x . x .
               . . . . .
               . x . x .
               . . . . .

    lookup-table-5x5x5-step12-LR-centers-stage-x-center-only.cost-only.bin
    =====================================================================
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
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        super().__init__(
            parent,
            PHASE1_X_CENTERS_TABLE_555,
            x_centers_without_middles_555,
            ("L", "R"),
        )


class LookupTableIDA555LRCenterStage(LookupTableIDA555RankedCenters):
    """
    Phase-1 IDA (``ida_search_555_phase1``): stage the LR t-centers and x-centers onto L and R.

    Component tables (diagrams and histograms live on the classes named below):
        lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin - LookupTable555LRTCenterStage
        lookup-table-5x5x5-step12-LR-centers-stage-x-center-only.cost-only.bin - LookupTable555LRXCenterStage

    Heuristic is the max of the two component costs; a state is pruned when either table reports
    an unreachable rank. The search always starts from the live cube (``--kociemba``) and rejects
    pre-ranked roots. ``solution_count`` returns a portfolio of optimal LR-staging solutions.
    6x6 and 7x7 keep that portfolio; native 5x5 no longer calls this search.
               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . L . .  . . x . .  . . L . .  . . x . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . L . .  . . x . .  . . L . .  . . x . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin
    =====================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 66 entries (0 percent, 16.50x previous step)
    3 steps has 900 entries (0 percent, 13.64x previous step)
    4 steps has 9,626 entries (1 percent, 10.70x previous step)
    5 steps has 80,202 entries (10 percent, 8.33x previous step)
    6 steps has 329,202 entries (44 percent, 4.10x previous step)
    7 steps has 302,146 entries (41 percent, 0.92x previous step)
    8 steps has 13,324 entries (1 percent, 0.04x previous step)

    Total: 735,471 entries
    Average: 6.31 moves

    lookup-table-5x5x5-step12-LR-centers-stage-x-center-only.cost-only.bin
    =====================================================================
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
    """

    def __init__(self, parent):
        self.parent = parent
        self.prune_tables = (parent.lt_LR_t_centers_stage, parent.lt_LR_x_centers_stage)

    def solutions_via_c(
        self,
        pt_states=(),
        min_ida_threshold=None,
        max_ida_threshold=None,
        solution_count=1,
        **_kwargs,
    ):
        if pt_states:
            raise SolveError("5x5 phase 1 does not accept pre-ranked roots")
        download_file_if_needed(PHASE1_T_CENTERS_TABLE_555)
        download_file_if_needed(PHASE1_X_CENTERS_TABLE_555)
        cmd = [
            "./ida_search_555_phase1",
            "--kociemba",
            self.parent.get_kociemba_string(True),
            "--t-center-cost",
            PHASE1_T_CENTERS_TABLE_555,
            "--x-center-cost",
            PHASE1_X_CENTERS_TABLE_555,
        ]
        if min_ida_threshold is not None:
            cmd.extend(("--min-ida-threshold", str(min_ida_threshold)))
        if max_ida_threshold is not None:
            cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))
        if solution_count != 1:
            cmd.extend(("--solution-count", str(solution_count)))
        output = self._run(cmd)
        solutions = []
        for line in output.splitlines():
            if line.startswith("SOLUTION"):
                solutions.append((tuple(line.split(":", 1)[1].strip().split()), (None,) * 5))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        return solutions


class LookupTableIDA555LRTCenterStage(LookupTableIDA555RankedCenters):
    """
    LR t-center staging IDA used by 7x7/NNNOdd after they have reduced to a 5x5x5.

    Component table (diagram and histogram live on the class named below):
        lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin - LookupTable555LRTCenterStage

    Same ``ida_search_555_phase1`` binary as LookupTableIDA555LRCenterStage, run with
    ``--t-centers-only`` so the x-center term contributes nothing and the heuristic is the
    t-center cost alone. Pre-ranked roots are rejected; the search starts from the live cube.
               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . L . .  . . x . .  . . L . .  . . x . .
    . L . L .  . x . x .  . L . L .  . x . x .
    . . L . .  . . x . .  . . L . .  . . x . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    lookup-table-5x5x5-step11-LR-centers-stage-t-center-only.cost-only.bin
    =====================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 66 entries (0 percent, 16.50x previous step)
    3 steps has 900 entries (0 percent, 13.64x previous step)
    4 steps has 9,626 entries (1 percent, 10.70x previous step)
    5 steps has 80,202 entries (10 percent, 8.33x previous step)
    6 steps has 329,202 entries (44 percent, 4.10x previous step)
    7 steps has 302,146 entries (41 percent, 0.92x previous step)
    8 steps has 13,324 entries (1 percent, 0.04x previous step)

    Total: 735,471 entries
    Average: 6.31 moves
    """

    def __init__(self, parent):
        self.parent = parent
        self.prune_tables = (parent.lt_LR_t_centers_stage,)

    def solutions_via_c(
        self,
        pt_states=(),
        min_ida_threshold=None,
        max_ida_threshold=None,
        solution_count=1,
        **_kwargs,
    ):
        if pt_states:
            raise SolveError("5x5 phase 1 t-center search does not accept pre-ranked roots")
        download_file_if_needed(PHASE1_T_CENTERS_TABLE_555)
        cmd = [
            "./ida_search_555_phase1",
            "--kociemba",
            self.parent.get_kociemba_string(True),
            "--t-center-cost",
            PHASE1_T_CENTERS_TABLE_555,
            "--t-centers-only",
        ]
        if min_ida_threshold is not None:
            cmd.extend(("--min-ida-threshold", str(min_ida_threshold)))
        if max_ida_threshold is not None:
            cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))
        if solution_count != 1:
            cmd.extend(("--solution-count", str(solution_count)))
        output = self._run(cmd)
        solutions = []
        for line in output.splitlines():
            if line.startswith("SOLUTION"):
                solutions.append((tuple(line.split(":", 1)[1].strip().split()), (None,) * 5))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        return solutions


# ==================================================
# phase 2
# stage FB (and UD) centers
# ==================================================
class LookupTable555FBTCenterStage(RankedCenterCoordinate555):
    """
    16! / (8! * 8!) = 12,870 states

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . . F . .  . . . . .  . . F . .
    . . . . .  . F . F .  . . . . .  . F . F .
    . . . . .  . . F . .  . . . . .  . . F . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    lookup-table-5x5x5-step21-FB-t-centers-stage.cost-only.bin
    =========================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 25 entries (0 percent, 12.50x previous step)
    3 steps has 210 entries (1 percent, 8.40x previous step)
    4 steps has 722 entries (5 percent, 3.44x previous step)
    5 steps has 1,752 entries (13 percent, 2.43x previous step)
    6 steps has 4,033 entries (31 percent, 2.30x previous step)
    7 steps has 4,014 entries (31 percent, 1.00x previous step)
    8 steps has 1,977 entries (15 percent, 0.49x previous step)
    9 steps has 134 entries (1 percent, 0.07x previous step)

    Total: 12,870 entries
    Average: 6.34 moves
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        super().__init__(
            parent,
            PHASE2_T_CENTERS_TABLE_555,
            UFBD_t_centers_555,
            ("F", "B"),
        )


class LookupTable555FBXCenterStage(RankedCenterCoordinate555):
    """
    16! / (8! * 8!) = 12,870 states

               . . . . .
               . x . x .
               . . . . .
               . x . x .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . F . F .  . . . . .  . F . F .
    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . F . F .  . . . . .  . F . F .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . x . x .
               . . . . .
               . x . x .
               . . . . .

    lookup-table-5x5x5-step22-FB-x-centers-stage.cost-only.bin
    =========================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 234 entries (1 percent, 8.07x previous step)
    4 steps has 1,246 entries (9 percent, 5.32x previous step)
    5 steps has 4,466 entries (34 percent, 3.58x previous step)
    6 steps has 6,236 entries (48 percent, 1.40x previous step)
    7 steps has 656 entries (5 percent, 0.11x previous step)

    Total: 12,870 entries
    Average: 5.45 moves
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        super().__init__(
            parent,
            PHASE2_X_CENTERS_TABLE_555,
            UFBD_x_centers_555,
            ("F", "B"),
        )


class LookupTableIDA555FBCentersStage(LookupTableIDA555RankedCenters):
    """
    Phase-2 IDA (``ida_search_555_phase2``): stage FB centers onto F and B, which leaves the
    remaining centers on U and D.

    Component tables (diagrams and histograms live on the classes named below):
        lookup-table-5x5x5-step21-FB-t-centers-stage.cost-only.bin - LookupTable555FBTCenterStage
        lookup-table-5x5x5-step22-FB-x-centers-stage.cost-only.bin - LookupTable555FBXCenterStage

    Heuristic is the max of the two component costs, floored by the orbit-0 parity requirement so
    an already-staged state still pays for the wide turn it needs. Quarter-turn wide moves that
    would unstage LR are illegal. ``avoid_oll = 0`` turns into ``--orbit0-need-even-w`` or
    ``--orbit0-need-odd-w`` depending on whether the phase-1 endpoint already leads to OLL parity.
    A portfolio of phase-1 endpoints is passed as ``pt_states`` and written to a roots file;
    solutions come back sorted shortest first, each tagged with the root it came from.
               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . . F . .  . . . . .  . . F . .
    . . . . .  . F . F .  . . . . .  . F . F .
    . . . . .  . . F . .  . . . . .  . . F . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . x . .
               . x . x .
               . . x . .
               . . . . .

    lookup-table-5x5x5-step21-FB-t-centers-stage.cost-only.bin
    =========================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 25 entries (0 percent, 12.50x previous step)
    3 steps has 210 entries (1 percent, 8.40x previous step)
    4 steps has 722 entries (5 percent, 3.44x previous step)
    5 steps has 1,752 entries (13 percent, 2.43x previous step)
    6 steps has 4,033 entries (31 percent, 2.30x previous step)
    7 steps has 4,014 entries (31 percent, 1.00x previous step)
    8 steps has 1,977 entries (15 percent, 0.49x previous step)
    9 steps has 134 entries (1 percent, 0.07x previous step)

    Total: 12,870 entries
    Average: 6.34 moves

    lookup-table-5x5x5-step22-FB-x-centers-stage.cost-only.bin
    =========================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 234 entries (1 percent, 8.07x previous step)
    4 steps has 1,246 entries (9 percent, 5.32x previous step)
    5 steps has 4,466 entries (34 percent, 3.58x previous step)
    6 steps has 6,236 entries (48 percent, 1.40x previous step)
    7 steps has 656 entries (5 percent, 0.11x previous step)

    Total: 12,870 entries
    Average: 5.45 moves
    """

    def __init__(self, parent):
        self.parent = parent
        self.prune_tables = (parent.lt_FB_t_centers_stage, parent.lt_FB_x_centers_stage)
        self.avoid_oll = 0

    def solutions_via_c(
        self,
        pt_states=(),
        min_ida_threshold=None,
        max_ida_threshold=None,
        solution_count=1,
        **_kwargs,
    ):
        roots_filename = None
        roots = []
        download_file_if_needed(PHASE2_T_CENTERS_TABLE_555)
        download_file_if_needed(PHASE2_X_CENTERS_TABLE_555)
        cmd = [
            "./ida_search_555_phase2",
            "--t-center-cost",
            PHASE2_T_CENTERS_TABLE_555,
            "--x-center-cost",
            PHASE2_X_CENTERS_TABLE_555,
            *self._parity_args(),
        ]
        try:
            if pt_states:
                roots = sorted(set(tuple(root[:2]) for root in pt_states))
                with tempfile.NamedTemporaryFile(mode="w", delete=False) as roots_file:
                    roots_filename = roots_file.name
                    for root_id, (t_rank, x_rank) in enumerate(roots):
                        roots_file.write(f"{root_id},{t_rank},{x_rank}\n")
                cmd.extend(("--roots-file", roots_filename))
            else:
                roots = [(self.prune_tables[0].rank(), self.prune_tables[1].rank())]
                cmd.extend(("--kociemba", self.parent.get_kociemba_string(True)))
            if min_ida_threshold is not None:
                cmd.extend(("--min-ida-threshold", str(min_ida_threshold)))
            if max_ida_threshold is not None:
                cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))
            if solution_count != 1:
                cmd.extend(("--solution-count", str(solution_count)))
            output = self._run(cmd)
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        solutions = []
        solution_re = re.compile(r"^SOLUTION ROOT (\d+) \(\d+ steps\):(.*)$")
        for line in output.splitlines():
            match = solution_re.match(line)
            if match:
                root = roots[int(match.group(1))]
                solution = tuple(match.group(2).strip().split())
                solutions.append((len(solution), solution, root + (None, None, None)))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        solutions.sort()
        return [(solution, states) for _, solution, states in solutions]


# ==================================================
# phase 3
# EO the wings and midges; LR centers to 1-of-432
# ==================================================
class LookupTable555Phase3LRCenterStage:
    """
    (8! / (4! * 4!))^2 = 4,900 states

               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . L L L .  . . . . .  . R R R .  . . . . .
    . L . L .  . . . . .  . R . R .  . . . . .
    . L L L .  . . . . .  . R R R .  . . . . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    lookup-table-5x5x5-step901-LR-center-stage.cost-only.bin
    ========================================================
    0 steps has 432 entries (8 percent, 0.00x previous step)
    1 steps has 396 entries (8 percent, 0.92x previous step)
    2 steps has 1,064 entries (21 percent, 2.69x previous step)
    3 steps has 1,692 entries (34 percent, 1.59x previous step)
    4 steps has 1,220 entries (24 percent, 0.72x previous step)
    5 steps has 96 entries (1 percent, 0.08x previous step)

    Total: 4,900 entries
    Average: 2.64 moves
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        self.parent = parent
        self.filename = PHASE3_LR_CENTERS_TABLE_555

    def _group_rank(self, squares):
        selected_remaining = sum(self.parent.state[square] == "L" for square in squares)
        rank = 0

        if selected_remaining != 4:
            raise SolveError(f"{self}: expected 4 L stickers, found {selected_remaining}")
        for position, square in enumerate(squares):
            positions_after = len(squares) - position - 1
            if self.parent.state[square] == "L":
                selected_remaining -= 1
            elif selected_remaining:
                rank += comb(positions_after, selected_remaining - 1)
        return rank

    def rank(self):
        return self._group_rank(LR_t_centers_555) * 70 + self._group_rank(LR_x_centers_555)


class LookupTable555EdgeOrientOuterOrbit:
    """
    24! / (12! * 12!) = 2,704,156 states

               . U . D .
               D . . . U
               . . . . .
               U . . . D
               . D . U .

    . D . U .  . D . U .  . D . U .  . D . U .
    D . . . U  U . . . D  D . . . U  U . . . D
    . . . . .  . . . . .  . . . . .  . . . . .
    U . . . D  D . . . U  U . . . D  D . . . U
    . U . D .  . U . D .  . U . D .  . U . D .

               . U . D .
               D . . . U
               . . . . .
               U . . . D
               . D . U .

    lookup-table-5x5x5-step902-EO-outer-orbit.cost-only.bin
    ======================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 278 entries (0 percent, 9.59x previous step)
    4 steps has 1,934 entries (0 percent, 6.96x previous step)
    5 steps has 15,640 entries (0 percent, 8.09x previous step)
    6 steps has 124,249 entries (4 percent, 7.94x previous step)
    7 steps has 609,241 entries (22 percent, 4.90x previous step)
    8 steps has 1,224,098 entries (45 percent, 2.01x previous step)
    9 steps has 688,124 entries (25 percent, 0.56x previous step)
    10 steps has 40,560 entries (1 percent, 0.06x previous step)

    Total: 2,704,156 entries
    Average: 7.95 moves
    """

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        self.parent = parent
        self.filename = PHASE3_EO_OUTER_TABLE_555

    def highlow_by_square(self):
        return dict(
            zip(
                (square for square, _ in self.parent.reduce333_orient_edges_tuples),
                self.parent.highlow_edges_state(),
            )
        )

    def rank(self):
        highlow = self.highlow_by_square()
        selected_remaining = 12
        rank = 0

        for position, square in enumerate(PHASE3_OUTER_WING_SQUARES_555):
            positions_after = 23 - position
            if highlow[square] == "D":
                selected_remaining -= 1
            elif selected_remaining:
                rank += comb(positions_after, selected_remaining - 1)
        if selected_remaining:
            raise SolveError(f"{self}: expected 12 D wings, found {12 - selected_remaining}")
        return rank


class LookupTable555EdgeOrientInnerOrbit:
    """
    2^12 = 4,096 dense ranks; 2,048 even-parity states are reachable

               . . U . .
               . . . . .
               U . . . U
               . . . . .
               . . U . .

    . . U . .  . . U . .  . . U . .  . . U . .
    . . . . .  . . . . .  . . . . .  . . . . .
    U . . . U  U . . . U  U . . . U  U . . . U
    . . . . .  . . . . .  . . . . .  . . . . .
    . . U . .  . . U . .  . . U . .  . . U . .

               . . U . .
               . . . . .
               U . . . U
               . . . . .
               . . U . .

    lookup-table-5x5x5-step903-EO-inner-orbit.cost-only.bin
    ======================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 25 entries (1 percent, 12.50x previous step)
    3 steps has 202 entries (9 percent, 8.08x previous step)
    4 steps has 620 entries (30 percent, 3.07x previous step)
    5 steps has 900 entries (43 percent, 1.45x previous step)
    6 steps has 285 entries (13 percent, 0.32x previous step)
    7 steps has 13 entries (0 percent, 0.05x previous step)

    Total: 2,048 entries
    Average: 4.61 moves
    """

    midge_states = {
        (3, 103): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (11, 28): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (23, 53): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (15, 78): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (36, 115): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (40, 61): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (86, 65): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (90, 111): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (128, 73): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (136, 48): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (140, 98): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
        (148, 123): ["UB", "UL", "UR", "UF", "LB", "LF", "RB", "RF", "DB", "DL", "DR", "DF"],
    }

    def __init__(self, parent, build_state_index=False):
        del build_state_index
        self.parent = parent
        self.filename = PHASE3_EO_INNER_TABLE_555

    def rank(self):
        parent_state = self.parent.state
        rank = 0
        for index, (square, partner) in enumerate(zip(PHASE3_INNER_MIDGE_SQUARES_555, PHASE3_INNER_MIDGE_PARTNERS_555)):
            edge_str = parent_state[square] + parent_state[partner]
            oriented = edge_str in self.midge_states.get((square, partner), ())
            if not oriented:
                rank |= 1 << index
        return rank


class LookupTableIDA555LRCenterStageEOBothOrbits(LookupTableIDA555RankedCenters):
    """
    Phase-3 IDA (``ida_search_555_phase3``): orient the 24 wings and 12 midges while reducing the
    LR centers to one of 432 shapes.

    Component tables (diagrams and histograms live on the classes named below):
        lookup-table-5x5x5-step901-LR-center-stage.cost-only.bin - LookupTable555Phase3LRCenterStage
        lookup-table-5x5x5-step902-EO-outer-orbit.cost-only.bin  - LookupTable555EdgeOrientOuterOrbit
        lookup-table-5x5x5-step903-EO-inner-orbit.cost-only.bin  - LookupTable555EdgeOrientInnerOrbit

    Heuristic is the max of the three component costs; a state is pruned when any of them reports
    an unreachable rank. Every search goes through a roots file: when the caller passes no
    ``pt_states`` the current cube is ranked into a single root, and ``eo_edges`` instead hands in
    one root per legal EO mapping so all 2048 even-parity mappings are searched together.
    Solutions come back sorted shortest first, each tagged with the root it came from.
    ``reduce_333`` asks for every solution at that minimum length and keeps the endpoint whose
    phase 4+5+6 continuation is shortest.
               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . L L L .  . . . . .  . R R R .  . . . . .
    . L . L .  . . . . .  . R . R .  . . . . .
    . L L L .  . . . . .  . R R R .  . . . . .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    lookup-table-5x5x5-step901-LR-center-stage.cost-only.bin
    ========================================================
    0 steps has 432 entries (8 percent, 0.00x previous step)
    1 steps has 396 entries (8 percent, 0.92x previous step)
    2 steps has 1,064 entries (21 percent, 2.69x previous step)
    3 steps has 1,692 entries (34 percent, 1.59x previous step)
    4 steps has 1,220 entries (24 percent, 0.72x previous step)
    5 steps has 96 entries (1 percent, 0.08x previous step)

    Total: 4,900 entries
    Average: 2.64 moves

    lookup-table-5x5x5-step902-EO-outer-orbit.cost-only.bin
    ======================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 29 entries (0 percent, 14.50x previous step)
    3 steps has 278 entries (0 percent, 9.59x previous step)
    4 steps has 1,934 entries (0 percent, 6.96x previous step)
    5 steps has 15,640 entries (0 percent, 8.09x previous step)
    6 steps has 124,249 entries (4 percent, 7.94x previous step)
    7 steps has 609,241 entries (22 percent, 4.90x previous step)
    8 steps has 1,224,098 entries (45 percent, 2.01x previous step)
    9 steps has 688,124 entries (25 percent, 0.56x previous step)
    10 steps has 40,560 entries (1 percent, 0.06x previous step)

    Total: 2,704,156 entries
    Average: 7.95 moves

    lookup-table-5x5x5-step903-EO-inner-orbit.cost-only.bin
    ======================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 2 entries (0 percent, 2.00x previous step)
    2 steps has 25 entries (1 percent, 12.50x previous step)
    3 steps has 202 entries (9 percent, 8.08x previous step)
    4 steps has 620 entries (30 percent, 3.07x previous step)
    5 steps has 900 entries (43 percent, 1.45x previous step)
    6 steps has 285 entries (13 percent, 0.32x previous step)
    7 steps has 13 entries (0 percent, 0.05x previous step)

    Total: 2,048 entries
    Average: 4.61 moves
    """

    def __init__(self, parent):
        self.parent = parent
        self.prune_tables = (
            parent.lt_phase3_lr_center_stage,
            parent.lt_phase3_eo_outer_orbit,
            parent.lt_phase3_eo_inner_orbit,
        )

    def solutions_via_c(
        self,
        pt_states=(),
        min_ida_threshold=None,
        max_ida_threshold=None,
        solution_count=1,
        **_kwargs,
    ):
        roots_filename = None
        roots = []
        download_file_if_needed(PHASE3_LR_CENTERS_TABLE_555)
        download_file_if_needed(PHASE3_EO_OUTER_TABLE_555)
        download_file_if_needed(PHASE3_EO_INNER_TABLE_555)
        cmd = [
            "./ida_search_555_phase3",
            "--lr-center-cost",
            PHASE3_LR_CENTERS_TABLE_555,
            "--eo-outer-cost",
            PHASE3_EO_OUTER_TABLE_555,
            "--eo-inner-cost",
            PHASE3_EO_INNER_TABLE_555,
        ]
        try:
            if not pt_states:
                pt_states = [
                    (
                        self.prune_tables[0].rank(),
                        self.prune_tables[1].rank(),
                        self.prune_tables[2].rank(),
                    )
                ]
            roots = list(pt_states)
            with tempfile.NamedTemporaryFile(mode="w", delete=False) as roots_file:
                roots_filename = roots_file.name
                for root_id, (lr_rank, outer_rank, inner_rank) in enumerate(roots):
                    roots_file.write(f"{root_id},{lr_rank},{outer_rank},{inner_rank}\n")
            cmd.extend(("--roots-file", roots_filename))
            if min_ida_threshold is not None:
                cmd.extend(("--min-ida-threshold", str(min_ida_threshold)))
            if max_ida_threshold is not None:
                cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))
            if solution_count != 1:
                cmd.extend(("--solution-count", str(solution_count)))
            output = self._run(cmd)
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        solutions = []
        solution_re = re.compile(r"^SOLUTION ROOT (\d+) \(\d+ steps\):(.*)$")
        for line in output.splitlines():
            match = solution_re.match(line)
            if match:
                root = roots[int(match.group(1))]
                solution = tuple(match.group(2).strip().split())
                solutions.append((len(solution), solution, root + (None, None)))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        solutions.sort()
        return [(solution, states) for _, solution, states in solutions]


# ==================================================
# phase 4
# park four edges on the x-plane
# ==================================================
class LookupTable555Phase4:
    """
    Move one group of 4-edges out of the z-plane.

    (12! / (4! * 8!))^3 = 121,287,375 states

               . x x x .
               x . . . x
               x . . . x
               x . . . x
               . x x x .

    . x x x .  . x x x .  . x x x .  . x x x .
    L . . . L  L . . . L  L . . . L  L . . . L
    L . . . L  L . . . L  L . . . L  L . . . L
    L . . . L  L . . . L  L . . . L  L . . . L
    . x x x .  . x x x .  . x x x .  . x x x .

               . x x x .
               x . . . x
               x . . . x
               x . . . x
               . x x x .

    lookup-table-5x5x5-step40-phase4.cost-only.bin
    ==============================================
    0 steps has 343,000 entries (0 percent, 0.00x previous step)
    1 steps has 679,250 entries (0 percent, 1.98x previous step)
    2 steps has 6,276,787 entries (5 percent, 9.24x previous step)
    3 steps has 25,090,688 entries (20 percent, 4.00x previous step)
    4 steps has 50,710,890 entries (41 percent, 2.02x previous step)
    5 steps has 34,813,744 entries (28 percent, 0.69x previous step)
    6 steps has 3,360,706 entries (2 percent, 0.10x previous step)
    7 steps has 12,310 entries (0 percent, 0.00x previous step)

    Total: 121,287,375 entries
    Average: 4.00 moves

    This class is both the table descriptor and the driver for ``ida_search_555_phase4``. The cost
    is a single table lookup over the C(12,4) high-wing, midge, and low-wing ranks packed in radix
    495. One C invocation searches every four-edge choice written to the roots file; ``pair_edges``
    only keeps the choices that finish in fewer than three moves.
    """

    def __init__(self, parent):
        self.parent = parent
        self.filename = PHASE4_EDGES_TABLE_555
        self.wing_strs = None
        self.solution_by_wing_strs = {}

    @staticmethod
    def _combination_rank(selected):
        remaining = 4
        rank = 0

        if sum(selected) != remaining:
            raise SolveError(f"phase-4 orbit must contain four selected edges, found {sum(selected)}")
        for position, is_selected in enumerate(selected):
            positions_after = len(selected) - position - 1
            if is_selected:
                remaining -= 1
            elif remaining:
                rank += comb(positions_after, remaining - 1)
        return rank

    def rank(self, wing_strs=None):
        selected = set(wing_strs if wing_strs is not None else self.wing_strs)
        rank = 0

        if len(selected) != 4:
            raise SolveError(f"phase 4 needs four distinct edges, found {len(selected)}")
        for squares, partners in (
            (PHASE4_HIGH_EDGE_SQUARES_555, PHASE4_HIGH_EDGE_PARTNERS_555),
            (PHASE4_MIDGE_SQUARES_555, PHASE4_MIDGE_PARTNERS_555),
            (PHASE4_LOW_EDGE_SQUARES_555, PHASE4_LOW_EDGE_PARTNERS_555),
        ):
            orbit_selected = []
            for square, partner in zip(squares, partners):
                edge = wing_str_map[self.parent.state[square] + self.parent.state[partner]]
                orbit_selected.append(edge in selected)
            rank = (rank * 495) + self._combination_rank(orbit_selected)
        return rank

    def solutions_via_c(self, wing_str_combos, max_ida_threshold=2):
        download_file_if_needed(self.filename)
        combos = [tuple(sorted(combo)) for combo in wing_str_combos]
        roots_filename = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", delete=False) as roots_file:
                roots_filename = roots_file.name
                for root_id, combo in enumerate(combos):
                    roots_file.write(f"{root_id},{self.rank(combo)}\n")
            cmd = [
                "./ida_search_555_phase4",
                "--roots-file",
                roots_filename,
                "--cost-table",
                self.filename,
                "--max-ida-threshold",
                str(max_ida_threshold),
            ]
            logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
            process = subprocess.run(cmd, capture_output=True, text=True)
            output = process.stdout
            self.parent.solve_via_c_output = f"\n{' '.join(cmd)}\n{output}\n"
            if process.returncode not in (0, 1):
                raise SolveError(f"{' '.join(cmd)} failed:\n{output}\n{process.stderr}")
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        results = []
        for line in output.splitlines():
            match = re.match(r"^SOLUTION ROOT (\d+) \((\d+) steps\):(.*)$", line)
            if not match:
                continue
            combo = combos[int(match.group(1))]
            solution = tuple(match.group(3).split())
            self.solution_by_wing_strs[combo] = solution
            results.append((len(solution), list(combo), solution))
        results.sort()
        return results

    def solve(self, print_steps=False) -> bool:
        combo = tuple(sorted(self.wing_strs))
        if combo not in self.solution_by_wing_strs:
            self.solutions_via_c((combo,))
        steps = self.solution_by_wing_strs.get(combo)
        if steps is None:
            return False
        for step in steps:
            self.parent.rotate(step)
            if print_steps:
                logger.info(f"{self}: step {step}")
        return True


# ==================================================
# phase 5
# pair those four edges; LR/FB centers to vertical bars
# ==================================================
class LookupTableIDA555Phase5:
    """
    Phase-5 IDA (``ida_search_555_phase5``): pair the four parked x-plane edges and put the LR and
    FB centers into vertical bars.

    Component tables (diagrams and histograms live with their builder classes in
    ``rubiks-cube-lookup-tables``):
        lookup-table-5x5x5-step51-phase5-centers.cost-only.bin
            LR t/x and FB t/x occupancy. C(8,4)^4 = 24,010,000 dense ranks, of which phase-5 moves
            reach 2,116,800. Builder: Build555Phase5Centers.
        lookup-table-5x5x5-step55-phase5-fb-centers-high-edge-and-midge.cost-only.bin
            FB t/x occupancy, the four high wings labeled relative to the occupied
            midges in slot order, and midge occupancy. C(8,4)^2 * P(8,4) * C(8,4) = 576,240,000 ranks.
            Builder: Build555Phase5FBCentersHighEdgeMidge.
        lookup-table-5x5x5-step57-phase5-fb-centers-low-edge-and-midge.cost-only.bin
            Same coordinate against the low wings, also 576,240,000 ranks.
            Builder: Build555Phase5FBCentersLowEdgeMidge.

    Heuristic is the max of the three component costs; a state is pruned when any of them reports
    an unreachable rank. Roots are the ``ranks()`` tuples of the phase-4 endpoints that survived,
    deduplicated and written to a roots file.

    Every solution the searcher emits is exactly ``threshold`` moves long, so a portfolio buys
    phase 6 a choice of landing states rather than a choice of phase-5 lengths. ``pair_edges``
    asks for 10 with ``find_extra``, which measured the same move counts as asking for 500 while
    letting the searcher stop sweeping the threshold level early on cubes where solutions are
    plentiful. Solutions come back sorted shortest first, each tagged with the root it came from.
               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    . . . . .  . . . . .  . . . . .  . . . . .
    . L L L .  . B F B .  . R R R .  . F B F .
    . L . L .  . B . B .  . R . R .  . F . F .
    . L L L .  . B F B .  . R R R .  . F B F .
    . . . . .  . . . . .  . . . . .  . . . . .

               . . . . .
               . . . . .
               . . . . .
               . . . . .
               . . . . .

    lookup-table-5x5x5-step51-phase5-centers.cost-only.bin
    ======================================================
    0 steps has 36 entries (0 percent, 0.00x previous step)
    1 steps has 132 entries (0 percent, 3.67x previous step)
    2 steps has 1,146 entries (0 percent, 8.68x previous step)
    3 steps has 7,176 entries (0 percent, 6.26x previous step)
    4 steps has 36,836 entries (1 percent, 5.13x previous step)
    5 steps has 171,754 entries (8 percent, 4.66x previous step)
    6 steps has 503,484 entries (23 percent, 2.93x previous step)
    7 steps has 749,808 entries (35 percent, 1.49x previous step)
    8 steps has 483,736 entries (22 percent, 0.65x previous step)
    9 steps has 158,924 entries (7 percent, 0.33x previous step)
    10 steps has 3,768 entries (0 percent, 0.02x previous step)

    Total: 2,116,800 entries
    Average: 6.91 moves

    lookup-table-5x5x5-step55-phase5-fb-centers-high-edge-and-midge.cost-only.bin
    ===========================================================================
    0 steps has 6 entries (0 percent, 0.00x previous step)
    1 steps has 24 entries (0 percent, 4.00x previous step)
    2 steps has 216 entries (0 percent, 9.00x previous step)
    3 steps has 1,622 entries (0 percent, 7.51x previous step)
    4 steps has 11,198 entries (0 percent, 6.90x previous step)
    5 steps has 75,990 entries (0 percent, 6.79x previous step)
    6 steps has 498,774 entries (0 percent, 6.56x previous step)
    7 steps has 3,105,912 entries (0 percent, 6.23x previous step)
    8 steps has 17,585,391 entries (3 percent, 5.66x previous step)
    9 steps has 81,079,954 entries (14 percent, 4.61x previous step)
    10 steps has 230,361,431 entries (39 percent, 2.84x previous step)
    11 steps has 220,472,982 entries (38 percent, 0.96x previous step)
    12 steps has 23,022,104 entries (3 percent, 0.10x previous step)
    13 steps has 24,396 entries (0 percent, 0.00x previous step)

    Total: 576,240,000 entries
    Average: 10.24 moves

    lookup-table-5x5x5-step57-phase5-fb-centers-low-edge-and-midge.cost-only.bin
    ==========================================================================
    0 steps has 6 entries (0 percent, 0.00x previous step)
    1 steps has 24 entries (0 percent, 4.00x previous step)
    2 steps has 216 entries (0 percent, 9.00x previous step)
    3 steps has 1,622 entries (0 percent, 7.51x previous step)
    4 steps has 11,198 entries (0 percent, 6.90x previous step)
    5 steps has 75,990 entries (0 percent, 6.79x previous step)
    6 steps has 498,774 entries (0 percent, 6.56x previous step)
    7 steps has 3,105,912 entries (0 percent, 6.23x previous step)
    8 steps has 17,585,391 entries (3 percent, 5.66x previous step)
    9 steps has 81,079,954 entries (14 percent, 4.61x previous step)
    10 steps has 230,361,431 entries (39 percent, 2.84x previous step)
    11 steps has 220,472,982 entries (38 percent, 0.96x previous step)
    12 steps has 23,022,104 entries (3 percent, 0.10x previous step)
    13 steps has 24,396 entries (0 percent, 0.00x previous step)

    Total: 576,240,000 entries
    Average: 10.24 moves
    """

    centers_filename = "lookup-tables/lookup-table-5x5x5-step51-phase5-centers.cost-only.bin"
    high_filename = "lookup-tables/lookup-table-5x5x5-step55-phase5-fb-centers-high-edge-and-midge.cost-only.bin"
    low_filename = "lookup-tables/lookup-table-5x5x5-step57-phase5-fb-centers-low-edge-and-midge.cost-only.bin"

    def __init__(self, parent):
        self.parent = parent

    @staticmethod
    def _multiset_rank(state, symbols, counts):
        remaining = list(counts)
        permutations = 1
        slots = sum(counts)

        for count in counts:
            permutations *= comb(slots, count)
            slots -= count

        rank = 0
        for position, char in enumerate(state):
            slots = len(state) - position
            try:
                symbol_index = symbols.index(char)
            except ValueError as error:
                raise SolveError(f"phase-5 rank contains unknown symbol {char!r}") from error
            if not remaining[symbol_index]:
                raise SolveError(f"phase-5 rank contains too many {char!r} symbols")
            for smaller in range(symbol_index):
                rank += permutations * remaining[smaller] // slots
            permutations = permutations * remaining[symbol_index] // slots
            remaining[symbol_index] -= 1

        if any(remaining):
            raise SolveError("phase-5 rank has the wrong symbol counts")
        return rank

    def _binary_rank(self, squares, selected):
        state = ["L" if self.parent.state[square] in selected else "x" for square in squares]
        return self._multiset_rank(state, "Lx", (4, 4))

    def _fb_ranks(self):
        return (
            self._binary_rank(FB_t_centers_555, {"B"}),
            self._binary_rank(FB_x_centers_555, {"B"}),
        )

    def _label_by_midge(self, wing_strs):
        selected = tuple(sorted(wing_strs))
        if len(selected) != 4 or len(set(selected)) != 4:
            raise SolveError(f"phase 5 needs four distinct edges, found {len(set(selected))}")

        def edge_at(square):
            partner = edges_partner_555[square]
            return wing_str_map[self.parent.state[square] + self.parent.state[partner]]

        label_by_edge = {}
        for square in PHASE5_XY_MIDGE_SQUARES_555:
            edge = edge_at(square)
            if edge in selected and edge not in label_by_edge:
                label_by_edge[edge] = chr(ord("A") + len(label_by_edge))
        if len(label_by_edge) != 4:
            raise SolveError("phase 5 could not label the four selected midges")
        return label_by_edge, edge_at

    def _combo_rank(self, wing_strs, wing_squares):
        label_by_edge, edge_at = self._label_by_midge(wing_strs)
        wing_state = "".join(label_by_edge.get(edge_at(square), "x") for square in wing_squares)
        midge_state = "".join(
            "L" if edge_at(square) in label_by_edge else "x" for square in PHASE5_XY_MIDGE_SQUARES_555
        )
        fb_t_rank, fb_x_rank = self._fb_ranks()
        wing_rank = self._multiset_rank(wing_state, "ABCDx", (1, 1, 1, 1, 4))
        midge_rank = self._multiset_rank(midge_state, "Lx", (4, 4))
        return (((fb_t_rank * 70) + fb_x_rank) * 1680 + wing_rank) * 70 + midge_rank

    def _midge_rank(self, wing_strs):
        label_by_edge, edge_at = self._label_by_midge(wing_strs)
        state = "".join(label_by_edge.get(edge_at(square), "x") for square in PHASE5_XY_MIDGE_SQUARES_555)
        return self._multiset_rank(state, "ABCDx", (1, 1, 1, 1, 4))

    def ranks(self, wing_strs):
        lr_t_rank = self._binary_rank(LR_t_centers_555, {"L"})
        lr_x_rank = self._binary_rank(LR_x_centers_555, {"L"})
        fb_t_rank, fb_x_rank = self._fb_ranks()
        centers_rank = (((lr_t_rank * 70) + lr_x_rank) * 70 + fb_t_rank) * 70 + fb_x_rank
        return (
            centers_rank,
            self._combo_rank(wing_strs, PHASE5_XY_HIGH_SQUARES_555),
            self._combo_rank(wing_strs, PHASE5_XY_LOW_SQUARES_555),
            self._midge_rank(wing_strs),
        )

    def solutions_via_c(self, pt_states, solution_count=1, find_extra=False, max_ida_threshold=None):
        for filename in (self.centers_filename, self.high_filename, self.low_filename):
            download_file_if_needed(filename)

        roots = sorted(set(pt_states))
        roots_filename = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", delete=False) as roots_file:
                roots_filename = roots_file.name
                for root_id, root in enumerate(roots):
                    roots_file.write(f"{root_id},{root[0]},{root[1]},{root[2]},{root[3]}\n")

            cmd = [
                "./ida_search_555_phase5",
                "--roots-file",
                roots_filename,
                "--centers-cost",
                self.centers_filename,
                "--high-combo-cost",
                self.high_filename,
                "--low-combo-cost",
                self.low_filename,
                "--solution-count",
                str(solution_count),
            ]
            if find_extra:
                cmd.append("--find-extra")
            if max_ida_threshold is not None:
                cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))

            logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
            process = subprocess.run(cmd, capture_output=True, text=True)
            output = process.stdout
            self.parent.solve_via_c_output = f"\n{' '.join(cmd)}\n{output}\n"
            if process.returncode not in (0, 1):
                raise SolveError(f"{' '.join(cmd)} failed:\n{output}\n{process.stderr}")
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        solutions = []
        pattern = re.compile(r"^SOLUTION ROOT (\d+) \((\d+) steps\):(.*)$")
        for line in output.splitlines():
            match = pattern.match(line)
            if match:
                root_id = int(match.group(1))
                solution = tuple(match.group(3).strip().split())
                solutions.append((len(solution), solution, roots[root_id]))

        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        solutions.sort()
        return [(solution, root) for _, solution, root in solutions]


# ==================================================
# phase 6
# pair the last eight edges and solve the centers
# ==================================================
class LookupTableIDA555Phase6:
    """
    Phase-6 IDA (``ida_search_555_phase6``): pair the last eight edges and fully solve all 54
    centers.

    Component tables (diagrams and histograms live with their builder classes in
    ``rubiks-cube-lookup-tables``):
        lookup-table-5x5x5-step501-pair-last-eight-edges-edges-only.cost-only.bin
            Shared-parity edge coordinate: the high-wing permutation relative to the midges times
            the even low-wing delta, (8!)^2 / 2 = 812,851,200 ranks.
            Builder: Build555PairLastEightEdgesEdgesOnly.
        lookup-table-5x5x5-step61-phase6-centers.cost-only.bin
            Grouped centers: the LR x-center pair, the FB x-center pair, the UD x-centers, and the
            UD t-centers packed in radix 6, 6, 70, 70 for 176,400 ranks.
            Builder: Build555Phase6Centers.

    Heuristic is the max of the edge cost and the center cost; a state is pruned when either
    reports an unreachable rank. Roots are the ``ranks()`` tuples reached by each phase-4/phase-5
    prefix, deduplicated and written to a roots file. Because the C search returns the first root
    that solves at the minimum threshold and knows nothing about prefix cost, the caller groups
    roots by prefix length and searches each group separately. ``reduce_333`` builds that portfolio
    from the shortest phase-3 endpoints with the best phase-4 lower bound. After an incumbent
    total is known, a later group is capped one move below a tie with that total.
               . U U U .
               U . . . U
               U . . . U
               U . . . U
               . U U U .

    . L L L .  . F F F .  . R R R .  . B B B .
    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . . . . .  . . . . .  . . . . .
    . . . . .  . . . . .  . . . . .  . . . . .
    . L L L .  . F F F .  . R R R .  . B B B .

               . D D D .
               D . . . D
               D . . . D
               D . . . D
               . D D D .

    lookup-table-5x5x5-step501-pair-last-eight-edges-edges-only.cost-only.bin
    =========================================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 26 entries (0 percent, 6.50x previous step)
    3 steps has 156 entries (0 percent, 6.00x previous step)
    4 steps has 999 entries (0 percent, 6.40x previous step)
    5 steps has 5,892 entries (0 percent, 5.90x previous step)
    6 steps has 36,376 entries (0 percent, 6.17x previous step)
    7 steps has 222,480 entries (0 percent, 6.12x previous step)
    8 steps has 1,301,886 entries (0 percent, 5.85x previous step)
    9 steps has 7,238,228 entries (0 percent, 5.56x previous step)
    10 steps has 36,410,756 entries (4 percent, 5.03x previous step)
    11 steps has 144,974,952 entries (17 percent, 3.98x previous step)
    12 steps has 343,690,470 entries (42 percent, 2.37x previous step)
    13 steps has 262,142,742 entries (32 percent, 0.76x previous step)
    14 steps has 16,825,016 entries (2 percent, 0.06x previous step)
    15 steps has 1,216 entries (0 percent, 0.00x previous step)

    Total: 812,851,200 entries
    Average: 12.06 moves

    lookup-table-5x5x5-step61-phase6-centers.cost-only.bin
    ======================================================
    0 steps has 1 entries (0 percent, 0.00x previous step)
    1 steps has 4 entries (0 percent, 4.00x previous step)
    2 steps has 42 entries (0 percent, 10.50x previous step)
    3 steps has 280 entries (0 percent, 6.67x previous step)
    4 steps has 1,691 entries (0 percent, 6.04x previous step)
    5 steps has 8,806 entries (4 percent, 5.21x previous step)
    6 steps has 36,264 entries (20 percent, 4.12x previous step)
    7 steps has 77,966 entries (44 percent, 2.15x previous step)
    8 steps has 46,518 entries (26 percent, 0.60x previous step)
    9 steps has 4,828 entries (2 percent, 0.10x previous step)

    Total: 176,400 entries
    Average: 6.98 moves
    """

    edge_filename = "lookup-tables/lookup-table-5x5x5-step501-pair-last-eight-edges-edges-only.cost-only.bin"
    center_filename = "lookup-tables/lookup-table-5x5x5-step61-phase6-centers.cost-only.bin"
    edge_square_groups = (
        (2, 24, 16, 10, 127, 149, 141, 135),
        (3, 23, 11, 15, 128, 148, 136, 140),
        (4, 22, 6, 20, 129, 147, 131, 145),
    )
    center_square_groups = (
        (32, 44, 82, 94),
        (57, 69, 107, 119),
        (7, 9, 17, 19, 132, 134, 142, 144),
        (8, 12, 14, 18, 133, 137, 139, 143),
    )
    center_symbols_counts = (("LR", (2, 2)), ("BF", (2, 2)), ("DU", (4, 4)), ("DU", (4, 4)))
    center_radices = (6, 6, 70, 70)

    def __init__(self, parent):
        self.parent = parent

    @staticmethod
    def _permutation_rank(permutation):
        remaining = list(range(len(permutation)))
        rank = 0
        for position, value in enumerate(permutation):
            try:
                digit = remaining.index(value)
            except ValueError as error:
                raise SolveError("phase-6 edge coordinate is not a permutation") from error
            rank = rank * (len(permutation) - position) + digit
            remaining.pop(digit)
        return rank

    @staticmethod
    def _even_permutation_rank(permutation):
        remaining = list(range(len(permutation)))
        digits = []
        for value in permutation:
            try:
                digit = remaining.index(value)
            except ValueError as error:
                raise SolveError("phase-6 edge delta is not a permutation") from error
            digits.append(digit)
            remaining.pop(digit)
        if sum(digits) % 2:
            raise SolveError("phase-6 high/low edge permutations have different parity")
        rank = 0
        for position, digit in enumerate(digits[:-2]):
            rank = rank * (len(permutation) - position) + digit
        return rank

    def _edge_at(self, square):
        partner = edges_partner_555[square]
        try:
            return wing_str_map[self.parent.state[square] + self.parent.state[partner]]
        except KeyError as error:
            raise SolveError(f"phase-6 edge at square {square} is invalid") from error

    def edge_rank(self):
        high, midge, low = (tuple(self._edge_at(square) for square in group) for group in self.edge_square_groups)
        if len(set(midge)) != 8 or set(high) != set(midge) or set(low) != set(midge):
            raise SolveError("phase-6 edge groups must contain the same eight distinct edges")
        midge_position = {edge: position for position, edge in enumerate(midge)}
        high_permutation = tuple(midge_position[edge] for edge in high)
        low_permutation = tuple(midge_position[edge] for edge in low)
        inverse_high = [0] * 8
        for position, value in enumerate(high_permutation):
            inverse_high[value] = position
        delta = tuple(inverse_high[value] for value in low_permutation)
        return self._permutation_rank(high_permutation) * 20160 + self._even_permutation_rank(delta)

    def center_rank(self):
        rank = 0
        for squares, (symbols, counts), radix in zip(
            self.center_square_groups, self.center_symbols_counts, self.center_radices
        ):
            state = "".join(self.parent.state[square] for square in squares)
            part = LookupTableIDA555Phase5._multiset_rank(state, symbols, counts)
            rank = rank * radix + part
        return rank

    def ranks(self):
        return self.edge_rank(), self.center_rank()

    def solutions_via_c(
        self,
        pt_states,
        solution_count=1,
        find_extra=False,
        max_ida_threshold=None,
        extra_thresholds=0,
    ):
        for filename in (self.edge_filename, self.center_filename):
            download_file_if_needed(filename)

        roots = sorted(set(tuple(root[:2]) for root in pt_states))
        roots_filename = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", delete=False) as roots_file:
                roots_filename = roots_file.name
                for root_id, (edge_rank, center_rank) in enumerate(roots):
                    roots_file.write(f"{root_id},{edge_rank},{center_rank}\n")

            cmd = [
                "./ida_search_555_phase6",
                "--roots-file",
                roots_filename,
                "--edge-cost",
                self.edge_filename,
                "--center-cost",
                self.center_filename,
                "--solution-count",
                str(solution_count),
            ]
            if find_extra:
                cmd.append("--find-extra")
            if extra_thresholds:
                cmd.extend(("--extra-thresholds", str(extra_thresholds)))
            if max_ida_threshold is not None:
                cmd.extend(("--max-ida-threshold", str(max_ida_threshold)))

            logger.info("%s: solving via C\n%s", self.__class__.__name__, " ".join(cmd))
            process = subprocess.run(cmd, capture_output=True, text=True)
            output = process.stdout
            self.parent.solve_via_c_output = f"\n{' '.join(cmd)}\n{output}\n"
            if process.returncode not in (0, 1):
                raise SolveError(f"{' '.join(cmd)} failed:\n{output}\n{process.stderr}")
        finally:
            if roots_filename is not None:
                os.unlink(roots_filename)

        solutions = []
        pattern = re.compile(r"^SOLUTION ROOT (\d+) \((\d+) steps\):(.*)$")
        for line in output.splitlines():
            match = pattern.match(line)
            if match:
                root_id = int(match.group(1))
                if root_id >= len(roots):
                    raise SolveError(f"phase-6 solver returned unknown root {root_id}")
                solution = tuple(match.group(3).strip().split())
                solutions.append((len(solution), solution, roots[root_id]))
        if not solutions:
            raise NoIDASolution(f"Did not find SOLUTION line in\n{output}\n")
        solutions.sort()
        return [(solution, root) for _, solution, root in solutions]


class RubiksCube555(RubiksCube):
    """
    5x5x5 reduction: stage LR then FB centers, EO the edges, park and pair four
    x-plane edges, pair the last eight while solving the centers, then finish
    as a 3x3x3. See the module docstring for the six phases.
    """

    reduce333_orient_edges_tuples = (
        (2, 104),
        (3, 103),
        (4, 102),
        (6, 27),
        (10, 79),
        (11, 28),
        (15, 78),
        (16, 29),
        (20, 77),
        (22, 52),
        (23, 53),
        (24, 54),  # Upper
        (27, 6),
        (28, 11),
        (29, 16),
        (31, 110),
        (35, 56),
        (36, 115),
        (40, 61),
        (41, 120),
        (45, 66),
        (47, 141),
        (48, 136),
        (49, 131),  # Left
        (52, 22),
        (53, 23),
        (54, 24),
        (56, 35),
        (60, 81),
        (61, 40),
        (65, 86),
        (66, 45),
        (70, 91),
        (72, 127),
        (73, 128),
        (74, 129),  # Front
        (77, 20),
        (78, 15),
        (79, 10),
        (81, 60),
        (85, 106),
        (86, 65),
        (90, 111),
        (91, 70),
        (95, 116),
        (97, 135),
        (98, 140),
        (99, 145),  # Right
        (102, 4),
        (103, 3),
        (104, 2),
        (106, 85),
        (110, 31),
        (111, 90),
        (115, 36),
        (116, 95),
        (120, 41),
        (122, 149),
        (123, 148),
        (124, 147),  # Back
        (127, 72),
        (128, 73),
        (129, 74),
        (131, 49),
        (135, 97),
        (136, 48),
        (140, 98),
        (141, 47),
        (145, 99),
        (147, 124),
        (148, 123),
        (149, 122),  # Down
    )

    def nuke_edges_specific(self, edges):
        for square_index in edges:
            partner_index = edges_partner_555[square_index]
            self.state[square_index] = "."
            self.state[partner_index] = "."

    def nuke_edges_high(self):
        high_edges = (2, 10, 24, 16, 35, 41, 85, 91, 127, 135, 149, 141)
        self.nuke_edges_specific(high_edges)

    def nuke_edges_low(self):
        low_edges = (4, 20, 22, 6, 31, 45, 81, 95, 129, 145, 147, 131)
        self.nuke_edges_specific(low_edges)

    def nuke_edges_in_x_plane(self):
        x_plane_edges = (31, 36, 41, 35, 40, 45, 81, 86, 91, 85, 90, 95)
        self.nuke_edges_specific(x_plane_edges)

    def nuke_edges_in_y_plane(self):
        y_plane_edges = (2, 3, 4, 22, 23, 24, 127, 128, 129, 147, 148, 149)
        self.nuke_edges_specific(y_plane_edges)

    def nuke_edges_in_z_plane(self):
        z_plane_edges = (6, 11, 16, 10, 15, 20, 131, 136, 141, 135, 140, 145)
        self.nuke_edges_specific(z_plane_edges)

    def sanity_check(self):
        centers = (13, 38, 63, 88, 113, 138)

        self._sanity_check("edge-orbit-0", edge_orbit_0_555, 8)
        self._sanity_check("edge-orbit-1", edge_orbit_1_555, 4)
        self._sanity_check("corners", corners_555, 4)
        # self._sanity_check('x-centers', x_centers_555, 4)
        # self._sanity_check('t-centers', t_centers_555, 4)
        self._sanity_check("centers", centers, 1)

    def lt_init(self):
        if self.lt_init_called:
            return
        self.lt_init_called = True

        # Native phase 1 stages every center. The LR and FB solvers below stay
        # for 6x6, 7x7, and NNNOdd.
        self.lt_centers_stage = LookupTableIDA555CentersStage(self)

        # LR center staging. lt_LR_t_centers_stage_ida is for larger cubes.
        self.lt_LR_t_centers_stage = LookupTable555LRTCenterStage(self)
        self.lt_LR_x_centers_stage = LookupTable555LRXCenterStage(self)
        self.lt_LR_centers_stage = LookupTableIDA555LRCenterStage(self)
        self.lt_LR_t_centers_stage_ida = LookupTableIDA555LRTCenterStage(self)

        # phase 2 - stage FB (and UD) centers
        self.lt_FB_t_centers_stage = LookupTable555FBTCenterStage(self)
        self.lt_FB_x_centers_stage = LookupTable555FBXCenterStage(self)
        self.lt_FB_centers_stage = LookupTableIDA555FBCentersStage(self)
        self.lt_FB_centers_stage.avoid_oll = 0

        # phase 3 - EO the wings and midges; LR centers to 1-of-432
        self.lt_phase3_lr_center_stage = LookupTable555Phase3LRCenterStage(self)
        self.lt_phase3_eo_outer_orbit = LookupTable555EdgeOrientOuterOrbit(self)
        self.lt_phase3_eo_inner_orbit = LookupTable555EdgeOrientInnerOrbit(self)
        self.lt_phase3 = LookupTableIDA555LRCenterStageEOBothOrbits(self)

        # phase 4 - park four edges on the x-plane
        self.lt_phase4 = LookupTable555Phase4(self)

        # phase 5 - pair those four edges; LR/FB centers to vertical bars
        self.lt_phase5 = LookupTableIDA555Phase5(self)

        # phase 6 - pair the last eight edges and solve the centers
        self.lt_phase6 = LookupTableIDA555Phase6(self)

    def highlow_edges_state(self):
        state = self.state
        result = []

        for x, y in self.reduce333_orient_edges_tuples:
            try:
                result.append(highlow_edge_values_555[(x, y, state[x], state[y])])
            except KeyError:
                result.append(".")

        result = "".join(result)
        return result

    def highlow_edges_print(self):
        # save cube state
        original_state = self.state[:]
        original_solution = self.solution[:]

        self.nuke_corners()
        self.nuke_centers()

        orient_edge_state = list(self.highlow_edges_state())
        orient_edge_state_index = 0
        for side in list(self.sides.values()):
            for square_index in side.edge_pos:
                self.state[square_index] = orient_edge_state[orient_edge_state_index]
                orient_edge_state_index += 1
        self.print_cube(f"{self}: high/low edges")

        self.state = original_state[:]
        self.solution = original_solution[:]

    def edges_flip_orientation(self, must_be_uppercase=[], must_be_lowercase=[]):
        state = edges_recolor_pattern_555(self.state[:])
        edges_state = "".join([state[index] for index in wings_for_edges_pattern_555])

        to_flip = []

        # 000 000 000 011 111 111 112 222 222 222 333 333
        # 012 345 678 901 234 567 890 123 456 789 012 345
        # Roo rPz Qqw qrP Sss TTt Uuu VVv ZwW Xxx YYy pzO
        #  ^   ^   ^   ^   ^   ^   ^   ^   ^   ^   ^   ^
        #  UB  UL  UR  UD  LB  LF  RF  RB  DF  DL  DR  DB
        for edge_state_index, square_index, partner_index in (
            (1, 3, 103),  # UB
            (4, 11, 28),  # UL
            (7, 15, 78),  # UR
            (10, 23, 53),  # UF
            (13, 36, 115),  # LB
            (16, 40, 61),  # LF
            (19, 86, 65),  # RF
            (22, 90, 111),  # RB
            (25, 128, 73),  # DF
            (28, 136, 48),  # DL
            (31, 140, 98),  # DR
            (34, 148, 123),  # DB
        ):
            square_value = self.state[square_index]
            partner_value = self.state[partner_index]
            wing_str = wing_str_map[square_value + partner_value]

            if must_be_uppercase or must_be_lowercase:
                # logger.info("must_be_uppercase %s, must_be_lowercase %s" % (must_be_uppercase, must_be_lowercase))

                if wing_str in must_be_uppercase and edges_state[edge_state_index].islower():
                    to_flip.append(wing_str)
                elif wing_str in must_be_lowercase and edges_state[edge_state_index].isupper():
                    to_flip.append(wing_str)
            else:
                if edges_state[edge_state_index].islower():
                    to_flip.append(wing_str)

        for square_index in wings_for_edges_pattern_555:
            partner_index = edges_partner_555[square_index]
            square_value = self.state[square_index]
            partner_value = self.state[partner_index]
            wing_str = wing_str_map[square_value + partner_value]

            if wing_str in to_flip:
                self.state[square_index] = partner_value
                self.state[partner_index] = square_value

    def get_y_plane_wing_strs(self):
        result = []

        for square_index in (3, 23, 128, 148):
            partner_index = edges_partner_555[square_index]
            square_value = self.state[square_index]
            partner_value = self.state[partner_index]
            wing_str = wing_str_map[square_value + partner_value]
            result.append(wing_str)

        return set(result)

    def get_z_plane_wing_strs(self):
        result = []

        for square_index in (11, 15, 136, 140):
            partner_index = edges_partner_555[square_index]
            square_value = self.state[square_index]
            partner_value = self.state[partner_index]
            wing_str = wing_str_map[square_value + partner_value]
            result.append(wing_str)

        return set(result)

    def _phase3_eo_roots(self):
        """
        Rank every even EO mapping of the current cube.

        Each edge can be in its final orientation or not, and an odd number of flips
        is illegal, so there are 2048 roots. The cube is restored before returning.
        """
        permutations = []
        original_state = self.state[:]
        original_solution = self.solution[:]
        wing_strs = []

        for _, square_index, partner_index in midges_recolor_tuples_555:
            square_value = self.state[square_index]
            partner_value = self.state[partner_index]
            wing_strs.append(wing_str_map[square_value + partner_value])

        for num in range(4096):
            bits = str(bin(num)).lstrip("0b").zfill(12)
            if bits.count("1") % 2 == 0:
                permutations.append(list(map(int, bits)))

        pt_state_indexes = []
        for permutation in permutations:
            must_be_uppercase = []
            must_be_lowercase = []
            self.state = original_state[:]

            for wing_str, uppercase in zip(wing_strs, permutation):
                if uppercase:
                    must_be_uppercase.append(wing_str)
                else:
                    must_be_lowercase.append(wing_str)

            self.edges_flip_orientation(must_be_uppercase, must_be_lowercase)
            pt_state_indexes.append(
                (
                    self.lt_phase3_lr_center_stage.rank(),
                    self.lt_phase3_eo_outer_orbit.rank(),
                    self.lt_phase3_eo_inner_orbit.rank(),
                )
            )

        self.state = original_state[:]
        self.solution = original_solution[:]
        return wing_strs, pt_state_indexes

    def _phase3_solutions(self):
        """Every shortest phase-3 solution, without applying one."""
        wing_strs, pt_state_indexes = self._phase3_eo_roots()
        solutions = self.lt_phase3.solutions_via_c(pt_states=pt_state_indexes, solution_count=0)
        if not solutions:
            raise SolveError("phase 3 found no EO solution")
        return wing_strs, [solution for solution, _states in solutions]

    def _apply_phase3_solution(self, solution, wing_strs, pre_state, pre_solution, comment=False):
        """Apply one phase-3 solution and recolor edges for pairing."""
        self.state = list(pre_state)
        self.solution = list(pre_solution)
        for step in solution:
            self.rotate(step)
        if comment:
            self.print_cube_add_comment("Phase 3: edges EOed into high/low groups", len(pre_solution))
        self.post_eo_state = self.state[:]
        self.post_eo_solution = self.solution[:]
        self.edges_flip_orientation(wing_strs, [])

    def _phase45_prefixes(self):
        """
        Phase-4 and phase-5 solutions for the current recolored cube.

        The result maps each phase-6 rank to the cheapest phase-4 and phase-5
        moves that reach it. An empty dict means no four-edge choice under three
        moves produced a paired x-plane.
        """
        original_state = self.state[:]
        original_solution = self.solution[:]
        original_solution_len = len(original_solution)
        phase5_roots = []
        phase5_root_to_wing_str_combo = {}

        for phase4_solution_len, wing_str_combo in self.find_first_four_edges_to_pair():
            if phase4_solution_len >= 3:
                break
            self.state = original_state[:]
            self.solution = original_solution[:]

            self.lt_phase4.wing_strs = wing_str_combo
            self.lt_phase4.solve()
            self.edges_flip_orientation(wing_str_combo, [])

            phase5_root = self.lt_phase5.ranks(wing_str_combo)
            phase5_root_to_wing_str_combo[phase5_root] = wing_str_combo
            phase5_roots.append(phase5_root)

        self.state = original_state[:]
        self.solution = original_solution[:]
        if not phase5_roots:
            return {}

        phase5_solutions = self.lt_phase5.solutions_via_c(pt_states=phase5_roots, solution_count=10, find_extra=True)
        prefixes = {}
        for phase5_solution, phase5_root in phase5_solutions:
            wing_str_combo = phase5_root_to_wing_str_combo[phase5_root]
            self.state = original_state[:]
            self.solution = original_solution[:]

            self.lt_phase4.wing_strs = wing_str_combo
            self.lt_phase4.solve()
            phase4_solution = tuple(self.solution[original_solution_len:])

            self.edges_flip_orientation(wing_strs_all, [])
            for step in phase5_solution:
                self.rotate(step)

            if not self.x_plane_edges_paired():
                continue

            phase6_ranks = self.lt_phase6.ranks()
            prefix_len = len(phase4_solution) + len(phase5_solution)
            previous = prefixes.get(phase6_ranks)
            if previous is None or prefix_len < len(previous[0]) + len(previous[1]):
                prefixes[phase6_ranks] = (phase4_solution, phase5_solution)

        self.state = original_state[:]
        self.solution = original_solution[:]
        return prefixes

    def _phase6_candidates(self, prefixes, extra_moves, collect):
        """
        Phase-6 candidates for every prefix length, as ``(total, root, phase4, phase5, phase6)``.

        ``prefixes`` maps a phase-6 rank to ``(prefix_len, phase4_solution, phase5_solution)``.
        Groups are searched shortest prefix first. Once an incumbent total is known, a group is
        only searched up to ``extra_moves`` past it, and a group whose prefix alone is too long is
        skipped. With ``collect`` False each group returns one solution and ``extra_moves`` is -1,
        so a later group must beat the incumbent. With ``collect`` True each group returns every
        phase-6 solution of its roots from its shortest length to ``extra_moves`` longer
        (``--extra-thresholds``), and the ones within ``extra_moves`` of the best total are returned,
        sorted by total.
        """
        roots_by_prefix_len = {}
        for rank, (prefix_len, _phase4_solution, _phase5_solution) in prefixes.items():
            roots_by_prefix_len.setdefault(prefix_len, []).append(rank)

        candidates = []
        best = None
        for prefix_len, roots in sorted(roots_by_prefix_len.items()):
            if best is not None and prefix_len > best + extra_moves:
                logger.info(
                    "skip phase-6 prefix length %d, incumbent total is %d",
                    prefix_len,
                    best,
                )
                break

            phase6_limit = None if best is None else best + extra_moves - prefix_len
            try:
                results = self.lt_phase6.solutions_via_c(
                    pt_states=roots,
                    solution_count=0 if collect else 1,
                    find_extra=collect,
                    max_ida_threshold=phase6_limit,
                    extra_thresholds=max(extra_moves, 0) if collect else 0,
                )
            except NoIDASolution:
                if best is None:
                    raise
                logger.info(
                    "phase-6 prefix length %d has no solution within %d moves",
                    prefix_len,
                    phase6_limit,
                )
                continue
            for phase6_solution, phase6_states in results:
                root = tuple(phase6_states[:2])
                _prefix_len, phase4_solution, phase5_solution = prefixes[root]
                total = prefix_len + len(phase6_solution)
                candidates.append((total, root, phase4_solution, phase5_solution, phase6_solution))
                if best is None or total < best:
                    best = total

        if best is None:
            raise SolveError("could not solve phase 6 from any phase-4/5 portfolio endpoint")
        kept = sorted(candidate for candidate in candidates if candidate[0] <= best + max(extra_moves, 0))
        logger.info(
            "phase 6: %d candidates within %d moves of the best phases 4-6 total %d, from %d prefix-length groups",
            len(kept),
            max(extra_moves, 0),
            best,
            len(roots_by_prefix_len),
        )
        return kept

    def _choose_by_3x3x3(self, candidates, best_by_rank):
        """
        Return ``(candidate, steps_333)`` for the candidate with the shortest phases 3-6 plus 3x3x3.

        Each candidate is applied to its post-EO cube and rotated to U and F as ``solve()`` does, so
        the 3x3x3 string is the one ``solve_333`` will solve. Each distinct string is solved once, and
        at most ``PHASE6_SOLUTIONS_TO_EVALUATE`` distinct strings are solved. A candidate that kociemba
        cannot solve is skipped. If none can be solved, the shortest candidate is returned with None.
        """
        original_state = self.state[:]
        original_solution = self.solution[:]
        steps_by_string = {}
        best = None
        try:
            for candidate in candidates:
                if len(steps_by_string) >= PHASE6_SOLUTIONS_TO_EVALUATE:
                    break
                total, root, phase4_solution, phase5_solution, phase6_solution = candidate
                self.state = best_by_rank[root][2][:]
                self.solution = []
                for step in phase4_solution + phase5_solution + phase6_solution:
                    self.rotate(step)
                self.rotate_U_to_U()
                self.rotate_F_to_F()
                kociemba_string = self.get_kociemba_string(False)
                if kociemba_string not in steps_by_string:
                    steps_by_string[kociemba_string] = self._kociemba_steps(kociemba_string)
                steps_333 = steps_by_string[kociemba_string]
                if steps_333 is None:
                    continue
                key = (total + len(steps_333), total)
                if best is None or key < best[0]:
                    best = (key, candidate, len(steps_333))
        finally:
            self.state = original_state
            self.solution = original_solution

        if best is None:
            return candidates[0], None
        return best[1], best[2]

    def _kociemba_steps(self, kociemba_string):
        """The kociemba 3x3x3 solution for ``kociemba_string``, or None when kociemba cannot solve it."""
        try:
            output = subprocess.check_output(["kociemba", kociemba_string]).decode("utf-8")
        except Exception:
            return None
        return output.splitlines()[-1].strip().split()

    def _apply_phase456(self, phase4_solution, phase5_solution, phase6_solution):
        """Apply phases 4, 5, and 6 to the unrecolored post-EO cube."""
        tmp_solution_len = len(self.solution)
        for step in phase4_solution:
            self.rotate(step)
        self.print_cube_add_comment("Phase 4: four edges prepped for pairing", tmp_solution_len)

        tmp_solution_len = len(self.solution)
        for step in phase5_solution:
            self.rotate(step)
        if not self.x_plane_edges_paired():
            raise SolveError("phase 5 did not pair the x-plane edges")
        self.print_cube_add_comment("Phase 5: x-plane edges paired, LR FB centers vertical bars", tmp_solution_len)

        tmp_solution_len = len(self.solution)
        for step in phase6_solution:
            self.rotate(step)
        if not self.edges_paired() or not self.centers_solved():
            raise SolveError("phase 6 did not pair all edges and solve all centers")
        self.print_cube_add_comment("Phase 6: last eight edges paired, centers solved", tmp_solution_len)

    def _min_phase4_distance(self):
        """Shortest table cost among the 495 four-edge choices."""
        download_file_if_needed(self.lt_phase4.filename)
        best = None
        with open(self.lt_phase4.filename, "rb") as handle:
            for combo in itertools.combinations(wing_strs_all, 4):
                handle.seek(self.lt_phase4.rank(combo))
                encoded = handle.read(1)
                if not encoded or not encoded[0]:
                    continue
                distance = encoded[0] - 1
                if best is None or distance < best:
                    best = distance
                    if best == 0:
                        break
        if best is None:
            raise SolveError("phase 4 cost table has no reachable four-edge choice")
        return best

    def _pair_edges_from_phase3_portfolio(self, consider_solve_333: bool = False):
        """
        Rank every shortest phase-3 endpoint by its phase-4 lower bound.

        The best ``PHASE3_ENDPOINT_CAP`` endpoints continue into phases 4 and 5. Their phase-6
        states are merged, and phase 6 runs once for each distinct phase
        3+4+5 prefix length. The shortest of those totals is kept.
        """
        pre_state = self.state[:]
        pre_solution = self.solution[:]
        wing_strs, solutions = self._phase3_solutions()

        endpoints = []
        seen_states = set()
        for solution in solutions:
            self._apply_phase3_solution(solution, wing_strs, pre_state, pre_solution)
            state_key = tuple(self.post_eo_state)
            if state_key in seen_states:
                continue
            seen_states.add(state_key)
            if self.edge_swaps_odd(False, 0, False):
                logger.info("phase-3 endpoint %s has odd edge swaps", " ".join(solution))
                continue
            endpoints.append((self._min_phase4_distance(), solution))

        endpoints.sort(key=lambda item: (item[0], item[1]))
        endpoints = endpoints[:PHASE3_ENDPOINT_CAP]
        logger.info(
            "phase 3: keeping %d of %d distinct even endpoints before phases 4+5",
            len(endpoints),
            len(seen_states),
        )

        best_by_rank = {}
        paired_endpoints = 0
        for _phase4_lower_bound, solution in endpoints:
            self._apply_phase3_solution(solution, wing_strs, pre_state, pre_solution)
            try:
                prefixes = self._phase45_prefixes()
            except (SolveError, NoIDASolution) as exc:
                logger.info("phase-3 endpoint %s did not pair: %s", " ".join(solution), exc)
                continue
            if not prefixes:
                logger.info("phase-3 endpoint %s produced no paired x-plane prefix", " ".join(solution))
                continue
            paired_endpoints += 1
            for rank, (phase4_solution, phase5_solution) in prefixes.items():
                prefix_len = len(solution) + len(phase4_solution) + len(phase5_solution)
                previous = best_by_rank.get(rank)
                if previous is not None and prefix_len >= previous[0]:
                    continue
                best_by_rank[rank] = (
                    prefix_len,
                    solution,
                    self.post_eo_state[:],
                    self.post_eo_solution[:],
                    phase4_solution,
                    phase5_solution,
                )

        if not best_by_rank:
            raise SolveError("phase 3 portfolio produced no paired reduction")

        search_prefixes = {rank: (candidate[0], candidate[4], candidate[5]) for rank, candidate in best_by_rank.items()}
        logger.info(
            "phase 3: %d shortest solutions, %d paired endpoints, %d phase-6 roots",
            len(solutions),
            paired_endpoints,
            len(best_by_rank),
        )
        if consider_solve_333:
            candidates = self._phase6_candidates(search_prefixes, PHASE6_EXTRA_MOVES, collect=True)
            chosen, steps_333 = self._choose_by_3x3x3(candidates, best_by_rank)
        else:
            candidates = self._phase6_candidates(search_prefixes, -1, collect=False)
            chosen, steps_333 = candidates[0], None
        _total, root, phase4_solution, phase5_solution, phase6_solution = chosen
        (
            _prefix_len,
            phase3_solution,
            post_eo_state,
            post_eo_solution,
            _phase4_solution,
            _phase5_solution,
        ) = best_by_rank[root]
        self.state = list(post_eo_state)
        self.solution = list(post_eo_solution)
        self.print_cube_add_comment("Phase 3: edges EOed into high/low groups", len(pre_solution))
        self._apply_phase456(phase4_solution, phase5_solution, phase6_solution)
        logger.info(
            "kept phase-3 %s with phases 4-6 length %d%s",
            " ".join(phase3_solution),
            len(phase4_solution) + len(phase5_solution) + len(phase6_solution),
            "" if steps_333 is None else f", 3x3x3 length {steps_333}",
        )

    def eo_edges(self):
        """
        Apply one shortest high/low EO.

        ``reduce_333`` does not use this. It ranks every shortest phase-3
        endpoint by phase-4 cost and carries the best ``PHASE3_ENDPOINT_CAP`` into phases 4+5+6.
        """
        logger.info("eo_edges called")
        tmp_solution_len = len(self.solution)
        wing_strs, pt_state_indexes = self._phase3_eo_roots()
        self.lt_phase3.solve_via_c(pt_states=pt_state_indexes)
        self.print_cube_add_comment("Phase 3: edges EOed into high/low groups", tmp_solution_len)
        self.post_eo_state = self.state[:]
        self.post_eo_solution = self.solution[:]
        self.edges_flip_orientation(wing_strs, [])

    def find_first_four_edges_to_pair(self):
        """
        Rank all 12!/(4!*8!) = 495 four-edge combinations by phase-4 cost.
        Phase 4 parks the chosen four on the x-plane so phase 5 can pair them.
        """
        combos = itertools.combinations(wing_strs_all, 4)
        solutions = self.lt_phase4.solutions_via_c(combos, max_ida_threshold=2)
        return [(length, combo) for length, combo, _solution in solutions]

    def group_centers_phase1_and_2(self) -> None:
        """
        Stage every t-center and x-center without orbit-0 OLL. With the joint LR table
        this is one search; without it, on a machine too small to build it, LR then FB.
        """
        self.rotate_U_to_U()
        self.rotate_F_to_F()

        if self.centers_staged() and 0 not in self.center_solution_leads_to_oll_parity():
            return

        if use_joint_centers_stage():
            self.stage_centers_joint()
        else:
            self.stage_centers_LR_then_FB()

    def _best_phase1_ending(self, solutions):
        """
        The phase-1 solution whose ending has the cheapest phase 3.

        Every distinct ending is scored by the length of its shortest phase-3
        solutions, then by the best phase-4 lower bound among the endpoints
        ``_pair_edges_from_phase3_portfolio`` would keep (even edge swaps). The
        cube is restored before returning.
        """
        if len(solutions) == 1:
            return solutions[0][0]

        original_state = self.state[:]
        original_solution = self.solution[:]
        best_key = None
        best_steps = solutions[0][0]
        seen_states = set()

        for steps, _centers in solutions:
            self.state = original_state[:]
            self.solution = original_solution[:]
            for step in steps:
                self.rotate(step)
            state_key = tuple(self.state)
            if state_key in seen_states:
                continue
            seen_states.add(state_key)

            pre_state = self.state[:]
            pre_solution = self.solution[:]
            wing_strs, phase3_solutions = self._phase3_solutions()
            phase4_bounds = []
            for phase3_solution in phase3_solutions:
                self._apply_phase3_solution(phase3_solution, wing_strs, pre_state, pre_solution)
                if not self.edge_swaps_odd(False, 0, False):
                    phase4_bounds.append(self._min_phase4_distance())
            if not phase4_bounds:
                continue

            key = (len(phase3_solutions[0]), min(phase4_bounds))
            logger.info("phase 1 ending %s: phase 3 length %d, phase 4 bound %d", " ".join(steps), *key)
            if best_key is None or key < best_key:
                best_key = key
                best_steps = steps

        self.state = original_state[:]
        self.solution = original_solution[:]
        logger.info(
            "phase 1: kept %s of %d solutions, %d distinct endings",
            " ".join(best_steps),
            len(solutions),
            len(seen_states),
        )
        return best_steps

    def stage_centers_joint(self) -> None:
        """
        Stage every t-center and x-center with one search. The heuristic is the
        joint LR t+x table read on three axes, and the search owns orbit-0 OLL.
        The search first finds one shortest solution. If that is at most
        ``PHASE1_PORTFOLIO_MAX_MOVES`` moves, it runs again to keep up to
        ``PHASE1_SOLUTION_COUNT`` shortest solutions, and the one whose phase 3 is
        cheapest is applied. Longer phase 1s apply their single solution.
        """
        original_state = self.state[:]
        original_solution = self.solution[:]
        comment_start = len(self.solution)
        solutions = self.lt_centers_stage.solutions_via_c(solution_count=1)
        if len(solutions[0][0]) <= PHASE1_PORTFOLIO_MAX_MOVES:
            solutions = self.lt_centers_stage.solutions_via_c(solution_count=PHASE1_SOLUTION_COUNT)
        for step in self._best_phase1_ending(solutions):
            self.rotate(step)

        if not self.centers_staged() or 0 in self.center_solution_leads_to_oll_parity():
            self.state = original_state[:]
            self.solution = original_solution[:]
            raise SolveError("phase 1 did not stage centers")

        self.print_cube_add_comment("Phase 1: centers staged", comment_start)

    def stage_centers_LR_then_FB(self) -> None:
        """
        Find up to 64 optimal phase-1 LR-center solutions, then solve phase 2
        from all distinct endpoints and keep the pair with the shortest total
        solution. Phase-1 endpoints are grouped by orbit-0 parity because phase
        2 must use a different wide-turn parity constraint for each group.
        """
        original_state = self.state[:]
        original_solution = self.solution[:]
        phase1_comment_start = len(self.solution)

        if self.LR_centers_staged():
            phase1_solutions = [((), (None, None, None, None, None))]
        else:
            phase1_solutions = self.lt_LR_centers_stage.solutions_via_c(solution_count=64)

        phase2_roots_by_parity = {}
        phase1_solution_by_root = {}
        representative_state_by_parity = {}
        logger.info("found %d optimal phase-1 solutions", len(phase1_solutions))

        for phase1_solution, _ in phase1_solutions:
            self.state = original_state[:]
            self.solution = original_solution[:]

            for step in phase1_solution:
                self.rotate(step)

            phase2_root = tuple(pt.rank() for pt in self.lt_FB_centers_stage.prune_tables)
            orbit0_has_oll = 0 in self.center_solution_leads_to_oll_parity()
            root_key = (orbit0_has_oll, phase2_root)

            if root_key not in phase1_solution_by_root:
                phase2_roots_by_parity.setdefault(orbit0_has_oll, []).append(phase2_root)
                phase1_solution_by_root[root_key] = phase1_solution
                representative_state_by_parity.setdefault(
                    orbit0_has_oll,
                    (self.state[:], self.solution[:]),
                )

        logger.info(
            "phase-1 portfolio has %d distinct phase-2 roots in %d parity groups",
            len(phase1_solution_by_root),
            len(phase2_roots_by_parity),
        )

        best = None
        for orbit0_has_oll, phase2_roots in phase2_roots_by_parity.items():
            representative_state, representative_solution = representative_state_by_parity[orbit0_has_oll]
            self.state = representative_state[:]
            self.solution = representative_solution[:]

            phase2_solution, phase2_states = self.lt_FB_centers_stage.solutions_via_c(pt_states=phase2_roots)[0]
            phase2_root = tuple(phase2_states[: len(self.lt_FB_centers_stage.prune_tables)])
            phase1_solution = phase1_solution_by_root[orbit0_has_oll, phase2_root]
            candidate = (
                len(phase1_solution) + len(phase2_solution),
                len(phase2_solution),
                phase1_solution,
                phase2_solution,
            )

            if best is None or candidate < best:
                best = candidate

        if best is None:
            raise SolveError("could not solve phase 2 from any phase-1 portfolio endpoint")

        _, _, best_phase1_solution, best_phase2_solution = best
        self.state = original_state[:]
        self.solution = original_solution[:]

        for step in best_phase1_solution:
            self.rotate(step)

        self.print_cube_add_comment("Phase 1: LR centers staged", phase1_comment_start)

        phase2_comment_start = len(self.solution)
        for step in best_phase2_solution:
            self.rotate(step)

        if not self.LR_centers_staged() or not self.FB_centers_staged():
            raise SolveError("phase-1 portfolio did not stage LR and FB centers")

        logger.info(
            "selected phase-1 length %d and phase-2 length %d (%d total)",
            len(best_phase1_solution),
            len(best_phase2_solution),
            len(best_phase1_solution) + len(best_phase2_solution),
        )
        self.print_cube_add_comment("Phase 2: UD FB centers staged", phase2_comment_start)

    def pair_edges(self):
        """
        Phases 4+5+6 on the current EO endpoint. Keep the shortest combined path.
        """
        if self.edge_swaps_odd(False, 0, False):
            raise SolveError(f"{self} edge swaps are odd, cannot pair edges")

        prefixes = self._phase45_prefixes()
        if not prefixes:
            raise SolveError("no ranked phase-5 solution paired the x-plane edges")
        search_prefixes = {
            rank: (len(phase4_solution) + len(phase5_solution), phase4_solution, phase5_solution)
            for rank, (phase4_solution, phase5_solution) in prefixes.items()
        }
        candidates = self._phase6_candidates(search_prefixes, -1, collect=False)
        _total, _root, phase4_solution, phase5_solution, phase6_solution = candidates[0]
        self.state = self.post_eo_state
        self.solution = self.post_eo_solution[:]
        self._apply_phase456(phase4_solution, phase5_solution, phase6_solution)

    def reduce_333(self, consider_solve_333: bool = True):
        """
        Stage centers, EO, pair edges, and solve centers so the cube is a 3x3x3.

        ``consider_solve_333`` picks the phase-6 candidate by its 3x3x3 solve as well. Pass True only
        when this cube's 3x3x3 is the one that gets solved: a top-level 5x5x5, or the fake 5x5x5 that
        pairs a larger cube's last wing orbit. A fake 5x5x5 for an earlier orbit passes False.
        """
        self.lt_init()

        if self.centers_solved() and self.edges_paired():
            return

        self.rotate_U_to_U()
        self.rotate_F_to_F()

        self.group_centers_phase1_and_2()
        self._pair_edges_from_phase3_portfolio(consider_solve_333=consider_solve_333)


def rotate_555(cube, step):
    return [cube[x] for x in swaps_555[step]]
