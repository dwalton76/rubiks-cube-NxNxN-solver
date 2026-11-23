#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <locale.h>
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#include "center_symmetry_444.h"
#include "ida_search_core.h"
#include "lr_oblique_pair_666.h"

#define CUBE_SIZE 6
#define CUBE_ARRAY_SIZE 217
#define GROUP_SIZE 16
#define GROUP_U_COUNT 8
#define GROUP_UNIVERSE UINT64_C(12870)
#define PRODUCT_UNIVERSE UINT64_C(165636900)
#define AXIS_CENTER_UNIVERSE UINT64_C(735471)
#define ALL_CENTER_RAW_UNIVERSE UINT64_C(9465511770)
#define DEFAULT_MAX_IDA_THRESHOLD 20
#define MAX_IDA_THRESHOLD 99
#define MAX_THREADS 64
#define MAX_SPLIT_PREFIX 4
#define NO_TASK UINT_MAX
#define PARITY_ANY 0
#define PARITY_ODD 1
#define PARITY_EVEN 2

/*
 * The staged UD centers are a single point in the ranked coordinate, so any
 * maneuver that both starts and ends staged is a stabilizer element and the
 * shortest one that flips a given wide-turn parity is the same from every
 * staged state.  Exhaustive IDA from the staged state gives these minima:
 *
 *   one orbit    7   Lw U2 D2 Lw U2 D2 Lw
 *   both orbits  8   3Lw U2 D2 Lw 3Lw U2 D2 3Lw
 *
 * The staged inner x-centers of --stage-inner-x are a single point too, and a
 * breadth-first meet in the middle from it puts the shortest orbit-1 flip at 7
 * as well. --stage-lr-centers has no parity requirement.
 *
 * Without this floor a staged node whose parity is still wrong scores 0, so it
 * is never pruned and the search brute-forces every remaining ply beneath it.
 */
#define PARITY_FLOOR_ONE_ORBIT 7
#define PARITY_FLOOR_BOTH_ORBITS 8

#define ORBIT_OUTER_X 0
#define ORBIT_LEFT_OBLIQUE 1
#define ORBIT_RIGHT_OBLIQUE 2
#define ORBIT_COUNT 3
#define TABLE_COUNT 3
#define REQUIRED_TABLE_COUNT 3

/* These are the exact UFBD tuples in RubiksCube666.py. */
static const unsigned int outer_x_squares[GROUP_SIZE] = {
    8, 11, 26, 29, 80, 83, 98, 101, 152, 155, 170, 173, 188, 191, 206, 209,
};
static const unsigned int left_oblique_squares[GROUP_SIZE] = {
    9, 17, 20, 28, 81, 89, 92, 100, 153, 161, 164, 172, 189, 197, 200, 208,
};
static const unsigned int right_oblique_squares[GROUP_SIZE] = {
    10, 14, 23, 27, 82, 86, 95, 99, 154, 158, 167, 171, 190, 194, 203, 207,
};

static const unsigned int all_inner_x_squares[24] = {
    15, 16, 21, 22, 51, 52, 57, 58, 87, 88, 93, 94,
    123, 124, 129, 130, 159, 160, 165, 166, 195, 196, 201, 202,
};

static const unsigned int all_outer_x_squares[24] = {
    8, 11, 26, 29, 44, 47, 62, 65, 80, 83, 98, 101,
    116, 119, 134, 137, 152, 155, 170, 173, 188, 191, 206, 209,
};

static const unsigned int *orbit_squares[ORBIT_COUNT] = {
    outer_x_squares,
    left_oblique_squares,
    right_oblique_squares,
};

/*
 * Each table holds the exact joint distance for one pair of orbits, so the
 * heuristic is the max over all three pairings of the remaining phase-3
 * orbits. A cost of 0 therefore means all three UD center orbits are staged.
 */
static struct ranked_table {
    const char *flag;
    const char *label;
    unsigned char orbit_a;
    unsigned char orbit_b;
    const char *filename;
    unsigned char *costs;
    int fd;
} ranked_tables[TABLE_COUNT] = {
    {"--left-right-oblique-cost", "LROB", ORBIT_LEFT_OBLIQUE, ORBIT_RIGHT_OBLIQUE, NULL, NULL, -1},
    {"--left-oblique-outer-x-cost", "LOOX", ORBIT_LEFT_OBLIQUE, ORBIT_OUTER_X, NULL, NULL, -1},
    {"--right-oblique-outer-x-cost", "ROOX", ORBIT_RIGHT_OBLIQUE, ORBIT_OUTER_X, NULL, NULL, -1},
};

static const char *pair_even_filename[TABLE_COUNT];
static const char *pair_odd_filename[TABLE_COUNT];
static unsigned char *pair_even_costs[TABLE_COUNT];
static unsigned char *pair_odd_costs[TABLE_COUNT];
static int pair_even_fd[TABLE_COUNT];
static int pair_odd_fd[TABLE_COUNT];

static unsigned char legal_move_count[MOVE_MAX];
static unsigned char legal_move_index[MOVE_MAX][MOVE_COUNT_666];
static move_type inverse_move[MOVE_MAX];
static unsigned char orbit0_requirement;
static unsigned char orbit1_requirement;
static float cost_to_goal_multiplier;
static int stage_lr_inner_x;
static int stage_ud_inner_x_pair_lr_obliques;
static const char *ud_inner_x_filename;
static const char *ud_inner_x_even_filename;
static const char *ud_inner_x_odd_filename;
static const char *lr_inner_x_filename;
static unsigned char *ud_inner_x_costs;
static unsigned char *ud_inner_x_even_costs;
static unsigned char *ud_inner_x_odd_costs;
static unsigned char *lr_inner_x_costs;
static int ud_inner_x_fd = -1;
static int ud_inner_x_even_fd = -1;
static int ud_inner_x_odd_fd = -1;
static int lr_inner_x_fd = -1;
static int stage_inner_x;
static const char *all_center_filename;
static const char *all_center_index_filename;
static struct symmetry_index all_center_index = {-1, 0, NULL, NULL, NULL, NULL, NULL};
static unsigned char *all_center_costs;
static uint64_t all_center_universe;
static int all_center_fd = -1;
static const char *inner_x_axis_filename;
static unsigned char *inner_x_axis_costs;
static int inner_x_axis_fd = -1;
static int stage_lr_centers;
static const char *lr_oblique_pair_filename;
static unsigned char *lr_oblique_pair_map;
static size_t lr_oblique_pair_bytes;
static const unsigned char *lr_oblique_pair_data;
static unsigned int lr_oblique_pair_unseen_cost;
static unsigned char *lr_outer_x_costs;
static move_type best_solution[MAX_IDA_THRESHOLD + 1];
static unsigned int requested_solutions = 1;
static atomic_uint found_solutions;

static pthread_mutex_t best_solution_lock = PTHREAD_MUTEX_INITIALIZER;

struct heuristic_result {
    uint64_t orbit_rank[ORBIT_COUNT];
    uint64_t table_rank[TABLE_COUNT];
    unsigned char table_cost[TABLE_COUNT];
    unsigned char ud_inner_x_cost;
    unsigned char lr_bar_cost;
    unsigned char lr_inner_x_cost;
    unsigned char all_inner_x_cost;
    unsigned char lr_oblique_pair_cost;
    unsigned char lr_outer_x_cost;
    unsigned char cost;
};

struct search_root {
    unsigned int index;
    unsigned int input_order;
    unsigned char orbit0_requirement;
    unsigned char orbit1_requirement;
    unsigned char initial_cost;
    char cube[CUBE_ARRAY_SIZE];
};

struct worker {
    const char *root_cube;
    unsigned char threshold;
    unsigned int task_id;
    unsigned char aborted;
    uint64_t ida_count;
    move_type solution[MAX_IDA_THRESHOLD + 1];
};

/* pair_cost is the exact LR oblique pair depth in --stage-lr-centers, which a child needs to read its own. */
struct child {
    move_type move;
    unsigned char parity;
    unsigned char pair_cost;
    unsigned char cost;
};

static void usage(const char *program)
{
    printf(
        "usage: %s {--kociemba STATE | --kociemba-file FILE} "
        "{--stage-inner-x --all-center-cost FILE --all-center-index FILE "
        "--inner-x-axis-cost FILE | "
        "--stage-lr-centers --lr-oblique-pair-cost FILE | "
        "--stage-lr-inner-x --lr-inner-x-cost FILE | "
        "--stage-ud-inner-x-pair-lr-obliques --ud-inner-x-cost FILE "
        "[--ud-inner-x-even-cost FILE --ud-inner-x-odd-cost FILE] [--lr-bar-cost FILE] | "
        "--left-right-oblique-cost FILE --left-oblique-outer-x-cost FILE "
        "--right-oblique-outer-x-cost FILE} "
        "[--min-ida-threshold N] [--max-ida-threshold N] [--threads N] "
        "[--multiplier FLOAT] [--solution-count N] [--root-cap N] "
        "[--orbit0-need-odd-w|--orbit0-need-even-w] "
        "[--orbit1-need-odd-w|--orbit1-need-even-w] "
        "[--apply-move MOVE] [--print-ranks] [--print-legal-moves] [--benchmark COUNT]\n",
        program
    );
    printf(
        "  --kociemba-file lines: ROOT_INDEX,ORBIT0_REQUIREMENT,ORBIT1_REQUIREMENT,STATE\n"
        "  parity requirements are 0=any, 1=odd, 2=even\n"
        "  --stage-inner-x          stage the inner x-centers of all three axes; cost is the 4x4x4\n"
        "                           all-center staging table read on the inner x-centers\n"
        "  --inner-x-axis-cost FILE the all-moves UD inner-x table, read for all three axes as a\n"
        "                           cheap filter before the all-center lookup\n"
        "  --stage-lr-centers       with the inner x-centers staged, move the LR obliques and outer\n"
        "                           x-centers onto L and R without 3Xw quarter turns; cost is\n"
        "                           max(left + right oblique pair table, outer x-centers)\n"
        "  --stage-lr-inner-x and --stage-ud-inner-x-pair-lr-obliques are the low-memory\n"
        "  replacement for --stage-inner-x and --stage-lr-centers:\n"
        "  --ud-inner-x-even-cost   distance to staged UD inner x with even orbit-1 parity\n"
        "  --ud-inner-x-odd-cost    same coordinate with odd orbit-1 parity; both files are required\n"
        "                           together and the search switches on each 3Lw/3Rw quarter\n"
        "  --lr-bar-cost FILE       cost is max(LR bar table, UD inner x, orbit-1); a table\n"
        "                           miss looks one move ahead: depth+1 on a hit, depth+2 otherwise\n"
        "  --bar-lookup-stats       print direct hits, lookahead hits/misses, and hash probes\n"
        "  --solution-count N       stop after N solutions at the shortest length;\n"
        "                           0 keeps searching until that length is exhausted\n"
        "  --root-cap N             rank roots by initial cost and keep the best N\n"
    );
}

static uint64_t combination_rank_axis(
    const char *cube,
    const unsigned int *squares,
    unsigned int square_count,
    char first,
    char second
)
{
    uint64_t rank = 0;
    unsigned int selected_remaining = 8;

    for (unsigned int position = 0; position < square_count; position++) {
        unsigned int after = square_count - position - 1;
        char value = cube[squares[position]];

        if (value == first || value == second) {
            if (!selected_remaining) {
                return UINT64_MAX;
            }
            selected_remaining--;
        } else if (selected_remaining) {
            rank += binom[after][selected_remaining - 1];
        }
    }
    return selected_remaining ? UINT64_MAX : rank;
}

/*
 * Only 3Xw quarter turns move inner x-centers between faces, and they act on
 * the 24 inner x-centers exactly as 4x4x4 wide turns act on its centers;
 * every other move only spins a face. all_inner_x_squares is face by face
 * and row major, the 4x4x4 center order, so the 4x4x4 all-center staging
 * table is the exact distance to staging all three inner-x axes.
 *
 * The rank is that of the smallest of the 48 symmetric center strings, where
 * U/D, L/R and F/B are merged into U, L and F and strings compare with
 * F < L < U. The key holds two bits per position (F = 0, L = 1, U = 2),
 * position 0 highest, so comparing keys compares the strings.
 */
static uint64_t center_key_chunk[CENTER_SYMMETRY_COUNT_444][3][256];
static unsigned char center_source_symbol[CENTER_SYMMETRY_COUNT_444][3];
static uint64_t center_rank_step[9][9][9][3];

static uint64_t multinomial(unsigned int a, unsigned int b, unsigned int c)
{
    return binom[a + b + c][a] * binom[b + c][b];
}

static void init_center_ranking(void)
{
    static const char symbols[3] = {'F', 'L', 'U'};

    init_center_symmetry_444();
    for (unsigned int symmetry = 0; symmetry < CENTER_SYMMETRY_COUNT_444; symmetry++) {
        for (unsigned int chunk = 0; chunk < 3; chunk++) {
            for (unsigned int byte = 0; byte < 256; byte++) {
                uint64_t moved = 0;

                for (unsigned int bit = 0; bit < 8; bit++) {
                    if (byte & (1U << bit)) {
                        unsigned int position = center_symmetry_positions_444[symmetry][chunk * 8 + bit];

                        moved |= UINT64_C(1) << (2 * (23 - position));
                    }
                }
                center_key_chunk[symmetry][chunk][byte] = moved;
            }
        }
        for (unsigned int source = 0; source < 3; source++) {
            char target = (char)transform_center_symbol_444(symmetry, (unsigned char)symbols[source]);

            for (unsigned int code = 0; code < 3; code++) {
                if (symbols[code] == target) {
                    center_source_symbol[symmetry][code] = (unsigned char)source;
                }
            }
        }
    }
    for (unsigned int f = 0; f <= 8; f++) {
        for (unsigned int l = 0; l <= 8; l++) {
            for (unsigned int u = 0; u <= 8; u++) {
                center_rank_step[f][l][u][0] = 0;
                center_rank_step[f][l][u][1] = f ? multinomial(f - 1, l, u) : 0;
                center_rank_step[f][l][u][2] = center_rank_step[f][l][u][1] + (l ? multinomial(f, l - 1, u) : 0);
            }
        }
    }
}

static uint64_t center_key_bits(unsigned int symmetry, uint32_t mask)
{
    return center_key_chunk[symmetry][0][mask & 0xff] | center_key_chunk[symmetry][1][(mask >> 8) & 0xff] |
           center_key_chunk[symmetry][2][mask >> 16];
}

/* masks[0], [1], [2] hold the F/B, L/R and U/D inner x-centers, bit i for all_inner_x_squares[i]. */
static int inner_x_masks(const char *cube, uint32_t masks[3])
{
    masks[0] = masks[1] = masks[2] = 0;
    for (unsigned int index = 0; index < 24; index++) {
        switch (cube[all_inner_x_squares[index]]) {
            case 'F':
            case 'B': masks[0] |= UINT32_C(1) << index; break;
            case 'L':
            case 'R': masks[1] |= UINT32_C(1) << index; break;
            case 'U':
            case 'D': masks[2] |= UINT32_C(1) << index; break;
            default: return 0;
        }
    }
    return __builtin_popcount(masks[0]) == 8 && __builtin_popcount(masks[1]) == 8;
}

static uint64_t all_inner_x_canonical_rank(const uint32_t masks[3])
{
    uint64_t best = UINT64_MAX;
    unsigned int remaining[3] = {8, 8, 8};
    uint64_t rank = 0;

    for (unsigned int symmetry = 0; symmetry < CENTER_SYMMETRY_COUNT_444; symmetry++) {
        uint64_t key = center_key_bits(symmetry, masks[center_source_symbol[symmetry][1]]) |
                       (center_key_bits(symmetry, masks[center_source_symbol[symmetry][2]]) << 1);

        if (key < best) {
            best = key;
        }
    }
    for (int position = 23; position >= 0; position--) {
        unsigned int symbol = (unsigned int)(best >> (2 * position)) & 3;

        rank += center_rank_step[remaining[0]][remaining[1]][remaining[2]][symbol];
        remaining[symbol]--;
    }
    return rank;
}

/*
 * IDA revisits the same inner-x arrangement through transpositions, so a
 * shared direct-mapped cache keyed by the L/R and U/D masks skips both the
 * 48-symmetry canonicalization and the compressed index walk on a hit.
 */
#define INNER_X_CACHE_LOG2 22
static uint64_t *inner_x_cache;

static unsigned char all_inner_x_cost_from_masks(const uint32_t masks[3])
{
    uint64_t key = (uint64_t)masks[1] | ((uint64_t)masks[2] << 24);
    uint64_t slot = (key * UINT64_C(0x9E3779B97F4A7C15)) >> (64 - INNER_X_CACHE_LOG2);
    uint64_t cached = __atomic_load_n(&inner_x_cache[slot], __ATOMIC_RELAXED);
    uint64_t dense;
    unsigned char cost;

    if ((cached & ((UINT64_C(1) << 48) - 1)) == key) {
        return (unsigned char)(cached >> 48);
    }
    dense = symmetry_dense_rank(&all_center_index, all_inner_x_canonical_rank(masks));
    if (dense >= all_center_universe) {
        return UINT8_MAX;
    }
    cost = decode_cost_byte(all_center_costs[dense]);
    __atomic_store_n(&inner_x_cache[slot], key | ((uint64_t)cost << 48), __ATOMIC_RELAXED);
    return cost;
}

static unsigned char all_inner_x_cost(const char *cube)
{
    uint32_t masks[3];

    return inner_x_masks(cube, masks) ? all_inner_x_cost_from_masks(masks) : UINT8_MAX;
}

/*
 * The all-center lookup walks a compressed symmetry index, several dependent
 * cache misses per node. Each axis alone is a lower bound on it, and the UD
 * axis table is small enough to stay in cache. A symmetry that maps an axis
 * onto UD reads the LR and FB axes from the same table.
 */
static const char inner_x_axis_symbols[3] = {'U', 'L', 'F'};
/* inner_x_axis_chunk[axis][chunk][byte] moves eight inner_x_masks() bits into UD table order. */
static uint32_t inner_x_axis_chunk[3][3][256];
/* axis_rank_chunk[chunk][byte][remaining] is eight positions' share of combination_rank_axis(). */
static uint32_t axis_rank_chunk[3][256][9];

static void init_inner_x_axes(void)
{
    for (unsigned int axis = 0; axis < 3; axis++) {
        unsigned int symmetry = 0;

        while (transform_center_symbol_444(symmetry, (unsigned char)inner_x_axis_symbols[axis]) != 'U') {
            symmetry++;
        }
        for (unsigned int chunk = 0; chunk < 3; chunk++) {
            for (unsigned int byte = 0; byte < 256; byte++) {
                uint32_t moved = 0;

                for (unsigned int bit = 0; bit < 8; bit++) {
                    if (byte & (1U << bit)) {
                        moved |= UINT32_C(1) << center_symmetry_positions_444[symmetry][chunk * 8 + bit];
                    }
                }
                inner_x_axis_chunk[axis][chunk][byte] = moved;
            }
        }
    }
    for (unsigned int chunk = 0; chunk < 3; chunk++) {
        for (unsigned int byte = 0; byte < 256; byte++) {
            for (unsigned int remaining = 0; remaining <= 8; remaining++) {
                unsigned int left = remaining;
                uint32_t rank = 0;

                for (unsigned int bit = 0; bit < 8; bit++) {
                    unsigned int after = 23 - (chunk * 8 + bit);

                    if (byte & (1U << bit)) {
                        left -= left ? 1 : 0;
                    } else if (left) {
                        rank += (uint32_t)binom[after][left - 1];
                    }
                }
                axis_rank_chunk[chunk][byte][remaining] = rank;
            }
        }
    }
}

/* masks come from inner_x_masks(), which guarantees eight bits per axis. */
static unsigned char inner_x_axis_cost(const uint32_t masks[3], unsigned int axis)
{
    uint32_t mask = masks[2 - axis];
    uint32_t moved = inner_x_axis_chunk[axis][0][mask & 0xff] | inner_x_axis_chunk[axis][1][(mask >> 8) & 0xff] |
                     inner_x_axis_chunk[axis][2][mask >> 16];
    unsigned int low = moved & 0xff;
    unsigned int middle = (moved >> 8) & 0xff;
    unsigned int remaining = 8 - __builtin_popcount(low);
    uint32_t rank = axis_rank_chunk[0][low][8] + axis_rank_chunk[1][middle][remaining];

    remaining -= __builtin_popcount(middle);
    rank += axis_rank_chunk[2][moved >> 16][remaining];
    return decode_cost_byte(inner_x_axis_costs[rank]);
}

/*
 * --stage-lr-centers starts with the inner x-centers staged, and none of its
 * moves unstage them, so a state is the L/R masks of the left obliques, the
 * right obliques and the outer x-centers.
 */
static uint32_t lr_mask(const char *cube, const unsigned int squares[LOP_POSITIONS])
{
    uint32_t mask = 0;

    for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
        mask |= cube[squares[position]] == 'L' ? UINT32_C(1) << position : 0;
    }
    return mask;
}

/* masks[0], [1], [2] are the left oblique, right oblique and outer x-center masks. */
static int lr_center_masks(const char *cube, uint32_t masks[3])
{
    masks[0] = lr_mask(cube, lop_squares[0]);
    masks[1] = lr_mask(cube, lop_squares[1]);
    masks[2] = lr_mask(cube, all_outer_x_squares);
    return __builtin_popcount(masks[0]) == LOP_SELECTED && __builtin_popcount(masks[1]) == LOP_SELECTED &&
           __builtin_popcount(masks[2]) == LOP_SELECTED;
}

/* Outer x-center mask moves, and each phase-2 move's index into them and lop.chunk. */
static uint32_t lr_outer_x_chunks[LOP_MOVES][3][256];
static unsigned char lop_index_of_move[MOVE_MAX];

/* Breadth-first distance of every outer x-center mask to L/R over the phase-2 moves. */
static void init_lr_outer_x_costs(void)
{
    static unsigned char dest[LOP_MOVES][LOP_POSITIONS];
    uint32_t (*chunks)[3][256] = lr_outer_x_chunks;
    uint32_t *queue = malloc((size_t)LOP_UNIVERSE * sizeof(*queue));
    size_t head = 0;
    size_t tail = 0;

    lr_outer_x_costs = malloc((size_t)LOP_UNIVERSE);
    if (!queue || !lr_outer_x_costs) {
        fprintf(stderr, "ERROR: could not allocate the outer x-center table\n");
        exit(1);
    }
    lop_init_destinations(all_outer_x_squares, dest);
    for (unsigned int move = 0; move < LOP_MOVES; move++) {
        lop_init_chunk(dest[move], chunks[move]);
        lop_index_of_move[lop.moves[move]] = (unsigned char)move;
    }
    memset(lr_outer_x_costs, UINT8_MAX, (size_t)LOP_UNIVERSE);
    lr_outer_x_costs[lop_rank(LOP_GOAL_MASK)] = 0;
    queue[tail++] = LOP_GOAL_MASK;
    while (head < tail) {
        uint32_t mask = queue[head++];
        unsigned char next = (unsigned char)(lr_outer_x_costs[lop_rank(mask)] + 1);

        for (unsigned int move = 0; move < LOP_MOVES; move++) {
            uint32_t moved = lop_apply_chunks(mask, chunks[move]);
            uint32_t rank = lop_rank(moved);

            if (lr_outer_x_costs[rank] == UINT8_MAX) {
                lr_outer_x_costs[rank] = next;
                queue[tail++] = moved;
            }
        }
    }
    free(queue);
    if (tail != LOP_UNIVERSE) {
        fprintf(stderr, "ERROR: the phase-2 moves reach %zu of %" PRIu64 " outer x-center masks\n", tail, LOP_UNIVERSE);
        exit(1);
    }
}

/*
 * Phase-2 LR bar table. The key is one bit per oblique sticker, set when it
 * holds L or R: bit i is lop_squares[0][i] and bit i + 24 is
 * lop_squares[1][i]. A key with eight pairs fully set is a goal;
 * there are C(24, 8) of them. The file is an open-address hash of
 * key | cost << 48. rubiks-cube-lookup-tables writes it; this searcher only
 * loads a depth-3 file. A miss means more than that many moves remain. A key
 * always has 16 bits set, so 0 marks an empty slot.
 */
#define BAR_SQUARES 48
#define BAR_SYMMETRIES 16
#define BAR_KEY_MASK ((UINT64_C(1) << BAR_SQUARES) - 1)
#define BAR_COST_SHIFT 48
#define BAR_MAX_DEPTH 20
#define BAR_MAX_LOG2 31
#define BAR_CACHE_LOG2 23

struct bar_header {
    char magic[8];
    uint32_t depth;
    uint32_t log2_capacity;
    uint64_t count;
    uint64_t depth_count[BAR_MAX_DEPTH + 1];
};

static const char BAR_MAGIC[8] = {'L', 'R', 'B', 'A', 'R', '6', '6', '2'};
static const char *lr_bar_filename;
static const uint64_t *bar_slots;
static uint64_t bar_mask;
static unsigned int bar_shift;
static unsigned char bar_depth;
static unsigned char bar_miss_cost;
static void *bar_map;
static size_t bar_map_size;
static uint64_t *bar_cache;
static int bar_lookup_stats;
static atomic_uint_fast64_t bar_direct_hits;
static atomic_uint_fast64_t bar_lookahead_hits;
static atomic_uint_fast64_t bar_lookahead_misses;
static atomic_uint_fast64_t bar_cache_hits;
static atomic_uint_fast64_t bar_probes;
static uint64_t bar_symmetry_byte_map[BAR_SYMMETRIES][6][256];
static unsigned char bar_symmetry_position[BAR_SYMMETRIES][BAR_SQUARES];
static int bar_symmetry_initialized;
static unsigned int bar_move_count;

static unsigned int bar_square(unsigned int bit)
{
    return lop_squares[bit / LOP_POSITIONS][bit % LOP_POSITIONS];
}

static uint64_t bar_key(const char *cube)
{
    uint64_t key = 0;

    for (unsigned int bit = 0; bit < BAR_SQUARES; bit++) {
        char value = cube[bar_square(bit)];

        if (value == 'L' || value == 'R') {
            key |= UINT64_C(1) << bit;
        }
    }
    return key;
}

static void bar_square_position(unsigned int square, int8_t position[3])
{
    unsigned int face = (square - 1) / 36;
    unsigned int offset = (square - 1) % 36;
    int row = (int)(offset / 6);
    int col = (int)(offset % 6);
    static const int8_t coordinate[6] = {-5, -3, -1, 1, 3, 5};

    switch (face) {
        case 0: position[0] = coordinate[col]; position[1] = 5; position[2] = coordinate[row]; break;
        case 1: position[0] = -5; position[1] = -coordinate[row]; position[2] = coordinate[col]; break;
        case 2: position[0] = coordinate[col]; position[1] = -coordinate[row]; position[2] = 5; break;
        case 3: position[0] = 5; position[1] = -coordinate[row]; position[2] = -coordinate[col]; break;
        case 4: position[0] = -coordinate[col]; position[1] = -coordinate[row]; position[2] = -5; break;
        default: position[0] = coordinate[col]; position[1] = -5; position[2] = -coordinate[row]; break;
    }
}

static void bar_init_symmetry(void)
{
    static const unsigned char axis_permutations[2][3] = {
        {0, 1, 2}, {0, 2, 1},
    };
    int8_t coordinates[BAR_SQUARES][3];
    unsigned int symmetry = 0;

    if (bar_symmetry_initialized) {
        return;
    }
    for (unsigned int bit = 0; bit < BAR_SQUARES; bit++) {
        bar_square_position(bar_square(bit), coordinates[bit]);
    }
    for (unsigned int permutation = 0; permutation < 2; permutation++) {
        const unsigned char *axes = axis_permutations[permutation];

        for (unsigned int sign_bits = 0; sign_bits < 8; sign_bits++, symmetry++) {
            for (unsigned int source = 0; source < BAR_SQUARES; source++) {
                int8_t image[3] = {0, 0, 0};
                unsigned int destination = BAR_SQUARES;

                for (unsigned int axis = 0; axis < 3; axis++) {
                    int sign = (sign_bits & (1u << axis)) ? 1 : -1;
                    image[axes[axis]] = (int8_t)(sign * coordinates[source][axis]);
                }
                for (unsigned int candidate = 0; candidate < BAR_SQUARES; candidate++) {
                    if (coordinates[candidate][0] == image[0] &&
                        coordinates[candidate][1] == image[1] &&
                        coordinates[candidate][2] == image[2]) {
                        destination = candidate;
                        break;
                    }
                }
                if (destination == BAR_SQUARES) {
                    fprintf(stderr, "ERROR: LR-axis symmetry leaves the oblique coordinate\n");
                    exit(1);
                }
                bar_symmetry_position[symmetry][source] = (unsigned char)destination;
            }
        }
    }
    if (symmetry != BAR_SYMMETRIES) {
        abort();
    }
    for (unsigned int map = 0; map < BAR_SYMMETRIES; map++) {
        for (unsigned int byte = 0; byte < 6; byte++) {
            for (unsigned int value = 0; value < 256; value++) {
                uint64_t transformed = 0;

                for (unsigned int bit = 0; bit < 8; bit++) {
                    if (value & (1u << bit)) {
                        transformed |= UINT64_C(1) << bar_symmetry_position[map][byte * 8 + bit];
                    }
                }
                bar_symmetry_byte_map[map][byte][value] = transformed;
            }
        }
    }
    bar_symmetry_initialized = 1;
}

static inline uint64_t bar_transform(uint64_t key, unsigned int symmetry)
{
    const uint64_t (*map)[256] = bar_symmetry_byte_map[symmetry];

    return map[0][key & 0xff] | map[1][(key >> 8) & 0xff] | map[2][(key >> 16) & 0xff] |
           map[3][(key >> 24) & 0xff] | map[4][(key >> 32) & 0xff] | map[5][(key >> 40) & 0xff];
}

static inline uint64_t bar_canonical_key(uint64_t key)
{
    uint64_t canonical = UINT64_MAX;

    for (unsigned int symmetry = 0; symmetry < BAR_SYMMETRIES; symmetry++) {
        uint64_t transformed = bar_transform(key, symmetry);

        if (transformed < canonical) {
            canonical = transformed;
        }
    }
    return canonical;
}

static int bar_symmetry_is_consistent(uint64_t key)
{
    uint64_t canonical = bar_canonical_key(key);

    for (unsigned int symmetry = 0; symmetry < BAR_SYMMETRIES; symmetry++) {
        if (bar_canonical_key(bar_transform(key, symmetry)) != canonical) {
            return 0;
        }
    }
    return 1;
}

static inline uint64_t bar_hash_index(uint64_t key, unsigned int shift)
{
    return (key * UINT64_C(0x9E3779B97F4A7C15)) >> shift;
}

static void bar_init_moves(void);
static inline uint64_t bar_apply_move(uint64_t key, unsigned int move_index);

static unsigned char bar_probe(uint64_t canonical, uint64_t *probes)
{
    uint64_t index = bar_hash_index(canonical, bar_shift);

    while (1) {
        uint64_t slot = bar_slots[index];

        (*probes)++;
        if (!slot) {
            return UINT8_MAX;
        }
        if ((slot & BAR_KEY_MASK) == canonical) {
            return (unsigned char)(slot >> BAR_COST_SHIFT);
        }
        index = (index + 1) & bar_mask;
    }
}

static unsigned char bar_table_cost(const char *cube)
{
    uint64_t canonical = bar_canonical_key(bar_key(cube));
    uint64_t cache_index = bar_hash_index(canonical, 64 - BAR_CACHE_LOG2);
    uint64_t cached = __atomic_load_n(&bar_cache[cache_index], __ATOMIC_RELAXED);
    uint64_t probes = 0;
    unsigned char cost;

    if ((cached & BAR_KEY_MASK) == canonical) {
        if (bar_lookup_stats) {
            atomic_fetch_add_explicit(&bar_cache_hits, 1, memory_order_relaxed);
        }
        return (unsigned char)(cached >> BAR_COST_SHIFT);
    }
    cost = bar_probe(canonical, &probes);
    if (cost != UINT8_MAX) {
        __atomic_store_n(
            &bar_cache[cache_index],
            canonical | ((uint64_t)cost << BAR_COST_SHIFT),
            __ATOMIC_RELAXED
        );
        if (bar_lookup_stats) {
            atomic_fetch_add_explicit(&bar_direct_hits, 1, memory_order_relaxed);
            atomic_fetch_add_explicit(&bar_probes, probes, memory_order_relaxed);
        }
        return cost;
    }
    for (unsigned int move = 0; move < bar_move_count; move++) {
        uint64_t child = bar_canonical_key(bar_apply_move(canonical, move));

        cost = bar_probe(child, &probes);
        if (cost != UINT8_MAX) {
            if (cost != bar_depth) {
                fprintf(stderr, "ERROR: LR bar miss has a neighbor at depth %u\n", cost);
                abort();
            }
            if (bar_lookup_stats) {
                atomic_fetch_add_explicit(&bar_lookahead_hits, 1, memory_order_relaxed);
                atomic_fetch_add_explicit(&bar_probes, probes, memory_order_relaxed);
            }
            __atomic_store_n(
                &bar_cache[cache_index],
                canonical | ((uint64_t)bar_miss_cost << BAR_COST_SHIFT),
                __ATOMIC_RELAXED
            );
            return bar_miss_cost;
        }
    }
    if (bar_lookup_stats) {
        atomic_fetch_add_explicit(&bar_lookahead_misses, 1, memory_order_relaxed);
        atomic_fetch_add_explicit(&bar_probes, probes, memory_order_relaxed);
    }
    cost = (unsigned char)(bar_miss_cost + 1);
    __atomic_store_n(
        &bar_cache[cache_index],
        canonical | ((uint64_t)cost << BAR_COST_SHIFT),
        __ATOMIC_RELAXED
    );
    return cost;
}

static void print_bar_lookup_stats(void)
{
    if (!bar_lookup_stats) {
        return;
    }
    printf(
        "LR_BAR_LOOKUPS cache_hits %" PRIuFAST64 " direct_hits %" PRIuFAST64 " lookahead_hits %" PRIuFAST64
        " lookahead_misses %" PRIuFAST64 " probes %" PRIuFAST64 "\n",
        atomic_load_explicit(&bar_cache_hits, memory_order_relaxed),
        atomic_load_explicit(&bar_direct_hits, memory_order_relaxed),
        atomic_load_explicit(&bar_lookahead_hits, memory_order_relaxed),
        atomic_load_explicit(&bar_lookahead_misses, memory_order_relaxed),
        atomic_load_explicit(&bar_probes, memory_order_relaxed)
    );
}

static void map_bar_table(const char *filename)
{
    const struct bar_header *header;
    uint64_t counted = 0;
    struct stat info;
    int fd;

    bar_init_moves();
    fd = open(filename, O_RDONLY);

    if (fd < 0) {
        fprintf(stderr, "ERROR: could not open %s: %s\n", filename, strerror(errno));
        exit(1);
    }
    if (fstat(fd, &info) != 0 || (size_t)info.st_size < sizeof(*header)) {
        fprintf(stderr, "ERROR: %s is not an LR bar table\n", filename);
        exit(1);
    }
    bar_map_size = (size_t)info.st_size;
    bar_map = mmap(NULL, bar_map_size, PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (bar_map == MAP_FAILED) {
        fprintf(stderr, "ERROR: could not mmap %s: %s\n", filename, strerror(errno));
        exit(1);
    }
    header = bar_map;
    for (unsigned int depth = 0; depth <= header->depth && depth <= BAR_MAX_DEPTH; depth++) {
        counted += header->depth_count[depth];
    }
    if (memcmp(header->magic, BAR_MAGIC, sizeof(BAR_MAGIC)) != 0 ||
        header->log2_capacity < 1 || header->log2_capacity > BAR_MAX_LOG2 ||
        header->depth != 3 ||
        header->count != counted ||
        header->count >= (UINT64_C(1) << header->log2_capacity) ||
        bar_map_size != sizeof(*header) + (sizeof(uint64_t) << header->log2_capacity)) {
        fprintf(stderr, "ERROR: %s is not an LR bar table\n", filename);
        exit(1);
    }
    bar_slots = (const uint64_t *)(header + 1);
    bar_mask = (UINT64_C(1) << header->log2_capacity) - 1;
    bar_shift = 64 - header->log2_capacity;
    bar_depth = (unsigned char)header->depth;
    bar_miss_cost = bar_depth + 1;
    bar_cache = mmap(
        NULL,
        sizeof(uint64_t) << BAR_CACHE_LOG2,
        PROT_READ | PROT_WRITE,
        MAP_PRIVATE | MAP_ANONYMOUS,
        -1,
        0
    );
    if (bar_cache == MAP_FAILED) {
        fprintf(stderr, "ERROR: could not allocate LR bar lookup cache\n");
        exit(1);
    }
    /* The first phase-2 search otherwise faults random pages from a 16 GiB
     * file. Start asynchronous read-ahead when the table is mapped. */
    (void)madvise(bar_map, bar_map_size, MADV_WILLNEED);
}

static void unmap_bar_table(void)
{
    if (bar_map) {
        munmap(bar_map, bar_map_size);
    }
    if (bar_cache && bar_cache != MAP_FAILED) {
        munmap(bar_cache, sizeof(uint64_t) << BAR_CACHE_LOG2);
    }
    bar_map = NULL;
    bar_slots = NULL;
    bar_cache = NULL;
}

static uint64_t bar_byte_map[MOVE_COUNT_666][6][256];
static unsigned char bar_move_position[MOVE_COUNT_666][BAR_SQUARES];

static void bar_init_moves(void)
{
    char cube[CUBE_ARRAY_SIZE];
    char rotate_tmp[CUBE_ARRAY_SIZE];

    bar_init_symmetry();
    bar_move_count = legal_move_count[MOVE_NONE];
    for (unsigned int move_index = 0; move_index < bar_move_count; move_index++) {
        move_type move = moves_666[legal_move_index[MOVE_NONE][move_index]];
        unsigned char destination[BAR_SQUARES];

        memset(cube, '.', sizeof(cube));
        for (unsigned int bit = 0; bit < BAR_SQUARES; bit++) {
            cube[bar_square(bit)] = (char)(64 + bit);
        }
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, move);
        for (unsigned int bit = 0; bit < BAR_SQUARES; bit++) {
            int source = cube[bar_square(bit)] - 64;

            if (source < 0 || source >= BAR_SQUARES) {
                fprintf(stderr, "ERROR: %s moves a non-oblique onto an oblique square\n", move2str[move]);
                exit(1);
            }
            destination[source] = (unsigned char)bit;
            bar_move_position[move_index][source] = (unsigned char)bit;
        }
        for (unsigned int byte = 0; byte < 6; byte++) {
            for (unsigned int value = 0; value < 256; value++) {
                uint64_t moved = 0;

                for (unsigned int bit = 0; bit < 8; bit++) {
                    if (value & (1u << bit)) {
                        moved |= UINT64_C(1) << destination[byte * 8 + bit];
                    }
                }
                bar_byte_map[move_index][byte][value] = moved;
            }
        }
    }
    for (unsigned int symmetry = 0; symmetry < BAR_SYMMETRIES; symmetry++) {
        for (unsigned int move = 0; move < bar_move_count; move++) {
            int found = 0;

            for (unsigned int candidate = 0; candidate < bar_move_count && !found; candidate++) {
                found = 1;
                for (unsigned int bit = 0; bit < BAR_SQUARES; bit++) {
                    unsigned int left =
                        bar_symmetry_position[symmetry][bar_move_position[move][bit]];
                    unsigned int right =
                        bar_move_position[candidate][bar_symmetry_position[symmetry][bit]];

                    if (left != right) {
                        found = 0;
                        break;
                    }
                }
            }
            if (!found) {
                fprintf(
                    stderr,
                    "ERROR: LR symmetry %u does not conjugate legal move %s onto a legal move\n",
                    symmetry,
                    move2str[moves_666[legal_move_index[MOVE_NONE][move]]]
                );
                exit(1);
            }
        }
    }
}

static inline uint64_t bar_apply_move(uint64_t key, unsigned int move_index)
{
    const uint64_t (*map)[256] = bar_byte_map[move_index];

    return map[0][key & 0xff] | map[1][(key >> 8) & 0xff] | map[2][(key >> 16) & 0xff] |
           map[3][(key >> 24) & 0xff] | map[4][(key >> 32) & 0xff] | map[5][(key >> 40) & 0xff];
}

static uint64_t ud_inner_x_rank(const char *cube)
{
    return combination_rank_axis(cube, all_inner_x_squares, 24, 'U', 'D');
}

static unsigned char decode_rank_cost(const unsigned char *costs, uint64_t rank)
{
    unsigned char encoded;

    if (!costs || rank >= AXIS_CENTER_UNIVERSE) {
        return UINT8_MAX;
    }
    encoded = costs[rank];
    return encoded ? (unsigned char)(encoded - 1) : UINT8_MAX;
}


static unsigned char ud_inner_x_table_cost(const char *cube)
{
    return decode_rank_cost(ud_inner_x_costs, ud_inner_x_rank(cube));
}

/*
 * Even file: remaining path must contain an even number of orbit-1 quarter
 * turns. Odd file: an odd number. 3Lw/3Lw'/3Rw/3Rw' are the only legal flips
 * in this phase, so the file switches every time one of those is applied.
 * With no parity requirement the min of the two files is the phase-2 center
 * distance. That stays admissible beside the unrestricted step11 table.
 */
static unsigned char ud_inner_x_orbit1_cost(uint64_t rank, unsigned char parity)
{
    unsigned char current_odd = (parity >> 1) & 1;
    unsigned char even_cost;
    unsigned char odd_cost;
    unsigned char need_odd;

    if (!ud_inner_x_even_costs) {
        return 0;
    }
    even_cost = decode_rank_cost(ud_inner_x_even_costs, rank);
    odd_cost = decode_rank_cost(ud_inner_x_odd_costs, rank);
    if (orbit1_requirement == PARITY_ANY) {
        if (even_cost == UINT8_MAX) {
            return odd_cost;
        }
        if (odd_cost == UINT8_MAX) {
            return even_cost;
        }
        return even_cost < odd_cost ? even_cost : odd_cost;
    }
    need_odd = (orbit1_requirement == PARITY_ODD) ^ current_odd;
    return need_odd ? odd_cost : even_cost;
}

static unsigned char lift_with_orbit1(unsigned char base, uint64_t rank, unsigned char parity)
{
    unsigned char orbit_cost;

    if (!ud_inner_x_even_costs || base == UINT8_MAX) {
        return base;
    }
    orbit_cost = ud_inner_x_orbit1_cost(rank, parity);
    if (orbit_cost == UINT8_MAX) {
        return UINT8_MAX;
    }
    return orbit_cost > base ? orbit_cost : base;
}

static unsigned char decode_product_cost(const unsigned char *costs, uint64_t rank)
{
    unsigned char encoded;

    if (!costs || rank >= PRODUCT_UNIVERSE) {
        return UINT8_MAX;
    }
    encoded = costs[rank];
    return encoded ? (unsigned char)(encoded - 1) : UINT8_MAX;
}

static unsigned char pair_orbit0_cost(const struct heuristic_result *found, unsigned char parity)
{
    unsigned char current_odd = parity & 1;
    unsigned char best = 0;
    int need_odd = -1;

    if (orbit0_requirement == PARITY_ODD) {
        need_odd = !current_odd;
    } else if (orbit0_requirement == PARITY_EVEN) {
        need_odd = current_odd;
    }
    for (unsigned int index = 0; index < TABLE_COUNT; index++) {
        unsigned char even_cost;
        unsigned char odd_cost;
        unsigned char cost;

        if (!pair_even_costs[index]) {
            continue;
        }
        even_cost = decode_product_cost(pair_even_costs[index], found->table_rank[index]);
        odd_cost = decode_product_cost(pair_odd_costs[index], found->table_rank[index]);
        if (need_odd < 0) {
            if (even_cost == UINT8_MAX) {
                cost = odd_cost;
            } else if (odd_cost == UINT8_MAX) {
                cost = even_cost;
            } else {
                cost = even_cost < odd_cost ? even_cost : odd_cost;
            }
        } else {
            cost = need_odd ? odd_cost : even_cost;
        }
        if (cost == UINT8_MAX) {
            return UINT8_MAX;
        }
        if (cost > best) {
            best = cost;
        }
    }
    return best;
}

/*
 * Matches get_orbit0/1_wide_quarter_turn_count() in ida_search_core.c: every
 * wide quarter turn flips its orbit, half turns never do.
 */
static unsigned char parity_bit_of_move(move_type move)
{
    switch (move) {
        case Uw:
        case Uw_PRIME:
        case Lw:
        case Lw_PRIME:
        case Fw:
        case Fw_PRIME:
        case Rw:
        case Rw_PRIME:
        case Bw:
        case Bw_PRIME:
        case Dw:
        case Dw_PRIME:
            return 1;
        case threeUw:
        case threeUw_PRIME:
        case threeLw:
        case threeLw_PRIME:
        case threeFw:
        case threeFw_PRIME:
        case threeRw:
        case threeRw_PRIME:
        case threeBw:
        case threeBw_PRIME:
        case threeDw:
        case threeDw_PRIME:
            return 2;
        default:
            return 0;
    }
}

static unsigned char parity_after_move(unsigned char parity, move_type move)
{
    return parity ^ parity_bit_of_move(move);
}

/* Bit 0 is set when orbit0 still needs a parity flip, bit 1 for orbit1. */
static unsigned char wrong_parity_orbits(unsigned char parity)
{
    unsigned char orbit0 = parity & 1;
    unsigned char orbit1 = (parity >> 1) & 1;
    unsigned char wrong = 0;

    if ((orbit0_requirement == PARITY_ODD && !orbit0) ||
        (orbit0_requirement == PARITY_EVEN && orbit0)) {
        wrong |= 1;
    }
    if ((orbit1_requirement == PARITY_ODD && !orbit1) ||
        (orbit1_requirement == PARITY_EVEN && orbit1)) {
        wrong |= 2;
    }
    return wrong;
}

/*
 * Flipping both orbits cannot be cheaper than flipping whichever one is more
 * expensive on its own, so the max of the two is an admissible floor.
 */
static unsigned char parity_flip_floor(unsigned char parity)
{
    unsigned char wrong = wrong_parity_orbits(parity);
    unsigned char orbit0_floor = PARITY_FLOOR_ONE_ORBIT;
    unsigned char orbit1_floor = PARITY_FLOOR_ONE_ORBIT;
    unsigned char floor = 0;

    if (wrong & 1) {
        floor = orbit0_floor;
    }
    if ((wrong & 2) && orbit1_floor > floor) {
        floor = orbit1_floor;
    }
    if (wrong == 3) {
        floor = PARITY_FLOOR_BOTH_ORBITS;
    }
    return floor;
}

static struct heuristic_result heuristic(const char *cube)
{
    struct heuristic_result result;
    int ranks_are_valid = 1;

    if (stage_inner_x) {
        memset(&result, 0, sizeof(result));
        result.all_inner_x_cost = all_inner_x_cost(cube);
        result.cost = result.all_inner_x_cost;
        return result;
    }

    if (stage_lr_inner_x) {
        uint64_t lr_rank = combination_rank_axis(cube, all_inner_x_squares, 24, 'L', 'R');
        unsigned char encoded;

        memset(&result, 0, sizeof(result));
        if (lr_rank >= AXIS_CENTER_UNIVERSE) {
            result.cost = UINT8_MAX;
            return result;
        }
        encoded = lr_inner_x_costs[lr_rank];
        if (!encoded) {
            result.cost = UINT8_MAX;
            return result;
        }
        result.lr_inner_x_cost = decode_cost_byte(encoded);
        result.cost = result.lr_inner_x_cost;
        return result;
    }

    if (stage_ud_inner_x_pair_lr_obliques) {
        memset(&result, 0, sizeof(result));
        result.ud_inner_x_cost = ud_inner_x_table_cost(cube);
        if (result.ud_inner_x_cost == UINT8_MAX) {
            result.cost = UINT8_MAX;
            return result;
        }
        result.lr_bar_cost = bar_table_cost(cube);
        result.cost = result.lr_bar_cost > result.ud_inner_x_cost ? result.lr_bar_cost : result.ud_inner_x_cost;
        return result;
    }

    if (stage_lr_centers) {
        uint32_t masks[3];
        unsigned int pair;

        memset(&result, 0, sizeof(result));
        if (!lr_center_masks(cube, masks)) {
            result.cost = UINT8_MAX;
            return result;
        }
        pair = lop_depth(lr_oblique_pair_data, masks[0], masks[1], lr_oblique_pair_unseen_cost);
        result.lr_oblique_pair_cost = (unsigned char)(pair < UINT8_MAX ? pair : UINT8_MAX);
        result.lr_outer_x_cost = lr_outer_x_costs[lop_rank(masks[2])];
        result.cost = result.lr_oblique_pair_cost > result.lr_outer_x_cost ? result.lr_oblique_pair_cost
                                                                            : result.lr_outer_x_cost;
        return result;
    }

    for (unsigned int orbit = 0; orbit < ORBIT_COUNT; orbit++) {
        result.orbit_rank[orbit] = ida_combination_rank_ud(cube, orbit_squares[orbit], GROUP_SIZE, GROUP_U_COUNT);
        if (result.orbit_rank[orbit] == UINT64_MAX) {
            ranks_are_valid = 0;
        }
    }

    result.cost = 0;
    for (unsigned int index = 0; index < TABLE_COUNT; index++) {
        const struct ranked_table *table = &ranked_tables[index];
        unsigned char encoded;

        if (!ranks_are_valid || !table->costs) {
            result.table_rank[index] = UINT64_MAX;
            result.table_cost[index] = UINT8_MAX;
            continue;
        }
        result.table_rank[index] =
            result.orbit_rank[table->orbit_a] * GROUP_UNIVERSE + result.orbit_rank[table->orbit_b];
        encoded = table->costs[result.table_rank[index]];
        result.table_cost[index] = decode_cost_byte(encoded);

        if (!encoded) {
            result.cost = UINT8_MAX;
        } else if (result.cost != UINT8_MAX && result.table_cost[index] > result.cost) {
            result.cost = result.table_cost[index];
        }
    }

    if (!ranks_are_valid) {
        result.cost = UINT8_MAX;
    }
    return result;
}

/*
 * A cost of 0 means "staged with the parity the caller asked for", so callers
 * can treat 0 as a solved node without testing the parity a second time.
 */
static unsigned char apply_multiplier_and_parity_floor(unsigned char cost, unsigned char parity)
{
    if (cost == UINT8_MAX) {
        return UINT8_MAX;
    }
    if (cost_to_goal_multiplier) {
        cost = (unsigned char)round(cost * cost_to_goal_multiplier);
    }
    return cost ? cost : parity_flip_floor(parity);
}

static unsigned char cube_cost(const char *cube, unsigned char parity)
{
    struct heuristic_result found = heuristic(cube);
    unsigned char cost = found.cost;

    if (stage_ud_inner_x_pair_lr_obliques) {
        cost = lift_with_orbit1(cost, ud_inner_x_rank(cube), parity);
    } else if (pair_even_costs[0] || pair_even_costs[1] || pair_even_costs[2]) {
        unsigned char orbit_cost = pair_orbit0_cost(&found, parity);

        if (cost == UINT8_MAX || orbit_cost == UINT8_MAX) {
            return UINT8_MAX;
        }
        if (orbit_cost > cost) {
            cost = orbit_cost;
        }
    }
    return apply_multiplier_and_parity_floor(cost, parity);
}

/*
 * The in-cache axis bounds go first; the all-center lookup only runs when none
 * of them prunes. One staged axis says nothing about the other two, so the
 * parity floor only applies to the all-center cost.
 */
static unsigned char inner_x_cube_cost(const char *cube, unsigned char parity, unsigned char budget)
{
    uint32_t masks[3];

    if (!inner_x_masks(cube, masks)) {
        return UINT8_MAX;
    }
    for (unsigned int axis = 0; axis < 3; axis++) {
        unsigned char axis_cost = inner_x_axis_cost(masks, axis);

        if (axis_cost == UINT8_MAX) {
            return UINT8_MAX;
        }
        if (axis_cost > budget) {
            return axis_cost;
        }
    }
    return apply_multiplier_and_parity_floor(all_inner_x_cost_from_masks(masks), parity);
}

/*
 * The in-cache outer x-center cost goes first. pair_cost holds the parent's
 * exact pair depth on entry and the child's on return; the two differ by at
 * most one, so the child's two-bit depth mod 3 pins it down.
 */
static unsigned char lr_centers_cube_cost(
    const char *cube,
    unsigned char parity,
    unsigned char budget,
    unsigned char *pair_cost
)
{
    uint32_t outer = lr_mask(cube, all_outer_x_squares);
    unsigned char outer_cost = lr_outer_x_costs[lop_rank(outer)];
    unsigned char cost = apply_multiplier_and_parity_floor(outer_cost, parity);
    uint64_t cell;

    if (cost > budget) {
        return cost;
    }
    cell = lop_cell(lr_mask(cube, lop_squares[0]), lr_mask(cube, lop_squares[1]));
    *pair_cost = (unsigned char)lop_child_depth(
        *pair_cost, lop_value(lr_oblique_pair_data, cell), lr_oblique_pair_unseen_cost
    );
    return apply_multiplier_and_parity_floor(*pair_cost > outer_cost ? *pair_cost : outer_cost, parity);
}

static unsigned char phase2_cube_cost(const char *cube, unsigned char parity)
{
    uint64_t rank = ud_inner_x_rank(cube);
    unsigned char table = decode_rank_cost(ud_inner_x_costs, rank);
    unsigned char cost;

    if (table == UINT8_MAX) {
        return UINT8_MAX;
    }
    {
        unsigned char bar = bar_table_cost(cube);

        cost = bar > table ? bar : table;
    }
    cost = lift_with_orbit1(cost, rank, parity);
    return apply_multiplier_and_parity_floor(cost, parity);
}

static unsigned char child_cost(const char *cube, unsigned char parity, unsigned char budget, unsigned char *pair_cost)
{
    if (stage_inner_x) {
        return inner_x_cube_cost(cube, parity, budget);
    }
    if (stage_lr_centers) {
        return lr_centers_cube_cost(cube, parity, budget, pair_cost);
    }
    if (stage_ud_inner_x_pair_lr_obliques) {
        return phase2_cube_cost(cube, parity);
    }
    return cube_cost(cube, parity);
}

/*
 * Last ply must land on a goal: staged centers and both orbit parities already
 * correct. A move that leaves an orbit on the wrong parity still needs the
 * flip floor, so it cannot finish a solution at this threshold. Skip the
 * rotate and table lookup for those moves.
 */
static int last_ply_can_be_goal(unsigned char parity, move_type move)
{
    return !parity_flip_floor(parity_after_move(parity, move));
}

/* 0 means "every solution at this length". */
static int have_enough_solutions(void)
{
    return requested_solutions &&
           atomic_load_explicit(&found_solutions, memory_order_relaxed) >= requested_solutions;
}

/*
 * The default single-solution mode prints after the search so ROOT_INDEX comes
 * first, which is the order --kociemba-file callers parse. Asking for more than
 * one solution has no such caller, so those stream out as they are found.
 */
static int record_solution(move_type *solution)
{
    pthread_mutex_lock(&best_solution_lock);
    if (have_enough_solutions()) {
        pthread_mutex_unlock(&best_solution_lock);
        return 1;
    }
    if (requested_solutions != 1) {
        print_moves(solution, MAX_IDA_THRESHOLD);
        fflush(stdout);
    }
    memcpy(best_solution, solution, sizeof(best_solution));
    atomic_fetch_add_explicit(&found_solutions, 1, memory_order_relaxed);
    pthread_mutex_unlock(&best_solution_lock);
    return have_enough_solutions();
}

static int move_is_allowed(move_type move)
{
    if (stage_inner_x || stage_lr_inner_x) {
        return 1;
    }
    if (stage_lr_centers) {
        return lop_move_is_allowed(move);
    }
    if (stage_ud_inner_x_pair_lr_obliques) {
        switch (move) {
            case threeUw:
            case threeUw_PRIME:
            case threeDw:
            case threeDw_PRIME:
            case threeFw:
            case threeFw_PRIME:
            case threeBw:
            case threeBw_PRIME:
                return 0;
            default:
                return 1;
        }
    }
    switch (move) {
        case threeUw:
        case threeUw_PRIME:
        case threeDw:
        case threeDw_PRIME:
        case threeFw:
        case threeFw_PRIME:
        case threeLw:
        case threeLw_PRIME:
        case threeRw:
        case threeRw_PRIME:
        case threeBw:
        case threeBw_PRIME:
        case Uw:
        case Uw_PRIME:
        case Dw:
        case Dw_PRIME:
        case Fw:
        case Fw_PRIME:
        case Bw:
        case Bw_PRIME:
        case L:
        case L_PRIME:
        case L2:
        case R:
        case R_PRIME:
        case R2:
            return 0;
        default:
            return 1;
    }
}

static void init_move_tables(void)
{
    ida_init_move_tables(
        moves_666, MOVE_COUNT_666, move_is_allowed, legal_move_count, legal_move_index, inverse_move
    );
}

static int match_pair_orbit_flag(const char *arg, const char *suffix, unsigned int *table_out)
{
    for (unsigned int table = 0; table < TABLE_COUNT; table++) {
        const char *flag = ranked_tables[table].flag;
        size_t length = strlen(flag);
        char expected[96];

        if (length < 5 || strcmp(flag + length - 5, "-cost") != 0) {
            continue;
        }
        if (length - 5 + strlen(suffix) >= sizeof(expected)) {
            continue;
        }
        memcpy(expected, flag, length - 5);
        memcpy(expected + (length - 5), suffix, strlen(suffix) + 1);
        if (!strcmp(arg, expected)) {
            *table_out = table;
            return 1;
        }
    }
    return 0;
}

static void map_ranked_tables(void)
{
    if (stage_inner_x) {
        struct mapped_cost_file all;

        init_center_ranking();
        map_symmetry_index(
            &all_center_index, all_center_index_filename, ALL_CENTER_RAW_UNIVERSE, "4x4x4 center symmetry index"
        );
        all_center_universe = all_center_index.header->orbit_count;
        all = ida_map_cost_file(all_center_filename, all_center_universe);
        all_center_fd = all.fd;
        all_center_costs = all.costs;
        inner_x_cache = mmap(
            NULL, sizeof(uint64_t) << INNER_X_CACHE_LOG2, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0
        );
        if (inner_x_cache == MAP_FAILED) {
            fprintf(stderr, "ERROR: could not allocate the inner-x cost cache\n");
            exit(1);
        }
        init_inner_x_axes();
        all = ida_map_cost_file(inner_x_axis_filename, AXIS_CENTER_UNIVERSE);
        inner_x_axis_fd = all.fd;
        inner_x_axis_costs = all.costs;
        return;
    }
    if (stage_lr_centers) {
        struct lop_header header;
        struct stat info;
        int fd;

        lop_init();
        fd = open(lr_oblique_pair_filename, O_RDONLY);
        if (fd < 0 || fstat(fd, &info)) {
            fprintf(stderr, "ERROR: could not open %s: %s\n", lr_oblique_pair_filename, strerror(errno));
            exit(1);
        }
        if ((uint64_t)info.st_size != lop_packed_bytes()) {
            fprintf(
                stderr, "ERROR: %s is %" PRIu64 " bytes, expected %" PRIu64 "\n", lr_oblique_pair_filename,
                (uint64_t)info.st_size, lop_packed_bytes()
            );
            exit(1);
        }
        lr_oblique_pair_bytes = (size_t)info.st_size;
        lr_oblique_pair_map = mmap(NULL, lr_oblique_pair_bytes, PROT_READ, MAP_SHARED, fd, 0);
        close(fd);
        if (lr_oblique_pair_map == MAP_FAILED) {
            fprintf(stderr, "ERROR: could not map %s: %s\n", lr_oblique_pair_filename, strerror(errno));
            exit(1);
        }
        memcpy(&header, lr_oblique_pair_map, sizeof(header));
        if (memcmp(header.magic, LOP_MAGIC, sizeof(LOP_MAGIC)) || header.classes != lop.classes ||
            header.cells != lop.cells || !header.unseen_cost) {
            fprintf(stderr, "ERROR: %s is not a 6x6x6 LR oblique pair table\n", lr_oblique_pair_filename);
            exit(1);
        }
        madvise(lr_oblique_pair_map, lr_oblique_pair_bytes, MADV_RANDOM);
        lr_oblique_pair_data = lr_oblique_pair_map + LOP_HEADER_BYTES;
        lr_oblique_pair_unseen_cost = header.unseen_cost;
        if (header.partial) {
            LOG("LR oblique pair table is partial: unseen cells cost %u\n", header.unseen_cost);
        }
        init_lr_outer_x_costs();
        return;
    }
    if (stage_lr_inner_x) {
        struct mapped_cost_file lr = ida_map_cost_file(lr_inner_x_filename, AXIS_CENTER_UNIVERSE);

        lr_inner_x_fd = lr.fd;
        lr_inner_x_costs = lr.costs;
        return;
    }
    if (stage_ud_inner_x_pair_lr_obliques) {
        struct mapped_cost_file ud = ida_map_cost_file(ud_inner_x_filename, AXIS_CENTER_UNIVERSE);

        ud_inner_x_fd = ud.fd;
        ud_inner_x_costs = ud.costs;
        if (ud_inner_x_even_filename) {
            struct mapped_cost_file even = ida_map_cost_file(ud_inner_x_even_filename, AXIS_CENTER_UNIVERSE);
            struct mapped_cost_file odd = ida_map_cost_file(ud_inner_x_odd_filename, AXIS_CENTER_UNIVERSE);

            ud_inner_x_even_fd = even.fd;
            ud_inner_x_even_costs = even.costs;
            ud_inner_x_odd_fd = odd.fd;
            ud_inner_x_odd_costs = odd.costs;
        }
        if (lr_bar_filename) {
            map_bar_table(lr_bar_filename);
        }
        return;
    }

    for (unsigned int index = 0; index < TABLE_COUNT; index++) {
        struct ranked_table *table = &ranked_tables[index];
        struct mapped_cost_file file;

        if (!table->filename) {
            continue;
        }
        file = ida_map_cost_file(table->filename, PRODUCT_UNIVERSE);
        table->fd = file.fd;
        table->costs = file.costs;
        if (pair_even_filename[index]) {
            struct mapped_cost_file even = ida_map_cost_file(pair_even_filename[index], PRODUCT_UNIVERSE);
            struct mapped_cost_file odd = ida_map_cost_file(pair_odd_filename[index], PRODUCT_UNIVERSE);

            pair_even_fd[index] = even.fd;
            pair_even_costs[index] = even.costs;
            pair_odd_fd[index] = odd.fd;
            pair_odd_costs[index] = odd.costs;
        }
    }
}

static void unmap_ranked_tables(void)
{
    if (all_center_costs) {
        ida_unmap_cost_file(all_center_fd, all_center_costs, (size_t)all_center_universe);
        unmap_symmetry_index(&all_center_index);
        all_center_costs = NULL;
        all_center_fd = -1;
    }
    if (inner_x_axis_costs) {
        ida_unmap_cost_file(inner_x_axis_fd, inner_x_axis_costs, AXIS_CENTER_UNIVERSE);
        inner_x_axis_costs = NULL;
        inner_x_axis_fd = -1;
    }
    if (inner_x_cache) {
        munmap(inner_x_cache, sizeof(uint64_t) << INNER_X_CACHE_LOG2);
        inner_x_cache = NULL;
    }
    if (lr_oblique_pair_map) {
        munmap(lr_oblique_pair_map, lr_oblique_pair_bytes);
        lr_oblique_pair_map = NULL;
        lr_oblique_pair_data = NULL;
    }
    free(lr_outer_x_costs);
    lr_outer_x_costs = NULL;
    if (ud_inner_x_costs) {
        ida_unmap_cost_file(ud_inner_x_fd, ud_inner_x_costs, AXIS_CENTER_UNIVERSE);
    }
    if (ud_inner_x_even_costs) {
        ida_unmap_cost_file(ud_inner_x_even_fd, ud_inner_x_even_costs, AXIS_CENTER_UNIVERSE);
    }
    if (ud_inner_x_odd_costs) {
        ida_unmap_cost_file(ud_inner_x_odd_fd, ud_inner_x_odd_costs, AXIS_CENTER_UNIVERSE);
    }
    if (lr_inner_x_costs) {
        ida_unmap_cost_file(lr_inner_x_fd, lr_inner_x_costs, AXIS_CENTER_UNIVERSE);
    }
    print_bar_lookup_stats();
    unmap_bar_table();
    ud_inner_x_fd = ud_inner_x_even_fd = ud_inner_x_odd_fd = lr_inner_x_fd = -1;
    ud_inner_x_costs = ud_inner_x_even_costs = ud_inner_x_odd_costs = lr_inner_x_costs = NULL;

    for (unsigned int index = 0; index < TABLE_COUNT; index++) {
        struct ranked_table *table = &ranked_tables[index];

        ida_unmap_cost_file(table->fd, table->costs, (size_t)PRODUCT_UNIVERSE);
        table->costs = NULL;
        table->fd = -1;
        if (pair_even_costs[index]) {
            ida_unmap_cost_file(pair_even_fd[index], pair_even_costs[index], (size_t)PRODUCT_UNIVERSE);
            ida_unmap_cost_file(pair_odd_fd[index], pair_odd_costs[index], (size_t)PRODUCT_UNIVERSE);
            pair_even_costs[index] = pair_odd_costs[index] = NULL;
            pair_even_fd[index] = pair_odd_fd[index] = -1;
        }
    }
}

static void init_cube_from_kociemba(char cube[CUBE_ARRAY_SIZE], const char *kociemba)
{
    ida_init_cube(cube, CUBE_SIZE, kociemba);
}

/*
 * Opposite faces are interchangeable for staging, and the search never uses
 * edges or corners.  Map D/R/B onto U/L/F and blank the unused stickers so
 * the printed cube matches the state the heuristic sees.
 */
static void recolor_cube(char cube[CUBE_ARRAY_SIZE])
{
    for (unsigned int square = 1; square < CUBE_ARRAY_SIZE; square++) {
        if (cube[square] == 'D') {
            cube[square] = 'U';
        } else if (cube[square] == 'R') {
            cube[square] = 'L';
        } else if (cube[square] == 'B') {
            cube[square] = 'F';
        }

        if (ida_is_edge_or_corner(square, CUBE_SIZE)) {
            cube[square] = '.';
        }
    }

    /*
     * --stage-inner-x scores the inner x-centers only. Blanking the outer
     * x-centers and obliques keeps the printed cube honest about what the
     * heuristic actually sees.
     */
    if (stage_inner_x) {
        for (unsigned int index = 0; index < 24; index++) {
            cube[all_outer_x_squares[index]] = '.';
            cube[lop_squares[0][index]] = '.';
            cube[lop_squares[1][index]] = '.';
        }
    }

    /*
     * The low-memory inner-x phases score inner x-centers and LR obliques
     * only, so the outer x-centers carry no information and every oblique
     * that is not LR is interchangeable.
     */
    if (stage_lr_inner_x || stage_ud_inner_x_pair_lr_obliques) {
        for (unsigned int index = 0; index < 24; index++) {
            cube[all_outer_x_squares[index]] = '.';
            for (unsigned int orbit = 0; orbit < 2; orbit++) {
                if (cube[lop_squares[orbit][index]] != 'L') {
                    cube[lop_squares[orbit][index]] = 'x';
                }
            }
        }
    }
}

/*
 * A parity requirement can only be met if some legal move flips that orbit.
 * A mode can only satisfy a parity request when its legal moves include a
 * quarter turn that flips the requested wing orbit.
 */
static int parity_requirements_are_reachable(void)
{
    unsigned char flippable = 0;

    for (unsigned int index = 0; index < legal_move_count[MOVE_NONE]; index++) {
        flippable |= parity_bit_of_move(moves_666[legal_move_index[MOVE_NONE][index]]);
    }

    if (orbit0_requirement == PARITY_ODD && !(flippable & 1)) {
        fprintf(stderr, "ERROR: --orbit0-need-odd-w but no legal move is an orbit0 wide quarter turn\n");
        return 0;
    }
    if (orbit1_requirement == PARITY_ODD && !(flippable & 2)) {
        fprintf(stderr, "ERROR: --orbit1-need-odd-w but no legal move is an orbit1 wide quarter turn\n");
        return 0;
    }
    return 1;
}

static move_type parse_move(const char *move_string)
{
    return ida_parse_move(move_string, moves_666, MOVE_COUNT_666);
}

static void prepare_cube(char cube[CUBE_ARRAY_SIZE], const char *kociemba)
{
    init_cube_from_kociemba(cube, kociemba);
    recolor_cube(cube);
}

static struct search_root *read_search_roots(const char *filename, unsigned int *root_count)
{
    FILE *stream;
    char *line = NULL;
    size_t capacity = 0;
    ssize_t length;
    unsigned int allocated = 0;
    unsigned int line_number = 0;
    struct search_root *roots = NULL;

    stream = fopen(filename, "r");
    if (!stream) {
        fprintf(stderr, "ERROR: could not open --kociemba-file %s: %s\n", filename, strerror(errno));
        exit(1);
    }

    while ((length = getline(&line, &capacity, stream)) != -1) {
        unsigned int index;
        unsigned int orbit0;
        unsigned int orbit1;
        char kociemba[CUBE_ARRAY_SIZE];

        line_number++;
        if (length == 0 || line[0] == '\n' || line[0] == '\r') {
            continue;
        }
        if (sscanf(line, "%u,%u,%u,%216[^\r\n]", &index, &orbit0, &orbit1, kociemba) != 4 ||
            strlen(kociemba) != CUBE_ARRAY_SIZE - 1 || orbit0 > PARITY_EVEN || orbit1 > PARITY_EVEN) {
            fprintf(
                stderr,
                "ERROR: invalid --kociemba-file line %u; expected "
                "ROOT_INDEX,ORBIT0_REQUIREMENT,ORBIT1_REQUIREMENT,216-STICKER-STATE\n",
                line_number
            );
            free(line);
            free(roots);
            fclose(stream);
            exit(1);
        }

        if (*root_count == allocated) {
            struct search_root *grown;
            allocated = allocated ? allocated * 2 : 16;
            grown = realloc(roots, allocated * sizeof(*roots));
            if (!grown) {
                fprintf(stderr, "ERROR: could not allocate search roots\n");
                free(line);
                free(roots);
                fclose(stream);
                exit(1);
            }
            roots = grown;
        }

        roots[*root_count].index = index;
        roots[*root_count].input_order = *root_count;
        roots[*root_count].orbit0_requirement = (unsigned char)orbit0;
        roots[*root_count].orbit1_requirement = (unsigned char)orbit1;
        roots[*root_count].initial_cost = UINT8_MAX;
        prepare_cube(roots[*root_count].cube, kociemba);
        (*root_count)++;
    }

    free(line);
    fclose(stream);
    if (!*root_count) {
        fprintf(stderr, "ERROR: --kociemba-file %s contains no roots\n", filename);
        free(roots);
        exit(1);
    }
    return roots;
}

static int compare_search_roots(const void *left_pointer, const void *right_pointer)
{
    const struct search_root *left = left_pointer;
    const struct search_root *right = right_pointer;

    if (left->initial_cost != right->initial_cost) {
        return left->initial_cost < right->initial_cost ? -1 : 1;
    }
    if (left->input_order != right->input_order) {
        return left->input_order < right->input_order ? -1 : 1;
    }
    return 0;
}

static int ida_search(
    struct worker *worker,
    char cube[CUBE_ARRAY_SIZE],
    unsigned char depth,
    unsigned char threshold,
    move_type previous_move,
    unsigned char parity,
    unsigned char pair_cost
)
{
    struct child children[MOVE_COUNT_666];
    unsigned int child_count = 0;
    unsigned char count = legal_move_count[previous_move];
    unsigned char next_depth = depth + 1;
    int last_ply = next_depth == threshold;
    char rotate_tmp[CUBE_ARRAY_SIZE];

    if (have_enough_solutions()) {
        worker->aborted = 1;
        return 0;
    }

    for (unsigned int index = 0; index < count; index++) {
        move_type move = moves_666[legal_move_index[previous_move][index]];
        unsigned char next_parity;
        unsigned char next_pair_cost = pair_cost;
        unsigned char cost;

        if (last_ply && !last_ply_can_be_goal(parity, move)) {
            continue;
        }
        next_parity = parity_after_move(parity, move);
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, move);
        cost = child_cost(cube, next_parity, threshold - next_depth, &next_pair_cost);
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, inverse_move[move]);
        worker->ida_count++;

        if (cost == UINT8_MAX || next_depth + cost > threshold) {
            continue;
        }
        if (!cost) {
            worker->solution[depth] = move;
            worker->solution[next_depth] = MOVE_NONE;
            if (record_solution(worker->solution)) {
                return 1;
            }
            continue;
        }
        children[child_count].move = move;
        children[child_count].parity = next_parity;
        children[child_count].pair_cost = next_pair_cost;
        children[child_count].cost = cost;
        child_count++;
    }

    if (next_depth >= threshold || next_depth >= MAX_IDA_THRESHOLD) {
        worker->solution[depth] = MOVE_NONE;
        return 0;
    }

    for (unsigned int index = 1; index < child_count; index++) {
        struct child pending = children[index];
        unsigned int destination = index;

        while (destination && children[destination - 1].cost > pending.cost) {
            children[destination] = children[destination - 1];
            destination--;
        }
        children[destination] = pending;
    }

    for (unsigned int index = 0; index < child_count; index++) {
        struct child child = children[index];

        worker->solution[depth] = child.move;
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, child.move);
        if (ida_search(worker, cube, next_depth, threshold, child.move, child.parity, child.pair_cost)) {
            return 1;
        }
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, inverse_move[child.move]);
        if (worker->aborted || have_enough_solutions()) {
            return 0;
        }
    }
    worker->solution[depth] = MOVE_NONE;
    return 0;
}

/*
 * Subtree sizes are heavy tailed, so a shallow split leaves one task holding a
 * large share of the search and caps the speedup regardless of thread count.
 * The first plies are expanded level by level, in parallel and with the same
 * pruning as ida_search, until there are SPLIT_TASK_TARGET surviving states or
 * MAX_SPLIT_PREFIX plies; each survivor is then one task, cheapest first.
 */
#define SPLIT_TASK_TARGET 2048

struct frontier_node {
    char cube[CUBE_ARRAY_SIZE];
    move_type moves[MAX_SPLIT_PREFIX];
    move_type previous;
    unsigned char depth;
    unsigned char parity;
    unsigned char pair_cost;
    unsigned char cost;
    uint32_t order;
};

struct frontier_level {
    struct ida_ordered_tasks tasks;
    unsigned char threshold;
    struct frontier_node *nodes;
    size_t count;
    /* Expansion only: the surviving children of nodes[index]. */
    struct frontier_node **children;
    unsigned char *child_count;
    uint64_t explored;
};

static void prepare_worker(struct worker *worker, const struct frontier_node *node, unsigned char threshold)
{
    memset(worker, 0, sizeof(*worker));
    worker->threshold = threshold;
    worker->task_id = NO_TASK;
    memcpy(worker->solution, node->moves, node->depth * sizeof(*node->moves));
    worker->solution[node->depth] = MOVE_NONE;
}

/* One ply of ida_search: record goal children, keep the rest cheapest first. */
static void expand_frontier_node(struct ida_ordered_tasks *tasks, size_t index)
{
    struct frontier_level *level = tasks->context;
    const struct frontier_node *node = &level->nodes[index];
    unsigned char next_depth = node->depth + 1;
    int last_ply = next_depth == level->threshold;
    struct frontier_node *children = malloc(MOVE_COUNT_666 * sizeof(*children));
    struct worker worker;
    char rotate_tmp[CUBE_ARRAY_SIZE];
    unsigned int kept = 0;

    if (!children) {
        fprintf(stderr, "ERROR: could not allocate search tasks\n");
        exit(1);
    }
    prepare_worker(&worker, node, level->threshold);
    for (unsigned int move_index = 0; move_index < legal_move_count[node->previous]; move_index++) {
        move_type move = moves_666[legal_move_index[node->previous][move_index]];
        struct frontier_node *child = &children[kept];
        unsigned char cost;

        if (have_enough_solutions()) {
            break;
        }
        if (last_ply && !last_ply_can_be_goal(node->parity, move)) {
            continue;
        }
        memcpy(child->cube, node->cube, CUBE_ARRAY_SIZE);
        rotate_666_centers(child->cube, rotate_tmp, CUBE_ARRAY_SIZE, move);
        child->parity = parity_after_move(node->parity, move);
        child->pair_cost = node->pair_cost;
        worker.ida_count++;
        cost = child_cost(child->cube, child->parity, level->threshold - next_depth, &child->pair_cost);
        if (cost == UINT8_MAX || next_depth + cost > level->threshold) {
            continue;
        }
        worker.solution[node->depth] = move;
        if (!cost) {
            worker.solution[next_depth] = MOVE_NONE;
            if (record_solution(worker.solution)) {
                ida_stop_all_tasks(tasks);
                break;
            }
            continue;
        }
        memcpy(child->moves, node->moves, node->depth * sizeof(*node->moves));
        child->moves[node->depth] = move;
        child->previous = move;
        child->depth = next_depth;
        child->cost = cost;
        kept++;
    }
    for (unsigned int child = 1; child < kept; child++) {
        struct frontier_node pending = children[child];
        unsigned int destination = child;

        while (destination && children[destination - 1].cost > pending.cost) {
            children[destination] = children[destination - 1];
            destination--;
        }
        children[destination] = pending;
    }
    level->children[index] = children;
    level->child_count[index] = (unsigned char)kept;
    __atomic_fetch_add(&level->explored, worker.ida_count, __ATOMIC_RELAXED);
}

struct lr_child {
    uint64_t cell;
    struct lop_cell_steps steps;
    uint32_t left;
    uint32_t right;
    uint32_t outer;
    move_type move;
    unsigned char parity;
    unsigned char outer_cost;
    unsigned char pair_cost;
    unsigned char cost;
};

/*
 * ida_search for --stage-lr-centers, on the left oblique, right oblique and
 * outer x-center masks instead of the cube. A pair-table read is a cache and
 * TLB miss, so every child's outer x-center cost is checked first, then each
 * step of the survivors' pair cell lookups runs for all of them before the
 * next, so the misses overlap instead of queueing. Children are
 * visited in the same order as ida_search, so both explore the same nodes.
 */
static int ida_search_lr(
    struct worker *worker,
    const uint32_t masks[3],
    unsigned char depth,
    unsigned char threshold,
    move_type previous_move,
    unsigned char parity,
    unsigned char pair_cost
)
{
    struct lr_child children[MOVE_COUNT_666];
    unsigned int count = legal_move_count[previous_move];
    unsigned int candidates = 0;
    unsigned int kept = 0;
    unsigned char next_depth = depth + 1;
    unsigned char budget = threshold - next_depth;

    if (have_enough_solutions()) {
        worker->aborted = 1;
        return 0;
    }
    for (unsigned int index = 0; index < count; index++) {
        move_type move = moves_666[legal_move_index[previous_move][index]];
        unsigned int lop_index = lop_index_of_move[move];
        uint32_t outer;
        unsigned char next_parity;
        unsigned char outer_cost;
        struct lr_child *child;

        if (!budget && !last_ply_can_be_goal(parity, move)) {
            continue;
        }
        worker->ida_count++;
        next_parity = parity_after_move(parity, move);
        outer = lop_apply_chunks(masks[2], lr_outer_x_chunks[lop_index]);
        outer_cost = lr_outer_x_costs[lop_rank(outer)];
        if (apply_multiplier_and_parity_floor(outer_cost, next_parity) > budget) {
            continue;
        }
        child = &children[candidates++];
        child->move = move;
        child->parity = next_parity;
        child->outer = outer;
        child->outer_cost = outer_cost;
        child->left = lop_move(0, lop_index, masks[0]);
        child->right = lop_move(1, lop_index, masks[1]);
    }
    if (budget) {
        for (unsigned int index = 0; index < candidates; index++) {
            lop_cell_step_ranks(&children[index].steps, children[index].left, children[index].right);
        }
        for (unsigned int index = 0; index < candidates; index++) {
            lop_cell_step_row(&children[index].steps, children[index].left, children[index].right);
        }
        for (unsigned int index = 0; index < candidates; index++) {
            children[index].cell = lop_cell_step_cell(&children[index].steps);
            __builtin_prefetch(lr_oblique_pair_data + (children[index].cell >> 2));
        }
    }

    for (unsigned int index = 0; index < candidates; index++) {
        struct lr_child *child = &children[index];
        unsigned char cost;

        /* With no budget left only the goal survives, and the goal needs no table read. */
        if (budget) {
            child->pair_cost = (unsigned char)lop_child_depth(
                pair_cost, lop_value(lr_oblique_pair_data, child->cell), lr_oblique_pair_unseen_cost
            );
        } else {
            child->pair_cost = child->left == LOP_GOAL_MASK && child->right == LOP_GOAL_MASK ? 0 : 1;
        }
        cost = apply_multiplier_and_parity_floor(
            child->pair_cost > child->outer_cost ? child->pair_cost : child->outer_cost, child->parity
        );
        if (cost == UINT8_MAX || cost > budget) {
            continue;
        }
        if (!cost) {
            worker->solution[depth] = child->move;
            worker->solution[next_depth] = MOVE_NONE;
            if (record_solution(worker->solution)) {
                return 1;
            }
            continue;
        }
        child->cost = cost;
        children[kept++] = *child;
    }

    if (next_depth >= threshold || next_depth >= MAX_IDA_THRESHOLD) {
        worker->solution[depth] = MOVE_NONE;
        return 0;
    }

    for (unsigned int index = 1; index < kept; index++) {
        struct lr_child pending = children[index];
        unsigned int destination = index;

        while (destination && children[destination - 1].cost > pending.cost) {
            children[destination] = children[destination - 1];
            destination--;
        }
        children[destination] = pending;
    }

    for (unsigned int index = 0; index < kept; index++) {
        const struct lr_child *child = &children[index];
        uint32_t child_masks[3] = {child->left, child->right, child->outer};

        worker->solution[depth] = child->move;
        if (ida_search_lr(worker, child_masks, next_depth, threshold, child->move, child->parity, child->pair_cost)) {
            return 1;
        }
        if (worker->aborted || have_enough_solutions()) {
            return 0;
        }
    }
    worker->solution[depth] = MOVE_NONE;
    return 0;
}

static void search_frontier_node(struct ida_ordered_tasks *tasks, size_t index)
{
    struct frontier_level *level = tasks->context;
    struct frontier_node *node = &level->nodes[index];
    struct worker worker;
    int found;

    prepare_worker(&worker, node, level->threshold);
    if (stage_lr_centers) {
        uint32_t masks[3];

        lr_center_masks(node->cube, masks);
        found = ida_search_lr(
            &worker, masks, node->depth, level->threshold, node->previous, node->parity, node->pair_cost
        );
    } else {
        found = ida_search(
            &worker, node->cube, node->depth, level->threshold, node->previous, node->parity, node->pair_cost
        );
    }
    if (found || have_enough_solutions()) {
        ida_stop_all_tasks(tasks);
    }
    __atomic_fetch_add(&level->explored, worker.ida_count, __ATOMIC_RELAXED);
}

static int compare_frontier_nodes(const void *left, const void *right)
{
    const struct frontier_node *a = left;
    const struct frontier_node *b = right;

    if (a->cost != b->cost) {
        return a->cost < b->cost ? -1 : 1;
    }
    return a->order < b->order ? -1 : a->order > b->order;
}

static int search_threshold(
    const char cube[CUBE_ARRAY_SIZE],
    unsigned char threshold,
    unsigned int thread_count,
    uint64_t *nodes
)
{
    unsigned char cost = cube_cost(cube, 0);
    struct frontier_level level;

    *nodes = 1;
    atomic_store(&found_solutions, 0);
    if (cost == UINT8_MAX || cost > threshold) {
        return 0;
    }
    if (!cost) {
        best_solution[0] = MOVE_NONE;
        record_solution(best_solution);
        return 1;
    }
    if (!threshold) {
        return 0;
    }

    memset(&level, 0, sizeof(level));
    level.threshold = threshold;
    level.count = 1;
    level.nodes = calloc(1, sizeof(*level.nodes));
    if (!level.nodes) {
        fprintf(stderr, "ERROR: could not allocate search tasks\n");
        exit(1);
    }
    memcpy(level.nodes[0].cube, cube, CUBE_ARRAY_SIZE);
    level.nodes[0].previous = MOVE_NONE;
    level.nodes[0].pair_cost = stage_lr_centers ? heuristic(cube).lr_oblique_pair_cost : 0;
    level.nodes[0].cost = cost;

    for (unsigned char depth = 0;
         depth < MAX_SPLIT_PREFIX && level.count && level.count < SPLIT_TASK_TARGET && depth + 1 < threshold &&
         !have_enough_solutions();
         depth++) {
        struct frontier_node *next;
        size_t next_count = 0;

        level.children = calloc(level.count, sizeof(*level.children));
        level.child_count = calloc(level.count, sizeof(*level.child_count));
        if (!level.children || !level.child_count) {
            fprintf(stderr, "ERROR: could not allocate search tasks\n");
            exit(1);
        }
        level.tasks.task_count = level.count;
        level.tasks.run = expand_frontier_node;
        level.tasks.context = &level;
        ida_run_ordered_tasks(&level.tasks, thread_count);

        for (size_t index = 0; index < level.count; index++) {
            next_count += level.child_count[index];
        }
        next = malloc((next_count ? next_count : 1) * sizeof(*next));
        if (!next) {
            fprintf(stderr, "ERROR: could not allocate search tasks\n");
            exit(1);
        }
        next_count = 0;
        for (size_t index = 0; index < level.count; index++) {
            if (level.children[index]) {
                memcpy(&next[next_count], level.children[index], level.child_count[index] * sizeof(*next));
                next_count += level.child_count[index];
                free(level.children[index]);
            }
        }
        free(level.children);
        free(level.child_count);
        level.children = NULL;
        level.child_count = NULL;
        free(level.nodes);
        level.nodes = next;
        level.count = next_count;
    }

    if (level.count && !have_enough_solutions()) {
        for (size_t index = 0; index < level.count; index++) {
            level.nodes[index].order = (uint32_t)index;
        }
        qsort(level.nodes, level.count, sizeof(*level.nodes), compare_frontier_nodes);
        level.tasks.task_count = level.count;
        level.tasks.run = search_frontier_node;
        level.tasks.context = &level;
        ida_run_ordered_tasks(&level.tasks, thread_count);
    }
    free(level.nodes);
    *nodes += level.explored;
    return atomic_load(&found_solutions) > 0;
}

/*
 * --benchmark attributes per-node time to a stage. Every pass walks the same
 * captured states single threaded, so the difference between two passes is the
 * cost of whatever the later pass added.
 */
static double seconds_since(struct timespec start)
{
    struct timespec now;

    clock_gettime(CLOCK_MONOTONIC, &now);
    return (now.tv_sec - start.tv_sec) + (now.tv_nsec - start.tv_nsec) / 1e9;
}

static void run_benchmark(const char *root, unsigned int count)
{
    char (*states)[CUBE_ARRAY_SIZE] = malloc(CUBE_ARRAY_SIZE * (size_t) count);
    char rotate_tmp[CUBE_ARRAY_SIZE];
    char cube[CUBE_ARRAY_SIZE];
    struct timespec start;
    uint64_t sink = 0;

    if (!states) {
        printf("benchmark: could not allocate %u states\n", count);
        return;
    }

    srandom(20260915);
    memcpy(cube, root, CUBE_ARRAY_SIZE);
    for (unsigned int index = 0; index < count; index++) {
        rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, moves_666[random() % MOVE_COUNT_666]);
        memcpy(states[index], cube, CUBE_ARRAY_SIZE);
    }

    clock_gettime(CLOCK_MONOTONIC, &start);
    for (unsigned int index = 0; index < count; index++) {
        move_type move = moves_666[index % MOVE_COUNT_666];

        rotate_666_centers(states[index], rotate_tmp, CUBE_ARRAY_SIZE, move);
        rotate_666_centers(states[index], rotate_tmp, CUBE_ARRAY_SIZE, inverse_move[move]);
        sink += (unsigned char) states[index][1];
    }
    printf("rotate do+undo           %8.0f ns/op\n", seconds_since(start) * 1e9 / count);

    if (stage_inner_x) {
        unsigned int above = 0;
        unsigned int tight = 0;
        unsigned int ud_mismatch = 0;

        clock_gettime(CLOCK_MONOTONIC, &start);
        for (unsigned int index = 0; index < count; index++) {
            uint32_t masks[3];

            inner_x_masks(states[index], masks);
            for (unsigned int axis = 0; axis < 3; axis++) {
                sink += inner_x_axis_cost(masks, axis);
            }
        }
        printf("masks + three axis costs %8.0f ns/op\n", seconds_since(start) * 1e9 / count);

        clock_gettime(CLOCK_MONOTONIC, &start);
        for (unsigned int index = 0; index < count; index++) {
            sink += all_inner_x_cost(states[index]);
        }
        printf("inner-x cost             %8.0f ns/op\n", seconds_since(start) * 1e9 / count);

        for (unsigned int index = 0; index < count; index++) {
            uint32_t masks[3];
            unsigned char best = 0;
            unsigned char inner;
            uint64_t ud_rank = combination_rank_axis(states[index], all_inner_x_squares, 24, 'U', 'D');

            inner_x_masks(states[index], masks);
            inner = all_inner_x_cost_from_masks(masks);
            ud_mismatch += decode_cost_byte(inner_x_axis_costs[ud_rank]) != inner_x_axis_cost(masks, 0);
            for (unsigned int axis = 0; axis < 3; axis++) {
                unsigned char axis_cost = inner_x_axis_cost(masks, axis);

                best = axis_cost > best ? axis_cost : best;
            }
            above += best > inner;
            tight += best == inner;
        }
        printf(
            "axis bound above exact   %8u of %u (equal %u, UD symmetry mismatches %u)\n", above, count, tight,
            ud_mismatch
        );
    }

    if (stage_lr_centers) {
        unsigned int mismatch = 0;

        clock_gettime(CLOCK_MONOTONIC, &start);
        for (unsigned int index = 0; index < count; index++) {
            uint32_t masks[3];

            lr_center_masks(states[index], masks);
            sink += lop_value(lr_oblique_pair_data, lop_cell(masks[0], masks[1]));
        }
        printf("pair cell lookup         %8.0f ns/op\n", seconds_since(start) * 1e9 / count);

        for (unsigned int index = 0; index < count; index++) {
            uint32_t masks[3];
            unsigned int move = index % LOP_MOVES;
            unsigned int parent;
            uint32_t left;
            uint32_t right;

            lr_center_masks(states[index], masks);
            parent = lop_depth(lr_oblique_pair_data, masks[0], masks[1], lr_oblique_pair_unseen_cost);
            left = lop_move(0, move, masks[0]);
            right = lop_move(1, move, masks[1]);
            mismatch += lop_child_depth(
                            parent, lop_value(lr_oblique_pair_data, lop_cell(left, right)), lr_oblique_pair_unseen_cost
                        ) != lop_depth(lr_oblique_pair_data, left, right, lr_oblique_pair_unseen_cost);
        }
        printf("pair child decode wrong  %8u of %u\n", mismatch, count);
    }

    clock_gettime(CLOCK_MONOTONIC, &start);
    for (unsigned int index = 0; index < count; index++) {
        sink += heuristic(states[index]).cost;
    }
    printf("full heuristic           %8.0f ns/op\n", seconds_since(start) * 1e9 / count);

    printf("checksum %" PRIu64 "\n", sink);
    free(states);
}

static void print_ida_summary(char cube[CUBE_ARRAY_SIZE], const move_type *solution)
{
    char rotate_tmp[CUBE_ARRAY_SIZE];
    unsigned char solution_len = 0;
    unsigned char parity = 0;

    while (solution[solution_len] != MOVE_NONE) {
        solution_len++;
    }
    printf("\n      ");
    if (stage_inner_x) {
        printf(" %4s", "IX");
    } else if (stage_lr_centers) {
        printf(" %4s %4s", "LROB", "OX");
    } else if (stage_lr_inner_x) {
        printf(" %4s", "LRIX");
    } else if (stage_ud_inner_x_pair_lr_obliques) {
        printf(" %4s %4s", "UDIX", "BAR");
        if (ud_inner_x_even_costs) {
            printf(" %4s", "O1");
        }
    } else {
        for (unsigned int index = 0; index < TABLE_COUNT; index++) {
            if (ranked_tables[index].costs) {
                printf(" %4s", ranked_tables[index].label);
            }
        }
    }
    printf("  CTG  TRU  IDX\n      ");
    if (stage_inner_x || stage_lr_inner_x) {
        printf(" ====");
    } else if (stage_lr_centers) {
        printf(" ==== ====");
    } else if (stage_ud_inner_x_pair_lr_obliques) {
        printf(" ==== ====");
        if (ud_inner_x_even_costs) {
            printf(" ====");
        }
    } else {
        for (unsigned int index = 0; index < TABLE_COUNT; index++) {
            if (ranked_tables[index].costs) {
                printf(" ====");
            }
        }
    }
    printf("  ===  ===  ===\n");

    for (unsigned char step = 0; step <= solution_len; step++) {
        struct heuristic_result h = heuristic(cube);

        if (step) {
            printf("%5s ", move2str[solution[step - 1]]);
        } else {
            printf(" INIT ");
        }
        if (stage_inner_x) {
            printf(" %4u", h.all_inner_x_cost);
        } else if (stage_lr_centers) {
            printf(" %4u %4u", h.lr_oblique_pair_cost, h.lr_outer_x_cost);
        } else if (stage_lr_inner_x) {
            printf(" %4u", h.lr_inner_x_cost);
        } else if (stage_ud_inner_x_pair_lr_obliques) {
            printf(" %4u %4u", h.ud_inner_x_cost, h.lr_bar_cost);
            if (ud_inner_x_even_costs) {
                unsigned char orbit_cost = ud_inner_x_orbit1_cost(ud_inner_x_rank(cube), parity);

                printf(" %4u", orbit_cost == UINT8_MAX ? 255 : orbit_cost);
            }
        } else {
            for (unsigned int index = 0; index < TABLE_COUNT; index++) {
                if (ranked_tables[index].costs) {
                    printf(" %4u", h.table_cost[index]);
                }
            }
        }
        printf("  %3u  %3u  %3u\n", cube_cost(cube, parity), solution_len - step, step);
        if (step < solution_len) {
            parity = parity_after_move(parity, solution[step]);
            rotate_666_centers(cube, rotate_tmp, CUBE_ARRAY_SIZE, solution[step]);
        }
    }
    printf("\n");
}

int main(int argc, char **argv)
{
    const char *kociemba = NULL;
    const char *kociemba_filename = NULL;
    const char *apply_move_string = NULL;
    unsigned char min_threshold = UINT8_MAX;
    unsigned char max_threshold = DEFAULT_MAX_IDA_THRESHOLD;
    unsigned int thread_count = 0;
    unsigned int loaded_table_count = 0;
    int print_ranks = 0;
    int print_legal_moves = 0;
    int center_stage_mode;
    unsigned int benchmark_count = 0;
    char cube[CUBE_ARRAY_SIZE];
    char rotate_tmp[CUBE_ARRAY_SIZE];
    struct heuristic_result initial;
    struct search_root *roots = NULL;
    unsigned int root_count = 0;
    unsigned int root_limit = 0;
    struct timeval start;
    uint64_t total_nodes = 0;

    for (int index = 1; index < argc; index++) {
        int matched_table = 0;
        unsigned int orbit_table = 0;

        if (match_pair_orbit_flag(argv[index], "-even-cost", &orbit_table) && index + 1 < argc) {
            pair_even_filename[orbit_table] = argv[++index];
            continue;
        }
        if (match_pair_orbit_flag(argv[index], "-odd-cost", &orbit_table) && index + 1 < argc) {
            pair_odd_filename[orbit_table] = argv[++index];
            continue;
        }

        for (unsigned int table = 0; table < TABLE_COUNT; table++) {
            if (strmatch(argv[index], (char *)ranked_tables[table].flag) && index + 1 < argc) {
                ranked_tables[table].filename = argv[++index];
                matched_table = 1;
                break;
            }
        }
        if (matched_table) {
            continue;
        }

        if (strmatch(argv[index], "--stage-inner-x")) {
            stage_inner_x = 1;
        } else if (strmatch(argv[index], "--all-center-cost") && index + 1 < argc) {
            all_center_filename = argv[++index];
        } else if (strmatch(argv[index], "--all-center-index") && index + 1 < argc) {
            all_center_index_filename = argv[++index];
        } else if (strmatch(argv[index], "--inner-x-axis-cost") && index + 1 < argc) {
            inner_x_axis_filename = argv[++index];
        } else if (strmatch(argv[index], "--stage-lr-centers")) {
            stage_lr_centers = 1;
        } else if (strmatch(argv[index], "--lr-oblique-pair-cost") && index + 1 < argc) {
            lr_oblique_pair_filename = argv[++index];
        } else if (strmatch(argv[index], "--stage-lr-inner-x")) {
            stage_lr_inner_x = 1;
        } else if (strmatch(argv[index], "--stage-ud-inner-x-pair-lr-obliques")) {
            stage_ud_inner_x_pair_lr_obliques = 1;
        } else if (strmatch(argv[index], "--ud-inner-x-cost") && index + 1 < argc) {
            ud_inner_x_filename = argv[++index];
        } else if (strmatch(argv[index], "--ud-inner-x-even-cost") && index + 1 < argc) {
            ud_inner_x_even_filename = argv[++index];
        } else if (strmatch(argv[index], "--ud-inner-x-odd-cost") && index + 1 < argc) {
            ud_inner_x_odd_filename = argv[++index];
        } else if (strmatch(argv[index], "--lr-inner-x-cost") && index + 1 < argc) {
            lr_inner_x_filename = argv[++index];
        } else if (strmatch(argv[index], "--lr-bar-cost") && index + 1 < argc) {
            lr_bar_filename = argv[++index];
        } else if (strmatch(argv[index], "--bar-lookup-stats")) {
            bar_lookup_stats = 1;
        } else if (strmatch(argv[index], "--kociemba") && index + 1 < argc) {
            kociemba = argv[++index];
        } else if (strmatch(argv[index], "--kociemba-file") && index + 1 < argc) {
            kociemba_filename = argv[++index];
        } else if (strmatch(argv[index], "--min-ida-threshold") && index + 1 < argc) {
            min_threshold = (unsigned char)strtoul(argv[++index], NULL, 10);
        } else if (strmatch(argv[index], "--max-ida-threshold") && index + 1 < argc) {
            max_threshold = (unsigned char)strtoul(argv[++index], NULL, 10);
        } else if (strmatch(argv[index], "--threads") && index + 1 < argc) {
            thread_count = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (strmatch(argv[index], "--multiplier") && index + 1 < argc) {
            cost_to_goal_multiplier = atof(argv[++index]);
        } else if (strmatch(argv[index], "--solution-count") && index + 1 < argc) {
            requested_solutions = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (strmatch(argv[index], "--root-cap") && index + 1 < argc) {
            root_limit = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (strmatch(argv[index], "--orbit0-need-odd-w")) {
            orbit0_requirement = PARITY_ODD;
        } else if (strmatch(argv[index], "--orbit0-need-even-w")) {
            orbit0_requirement = PARITY_EVEN;
        } else if (strmatch(argv[index], "--orbit1-need-odd-w")) {
            orbit1_requirement = PARITY_ODD;
        } else if (strmatch(argv[index], "--orbit1-need-even-w")) {
            orbit1_requirement = PARITY_EVEN;
        } else if (strmatch(argv[index], "--apply-move") && index + 1 < argc) {
            apply_move_string = argv[++index];
        } else if (strmatch(argv[index], "--benchmark")) {
            index++;
            benchmark_count = (unsigned int) atoi(argv[index]);
        } else if (strmatch(argv[index], "--print-rank") || strmatch(argv[index], "--print-ranks")) {
            print_ranks = 1;
        } else if (strmatch(argv[index], "--print-legal-moves")) {
            print_legal_moves = 1;
        } else {
            usage(argv[0]);
            return 2;
        }
    }

    if ((!kociemba && !kociemba_filename) || (kociemba && kociemba_filename)) {
        usage(argv[0]);
        return 2;
    }
    if ((all_center_filename || all_center_index_filename || inner_x_axis_filename) && !stage_inner_x) {
        fprintf(
            stderr, "ERROR: --all-center-cost, --all-center-index and --inner-x-axis-cost need --stage-inner-x\n"
        );
        return 2;
    }
    if (lr_oblique_pair_filename && !stage_lr_centers) {
        fprintf(stderr, "ERROR: --lr-oblique-pair-cost is only valid with --stage-lr-centers\n");
        return 2;
    }
    if (lr_bar_filename && !stage_ud_inner_x_pair_lr_obliques) {
        fprintf(stderr, "ERROR: --lr-bar-cost is only valid with --stage-ud-inner-x-pair-lr-obliques\n");
        return 2;
    }
    if (lr_bar_filename && cost_to_goal_multiplier) {
        fprintf(stderr, "ERROR: --lr-bar-cost cannot be combined with --multiplier\n");
        return 2;
    }
    if (kociemba_filename &&
        (apply_move_string || print_ranks || orbit0_requirement != PARITY_ANY ||
         orbit1_requirement != PARITY_ANY)) {
        fprintf(
            stderr,
            "ERROR: --kociemba-file supplies per-root parity and cannot be combined with "
            "--apply-move, --print-ranks, or global parity flags\n"
        );
        return 2;
    }
    center_stage_mode = stage_inner_x + stage_lr_centers + stage_lr_inner_x + stage_ud_inner_x_pair_lr_obliques;
    if (center_stage_mode > 1) {
        fprintf(stderr, "ERROR: select only one center-stage mode\n");
        return 2;
    }
    if ((stage_inner_x && (!all_center_filename || !all_center_index_filename || !inner_x_axis_filename)) ||
        (stage_lr_centers && !lr_oblique_pair_filename) || (stage_lr_inner_x && !lr_inner_x_filename) ||
        (stage_ud_inner_x_pair_lr_obliques && (!ud_inner_x_filename || !lr_bar_filename))) {
        usage(argv[0]);
        return 2;
    }
    if ((ud_inner_x_even_filename == NULL) != (ud_inner_x_odd_filename == NULL) ||
        ((ud_inner_x_even_filename || ud_inner_x_odd_filename) && !stage_ud_inner_x_pair_lr_obliques)) {
        fprintf(
            stderr,
            "ERROR: --ud-inner-x-even-cost and --ud-inner-x-odd-cost must be passed together "
            "with --stage-ud-inner-x-pair-lr-obliques\n"
        );
        return 2;
    }
    {
        int loaded = 0;
        int missing = 0;

        for (unsigned int table = 0; table < TABLE_COUNT; table++) {
            int even_set = pair_even_filename[table] != NULL;
            int odd_set = pair_odd_filename[table] != NULL;

            if (even_set != odd_set) {
                fprintf(stderr, "ERROR: %s even and odd costs must be passed together\n", ranked_tables[table].label);
                return 2;
            }
            if (even_set) {
                loaded++;
            } else if (ranked_tables[table].filename) {
                missing++;
            }
        }
        if (loaded && center_stage_mode) {
            fprintf(stderr, "ERROR: phase-3 orbit0 tables cannot be combined with a center-stage mode\n");
            return 2;
        }
        if (loaded && missing) {
            fprintf(stderr, "ERROR: pass even and odd costs for every phase-3 pair table\n");
            return 2;
        }
    }
    if (center_stage_mode) {
        for (unsigned int table = 0; table < TABLE_COUNT; table++) {
            if (ranked_tables[table].filename) {
                fprintf(stderr, "ERROR: center-stage modes cannot be combined with ranked tables\n");
                return 2;
            }
        }
    } else {
        for (unsigned int table = 0; table < REQUIRED_TABLE_COUNT; table++) {
            if (!ranked_tables[table].filename) {
                usage(argv[0]);
                return 2;
            }
        }
    }
    if (!thread_count) {
        long online = sysconf(_SC_NPROCESSORS_ONLN);
        thread_count = online > 1 ? (unsigned int)online : 1;
    }
    if (thread_count > MAX_THREADS) {
        thread_count = MAX_THREADS;
    }
    if (max_threshold > MAX_IDA_THRESHOLD ||
        (min_threshold != UINT8_MAX && min_threshold > max_threshold)) {
        fprintf(stderr, "ERROR: invalid IDA threshold range\n");
        return 2;
    }
    /*
     * Anything below 1.0 would weaken an already admissible bound, and could
     * round a non-zero cost down to 0 and report an unstaged cube as solved.
     */
    if (cost_to_goal_multiplier && cost_to_goal_multiplier < 1.0) {
        fprintf(stderr, "ERROR: --multiplier must be at least 1.0\n");
        return 2;
    }
    /* Line buffer so threshold progress still appears when stdout is a pipe. */
    setvbuf(stdout, NULL, _IOLBF, 0);
    setlocale(LC_NUMERIC, "");
    init_binom();
    init_move_tables();

    if (kociemba_filename) {
        roots = read_search_roots(kociemba_filename, &root_count);
    } else {
        roots = calloc(1, sizeof(*roots));
        if (!roots) {
            fprintf(stderr, "ERROR: could not allocate search root\n");
            return 1;
        }
        root_count = 1;
        roots[0].index = 0;
        roots[0].input_order = 0;
        roots[0].orbit0_requirement = orbit0_requirement;
        roots[0].orbit1_requirement = orbit1_requirement;
        init_cube_from_kociemba(roots[0].cube, kociemba);
        if (apply_move_string) {
            move_type move = parse_move(apply_move_string);
            if (move == MOVE_NONE) {
                fprintf(stderr, "ERROR: invalid --apply-move %s\n", apply_move_string);
                free(roots);
                return 2;
            }
            rotate_666_centers(roots[0].cube, rotate_tmp, CUBE_ARRAY_SIZE, move);
        }
        recolor_cube(roots[0].cube);
    }

    for (unsigned int root_index = 0; root_index < root_count; root_index++) {
        orbit0_requirement = roots[root_index].orbit0_requirement;
        orbit1_requirement = roots[root_index].orbit1_requirement;
        if (!parity_requirements_are_reachable()) {
            free(roots);
            return 2;
        }
    }

    map_ranked_tables();
    memcpy(cube, roots[0].cube, sizeof(cube));
    orbit0_requirement = roots[0].orbit0_requirement;
    orbit1_requirement = roots[0].orbit1_requirement;
    initial = heuristic(roots[0].cube);

    if (print_legal_moves) {
        printf("LEGAL_MOVES");
        for (unsigned int index = 0; index < legal_move_count[MOVE_NONE]; index++) {
            printf(" %s", move2str[moves_666[legal_move_index[MOVE_NONE][index]]]);
        }
        printf("\n");
    }
    if (benchmark_count) {
        run_benchmark(roots[0].cube, benchmark_count);
        unmap_ranked_tables();
        free(roots);
        return 0;
    }
    if (print_ranks) {
        if (stage_inner_x) {
            uint32_t masks[3] = {0, 0, 0};
            int valid = inner_x_masks(cube, masks);

            printf(
                "ALL_INNER_X_COST %u UD_AXIS %u LR_AXIS %u FB_AXIS %u",
                initial.all_inner_x_cost,
                valid ? inner_x_axis_cost(masks, 0) : UINT8_MAX,
                valid ? inner_x_axis_cost(masks, 1) : UINT8_MAX,
                valid ? inner_x_axis_cost(masks, 2) : UINT8_MAX
            );
        } else if (stage_lr_centers) {
            printf(
                "LR_OBLIQUE_PAIR_COST %u OUTER_X_COST %u", initial.lr_oblique_pair_cost, initial.lr_outer_x_cost
            );
        } else if (stage_lr_inner_x) {
            printf("LR_INNER_X_COST %u", initial.lr_inner_x_cost);
        } else if (stage_ud_inner_x_pair_lr_obliques) {
            printf(
                "UD_INNER_X_COST %u LR_BAR_COST %u LR_BAR_SYMMETRY_OK %u",
                initial.ud_inner_x_cost,
                initial.lr_bar_cost,
                bar_symmetry_is_consistent(bar_key(cube))
            );
            if (ud_inner_x_even_costs) {
                unsigned char orbit_cost = ud_inner_x_orbit1_cost(ud_inner_x_rank(cube), 0);

                printf(" ORBIT1_COST %u", orbit_cost == UINT8_MAX ? 255 : orbit_cost);
            }
        } else {
            printf(
                "OUTER_RANK %" PRIu64 " LEFT_RANK %" PRIu64 " RIGHT_RANK %" PRIu64,
                initial.orbit_rank[ORBIT_OUTER_X],
                initial.orbit_rank[ORBIT_LEFT_OBLIQUE], initial.orbit_rank[ORBIT_RIGHT_OBLIQUE]
            );
            for (unsigned int index = 0; index < TABLE_COUNT; index++) {
                if (!ranked_tables[index].costs) {
                    continue;
                }
                printf(
                    " %s_RANK %" PRIu64 " %s_COST %u",
                    ranked_tables[index].label, initial.table_rank[index],
                    ranked_tables[index].label, initial.table_cost[index]
                );
            }
        }
        printf(" COST %u\n", stage_ud_inner_x_pair_lr_obliques ? cube_cost(cube, 0) : initial.cost);
        unmap_ranked_tables();
        free(roots);
        return initial.cost == UINT8_MAX;
    }

    for (unsigned int root_index = 0; root_index < root_count; root_index++) {
        orbit0_requirement = roots[root_index].orbit0_requirement;
        orbit1_requirement = roots[root_index].orbit1_requirement;
        roots[root_index].initial_cost = cube_cost(roots[root_index].cube, 0);
        if (roots[root_index].initial_cost == UINT8_MAX) {
            fprintf(
                stderr,
                "ERROR: root %u center state is absent from a ranked cost table\n",
                roots[root_index].index
            );
            unmap_ranked_tables();
            free(roots);
            return 1;
        }
    }
    qsort(roots, root_count, sizeof(*roots), compare_search_roots);
    if (root_limit && root_count > root_limit) {
        LOG("keeping %u of %u roots after heuristic ranking\n", root_limit, root_count);
        root_count = root_limit;
    }

    if (min_threshold == UINT8_MAX) {
        min_threshold = roots[0].initial_cost;
        for (unsigned int root_index = 1; root_index < root_count; root_index++) {
            if (roots[root_index].initial_cost < min_threshold) {
                min_threshold = roots[root_index].initial_cost;
            }
        }
    }

    for (unsigned int index = 0; index < TABLE_COUNT; index++) {
        if (ranked_tables[index].costs) {
            loaded_table_count++;
        }
    }
    if (stage_inner_x || stage_lr_centers) {
        loaded_table_count = 2;
    } else if (stage_lr_inner_x || stage_ud_inner_x_pair_lr_obliques) {
        loaded_table_count = ud_inner_x_even_filename ? 3 : 1;
        loaded_table_count += bar_slots ? 1 : 0;
    }
    if (root_count == 1) {
        print_cube(cube, CUBE_SIZE);
    } else {
        LOG("loaded %u starting states from %s\n", root_count, kociemba_filename);
    }
    if (stage_inner_x) {
        LOG("staging all inner x-centers\n");
    } else if (stage_lr_centers) {
        LOG("staging LR obliques and outer x-centers onto L and R\n");
    } else if (stage_lr_inner_x) {
        LOG("staging LR inner x-centers\n");
    } else if (stage_ud_inner_x_pair_lr_obliques) {
        LOG(
            "staging UD inner x-centers while pairing LR obliques anywhere, LR bar table depth %u "
            "(a miss costs %u)%s\n",
            bar_depth,
            bar_miss_cost,
            ud_inner_x_even_costs ? ", orbit1 parity tables" : ""
        );
    }
    LOG("searching with %u threads over %u ranked tables\n", thread_count, loaded_table_count);
    memset(best_solution, 0, sizeof(best_solution));
    gettimeofday(&start, NULL);
    for (unsigned char threshold = min_threshold; threshold <= max_threshold; threshold++) {
        struct timeval threshold_start;
        struct timeval stop;
        uint64_t threshold_nodes = 0;
        float us;
        float nodes_per_us;
        unsigned int nodes_per_sec;
        struct search_root *selected_root = NULL;

        gettimeofday(&threshold_start, NULL);
        for (unsigned int root_index = 0; root_index < root_count; root_index++) {
            uint64_t root_nodes;

            if (roots[root_index].initial_cost > threshold) {
                continue;
            }
            orbit0_requirement = roots[root_index].orbit0_requirement;
            orbit1_requirement = roots[root_index].orbit1_requirement;
            memset(best_solution, 0, sizeof(best_solution));
            if (search_threshold(roots[root_index].cube, threshold, thread_count, &root_nodes)) {
                threshold_nodes += root_nodes;
                selected_root = &roots[root_index];
                break;
            }
            threshold_nodes += root_nodes;
        }
        gettimeofday(&stop, NULL);
        total_nodes += threshold_nodes;

        us = ((stop.tv_sec - threshold_start.tv_sec) * 1000000) +
             ((stop.tv_usec - threshold_start.tv_usec));
        nodes_per_us = us ? threshold_nodes / us : 0;
        nodes_per_sec = nodes_per_us * 1000000;
        LOG("IDA threshold %u, explored %'llu nodes, took %.3fs, %'llu nodes-per-sec\n",
            threshold, (unsigned long long)threshold_nodes, us / 1000000, (unsigned long long)nodes_per_sec);

        if (selected_root) {
            us = ((stop.tv_sec - start.tv_sec) * 1000000) + ((stop.tv_usec - start.tv_usec));
            nodes_per_us = us ? total_nodes / us : 0;
            nodes_per_sec = nodes_per_us * 1000000;
            LOG("IDA found %u solution%s, explored %'llu total nodes, took %.3fs, %'llu nodes-per-sec\n\n",
                atomic_load(&found_solutions),
                atomic_load(&found_solutions) == 1 ? "" : "s",
                (unsigned long long)total_nodes, us / 1000000, (unsigned long long)nodes_per_sec);
            if (kociemba_filename) {
                printf("ROOT_INDEX %u\n", selected_root->index);
            }
            if (requested_solutions == 1) {
                print_moves(best_solution, threshold);
                print_ida_summary(selected_root->cube, best_solution);
                print_cube(selected_root->cube, CUBE_SIZE);
            }
            unmap_ranked_tables();
            free(roots);
            return 0;
        }
    }

    LOG("IDA failed with range %u->%u\n", min_threshold, max_threshold);
    unmap_ranked_tables();
    free(roots);
    return 1;
}
