#include "internal.h"

LinkingPairNetwork get_linking_pair_network(RotationDigraph g, size_t n) {
    LinkingPairNetwork result = {0};
    if (n == 0 || n > INT_MAX || g.n_rotations < 2 || g.n_rotations > INT_MAX ||
        !g.n_dependencies || !g.dependencies_list) { errno = EINVAL; return result; }
    size_t arcs = g.n_dependencies;
    for (size_t i = 0; i < g.n_dependencies; ++i) {
        Dependency d = g.dependencies_list[i];
        if (d.from < 0 || d.from >= d.to || (size_t)d.to >= g.n_rotations ||
            d.capacity < 0 || (size_t)d.capacity > n) { errno = EINVAL; return result; }
        arcs += d.capacity > 0;
    }
    result.arcs_list = array_alloc(arcs, sizeof(Arc));
    if (!result.arcs_list) return result;
    result.n_rotations = g.n_rotations;
    for (size_t i = 0; i < g.n_dependencies; ++i) {
        Dependency d = g.dependencies_list[i];
        result.arcs_list[result.n_arcs++] = (Arc){d.to, d.from, 0, (int)n};
        if (d.capacity)
            result.arcs_list[result.n_arcs++] = (Arc){d.from, d.to, 1, d.capacity};
    }
    return result;
}
void free_linking_pair_network(LinkingPairNetwork g) { free(g.arcs_list); }
void free_girl_path_graph(GirlPathGraph g) { free(g.arcs_list); }

static int append_arc(GirlPathGraph *g, size_t *capacity, int from, int to, int cost, int cap) {
    void *buf = g->arcs_list;
    if (!reserve_array(&buf, capacity, g->n_arcs + 1, sizeof(Arc))) return 0;
    g->arcs_list = buf;
    g->arcs_list[g->n_arcs++] = (Arc){from, to, cost, cap};
    return 1;
}

static int path_pair(GirlPathGraph *g, size_t *capacity, int u, int v, int cap, int n) {
    return append_arc(g, capacity, u, v, 1, cap) &&
           append_arc(g, capacity, v, u, 0, n);
}

GirlPathGraph get_girl_path_graph(RotationDigraph d, PositionMapMatrix women) {
    GirlPathGraph g = {0};
    if (!matrix_shape(women.n) || !women.data || !d.starting_indexes || !d.pairs_list ||
        !d.dependencies_list || !d.n_dependencies || d.n_rotations < 2 ||
        d.n_rotations > INT_MAX || d.n_pairs < women.n || d.n_pairs > INT_MAX ||
        d.n_pairs - women.n > INT_MAX - 2) { errno = EINVAL; return g; }
    int n = (int)women.n, nr = (int)d.n_rotations, sink = (int)(d.n_pairs - women.n) + 1;
    const int *starts = d.starting_indexes;
    if (starts[0] != 0 || starts[1] != n || starts[nr-1] != (int)d.n_pairs) {
        errno = EINVAL; return g;
    }
    size_t cap = 0;
    int *last = array_zero(n, sizeof(int)), *first = array_zero(n, sizeof(int));
    int *next = array_zero(sink, sizeof(int)), *intro = array_zero(sink, sizeof(int));
    int *state = array_alloc(nr, sizeof(int)), *active = array_zero(nr, sizeof(int));
    unsigned char *back_to_source = array_zero(sink, 1);
    size_t *offset = array_zero((size_t)nr + 1, sizeof(size_t));
    size_t *write = array_alloc(nr, sizeof(size_t));
    int *parents = array_alloc(d.n_dependencies, sizeof(int));
    int ok = 0;
    if (!last || !first || !next || !intro || !state || !active || !back_to_source ||
        !offset || !write || !parents) goto done;

    /* Input dependencies can be in any order. Rotation IDs are topological. */
    for (size_t i = 0; i < d.n_dependencies; ++i) {
        Dependency e = d.dependencies_list[i];
        if (e.from < 0 || e.from >= e.to || e.to >= nr) { errno = EINVAL; goto done; }
        ++offset[e.to + 1];
    }
    for (int r = 0; r < nr; ++r) { offset[r+1] += offset[r]; write[r] = offset[r]; }
    for (size_t i = 0; i < d.n_dependencies; ++i) {
        Dependency e = d.dependencies_list[i];
        parents[write[e.to]++] = e.from;
    }
    for (int r = 1; r < nr - 1; ++r) {
        if (starts[r+1] <= starts[r] || starts[r+1] > (int)d.n_pairs) { errno = EINVAL; goto done; }
        for (int i = starts[r]; i < starts[r+1]; ++i) {
            int w = d.pairs_list[i].woman;
            if (w < 0 || w >= n) { errno = EINVAL; goto done; }
            int u = last[w], v = i - n + 1;
            if (!path_pair(&g, &cap, u, v, 1, n)) goto done;
            if (u) next[u] = v;
            else { first[w] = v; back_to_source[v] = 1; }
            intro[v] = r;
            last[w] = v;
        }
    }
    int fixed = 0;
    for (int w = 0; w < n; ++w) {
        if (!last[w]) ++fixed;
        else if (!path_pair(&g, &cap, last[w], sink, 1, n)) goto done;
    }
    if (fixed && !path_pair(&g, &cap, 0, sink, fixed, n)) goto done;

    /* At a rotation, the best inherited partner for one woman is her latest
       reachable introduction. Its vertex ID increases each time she improves.
       Generate one woman's column at a time; only vertex zero is shared. */
    for (int w = 0; w < n; ++w) {
        int v = first[w];
        if (!v) continue;
        int start = intro[v];
        for (int r = start; r < nr - 1; ++r) {
            int target = 0;
            if (v && intro[v] == r) { target = v; v = next[v]; }
            else {
                for (size_t j = offset[r]; j < offset[r+1]; ++j) {
                    int p = parents[j];
                    if (p >= start && state[p] > target) target = state[p];
                }
            }
            state[r] = target;
            if (!target) continue;
            ++active[r];
            for (int i = starts[r]; i < starts[r+1]; ++i) {
                int u = i - n + 1;
                if (u != target && !append_arc(&g, &cap, u, target, 0, n)) goto done;
            }
        }
    }
    for (int r = 1; r < nr - 1; ++r) {
        if (active[r] == n) continue;
        for (int i = starts[r]; i < starts[r+1]; ++i) {
            int u = i - n + 1;
            if (!back_to_source[u] && !append_arc(&g, &cap, u, 0, 0, n)) goto done;
        }
    }
    g.n_vertices = (size_t)sink + 1;
    ok = 1;
done:
    free(last); free(first); free(next); free(intro); free(state); free(active);
    free(back_to_source); free(offset); free(write); free(parents);
    if (!ok) { free(g.arcs_list); g = (GirlPathGraph){0}; }
    return g;
}

static int64_t smallest_sum(const int *degree, int n, int tau, int *frequency) {
    memset(frequency, 0, ((size_t)n + 1) * sizeof(int));
    for (int i = 0; i < n; ++i) {
        if (degree[i] < 1 || degree[i] > n) return RES_INVALID;
        ++frequency[degree[i]];
    }
    int64_t sum = 0;
    for (int k = 1; tau; ++k) {
        int take = frequency[k] < tau ? frequency[k] : tau;
        sum += (int64_t)take * k;
        tau -= take;
        if (!tau) break;
    }
    return sum;
}

int64_t tau_resilience_heuristic(RotationDigraph g, int tau) {
    if (tau < 0 || !g.n_pairs || !g.pairs_list) return RES_INVALID;
    int high = -1;
    for (size_t i = 0; i < g.n_pairs; ++i) {
        StablePair p = g.pairs_list[i];
        if (p.man < 0 || p.woman < 0) return RES_INVALID;
        if (p.man > high) high = p.man;
        if (p.woman > high) high = p.woman;
    }
    if (high == INT_MAX || (size_t)high >= g.n_pairs || tau > high + 1) return RES_INVALID;
    int n = high + 1;
    if (!tau) return 0;
    int *men = array_zero(n, sizeof(int)), *women = array_zero(n, sizeof(int));
    int *frequency = array_alloc((size_t)n + 1, sizeof(int));
    int64_t result = RES_NOMEM;
    if (men && women && frequency) {
        for (size_t i = 0; i < g.n_pairs; ++i) {
            StablePair p = g.pairs_list[i];
            if (men[p.man] == n || women[p.woman] == n) { result = RES_INVALID; goto done; }
            ++men[p.man]; ++women[p.woman];
        }
        int64_t hm = smallest_sum(men, n, tau, frequency);
        int64_t hw = smallest_sum(women, n, tau, frequency);
        result = hm < hw ? hm : hw;
    }
done:
    free(men); free(women); free(frequency);
    return result;
}
