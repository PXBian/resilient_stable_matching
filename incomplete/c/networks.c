#include "internal.h"

LinkingPairNetwork get_linking_pair_network(RotationDigraph g, size_t n) {
    LinkingPairNetwork result = {0};
    if (g.n_rotations == 2 && !g.n_pairs && !g.n_dependencies)
        return (LinkingPairNetwork){2, NULL, 0};  /* empty stable matching */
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

Witness get_witness(RotationDigraph g, PaidArcs paid) {
    Witness result = {0};
    if (g.n_rotations < 2 || g.n_rotations > INT_MAX || !g.starting_indexes || !g.pairs_list ||
        (paid.n_arcs && !paid.arcs_list)) { errno = EINVAL; return result; }
    int nr = (int)g.n_rotations;
    const int *starts = g.starting_indexes;
    size_t total = 0, taken = 0;
    size_t *offset = array_zero((size_t)nr + 1, sizeof(size_t));
    size_t *write = array_alloc(nr, sizeof(size_t));
    PaidArc *by_tail = array_alloc(paid.n_arcs, sizeof(PaidArc));
    int *need = array_zero(nr, sizeof(int));
    WitnessPair *pairs = NULL;
    int ok = 0;
    if (!offset || !write || !by_tail || !need) goto done;
    for (size_t i = 0; i < paid.n_arcs; ++i) {
        PaidArc a = paid.arcs_list[i];
        if (a.from < 0 || a.from >= a.to || a.to >= nr || a.units <= 0 ||
            (size_t)a.units > g.n_pairs - total) { errno = EINVAL; goto done; }
        total += (size_t)a.units;
        ++offset[a.from + 1];
    }
    for (int r = 0; r < nr; ++r) { offset[r+1] += offset[r]; write[r] = offset[r]; }
    for (size_t i = 0; i < paid.n_arcs; ++i) by_tail[write[paid.arcs_list[i].from]++] = paid.arcs_list[i];
    pairs = array_alloc(total, sizeof(WitnessPair));
    if (!pairs) goto done;
    for (int r = 0; r < nr - 1; ++r) {
        size_t left = 0;
        for (size_t i = offset[r]; i < offset[r+1]; ++i) {
            need[by_tail[i].to] += by_tail[i].units;
            left += (size_t)by_tail[i].units;
        }
        if (!left) continue;
        if (starts[r] < 0 || starts[r+1] < starts[r] || (size_t)starts[r+1] > g.n_pairs) {
            errno = EINVAL; goto done;
        }
        for (int i = starts[r]; i < starts[r+1] && left; ++i) {
            StablePair p = g.pairs_list[i];
            if (p.rem_rotation < 0 || p.rem_rotation >= nr) { errno = EINVAL; goto done; }
            if (!need[p.rem_rotation]) continue;
            --need[p.rem_rotation]; --left;
            pairs[taken++] = (WitnessPair){p.man, p.woman};
        }
        if (left) { errno = EINVAL; goto done; }
        for (size_t i = offset[r]; i < offset[r+1]; ++i) need[by_tail[i].to] = 0;
    }
    ok = 1;
done:
    free(offset); free(write); free(by_tail); free(need);
    if (ok) result = (Witness){pairs, taken};
    else free(pairs);
    return result;
}
void free_witness(Witness w) { free(w.pairs_list); }

static int append_arc(GirlPathGraph *g, size_t *capacity, int from, int to, int cost, int cap) {
    void *buf = g->arcs_list;
    if (!reserve_array(&buf, capacity, g->n_arcs + 1, sizeof(Arc))) return 0;
    g->arcs_list = buf;
    g->arcs_list[g->n_arcs++] = (Arc){from, to, cost, cap};
    return 1;
}

static int path_pair(GirlPathGraph *g, size_t *capacity, int u, int v, int cap, int k) {
    return append_arc(g, capacity, u, v, 1, cap) &&
           append_arc(g, capacity, v, u, 0, k);
}

GirlPathGraph get_girl_path_graph_for_size(RotationDigraph d, size_t n_agents) {
    GirlPathGraph g = {0};
    if (!n_agents || n_agents > INT_MAX || !d.starting_indexes ||
        d.n_rotations < 2 || d.n_rotations > INT_MAX || d.n_pairs > INT_MAX) {
        errno = EINVAL; return g;
    }
    /* Original IDs range over n, but only the k initial pairs start paths. */
    const int *starts = d.starting_indexes;
    int n = (int)n_agents, nr = (int)d.n_rotations, k = starts[1];
    if (starts[0] != 0 || k < 0 || k > n || (size_t)k > d.n_pairs ||
        starts[nr-1] != (int)d.n_pairs || d.n_pairs - k > INT_MAX - 2) {
        errno = EINVAL; return g;
    }
    if (!k && nr == 2 && !d.n_dependencies) return (GirlPathGraph){2, NULL, 0};
    if (!k || !d.pairs_list || !d.dependencies_list || !d.n_dependencies) {
        errno = EINVAL; return g;
    }
    int sink = (int)d.n_pairs - k + 1;
    size_t cap = 0;
    int *last = array_alloc(n, sizeof(int)), *first = array_zero(n, sizeof(int));
    int *next = array_zero(sink, sizeof(int)), *intro = array_zero(sink, sizeof(int));
    int *state = array_alloc(nr, sizeof(int)), *active = array_zero(nr, sizeof(int));
    unsigned char *back_to_source = array_zero(sink, 1);
    size_t *offset = array_zero((size_t)nr + 1, sizeof(size_t));
    size_t *write = array_alloc(nr, sizeof(size_t));
    int *parents = array_alloc(d.n_dependencies, sizeof(int));
    int ok = 0;
    if (!last || !first || !next || !intro || !state || !active || !back_to_source ||
        !offset || !write || !parents) goto done;

    for (int w = 0; w < n; ++w) last[w] = -1;
    for (int i = 0; i < k; ++i) {
        int w = d.pairs_list[i].woman;
        if (w < 0 || w >= n || last[w] != -1) { errno = EINVAL; goto done; }
        last[w] = 0;
    }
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
            if (w < 0 || w >= n || last[w] < 0) { errno = EINVAL; goto done; }
            int u = last[w], v = i - k + 1;
            if (!path_pair(&g, &cap, u, v, 1, k)) goto done;
            if (u) next[u] = v;
            else { first[w] = v; back_to_source[v] = 1; }
            intro[v] = r;
            last[w] = v;
        }
    }
    int fixed = 0;
    for (int w = 0; w < n; ++w) {
        if (last[w] < 0) continue; /* unmatched, not a forced pair */
        if (!last[w]) ++fixed;
        else if (!path_pair(&g, &cap, last[w], sink, 1, k)) goto done;
    }
    if (fixed && !path_pair(&g, &cap, 0, sink, fixed, k)) goto done;

    /* Higher vertex IDs along a woman's path indicate better partners. */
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
                int u = i - k + 1;
                if (u != target && !append_arc(&g, &cap, u, target, 0, k)) goto done;
            }
        }
    }
    for (int r = 1; r < nr - 1; ++r) {
        if (active[r] == k) continue;
        for (int i = starts[r]; i < starts[r+1]; ++i) {
            int u = i - k + 1;
            if (!back_to_source[u] && !append_arc(&g, &cap, u, 0, 0, k)) goto done;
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

GirlPathGraph get_girl_path_graph(RotationDigraph d, PositionMapMatrix women) {
    if (!women.data) { errno = EINVAL; return (GirlPathGraph){0}; }
    return get_girl_path_graph_for_size(d, women.n);
}

/* A paid arc selects the partner before the transition. Initial pairs share the source. */
Witness get_gpg_witness(RotationDigraph g, PaidArcs paid) {
    Witness result = {0};
    const int *starts = g.starting_indexes;
    if (!starts || !g.pairs_list || g.n_rotations < 2 || g.n_rotations > INT_MAX ||
        g.n_pairs > INT_MAX || starts[0] != 0 || starts[1] < 1 ||
        (size_t)starts[1] > g.n_pairs || (size_t)starts[g.n_rotations-1] != g.n_pairs ||
        !paid.arcs_list || !paid.n_arcs || paid.n_arcs > (size_t)starts[1]) {
        errno = EINVAL;
        return result;
    }
    int matched = starts[1], last = (int)g.n_rotations - 1;
    int sink = (int)g.n_pairs - matched + 1;
    WitnessPair *pairs = array_alloc(paid.n_arcs, sizeof *pairs);
    if (!pairs) return result;
    int source_seen = 0, sink_seen = 0;
    for (size_t k = 0; k < paid.n_arcs; ++k) {
        PaidArc a = paid.arcs_list[k];
        if (a.units != 1 || a.from < 0 || a.from >= a.to || a.to > sink) goto invalid;
        int tail = matched - 1 + a.from, head = matched - 1 + a.to;
        if (a.from == 0) {
            if (source_seen) goto invalid;
            source_seen = 1;
            /* The direct source-to-sink arc combines all forced pairs. */
            for (tail = 0; tail < matched; ++tail) {
                StablePair initial = g.pairs_list[tail];
                if (a.to == sink ? initial.rem_rotation == last
                                 : initial.woman == g.pairs_list[head].woman) break;
            }
            if (tail == matched) goto invalid;
        }
        StablePair p = g.pairs_list[tail];
        int r = p.rem_rotation;
        if (a.to == sink) {
            if (sink_seen || r != last) goto invalid;
            sink_seen = 1;
        } else if (r <= 0 || r >= last || head < starts[r] || head >= starts[r+1] ||
                   p.woman != g.pairs_list[head].woman) goto invalid;
        pairs[k] = (WitnessPair){p.man, p.woman};
    }
    if (source_seen && sink_seen) return (Witness){pairs, paid.n_arcs};
invalid:
    free(pairs);
    errno = EINVAL;
    return result;
}

static int64_t smallest_sum(const int *degree, int n, int tau, int *frequency) {
    memset(frequency, 0, ((size_t)n + 1) * sizeof(int));
    int matched = 0;
    for (int i = 0; i < n; ++i) {
        if (!degree[i]) continue; /* no stable partner, hence never matched */
        ++matched;
        ++frequency[degree[i]];
    }
    if (tau > matched) return RES_INFEASIBLE;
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
    if (tau < 0) return RES_INVALID;
    if (!g.n_pairs && g.n_rotations == 2 && !g.n_dependencies)
        return tau ? RES_INFEASIBLE : 0;
    if (!g.n_pairs || !g.pairs_list) return RES_INVALID;
    int high = -1;
    for (size_t i = 0; i < g.n_pairs; ++i) {
        StablePair p = g.pairs_list[i];
        if (p.man < 0 || p.woman < 0) return RES_INVALID;
        if (p.man > high) high = p.man;
        if (p.woman > high) high = p.woman;
    }
    /* Stable pairs retain the original, potentially nonconsecutive IDs. */
    if (high == INT_MAX) return RES_INVALID;
    int n = high + 1;
    if (!tau) return 0;
    if (tau > n) return RES_INFEASIBLE;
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
