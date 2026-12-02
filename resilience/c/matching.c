#include "internal.h"

void invert_matrix(int *matrix, size_t n) {
    if (!matrix || !matrix_shape(n)) { errno = EINVAL; return; }
    int *tmp = array_alloc(n, sizeof *tmp);
    if (!tmp) return;
    for (size_t i = 0; i < n; ++i) {
        int *r = matrix + i * n;
        for (size_t j = 0; j < n; ++j) tmp[r[j]] = (int)j;
        memcpy(r, tmp, n * sizeof *tmp);
    }
    free(tmp);
}

/* A new round starts with all men free. A woman's incumbent from an earlier
   round sets her rejection threshold but is not engaged in the new round. */
static int proposal_round(RankingListMatrix men, PositionMapMatrix women, int round,
                          int *next, int *holder, int *engaged, int *partner_rank) {
    const int n = (int)men.n;
    for (int start = n - 1; start >= 0; --start) {
        int m = start;
        for (;;) {
            if (next[m] == n) return 0;
            int rank = next[m]++;
            int w = row(men.data, men.n, m)[rank];
            int prev = holder[w];
            const int *pos = row(women.data, women.n, w);
            if (prev >= 0 && pos[m] >= pos[prev]) continue;
            holder[w] = m;
            if (partner_rank) partner_rank[m] = rank;
            if (engaged[w] != round) { engaged[w] = round; break; }
            m = prev;
        }
    }
    return 1;
}

static int match_rounds(RankingListMatrix men, PositionMapMatrix women,
                        int *holder, int *partner_rank) {
    size_t n = men.n;
    int *next = array_zero(n, sizeof *next);
    int *engaged = array_zero(n, sizeof *engaged);
    int rounds = 0;
    if (!next || !engaged) { rounds = RES_NOMEM; goto done; }
    for (size_t w = 0; w < n; ++w) holder[w] = -1;
    while ((size_t)rounds < n &&
           proposal_round(men, women, rounds + 1, next, holder, engaged, partner_rank)) {
        ++rounds;
        if (partner_rank) break;
    }
done:
    free(next);
    free(engaged);
    return rounds;
}

int resilience_via_packing(RankingListMatrix men, PositionMapMatrix women) {
    if (!valid_profile(men, women)) return RES_INVALID;
    int *holder = array_alloc(men.n, sizeof *holder);
    if (!holder) return RES_NOMEM;
    int count = match_rounds(men, women, holder, NULL);
    free(holder);
    return count;
}

typedef struct { int man, woman, rotation, next; } Event;
typedef struct {
    Event *events;
    StablePair *plain_pairs;
    int pairs_only;
    size_t length, capacity;
    int rotations; /* includes source and sink after enumeration */
} History;

static int record_pair(History *h, int *last, int m, int w, int rotation) {
    if (h->length >= INT_MAX) { errno = EOVERFLOW; return 0; }
    if (h->pairs_only) {
        void *buf = h->plain_pairs;
        if (!reserve_array(&buf, &h->capacity, h->length + 1, sizeof(StablePair))) return 0;
        h->plain_pairs = buf;
        h->plain_pairs[h->length++] = (StablePair){m, w, 0};
        return 1;
    }
    void *buf = h->events;
    if (!reserve_array(&buf, &h->capacity, h->length + 1, sizeof(Event))) return 0;
    h->events = buf;
    int index = (int)h->length++;
    h->events[index] = (Event){m, w, rotation, -1};
    if (last) {
        if (last[m] >= 0) h->events[last[m]].next = index;
        last[m] = index;
    }
    return 1;
}

/* Follow successors of men on a single explicit stack. Rejections stay valid
   as women's partners improve. Recheck a prefix's candidate after each cycle. */
static int enumerate(RankingListMatrix men, PositionMapMatrix women, History *h, int track_next) {
    const int n = (int)men.n;
    int *holder = array_alloc(n, sizeof(int)), *cursor = array_alloc(n, sizeof(int));
    int *stack = array_alloc(n, sizeof(int)), *depth = array_alloc(n, sizeof(int));
    int *last = track_next ? array_alloc(n, sizeof(int)) : NULL;
    int ok = 0;
    if (!holder || !cursor || !stack || !depth || (track_next && !last)) goto done;
    if (match_rounds(men, women, holder, cursor) != 1) goto done;
    for (int m = 0; m < n; ++m) {
        depth[m] = -1;
        if (last) last[m] = -1;
        int w = row(men.data, men.n, m)[cursor[m]++];
        if (!record_pair(h, last, m, w, 0)) goto done;
    }
    int rotation = 0;
    for (int start = 0; start < n; ++start) {
        if (depth[start] == -2) continue; /* certified dead end */
        int len = 1;
        stack[0] = start;
        depth[start] = 0;
        while (len) {
            int m = stack[len - 1];
            const int *rank = row(men.data, men.n, m);
            int w = -1;
            while (cursor[m] < n) {
                w = rank[cursor[m]];
                const int *pos = row(women.data, women.n, w);
                if (pos[m] < pos[holder[w]]) break;
                ++cursor[m];
            }
            if (cursor[m] == n || depth[holder[w]] == -2) {
                while (len) depth[stack[--len]] = -2;
                break;
            }
            int successor = holder[w];
            int cycle_start = depth[successor];
            if (cycle_start == -1) {
                stack[len] = successor;
                depth[successor] = len++;
                continue;
            }
            if (rotation >= INT_MAX - 2) { errno = EOVERFLOW; goto done; }
            ++rotation;
            for (int i = cycle_start; i < len; ++i) {
                int man = stack[i];
                int woman = row(men.data, men.n, man)[cursor[man]++];
                if (!record_pair(h, last, man, woman, rotation)) goto done;
                holder[woman] = man;
                depth[man] = -1;
            }
            len = cycle_start;
            /* With no prefix, this man can still take part in a later cycle. */
            if (!len) { stack[0] = start; depth[start] = 0; len = 1; }
        }
    }
    h->rotations = rotation + 2;
    ok = 1;
done:
    free(holder); free(cursor); free(stack); free(depth); free(last);
    return ok;
}

/* Each woman's stable partners appear in order of strictly improving rank.
   For long lists, a directory at 64-rank intervals bounds the binary search. */
typedef struct { int position, rotation; } Label;
typedef struct { int begin, end, first_block; size_t directory; } WomanLabels;
typedef struct { Label *labels; WomanLabels *women; int *blocks; } Labels;

static int label_index(const Label *a, int lo, int hi, int position) {
    while (lo < hi) {
        int mid = lo + (hi - lo) / 2;
        if (a[mid].position > position) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

static int build_labels(const History *h, PositionMapMatrix wp, Labels *t) {
    int n = (int)wp.n;
    t->women = array_zero(n, sizeof *t->women);
    t->labels = array_alloc(h->length, sizeof *t->labels);
    if (!t->women || !t->labels) return 0;
    for (size_t i = 0; i < h->length; ++i) ++t->women[h->events[i].woman].end;
    int offset = 0;
    for (int w = 0; w < n; ++w) {
        int count = t->women[w].end;
        t->women[w].begin = t->women[w].end = offset;
        offset += count;
    }
    for (size_t i = 0; i < h->length; ++i) {
        Event e = h->events[i];
        int pos = row(wp.data, wp.n, e.woman)[e.man];
        t->labels[t->women[e.woman].end++] = (Label){pos, e.rotation};
    }
    size_t total = 0;
    for (int w = 0; w < n; ++w) {
        WomanLabels *v = &t->women[w];
        if (v->end - v->begin <= 16) continue;
        v->first_block = t->labels[v->end - 1].position / 64;
        int last_block = t->labels[v->begin].position / 64;
        v->directory = total;
        total += (size_t)(last_block - v->first_block) + 1;
    }
    if (!total) return 1;
    t->blocks = array_alloc(total, sizeof(int));
    if (!t->blocks) return 0;
    for (int w = 0; w < n; ++w) {
        WomanLabels v = t->women[w];
        if (v.end - v.begin <= 16) continue;
        int *dir = t->blocks + v.directory;
        int last_block = t->labels[v.begin].position / 64;
        int i = v.end;
        for (int b = v.first_block; b <= last_block; ++b) {
            while (i > v.begin && t->labels[i-1].position / 64 <= b) --i;
            dir[b - v.first_block] = i;
        }
        /* dir[b] is the first label in or below block b (descending ranks). */
    }
    return 1;
}

static int threshold(const Labels *t, int w, int pos) {
    WomanLabels v = t->women[w];
    int lo = v.begin, hi = v.end;
    if (pos > t->labels[lo].position || pos < t->labels[hi - 1].position) return -1;
    if (hi - lo > 16) {
        int b = pos / 64 - v.first_block;
        const int *dir = t->blocks + v.directory;
        lo = dir[b];
        if (b) hi = dir[b - 1];
    }
    /* May select the first partner in the next better block. */
    return t->labels[label_index(t->labels, lo, hi, pos)].rotation;
}

static void add_dependency(int from, int capacity, int *counts, int *used, int *length) {
    if (counts[from] < 0) { used[(*length)++] = from; counts[from] = 0; }
    counts[from] += capacity;
}

static int dependencies(const History *h, RankingListMatrix men, PositionMapMatrix wp,
                        RotationDigraph *g) {
    int n = (int)men.n, nr = h->rotations;
    Labels t = {0};
    int *scan = array_zero(n, sizeof(int)), *previous = array_alloc(n, sizeof(int));
    int *counts = array_alloc(nr, sizeof(int)), *used = array_alloc(nr, sizeof(int));
    size_t cap = 0, i = 0;
    int ok = 0;
    if (!scan || !previous || !counts || !used || !build_labels(h, wp, &t)) goto done;
    for (int r = 0; r < nr; ++r) counts[r] = -1;
    for (int r = 0; r < nr; ++r) {
        int length = 0;
        while (i < h->length && h->events[i].rotation == r) {
            Event e = h->events[i++];
            const int *rank = row(men.data, n, e.man);
            if (r) add_dependency(previous[e.man], 1, counts, used, &length);
            while (rank[scan[e.man]] != e.woman) {
                int w = rank[scan[e.man]++];
                if (r) {
                    int from = threshold(&t, w, row(wp.data, n, w)[e.man]);
                    if (from >= 0) add_dependency(from, 0, counts, used, &length);
                }
            }
            ++scan[e.man];
            previous[e.man] = r;
        }
        if (r == nr - 1) {
            for (int m = 0; m < n; ++m) add_dependency(previous[m], 1, counts, used, &length);
        }
        void *buf = g->dependencies_list;
        if (!reserve_array(&buf, &cap, g->n_dependencies + (size_t)length, sizeof(Dependency))) goto done;
        g->dependencies_list = buf;
        for (int j = 0; j < length; ++j) {
            int from = used[j];
            g->dependencies_list[g->n_dependencies++] = (Dependency){from,r,counts[from]};
            counts[from] = -1;
        }
    }
    ok = 1;
done:
    free(t.labels); free(t.women); free(t.blocks);
    free(scan); free(previous); free(counts); free(used);
    return ok;
}

static int export_pairs(const History *h, int n, RotationDigraph *g) {
    g->pairs_list = array_alloc(h->length, sizeof(StablePair));
    if (!g->pairs_list) return 0;
    g->n_pairs = h->length;
    g->starting_indexes = array_alloc(h->rotations, sizeof(int));
    int *write_at = array_alloc(h->rotations, sizeof(int));
    if (!g->starting_indexes || !write_at) { free(write_at); return 0; }
    size_t i = 0;
    for (int r = 0; r < h->rotations; ++r) {
        write_at[r] = g->starting_indexes[r] = (int)i;
        while (i < h->length && h->events[i].rotation == r) ++i;
    }
    /* The first n events are in man order. Traversing each man's chain gives
       sorted rotation slices without a comparison sort. */
    for (int m = 0; m < n; ++m) {
        for (int j = m; j >= 0; j = h->events[j].next) {
            Event e = h->events[j];
            int rem = e.next < 0 ? h->rotations - 1 : h->events[e.next].rotation;
            g->pairs_list[write_at[e.rotation]++] = (StablePair){m, e.woman, rem};
        }
    }
    free(write_at);
    return 1;
}

RotationDigraph get_rotation_digraph(RankingListMatrix men, PositionMapMatrix women,
                                     int find_dependencies, int find_pairs) {
    RotationDigraph g = {0};
    History h = {0};
    if (!valid_profile(men, women)) return g;
    int deps = find_dependencies || !find_pairs;
    h.pairs_only = !deps;
    if (enumerate(men, women, &h, deps && find_pairs) &&
        (!deps || dependencies(&h, men, women, &g)) &&
        (!deps || !find_pairs || export_pairs(&h, (int)men.n, &g))) {
        if (h.pairs_only) {
            g.pairs_list = h.plain_pairs;
            g.n_pairs = h.length;
            h.plain_pairs = NULL;
        }
        g.n_rotations = (size_t)h.rotations;
    } else {
        free_rotation_digraph(g);
        g = (RotationDigraph){0};
    }
    free(h.events);
    free(h.plain_pairs);
    return g;
}

void free_rotation_digraph(RotationDigraph g) {
    free(g.starting_indexes);
    free(g.pairs_list);
    free(g.dependencies_list);
}
