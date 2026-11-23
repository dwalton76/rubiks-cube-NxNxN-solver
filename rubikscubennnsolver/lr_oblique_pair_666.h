/*
 * Joint left + right oblique table for 6x6x6 phase 2, which moves the LR
 * obliques and outer x-centers onto L and R with the inner x-centers staged.
 *
 * A state is the pair of 24-bit masks that mark the L/R stickers on the 24
 * left oblique and the 24 right oblique positions (8 of each): C(24,8)^2 =
 * 540,917,591,841 raw states. Phase 2 uses every 6x6x6 move except the 3Xw
 * quarter turns. The 16 symmetries that keep the LR axis map that move set
 * onto itself; the 8 rotations keep each oblique orbit and the 8 mirrors swap
 * the left and right orbits.
 *
 * Indexing: the left mask is reduced to one of the classes under the 8
 * rotations, with the rotation k that sends it to the class representative,
 * and the right mask is rotated by the same k. A fixed mirror turns (left,
 * right) into (mirror right, mirror left), the same state, so only the view
 * whose first mask has the smaller class is stored: row c only holds right
 * masks whose mirror class is at least c. Right masks are numbered in order
 * of mirror class (lop.order), which makes row c the suffix that starts at
 * lop.row_start[c]. A state whose representative has a nontrivial
 * stabilizer, or whose two views tie, has several cells holding the same
 * value, and every writer must write all of them.
 *
 * The file is a LOP_HEADER_BYTES header followed by two bits per cell,
 * depth % 3 + 1, with 0 for unseen. A neighbour's depth differs by at most
 * one, so a searcher that knows the parent's depth reads the child's exactly,
 * and lop_depth walks a state down to the goal to find its depth from scratch.
 *
 * The lookup-tables builder (build-666-lr-oblique-pair.c) and the searcher
 * both include this file, so geometry and indexing cannot drift apart.
 */
#ifndef LR_OBLIQUE_PAIR_666_H
#define LR_OBLIQUE_PAIR_666_H

#include "ida_search_core.h"

#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LOP_POSITIONS 24
#define LOP_SELECTED 8
#define LOP_UNIVERSE UINT64_C(735471)
#define LOP_ROTATIONS 8
#define LOP_KEEPERS 16
#define LOP_MOVES 42
#define LOP_CUBE_ARRAY 217
#define LOP_GOAL_MASK UINT32_C(0x00F0F0)
#define LOP_HEADER_BYTES 4096
#define LOP_MAX_DEPTH 30

static const char LOP_MAGIC[8] = {'L', 'R', 'O', 'P', '6', '6', '6', '1'};

struct lop_header {
    char magic[8];
    uint32_t classes;
    /* Lower bound for an unseen cell: max depth + 1 of a partial build, deepest + 1 of a complete one. */
    uint32_t unseen_cost;
    uint64_t cells;
    uint32_t deepest;
    uint32_t partial;
    uint64_t depth_count[LOP_MAX_DEPTH + 1];
};

/* Faces U, L, F, R, B, D with 36 squares each; index 0 of the cube array is unused. */
static const unsigned int lop_squares[2][LOP_POSITIONS] = {
    {9, 20, 17, 28, 45, 56, 53, 64, 81, 92, 89, 100, 117, 128, 125, 136, 153, 164, 161, 172, 189, 200, 197, 208},
    {10, 14, 23, 27, 46, 50, 59, 63, 82, 86, 95, 99, 118, 122, 131, 135, 154, 158, 167, 171, 190, 194, 203, 207},
};

struct lop_state {
    move_type moves[LOP_MOVES];
    unsigned char dest[2][LOP_MOVES][LOP_POSITIONS];
    uint32_t chunk[2][LOP_MOVES][3][256];
    unsigned char rotation[LOP_ROTATIONS][2][LOP_POSITIONS]; /* rotation 0 is the identity */
    unsigned char mirror[2][LOP_POSITIONS];                  /* orbit o position -> orbit 1 - o position */
    uint32_t rotation_chunk[LOP_ROTATIONS][2][3][256];
    uint32_t mirror_chunk[2][3][256];
    unsigned char compose[LOP_ROTATIONS][LOP_ROTATIONS]; /* compose[a][b] is rotation b, then a */
    uint32_t classes;
    uint32_t *class_of;        /* left rank -> class << 3 | rotation that sends it to the representative */
    uint32_t *mirror_class_of; /* right rank -> class_of entry of the mirrored (left) mask */
    uint32_t *rep_mask;        /* class -> representative left mask */
    unsigned char *stab_count; /* class -> rotations that fix the representative */
    unsigned char (*stab)[LOP_ROTATIONS];
    uint32_t *order;       /* right rank -> position when right masks are sorted by mirror class */
    uint32_t *row_start;   /* class -> first order position whose mirror class is at least the class */
    uint64_t *row_offset;  /* class -> first cell of the row */
    uint64_t cells;
    /* C(24,8) rank split at position 12: low 12 bits, then high 12 bits given how many selected bits remain. */
    uint32_t rank_low[1 << 12];
    uint32_t rank_high[LOP_SELECTED + 1][1 << 12];
};

static struct lop_state lop;

static inline void lop_fail(const char *message)
{
    fprintf(stderr, "ERROR: %s\n", message);
    exit(1);
}

/* Lexicographic C(24,8) rank of an 8-bit mask; lop_init must run first. */
static inline uint32_t lop_rank(uint32_t selected)
{
    uint32_t low = selected & 0xfff;

    return lop.rank_low[low] + lop.rank_high[LOP_SELECTED - __builtin_popcount(low)][selected >> 12];
}

static inline uint32_t lop_rank_span(uint32_t bits, unsigned int first, unsigned int remaining)
{
    uint64_t rank = 0;

    for (unsigned int offset = 0; offset < 12; offset++) {
        if (bits & (UINT32_C(1) << offset)) {
            remaining -= remaining ? 1 : 0;
        } else if (remaining) {
            rank += binom[LOP_POSITIONS - (first + offset) - 1][remaining - 1];
        }
    }
    return (uint32_t)rank;
}

static inline uint32_t lop_unrank(uint32_t rank_in)
{
    uint64_t rank = rank_in;
    uint32_t mask = 0;
    unsigned int remaining = LOP_SELECTED;

    for (unsigned int position = 0; position < LOP_POSITIONS && remaining; position++) {
        uint64_t selected_prefix = binom[LOP_POSITIONS - position - 1][remaining - 1];

        if (rank < selected_prefix) {
            mask |= UINT32_C(1) << position;
            remaining--;
        } else {
            rank -= selected_prefix;
        }
    }
    return mask;
}

static inline uint32_t lop_apply_chunks(uint32_t mask, const uint32_t chunks[3][256])
{
    return chunks[0][mask & 0xff] | chunks[1][(mask >> 8) & 0xff] | chunks[2][(mask >> 16) & 0xff];
}

static inline uint32_t lop_move(unsigned int orbit, unsigned int move_index, uint32_t mask)
{
    return lop_apply_chunks(mask, lop.chunk[orbit][move_index]);
}

static inline uint32_t lop_rotate(unsigned int rotation, unsigned int orbit, uint32_t mask)
{
    return lop_apply_chunks(mask, lop.rotation_chunk[rotation][orbit]);
}

/* The mirror image of an orbit-o mask, which is an orbit 1 - o mask. */
static inline uint32_t lop_mirror(unsigned int orbit, uint32_t mask)
{
    return lop_apply_chunks(mask, lop.mirror_chunk[orbit]);
}

static inline uint64_t lop_row_cell(uint32_t class_id, uint32_t right_mask)
{
    return lop.row_offset[class_id] + lop.order[lop_rank(right_mask)] - lop.row_start[class_id];
}

/* The cell a searcher reads for (left, right). */
static inline uint64_t lop_cell(uint32_t left, uint32_t right)
{
    uint32_t left_entry = lop.class_of[lop_rank(left)];
    uint32_t mirror_entry = lop.mirror_class_of[lop_rank(right)];

    if ((left_entry >> 3) <= (mirror_entry >> 3)) {
        return lop_row_cell(left_entry >> 3, lop_rotate(left_entry & 7, 1, right));
    }
    return lop_row_cell(mirror_entry >> 3, lop_rotate(mirror_entry & 7, 1, lop_mirror(0, left)));
}

/*
 * lop_cell in three steps, each prefetching what the next one reads, so a
 * caller can run one step for many cells before starting the next and the
 * cache misses overlap.
 */
struct lop_cell_steps {
    uint32_t left_rank;
    uint32_t right_rank;
    uint32_t row;
};

static inline void lop_cell_step_ranks(struct lop_cell_steps *steps, uint32_t left, uint32_t right)
{
    steps->left_rank = lop_rank(left);
    steps->right_rank = lop_rank(right);
    __builtin_prefetch(&lop.class_of[steps->left_rank]);
    __builtin_prefetch(&lop.mirror_class_of[steps->right_rank]);
}

static inline void lop_cell_step_row(struct lop_cell_steps *steps, uint32_t left, uint32_t right)
{
    uint32_t left_entry = lop.class_of[steps->left_rank];
    uint32_t mirror_entry = lop.mirror_class_of[steps->right_rank];

    if ((left_entry >> 3) <= (mirror_entry >> 3)) {
        steps->row = left_entry >> 3;
        steps->right_rank = lop_rank(lop_rotate(left_entry & 7, 1, right));
    } else {
        steps->row = mirror_entry >> 3;
        steps->right_rank = lop_rank(lop_rotate(mirror_entry & 7, 1, lop_mirror(0, left)));
    }
    __builtin_prefetch(&lop.order[steps->right_rank]);
    __builtin_prefetch(&lop.row_offset[steps->row]);
    __builtin_prefetch(&lop.row_start[steps->row]);
}

static inline uint64_t lop_cell_step_cell(const struct lop_cell_steps *steps)
{
    return lop.row_offset[steps->row] + lop.order[steps->right_rank] - lop.row_start[steps->row];
}

static inline uint64_t lop_packed_bytes(void)
{
    return LOP_HEADER_BYTES + (lop.cells + 3) / 4;
}

/* data is the packed area after the header: cell i is bits 2(i % 4) of byte i / 4. */
static inline unsigned int lop_value(const unsigned char *data, uint64_t cell)
{
    return (data[cell >> 2] >> (2 * (cell & 3))) & 3;
}

/* Depth of a child from its parent's depth, which differs by at most one. */
static inline unsigned int lop_child_depth(unsigned int parent, unsigned int value, unsigned int unseen_cost)
{
    unsigned int mod = value - 1;

    if (!value) {
        return unseen_cost;
    }
    if (parent >= unseen_cost) {
        /* Only a partial table: an unseen parent with a seen child sits on the boundary. */
        return unseen_cost - 1;
    }
    if (parent % 3 == mod) {
        return parent;
    }
    return (parent + 1) % 3 == mod ? parent + 1 : parent - 1;
}

/*
 * Depth of (left, right) from scratch: every step moves to the neighbour one
 * ply closer, whose value is the only one that encodes depth - 1. Returns
 * UINT8_MAX when no such neighbour exists, which only a damaged table allows.
 */
static inline unsigned int lop_depth(const unsigned char *data, uint32_t left, uint32_t right, unsigned int unseen_cost)
{
    unsigned int value = lop_value(data, lop_cell(left, right));
    unsigned int steps = 0;

    if (!value) {
        return unseen_cost;
    }
    while (left != LOP_GOAL_MASK || right != LOP_GOAL_MASK) {
        unsigned int closer = (value + 1) % 3 + 1;
        int found = 0;

        for (unsigned int move = 0; move < LOP_MOVES && !found; move++) {
            uint32_t next_left = lop_move(0, move, left);
            uint32_t next_right = lop_move(1, move, right);

            if (lop_value(data, lop_cell(next_left, next_right)) == closer) {
                left = next_left;
                right = next_right;
                value = closer;
                found = 1;
            }
        }
        if (!found || ++steps > LOP_MAX_DEPTH) {
            return UINT8_MAX;
        }
    }
    return value == 1 ? steps : UINT8_MAX;
}

static inline void lop_square_coordinate(unsigned int square, int position[3])
{
    static const int coordinate[6] = {-5, -3, -1, 1, 3, 5};
    unsigned int face = (square - 1) / 36;
    unsigned int offset = (square - 1) % 36;
    int row = (int)(offset / 6);
    int col = (int)(offset % 6);

    switch (face) {
    case 0: position[0] = coordinate[col]; position[1] = 6; position[2] = coordinate[row]; break;
    case 1: position[0] = -6; position[1] = -coordinate[row]; position[2] = coordinate[col]; break;
    case 2: position[0] = coordinate[col]; position[1] = -coordinate[row]; position[2] = 6; break;
    case 3: position[0] = 6; position[1] = -coordinate[row]; position[2] = -coordinate[col]; break;
    case 4: position[0] = -coordinate[col]; position[1] = -coordinate[row]; position[2] = -6; break;
    default: position[0] = coordinate[col]; position[1] = -6; position[2] = -coordinate[row]; break;
    }
}

static inline int lop_move_is_allowed(move_type move)
{
    switch (move) {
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
        return 0;
    default:
        return 1;
    }
}

/* dest[move][source position] = position that sticker lands on, for a 24-square orbit. */
static inline void lop_init_destinations(
    const unsigned int squares[LOP_POSITIONS],
    unsigned char dest[LOP_MOVES][LOP_POSITIONS]
)
{
    char marker[LOP_CUBE_ARRAY];
    char scratch[LOP_CUBE_ARRAY];
    int square_to_position[LOP_CUBE_ARRAY];

    for (unsigned int square = 0; square < LOP_CUBE_ARRAY; square++) {
        marker[square] = (char)square;
        square_to_position[square] = -1;
    }
    for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
        square_to_position[squares[position]] = (int)position;
    }
    for (unsigned int move_index = 0; move_index < LOP_MOVES; move_index++) {
        char moved[LOP_CUBE_ARRAY];

        memcpy(moved, marker, sizeof(moved));
        rotate_666_centers(moved, scratch, LOP_CUBE_ARRAY, lop.moves[move_index]);
        for (unsigned int destination = 0; destination < LOP_POSITIONS; destination++) {
            unsigned int source_square = (unsigned char)moved[squares[destination]];
            int source = source_square < LOP_CUBE_ARRAY ? square_to_position[source_square] : -1;

            if (source < 0) {
                lop_fail("a 6x6x6 center orbit is not closed under a phase-2 move");
            }
            dest[move_index][source] = (unsigned char)destination;
        }
    }
}

static inline void lop_init_chunk(const unsigned char permutation[LOP_POSITIONS], uint32_t chunks[3][256])
{
    for (unsigned int chunk = 0; chunk < 3; chunk++) {
        for (unsigned int value = 0; value < 256; value++) {
            uint32_t transformed = 0;

            for (unsigned int bit = 0; bit < 8; bit++) {
                if (value & (1U << bit)) {
                    transformed |= UINT32_C(1) << permutation[chunk * 8 + bit];
                }
            }
            chunks[chunk][value] = transformed;
        }
    }
}

/*
 * The 16 LR-axis keepers fix the x axis up to sign and either keep or swap y
 * and z. Each one maps the 48 oblique squares onto themselves; image[k][p]
 * is the destination of position p, where positions 24..47 are the right
 * orbit. Determinant +1 is a rotation.
 */
static inline void lop_init_symmetries(void)
{
    int coords[2 * LOP_POSITIONS][3];
    unsigned int rotations = 0;
    int have_mirror = 0;

    for (unsigned int position = 0; position < 2 * LOP_POSITIONS; position++) {
        lop_square_coordinate(lop_squares[position / LOP_POSITIONS][position % LOP_POSITIONS], coords[position]);
    }
    for (unsigned int keeper = 0; keeper < LOP_KEEPERS; keeper++) {
        unsigned int swap = keeper >> 3;
        int sign[3];
        unsigned char image[2 * LOP_POSITIONS];
        int determinant;

        for (unsigned int axis = 0; axis < 3; axis++) {
            sign[axis] = (keeper & (1U << axis)) ? -1 : 1;
        }
        determinant = sign[0] * sign[1] * sign[2] * (swap ? -1 : 1);
        for (unsigned int source = 0; source < 2 * LOP_POSITIONS; source++) {
            int target[3];
            unsigned int destination = 2 * LOP_POSITIONS;

            target[0] = sign[0] * coords[source][0];
            target[1] = sign[1] * coords[source][swap ? 2 : 1];
            target[2] = sign[2] * coords[source][swap ? 1 : 2];
            for (unsigned int candidate = 0; candidate < 2 * LOP_POSITIONS; candidate++) {
                if (coords[candidate][0] == target[0] && coords[candidate][1] == target[1] &&
                    coords[candidate][2] == target[2]) {
                    destination = candidate;
                    break;
                }
            }
            if (destination == 2 * LOP_POSITIONS) {
                lop_fail("an LR-axis symmetry leaves the oblique squares");
            }
            if ((source < LOP_POSITIONS) != (destination < LOP_POSITIONS) ? determinant > 0 : determinant < 0) {
                lop_fail("rotations must keep each oblique orbit and mirrors must swap them");
            }
            image[source] = (unsigned char)destination;
        }
        if (determinant > 0) {
            for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
                lop.rotation[rotations][0][position] = image[position];
                lop.rotation[rotations][1][position] = (unsigned char)(image[LOP_POSITIONS + position] - LOP_POSITIONS);
            }
            rotations++;
        } else if (!have_mirror) {
            for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
                lop.mirror[0][position] = (unsigned char)(image[position] - LOP_POSITIONS);
                lop.mirror[1][position] = image[LOP_POSITIONS + position];
            }
            have_mirror = 1;
        }
    }
    if (rotations != LOP_ROTATIONS || !have_mirror) {
        lop_fail("expected 8 LR-axis rotations and 8 mirrors");
    }
    for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
        if (lop.rotation[0][0][position] != position || lop.rotation[0][1][position] != position) {
            lop_fail("rotation 0 must be the identity");
        }
    }
    for (unsigned int first = 0; first < LOP_ROTATIONS; first++) {
        for (unsigned int second = 0; second < LOP_ROTATIONS; second++) {
            int found = 0;

            for (unsigned int product = 0; product < LOP_ROTATIONS && !found; product++) {
                found = 1;
                for (unsigned int orbit = 0; orbit < 2 && found; orbit++) {
                    for (unsigned int position = 0; position < LOP_POSITIONS && found; position++) {
                        found = lop.rotation[first][orbit][lop.rotation[second][orbit][position]] ==
                                lop.rotation[product][orbit][position];
                    }
                }
                if (found) {
                    lop.compose[first][second] = (unsigned char)product;
                }
            }
            if (!found) {
                lop_fail("the LR-axis rotations are not closed under composition");
            }
        }
    }
    for (unsigned int rotation = 0; rotation < LOP_ROTATIONS; rotation++) {
        for (unsigned int orbit = 0; orbit < 2; orbit++) {
            lop_init_chunk(lop.rotation[rotation][orbit], lop.rotation_chunk[rotation][orbit]);
        }
    }
    lop_init_chunk(lop.mirror[0], lop.mirror_chunk[0]);
    lop_init_chunk(lop.mirror[1], lop.mirror_chunk[1]);
}

/* Each rotation and the mirror must carry every phase-2 move onto a phase-2 move. */
static inline void lop_check_conjugation(void)
{
    for (unsigned int symmetry = 0; symmetry <= LOP_ROTATIONS; symmetry++) {
        for (unsigned int move = 0; move < LOP_MOVES; move++) {
            int found = 0;

            for (unsigned int candidate = 0; candidate < LOP_MOVES && !found; candidate++) {
                found = 1;
                for (unsigned int orbit = 0; orbit < 2 && found; orbit++) {
                    for (unsigned int source = 0; source < LOP_POSITIONS && found; source++) {
                        if (symmetry < LOP_ROTATIONS) {
                            const unsigned char *map = lop.rotation[symmetry][orbit];

                            found = map[lop.dest[orbit][move][source]] == lop.dest[orbit][candidate][map[source]];
                        } else {
                            const unsigned char *map = lop.mirror[orbit];

                            found = map[lop.dest[orbit][move][source]] == lop.dest[1 - orbit][candidate][map[source]];
                        }
                    }
                }
            }
            if (!found) {
                lop_fail("6x6x6 phase-2 moves do not match the LR-axis symmetry geometry");
            }
        }
    }
}

static inline void lop_init_rank(void)
{
    for (uint32_t bits = 0; bits < (1 << 12); bits++) {
        lop.rank_low[bits] = lop_rank_span(bits, 0, LOP_SELECTED);
        for (unsigned int remaining = 0; remaining <= LOP_SELECTED; remaining++) {
            lop.rank_high[remaining][bits] = lop_rank_span(bits, 12, remaining);
        }
    }
    for (uint32_t rank = 0; rank < LOP_UNIVERSE; rank++) {
        if (lop_rank(lop_unrank(rank)) != rank) {
            lop_fail("split C(24,8) rank disagrees with unrank");
        }
    }
}

static inline void lop_init_classes(void)
{
    uint32_t *class_by_rank = malloc((size_t)LOP_UNIVERSE * sizeof(*class_by_rank));
    uint32_t class_total = 0;

    lop.class_of = malloc((size_t)LOP_UNIVERSE * sizeof(*lop.class_of));
    if (!class_by_rank || !lop.class_of) {
        lop_fail("out of memory");
    }
    for (uint32_t rank = 0; rank < LOP_UNIVERSE; rank++) {
        uint32_t mask = lop_unrank(rank);
        int is_canonical = 1;

        for (unsigned int rotation = 1; rotation < LOP_ROTATIONS && is_canonical; rotation++) {
            is_canonical = lop_rotate(rotation, 0, mask) >= mask;
        }
        class_by_rank[rank] = is_canonical ? class_total++ : UINT32_MAX;
    }
    lop.classes = class_total;
    lop.rep_mask = malloc((size_t)class_total * sizeof(*lop.rep_mask));
    lop.stab_count = calloc(class_total, sizeof(*lop.stab_count));
    lop.stab = calloc(class_total, sizeof(*lop.stab));
    if (!lop.rep_mask || !lop.stab_count || !lop.stab) {
        lop_fail("out of memory");
    }
    for (uint32_t rank = 0; rank < LOP_UNIVERSE; rank++) {
        uint32_t mask = lop_unrank(rank);
        uint32_t canonical = mask;
        unsigned int canonical_rotation = 0;

        for (unsigned int rotation = 1; rotation < LOP_ROTATIONS; rotation++) {
            uint32_t image = lop_rotate(rotation, 0, mask);

            if (image < canonical) {
                canonical = image;
                canonical_rotation = rotation;
            }
        }
        if (canonical == mask) {
            uint32_t class_id = class_by_rank[rank];

            lop.rep_mask[class_id] = mask;
            for (unsigned int rotation = 0; rotation < LOP_ROTATIONS; rotation++) {
                if (lop_rotate(rotation, 0, mask) == mask) {
                    lop.stab[class_id][lop.stab_count[class_id]++] = (unsigned char)rotation;
                }
            }
            lop.class_of[rank] = class_id << 3;
        } else {
            lop.class_of[rank] = (class_by_rank[lop_rank(canonical)] << 3) | canonical_rotation;
        }
    }
    free(class_by_rank);
}

static inline void lop_init_rows(void)
{
    uint32_t *next = calloc(lop.classes + 1, sizeof(*next));

    lop.mirror_class_of = malloc((size_t)LOP_UNIVERSE * sizeof(*lop.mirror_class_of));
    lop.order = malloc((size_t)LOP_UNIVERSE * sizeof(*lop.order));
    lop.row_start = calloc(lop.classes + 1, sizeof(*lop.row_start));
    lop.row_offset = malloc((size_t)(lop.classes + 1) * sizeof(*lop.row_offset));
    if (!next || !lop.mirror_class_of || !lop.order || !lop.row_start || !lop.row_offset) {
        lop_fail("out of memory");
    }
    for (uint32_t rank = 0; rank < LOP_UNIVERSE; rank++) {
        lop.mirror_class_of[rank] = lop.class_of[lop_rank(lop_mirror(1, lop_unrank(rank)))];
        lop.row_start[(lop.mirror_class_of[rank] >> 3) + 1]++;
    }
    for (uint32_t class_id = 0; class_id < lop.classes; class_id++) {
        lop.row_start[class_id + 1] += lop.row_start[class_id];
    }
    memcpy(next, lop.row_start, (lop.classes + 1) * sizeof(*next));
    for (uint32_t rank = 0; rank < LOP_UNIVERSE; rank++) {
        lop.order[rank] = next[lop.mirror_class_of[rank] >> 3]++;
    }
    lop.row_offset[0] = 0;
    for (uint32_t class_id = 0; class_id < lop.classes; class_id++) {
        lop.row_offset[class_id + 1] = lop.row_offset[class_id] + (LOP_UNIVERSE - lop.row_start[class_id]);
    }
    lop.cells = lop.row_offset[lop.classes];
    free(next);
}

static inline void lop_init(void)
{
    unsigned int move_count = 0;

    init_binom();
    for (unsigned int index = 0; index < MOVE_COUNT_666; index++) {
        if (lop_move_is_allowed(moves_666[index])) {
            if (move_count == LOP_MOVES) {
                lop_fail("more phase-2 moves than LOP_MOVES");
            }
            lop.moves[move_count++] = moves_666[index];
        }
    }
    if (move_count != LOP_MOVES) {
        lop_fail("fewer phase-2 moves than LOP_MOVES");
    }
    lop_init_rank();
    for (unsigned int orbit = 0; orbit < 2; orbit++) {
        lop_init_destinations(lop_squares[orbit], lop.dest[orbit]);
        for (unsigned int move = 0; move < LOP_MOVES; move++) {
            lop_init_chunk(lop.dest[orbit][move], lop.chunk[orbit][move]);
        }
    }
    lop_init_symmetries();
    lop_check_conjugation();
    for (unsigned int orbit = 0; orbit < 2; orbit++) {
        uint32_t goal = 0;

        for (unsigned int position = 0; position < LOP_POSITIONS; position++) {
            unsigned int face = (lop_squares[orbit][position] - 1) / 36;

            goal |= (face == 1 || face == 3) ? UINT32_C(1) << position : 0;
        }
        if (goal != LOP_GOAL_MASK || lop_mirror(orbit, goal) != LOP_GOAL_MASK) {
            lop_fail("LOP_GOAL_MASK does not mark the L and R faces");
        }
    }
    lop_init_classes();
    lop_init_rows();
}

#endif
