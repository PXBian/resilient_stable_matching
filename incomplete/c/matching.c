#include "internal.h"
#include "../profile.h"

void invert_matrix(int *matrix, size_t n) {
    if (!matrix || !matrix_shape(n)) { errno = EINVAL; return; }
    int *tmp = array_alloc(n, sizeof *tmp);
    if (!tmp) return;
    for (size_t i = 0; i < n; ++i) {
        int *r = matrix + i * n;
        for (size_t j = 0; j < n; ++j) tmp[j] = -1;
        int ended = 0;
        for (size_t j = 0; j < n; ++j) {
            int id = r[j];
            if (id == -1) { ended = 1; continue; }
            if (ended || id < 0 || (size_t)id >= n || tmp[id] >= 0) {
                free(tmp); errno = EINVAL; return;
            }
            tmp[id] = (int)j;
        }
        memcpy(r, tmp, n * sizeof *tmp);
    }
    free(tmp);
}

/* Both the compact reader and the dense matrix API retain original IDs. */
static inline int choice(PreferenceProfile p, int m, int j) {
    if (p.offsets) {
        size_t index = p.offsets[m] + (size_t)j;
        return index < p.offsets[m+1] ? p.choices[index] : -1;
    }
    return (size_t)j < p.n ? p.choices[(size_t)m * p.n + j] : -1;
}

static inline int position(PreferenceProfile p, int m, int j, int w) {
    return p.ranks[p.offsets ? p.offsets[m] + j : (size_t)w * p.n + m];
}

/* Exhaustion leaves just this proposer unmatched. next[m] is the position
   after his partner, or -1 if he is unmatched in every stable matching. */
static int male_optimal(PreferenceProfile p, int *next, int *holder, int *best) {
    int n = (int)p.n, matched = 0;
    for (int i = 0; i < n; ++i) {
        next[i] = 0;
        holder[i] = -1;
        best[i] = INT_MAX;
    }
    for (int start = n - 1; start >= 0; --start) {
        int m = start;
        for (;;) {
            int w = choice(p, m, next[m]);
            if (w == -1) { next[m] = -1; break; }
            if (w < 0 || w >= n) { errno = EINVAL; return RES_INVALID; }
            int rank = position(p, m, next[m]++, w);
            if (rank < 0 || rank >= best[w]) continue;
            int prev = holder[w];
            holder[w] = m;
            best[w] = rank;
            if (prev < 0) { ++matched; break; }
            m = prev;
        }
    }
    return matched;
}

/* Only matched men propose again. Reaching a mutually acceptable unmatched
   woman rules out every later choice: she would form a blocking pair. */
static int proposal_round(PreferenceProfile p, int round, const int *active, int k,
                          int *next, int *holder, int *engaged, int *best) {
    for (int start = k - 1; start >= 0; --start) {
        int m = active[start];
        for (;;) {
            int w = choice(p, m, next[m]);
            if (w == -1) return 0;
            if (w < 0 || (size_t)w >= p.n) return RES_INVALID;
            int rank = position(p, m, next[m]++, w);
            if (rank < 0 || rank >= best[w]) continue;
            int prev = holder[w];
            if (prev < 0) return 0;
            holder[w] = m;
            best[w] = rank;
            if (engaged[w] != round) { engaged[w] = round; break; }
            m = prev;
        }
    }
    return 1;
}

int profile_packing(PreferenceProfile p) {
    int *next = array_alloc(p.n, sizeof(int)), *holder = array_alloc(p.n, sizeof(int));
    int *best = array_alloc(p.n, sizeof(int)), *engaged = array_zero(p.n, sizeof(int));
    int *active = array_alloc(p.n, sizeof(int));
    int rounds = RES_NOMEM;
    if (!next || !holder || !best || !engaged || !active) goto done;
    int k = male_optimal(p, next, holder, best);
    if (k <= 0) { rounds = k ? k : RES_INFEASIBLE; goto done; }
    for (int m = 0, i = 0; m < (int)p.n; ++m)
        if (next[m] >= 0) active[i++] = m;
    for (rounds = 1; rounds < k; ++rounds) {
        int rc = proposal_round(p, rounds, active, k, next, holder, engaged, best);
        if (rc < 0) { rounds = rc; break; }
        if (!rc) break;
    }
done:
    free(next); free(holder); free(best); free(engaged); free(active);
    return rounds;
}

int resilience_via_packing(RankingListMatrix men, PositionMapMatrix women) {
    if (!valid_profile(men, women)) return RES_INVALID;
    return profile_packing((PreferenceProfile){men.n, NULL, men.data, women.data});
}

typedef struct { int man, woman, rotation, next, position; } Event;
typedef struct {
    Event *events;
    StablePair *plain_pairs;
    int pairs_only;
    size_t length, capacity;
    int rotations, matched;
} History;

static int record_pair(History *h, int *last, int m, int w, int rotation, int position) {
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
    h->events[index] = (Event){m, w, rotation, -1, position};
    if (last) {
        if (last[m] >= 0) h->events[last[m]].next = index;
        last[m] = index;
    }
    return 1;
}

/* Rejections remain valid as women's partners improve. Recheck the prefix after each cycle. */
static int enumerate(PreferenceProfile p, History *h, int track_next) {
    const int n = (int)p.n;
    int *best = array_alloc(n, sizeof(int));
    int *holder = array_alloc(n, sizeof(int)), *cursor = array_alloc(n, sizeof(int));
    int *stack = array_alloc(n, sizeof(int)), *depth = array_alloc(n, sizeof(int));
    int *last = track_next ? array_alloc(n, sizeof(int)) : NULL;
    int ok = 0;
    if (!best || !holder || !cursor || !stack || !depth || (track_next && !last)) goto done;
    h->matched = male_optimal(p, cursor, holder, best);
    if (h->matched < 0) goto done;
    for (int m = 0; m < n; ++m) {
        if (cursor[m] < 0) { depth[m] = -2; continue; }
        depth[m] = -1;
        if (last) last[m] = -1;
        int w = choice(p, m, cursor[m] - 1);
        if (!record_pair(h, last, m, w, 0, best[w])) goto done;
    }
    int rotation = 0;
    for (int start = 0; start < n; ++start) {
        if (depth[start] == -2) continue; /* certified dead end */
        int len = 1;
        stack[0] = start;
        depth[start] = 0;
        while (len) {
            int m = stack[len - 1];
            int w;
            while ((w = choice(p, m, cursor[m])) != -1) {
                if (w < 0 || w >= n) { errno = EINVAL; goto done; }
                int rank = position(p, m, cursor[m], w);
                if (rank >= 0 && rank < best[w]) break;
                ++cursor[m];
            }
            /* An unmatched woman never starts a rotation. She sets a cutoff
               for any man whom she would accept, as in proposal_round. */
            if (w < 0 || holder[w] < 0 || depth[holder[w]] == -2) {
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
                int woman = choice(p, man, cursor[man]);
                best[woman] = position(p, man, cursor[man]++, woman);
                if (!record_pair(h, last, man, woman, rotation, best[woman])) goto done;
                holder[woman] = man;
                depth[man] = -1;
            }
            len = cycle_start;
            /* The starting man may belong to another cycle. */
            if (!len) { stack[0] = start; depth[start] = 0; len = 1; }
        }
    }
    h->rotations = rotation + 2;
    ok = 1;
done:
    free(best); free(holder); free(cursor); free(stack); free(depth); free(last);
    return ok;
}

/* Each woman's labels are ordered by strictly improving rank. */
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

static int build_labels(const History *h, int n, Labels *t) {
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
        t->labels[t->women[e.woman].end++] = (Label){e.position, e.rotation};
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
    }
    return 1;
}

static int threshold(const Labels *t, int w, int pos) {
    WomanLabels v = t->women[w];
    int lo = v.begin, hi = v.end;
    if (lo == hi || pos < 0 || pos > t->labels[lo].position || pos < t->labels[hi - 1].position) return -1;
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

static int dependencies(const History *h, PreferenceProfile p, RotationDigraph *g) {
    int n = (int)p.n, nr = h->rotations;
    Labels t = {0};
    int *scan = array_zero(n, sizeof(int)), *previous = array_alloc(n, sizeof(int));
    int *counts = array_alloc(nr, sizeof(int)), *used = array_alloc(nr, sizeof(int));
    size_t cap = 0, i = 0;
    int ok = 0;
    if (!scan || !previous || !counts || !used || !build_labels(h, n, &t)) goto done;
    for (int r = 0; r < nr; ++r) counts[r] = -1;
    for (int r = 0; r < nr; ++r) {
        int length = 0;
        while (i < h->length && h->events[i].rotation == r) {
            Event e = h->events[i++];
            if (r) add_dependency(previous[e.man], 1, counts, used, &length);
            int w;
            while ((w = choice(p, e.man, scan[e.man])) != e.woman) {
                int j = scan[e.man]++;
                if (r) {
                    int from = threshold(&t, w, position(p, e.man, j, w));
                    if (from >= 0) add_dependency(from, 0, counts, used, &length);
                }
            }
            ++scan[e.man];
            previous[e.man] = r;
        }
        if (r == nr - 1) {
            for (int i = 0; i < h->matched; ++i)
                add_dependency(previous[h->events[i].man], 1, counts, used, &length);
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

static int export_pairs(const History *h, RotationDigraph *g) {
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
    /* The initial events are in man order but may skip unmatched IDs. */
    for (int first = 0; first < h->matched; ++first) {
        for (int j = first; j >= 0; j = h->events[j].next) {
            Event e = h->events[j];
            int rem = e.next < 0 ? h->rotations - 1 : h->events[e.next].rotation;
            g->pairs_list[write_at[e.rotation]++] = (StablePair){e.man, e.woman, rem};
        }
    }
    free(write_at);
    return 1;
}

RotationDigraph get_rotation_digraph(RankingListMatrix men, PositionMapMatrix women,
                                     int find_dependencies, int find_pairs) {
    if (!valid_profile(men, women)) return (RotationDigraph){0};
    PreferenceProfile p = {men.n, NULL, men.data, women.data};
    return profile_rotation_digraph(p, find_dependencies, find_pairs, NULL);
}

RotationDigraph profile_rotation_digraph(PreferenceProfile p, int find_dependencies,
                                         int find_pairs, size_t *matched) {
    RotationDigraph g = {0};
    History h = {0};
    if (matched) *matched = 0;
    int deps = find_dependencies || !find_pairs;
    h.pairs_only = !deps;
    if (enumerate(p, &h, deps && find_pairs) &&
        (!deps || dependencies(&h, p, &g)) &&
        (!deps || !find_pairs || export_pairs(&h, &g))) {
        if (h.pairs_only) {
            g.pairs_list = h.plain_pairs;
            g.n_pairs = h.length;
            h.plain_pairs = NULL;
        }
        g.n_rotations = (size_t)h.rotations;
        if (matched) *matched = (size_t)h.matched;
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
