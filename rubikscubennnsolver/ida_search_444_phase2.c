#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>

#include "ida_search_core.h"

#define CUBE_SIZE 4
#define CUBE_ARRAY_SIZE 97
#define PAIR_COUNT 12
#define EDGE_PAIRING_UNIVERSE UINT64_C(239500800)
#define CENTER_GROUP_SIZE 8
#define CENTER_GROUP_UNIVERSE UINT64_C(70)
#define CENTER_UNIVERSE UINT64_C(343000)
#define DEFAULT_MAX_THRESHOLD 24
#define MAX_THRESHOLD 40
#define PHASE2_EDGE_MAX 12
#define PHASE2_CENTER_MAX 9

/*
 * Combined heuristic matrix rebuilt by utils/build-444-heuristic-matrices.py
 * from 200 random cubes after replacing the LFRB-only graph with the exact
 * all-center table (58,800 reachable states in a 70^3 ranked universe).
 *
 * Temporarily unused: the searcher uses max(edge, center) only. Several cells
 * overestimate remaining length, so this table is not admissible.
 */
static const unsigned char phase2_cost_matrix_444[PHASE2_EDGE_MAX + 1][PHASE2_CENTER_MAX + 1] __attribute__((unused)) = {
    { 0,  1,  2,  3,  4,  5,  6,  7,  8,  9},  // edge cost 0
    { 1,  1,  2,  3,  4,  5,  6,  7,  8,  9},  // edge cost 1
    { 2,  2,  2,  3,  4,  5,  6,  7,  8,  9},  // edge cost 2
    { 3,  3,  3,  3,  4,  5,  6,  7,  8,  9},  // edge cost 3
    { 4,  4,  4,  4,  4,  5,  6,  7,  8,  9},  // edge cost 4
    { 5,  5,  5,  5,  5,  5,  6,  7,  8,  9},  // edge cost 5
    { 6,  6,  6,  6,  6,  6,  6,  7,  8,  9},  // edge cost 6
    { 7,  7,  7,  8,  8,  8,  8,  8, 12, 12},  // edge cost 7
    { 8,  8,  8,  8,  8,  8,  8,  8, 12, 12},  // edge cost 8
    { 9,  9,  9,  9,  9,  9,  9,  9, 12, 12},  // edge cost 9
    {10, 10, 10, 11, 11, 11, 11, 11, 12, 12},  // edge cost 10
    {11, 11, 11, 12, 12, 12, 12, 12, 12, 12},  // edge cost 11
    {12, 12, 13, 14, 14, 14, 14, 14, 14, 14},  // edge cost 12
};

void rotate_444(char *cube, char *cube_tmp, int array_size, move_type move);

/* Must match the dense-edge-pairing-cost-v1 metadata. */
static const unsigned int high_squares[PAIR_COUNT] = {
    15, 9, 2, 8, 95, 89, 82, 88, 24, 25, 56, 57,
};
static const unsigned int low_squares[PAIR_COUNT] = {
    14, 5, 3, 12, 94, 85, 83, 92, 28, 21, 60, 53,
};
static const unsigned int high_partners[PAIR_COUNT] = {
    35, 19, 67, 51, 78, 30, 46, 62, 37, 76, 69, 44,
};
static const unsigned int low_partners[PAIR_COUNT] = {
    34, 18, 66, 50, 79, 31, 47, 63, 41, 72, 73, 40,
};

/* Must match Build444Reduce333Centers ranked_cost_square_groups / dense-multiset-cost-v1. */
static const unsigned int ud_center_squares[CENTER_GROUP_SIZE] = {
    6, 7, 10, 11, 86, 87, 90, 91,
};
static const unsigned int lr_center_squares[CENTER_GROUP_SIZE] = {
    22, 23, 26, 27, 54, 55, 58, 59,
};
static const unsigned int fb_center_squares[CENTER_GROUP_SIZE] = {
    38, 39, 42, 43, 70, 71, 74, 75,
};

static unsigned char *edge_costs;
static int edge_cost_fd = -1;
static unsigned char *center_costs;
static int center_cost_fd = -1;
static unsigned int requested_solutions = 1;
/* --solution-count 0: keep every solution at the first threshold that has one, then stop.
 * --extra-thresholds N: then keep every solution of the next N thresholds as well. */
static int collect_all_solutions;
static unsigned int extra_thresholds;
static unsigned int min_threshold;
static unsigned int max_threshold = DEFAULT_MAX_THRESHOLD;
static int avoid_pll;
static unsigned int thread_count;
static atomic_uint found_solutions;
static atomic_int stop_search;
static pthread_mutex_t solution_lock = PTHREAD_MUTEX_INITIALIZER;
static char summary_root_cube[CUBE_ARRAY_SIZE];

struct worker {
    uint64_t nodes;
    move_type path[MAX_THRESHOLD + 1];
};

static void usage(const char *program)
{
    printf(
        "usage: %s --kociemba STATE --edge-pairing-cost FILE "
        "--center-cost FILE "
        "[--solution-count N, 0 for every solution at the shortest length] "
        "[--extra-thresholds N, with --solution-count 0 also every solution of the next N lengths] "
        "[--min-ida-threshold N] "
        "[--max-ida-threshold N] [--avoid-pll] [--threads N] [--print-rank]\n",
        program
    );
}

static unsigned int edge_id(char first, char second)
{
    unsigned int key;
    if (first > second) {
        char tmp = first;
        first = second;
        second = tmp;
    }
    key = ((unsigned int)(unsigned char)first << 8) | (unsigned char)second;

#define EDGE_KEY(a, b) (((unsigned int)(a) << 8) | (unsigned int)(b))
    switch (key) {
        case EDGE_KEY('B', 'U'): return 0;
        case EDGE_KEY('L', 'U'): return 1;
        case EDGE_KEY('R', 'U'): return 2;
        case EDGE_KEY('F', 'U'): return 3;
        case EDGE_KEY('B', 'L'): return 4;
        case EDGE_KEY('F', 'L'): return 5;
        case EDGE_KEY('B', 'R'): return 6;
        case EDGE_KEY('F', 'R'): return 7;
        case EDGE_KEY('B', 'D'): return 8;
        case EDGE_KEY('D', 'L'): return 9;
        case EDGE_KEY('D', 'R'): return 10;
        case EDGE_KEY('D', 'F'): return 11;
        default: return UINT_MAX;
    }
#undef EDGE_KEY
}

/* edge_id for every pair of sticker characters, 0xff when they are not an edge. */
static unsigned char edge_id_of[128][128];

static void init_edge_ids(void)
{
    for (unsigned int first = 0; first < 128; first++) {
        for (unsigned int second = 0; second < 128; second++) {
            unsigned int id = edge_id((char)first, (char)second);

            edge_id_of[first][second] = id < PAIR_COUNT ? (unsigned char)id : 0xff;
        }
    }
}

static unsigned int cube_edge_id(const char cube[CUBE_ARRAY_SIZE], unsigned int square, unsigned int partner)
{
    return edge_id_of[(unsigned char)cube[square] & 0x7f][(unsigned char)cube[partner] & 0x7f];
}

/* The Lehmer code of the first ten positions; odd permutations are not in the table. */
static uint64_t even_permutation_rank(const unsigned char permutation[PAIR_COUNT])
{
    unsigned int remaining = (1U << PAIR_COUNT) - 1;
    uint64_t rank = 0;
    unsigned int parity = 0;

    for (unsigned int index = 0; index < PAIR_COUNT; index++) {
        unsigned int value = permutation[index];
        unsigned int digit = __builtin_popcount(remaining & ((1U << value) - 1));

        if (!(remaining & (1U << value))) {
            return UINT64_MAX;
        }
        parity ^= digit & 1;
        if (index < PAIR_COUNT - 2) {
            rank = (rank * (PAIR_COUNT - index)) + digit;
        }
        remaining &= ~(1U << value);
    }
    return parity ? UINT64_MAX : rank;
}

static uint64_t edge_pairing_rank(const char cube[CUBE_ARRAY_SIZE])
{
    unsigned char low_position[PAIR_COUNT];
    unsigned char permutation[PAIR_COUNT];

    memset(low_position, 0xff, sizeof(low_position));
    for (unsigned int low = 0; low < PAIR_COUNT; low++) {
        unsigned int id = cube_edge_id(cube, low_squares[low], low_partners[low]);
        if (id >= PAIR_COUNT || low_position[id] != 0xff) {
            return UINT64_MAX;
        }
        low_position[id] = (unsigned char)low;
    }
    for (unsigned int high = 0; high < PAIR_COUNT; high++) {
        unsigned int id = cube_edge_id(cube, high_squares[high], high_partners[high]);
        if (id >= PAIR_COUNT || low_position[id] == 0xff) {
            return UINT64_MAX;
        }
        permutation[high] = low_position[id];
    }
    return even_permutation_rank(permutation);
}

static uint64_t center_rank(const char cube[CUBE_ARRAY_SIZE])
{
    uint64_t ranks[3];

    ranks[0] = ida_combination_rank_pair(
        cube, ud_center_squares, CENTER_GROUP_SIZE, 4, CENTER_GROUP_UNIVERSE, 'D', 'U');
    ranks[1] = ida_combination_rank_pair(
        cube, lr_center_squares, CENTER_GROUP_SIZE, 4, CENTER_GROUP_UNIVERSE, 'L', 'R');
    ranks[2] = ida_combination_rank_pair(
        cube, fb_center_squares, CENTER_GROUP_SIZE, 4, CENTER_GROUP_UNIVERSE, 'B', 'F');
    return ida_mixed_radix_rank(ranks, 3, CENTER_GROUP_UNIVERSE);
}

static unsigned char encoded_cost(const unsigned char *table, uint64_t rank, uint64_t universe)
{
    unsigned char encoded;

    if (rank >= universe) {
        return UINT8_MAX;
    }
    encoded = table[rank];
    if (!encoded) {
        return UINT8_MAX;
    }
    return encoded - 1;
}

static unsigned char heuristic(const char cube[CUBE_ARRAY_SIZE])
{
    unsigned char edge_cost = encoded_cost(edge_costs, edge_pairing_rank(cube), EDGE_PAIRING_UNIVERSE);
    unsigned char centers = encoded_cost(center_costs, center_rank(cube), CENTER_UNIVERSE);

    if (edge_cost == UINT8_MAX || centers == UINT8_MAX) {
        return UINT8_MAX;
    }
    /* Matrix temporarily disabled; max of the two exact tables is admissible. */
    return edge_cost > centers ? edge_cost : centers;
}

static int move_is_allowed(move_type move)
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
        case L:
        case L_PRIME:
        case R:
        case R_PRIME:
            return 0;
        default:
            return 1;
    }
}

static int move_follows(move_type previous, move_type move)
{
    if (previous == MOVE_NONE) {
        return 1;
    }
    return !steps_on_same_face_and_layer(previous, move) &&
           steps_on_same_face_in_order(previous, move) &&
           steps_on_opposite_faces_in_order(previous, move);
}

static void print_solution(const move_type path[MAX_THRESHOLD + 1], unsigned int depth)
{
    printf("SOLUTION (%u steps):", depth);
    for (unsigned int index = 0; index < depth; index++) {
        printf(" %s", move2str[path[index]]);
    }
    printf("\n");
    fflush(stdout);
}

static unsigned int solved_color(unsigned int square)
{
    static const char colors[] = {'U', 'L', 'F', 'R', 'B', 'D'};
    return (unsigned int)colors[(square - 1) / 16];
}

static unsigned int color_bit(char color)
{
    switch (color) {
        case 'U': return 1U << 0;
        case 'L': return 1U << 1;
        case 'F': return 1U << 2;
        case 'R': return 1U << 3;
        case 'B': return 1U << 4;
        case 'D': return 1U << 5;
        default: return 0;
    }
}

static unsigned int corner_id(char first, char second, char third)
{
    return color_bit(first) | color_bit(second) | color_bit(third);
}

static int permutation_is_even(const unsigned int *current, const unsigned int *target, unsigned int count)
{
    unsigned int permutation[PAIR_COUNT];
    unsigned int seen = 0;
    unsigned int parity = 0;

    for (unsigned int position = 0; position < count; position++) {
        unsigned int solved_position = 0;

        while (solved_position < count && target[solved_position] != current[position]) {
            solved_position++;
        }
        if (solved_position == count || (seen & (1U << solved_position))) {
            return 0;
        }
        seen |= 1U << solved_position;
        permutation[position] = solved_position;
    }
    for (unsigned int left = 0; left < count; left++) {
        for (unsigned int right = left + 1; right < count; right++) {
            parity ^= permutation[left] > permutation[right];
        }
    }
    return !parity;
}

static int reduction_has_pll_parity(const char cube[CUBE_ARRAY_SIZE])
{
    static const unsigned int corner_squares[8][3] = {
        {1, 17, 68}, {4, 52, 65}, {13, 20, 33}, {16, 36, 49},
        {81, 32, 45}, {84, 48, 61}, {93, 29, 80}, {96, 64, 77},
    };
    unsigned int current_edges[PAIR_COUNT];
    unsigned int target_edges[PAIR_COUNT];
    unsigned int current_corners[8];
    unsigned int target_corners[8];

    for (unsigned int index = 0; index < PAIR_COUNT; index++) {
        current_edges[index] = edge_id(cube[high_squares[index]], cube[high_partners[index]]);
        target_edges[index] = edge_id(
            (char)solved_color(high_squares[index]),
            (char)solved_color(high_partners[index])
        );
    }
    for (unsigned int index = 0; index < 8; index++) {
        const unsigned int *squares = corner_squares[index];

        current_corners[index] = corner_id(cube[squares[0]], cube[squares[1]], cube[squares[2]]);
        target_corners[index] = corner_id(
            (char)solved_color(squares[0]),
            (char)solved_color(squares[1]),
            (char)solved_color(squares[2])
        );
    }
    return permutation_is_even(current_edges, target_edges, PAIR_COUNT) !=
           permutation_is_even(current_corners, target_corners, 8);
}

static void print_ida_summary(const move_type path[MAX_THRESHOLD + 1], unsigned int length)
{
    char cube[CUBE_ARRAY_SIZE];
    char scratch[CUBE_ARRAY_SIZE];

    memcpy(cube, summary_root_cube, sizeof(cube));
    printf("\n       EDGE  CTR  CTG  TRU  IDX\n");
    printf("       ====  ===  ===  ===  ===\n");
    for (unsigned int step = 0; step <= length; step++) {
        unsigned char edge = encoded_cost(edge_costs, edge_pairing_rank(cube), EDGE_PAIRING_UNIVERSE);
        unsigned char centers = encoded_cost(center_costs, center_rank(cube), CENTER_UNIVERSE);
        if (step) {
            printf("%5s ", move2str[path[step - 1]]);
        } else {
            printf(" INIT ");
        }
        printf(
            " %4u  %3u  %3u  %3u  %3u\n",
            edge,
            centers,
            edge > centers ? edge : centers,
            length - step,
            step
        );
        if (step < length) {
            rotate_444(cube, scratch, CUBE_ARRAY_SIZE, path[step]);
        }
    }
    printf("\n");
}

/*
 * Children are scored in their parent: every child's ranks are computed and its
 * edge table byte prefetched before any table is read, since the 240 MB edge
 * table misses cache on nearly every probe.
 */
struct child {
    char cube[CUBE_ARRAY_SIZE];
    move_type move;
    unsigned char cost;
};

static unsigned int score_children(const char cube[CUBE_ARRAY_SIZE], move_type previous, struct child children[])
{
    uint64_t edge_ranks[MOVE_COUNT_444];
    uint64_t center_ranks[MOVE_COUNT_444];
    char scratch[CUBE_ARRAY_SIZE];
    unsigned int count = 0;

    for (unsigned int index = 0; index < MOVE_COUNT_444; index++) {
        move_type move = moves_444[index];

        if (!move_is_allowed(move) || !move_follows(previous, move)) {
            continue;
        }
        memcpy(children[count].cube, cube, CUBE_ARRAY_SIZE);
        rotate_444(children[count].cube, scratch, CUBE_ARRAY_SIZE, move);
        children[count].move = move;
        edge_ranks[count] = edge_pairing_rank(children[count].cube);
        center_ranks[count] = center_rank(children[count].cube);
        if (edge_ranks[count] < EDGE_PAIRING_UNIVERSE) {
            __builtin_prefetch(&edge_costs[edge_ranks[count]]);
        }
        count++;
    }
    for (unsigned int index = 0; index < count; index++) {
        unsigned char edge = encoded_cost(edge_costs, edge_ranks[index], EDGE_PAIRING_UNIVERSE);
        unsigned char centers = encoded_cost(center_costs, center_ranks[index], CENTER_UNIVERSE);

        children[index].cost = edge == UINT8_MAX || centers == UINT8_MAX ? UINT8_MAX
                               : edge > centers                          ? edge
                                                                         : centers;
    }
    return count;
}

/* 1 when the search should stop. */
static int report_solution(const char cube[CUBE_ARRAY_SIZE], const move_type path[MAX_THRESHOLD + 1], unsigned int depth)
{
    if (avoid_pll && reduction_has_pll_parity(cube)) {
        return 0;
    }
    pthread_mutex_lock(&solution_lock);
    if (!atomic_load_explicit(&stop_search, memory_order_relaxed)) {
        print_solution(path, depth);
        print_ida_summary(path, depth);
        if (atomic_fetch_add_explicit(&found_solutions, 1, memory_order_relaxed) + 1 >= requested_solutions) {
            atomic_store_explicit(&stop_search, 1, memory_order_relaxed);
        }
    }
    pthread_mutex_unlock(&solution_lock);
    return atomic_load_explicit(&stop_search, memory_order_relaxed);
}

enum child_action { CHILD_PRUNED, CHILD_STOP, CHILD_EXPAND };

/*
 * A goal is only accepted at the threshold. A goal above it would have been
 * found at a smaller threshold, so its subtree is skipped.
 */
static enum child_action classify_child(
    struct worker *worker,
    const struct child *child,
    unsigned int next_depth,
    unsigned int threshold)
{
    worker->nodes++;
    if (atomic_load_explicit(&stop_search, memory_order_relaxed)) {
        return CHILD_STOP;
    }
    if (child->cost == UINT8_MAX || next_depth + child->cost > threshold) {
        return CHILD_PRUNED;
    }
    worker->path[next_depth - 1] = child->move;
    if (!child->cost) {
        if (next_depth == threshold && report_solution(child->cube, worker->path, next_depth)) {
            return CHILD_STOP;
        }
        return CHILD_PRUNED;
    }
    return next_depth == threshold ? CHILD_PRUNED : CHILD_EXPAND;
}

static int search(
    struct worker *worker,
    const char cube[CUBE_ARRAY_SIZE],
    unsigned int depth,
    unsigned int threshold,
    move_type previous)
{
    struct child children[MOVE_COUNT_444];
    unsigned int count = score_children(cube, previous, children);

    for (unsigned int index = 0; index < count; index++) {
        switch (classify_child(worker, &children[index], depth + 1, threshold)) {
            case CHILD_STOP:
                return 1;
            case CHILD_EXPAND:
                if (search(worker, children[index].cube, depth + 1, threshold, children[index].move)) {
                    return 1;
                }
                break;
            case CHILD_PRUNED:
                break;
        }
    }
    return 0;
}

static double elapsed_seconds(const struct timeval *start, const struct timeval *end)
{
    return (end->tv_sec - start->tv_sec) + (end->tv_usec - start->tv_usec) / 1000000.0;
}

/*
 * One task per root move left a few heavy subtrees running alone. The first
 * plies are expanded level by level, in parallel and with the same rules as
 * search, until there are SPLIT_TASK_TARGET surviving states or
 * MAX_SPLIT_PREFIX plies; each survivor is then one task, in search order.
 * Sorting the tasks by cost made the first solution arrive later.
 */
#define MAX_SPLIT_PREFIX 3
#define SPLIT_TASK_TARGET 2048

struct frontier_node {
    char cube[CUBE_ARRAY_SIZE];
    move_type path[MAX_SPLIT_PREFIX];
    move_type previous;
    unsigned char depth;
};

struct frontier_level {
    struct ida_ordered_tasks tasks;
    unsigned int threshold;
    struct frontier_node *nodes;
    size_t count;
    /* Expansion only: the surviving children of nodes[index]. */
    struct frontier_node **children;
    unsigned char *child_count;
    uint64_t explored;
};

static void start_task(struct worker *worker, const struct frontier_node *node)
{
    memset(worker, 0, sizeof(*worker));
    memcpy(worker->path, node->path, node->depth * sizeof(*node->path));
}

static void expand_frontier_node(struct ida_ordered_tasks *tasks, size_t index)
{
    struct frontier_level *level = tasks->context;
    const struct frontier_node *node = &level->nodes[index];
    struct child children[MOVE_COUNT_444];
    struct frontier_node *kept = malloc(MOVE_COUNT_444 * sizeof(*kept));
    unsigned int count = score_children(node->cube, node->previous, children);
    unsigned int kept_count = 0;
    struct worker worker;

    if (!kept) {
        fprintf(stderr, "ERROR: could not allocate search tasks\n");
        exit(1);
    }
    start_task(&worker, node);
    for (unsigned int child = 0; child < count; child++) {
        enum child_action action = classify_child(&worker, &children[child], node->depth + 1, level->threshold);

        if (action == CHILD_STOP) {
            ida_stop_all_tasks(tasks);
            break;
        }
        if (action == CHILD_EXPAND) {
            struct frontier_node *next = &kept[kept_count++];

            memcpy(next->cube, children[child].cube, CUBE_ARRAY_SIZE);
            memcpy(next->path, worker.path, (node->depth + 1) * sizeof(*next->path));
            next->previous = children[child].move;
            next->depth = node->depth + 1;
        }
    }
    level->children[index] = kept;
    level->child_count[index] = (unsigned char)kept_count;
    __atomic_fetch_add(&level->explored, worker.nodes, __ATOMIC_RELAXED);
}

static void search_frontier_node(struct ida_ordered_tasks *tasks, size_t index)
{
    struct frontier_level *level = tasks->context;
    const struct frontier_node *node = &level->nodes[index];
    struct worker worker;

    start_task(&worker, node);
    if (search(&worker, node->cube, node->depth, level->threshold, node->previous)) {
        ida_stop_all_tasks(tasks);
    }
    __atomic_fetch_add(&level->explored, worker.nodes, __ATOMIC_RELAXED);
}

static uint64_t search_threshold(
    const char cube[CUBE_ARRAY_SIZE],
    unsigned int threshold)
{
    struct frontier_level level;

    atomic_store(&found_solutions, 0);
    atomic_store(&stop_search, 0);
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

    for (unsigned int depth = 0;
         !depth || (depth < MAX_SPLIT_PREFIX && level.count && level.count < SPLIT_TASK_TARGET &&
                    depth + 1 < threshold && !atomic_load(&stop_search));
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

    if (level.count && !atomic_load(&stop_search)) {
        level.tasks.task_count = level.count;
        level.tasks.run = search_frontier_node;
        level.tasks.context = &level;
        ida_run_ordered_tasks(&level.tasks, thread_count);
    }
    free(level.nodes);
    return 1 + level.explored;
}

static void init_cube(char cube[CUBE_ARRAY_SIZE], const char *kociemba)
{
    ida_init_cube(cube, CUBE_SIZE, kociemba);
}

static void map_cost_file(const char *filename, uint64_t universe, int *fd, unsigned char **costs)
{
    struct mapped_cost_file mapped = ida_map_cost_file(filename, universe);

    *fd = mapped.fd;
    *costs = mapped.costs;
}

int main(int argc, char **argv)
{
    const char *kociemba = NULL;
    const char *cost_filename = NULL;
    const char *center_cost_filename = NULL;
    int print_rank = 0;
    char cube[CUBE_ARRAY_SIZE];

    for (int index = 1; index < argc; index++) {
        if (!strcmp(argv[index], "--kociemba") && index + 1 < argc) {
            kociemba = argv[++index];
        } else if (!strcmp(argv[index], "--edge-pairing-cost") && index + 1 < argc) {
            cost_filename = argv[++index];
        } else if (!strcmp(argv[index], "--center-cost") && index + 1 < argc) {
            center_cost_filename = argv[++index];
        } else if (!strcmp(argv[index], "--solution-count") && index + 1 < argc) {
            requested_solutions = (unsigned int)strtoul(argv[++index], NULL, 10);
            if (!requested_solutions) {
                collect_all_solutions = 1;
                requested_solutions = UINT_MAX;
            }
        } else if (!strcmp(argv[index], "--extra-thresholds") && index + 1 < argc) {
            extra_thresholds = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (!strcmp(argv[index], "--min-ida-threshold") && index + 1 < argc) {
            min_threshold = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (!strcmp(argv[index], "--max-ida-threshold") && index + 1 < argc) {
            max_threshold = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (!strcmp(argv[index], "--avoid-pll")) {
            avoid_pll = 1;
        } else if (!strcmp(argv[index], "--threads") && index + 1 < argc) {
            thread_count = (unsigned int)strtoul(argv[++index], NULL, 10);
        } else if (!strcmp(argv[index], "--print-rank")) {
            print_rank = 1;
        } else if (!strcmp(argv[index], "-h") || !strcmp(argv[index], "--help")) {
            usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "ERROR: invalid argument %s\n", argv[index]);
            usage(argv[0]);
            return 1;
        }
    }
    if (!kociemba || !cost_filename || !center_cost_filename || max_threshold > MAX_THRESHOLD) {
        usage(argv[0]);
        return 1;
    }

    thread_count = ida_thread_count(thread_count);
    init_edge_ids();
    init_cube(cube, kociemba);
    map_cost_file(cost_filename, EDGE_PAIRING_UNIVERSE, &edge_cost_fd, &edge_costs);
    map_cost_file(center_cost_filename, CENTER_UNIVERSE, &center_cost_fd, &center_costs);
    memcpy(summary_root_cube, cube, sizeof(summary_root_cube));
    if (print_rank) {
        printf("EDGE_PAIRING_RANK %" PRIu64 "\n", edge_pairing_rank(cube));
        printf("CENTER_RANK %" PRIu64 "\n", center_rank(cube));
        printf("CENTER_EXACT_COST %u\n", encoded_cost(center_costs, center_rank(cube), CENTER_UNIVERSE));
        printf("HEURISTIC %u\n", heuristic(cube));
    }

    unsigned char initial_cost = heuristic(cube);
    if (initial_cost == UINT8_MAX) {
        fprintf(stderr, "ERROR: cube is outside the phase 2 tables\n");
        return 1;
    }
    fprintf(stderr, "searching with max(edge, center); matrix disabled\n");
    if (!initial_cost) {
        move_type empty[MAX_THRESHOLD + 1] = {MOVE_NONE};
        print_solution(empty, 0);
        found_solutions = 1;
    }
    unsigned int first_threshold = initial_cost > min_threshold ? initial_cost : min_threshold;
    int reached_solution = 0;
    unsigned int extra_left = extra_thresholds;
    for (unsigned int threshold = first_threshold; initial_cost && threshold <= max_threshold; threshold++) {
        if (collect_all_solutions && reached_solution && !extra_left--) {
            break;
        }
        struct timeval start;
        struct timeval end;
        uint64_t nodes;
        double seconds;
        uint64_t nodes_per_sec;

        gettimeofday(&start, NULL);
        nodes = search_threshold(cube, threshold);
        gettimeofday(&end, NULL);
        seconds = elapsed_seconds(&start, &end);
        nodes_per_sec = seconds > 0.0 ? (uint64_t)(nodes / seconds) : 0;
        fprintf(
            stderr,
            "IDA threshold %u, explored %" PRIu64 " nodes, took %.3fs, %" PRIu64 " nodes-per-sec\n",
            threshold,
            nodes,
            seconds,
            nodes_per_sec
        );
        if (atomic_load(&stop_search)) {
            break;
        }
        if (collect_all_solutions && atomic_load(&found_solutions)) {
            reached_solution = 1;
        }
    }

    ida_unmap_cost_file(edge_cost_fd, edge_costs, EDGE_PAIRING_UNIVERSE);
    ida_unmap_cost_file(center_cost_fd, center_costs, CENTER_UNIVERSE);
    return atomic_load(&found_solutions) ? 0 : 1;
}
