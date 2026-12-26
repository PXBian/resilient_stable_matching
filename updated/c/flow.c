#include "internal.h"

typedef struct { int to, cost; } Neighbor;
typedef struct { size_t reverse; int to, cost, cap; } Edge;
typedef struct { int n; size_t *offset; Edge *edge; } Residual;

static int valid_shape(NetworkView g) {
    return g.n_vertices >= 2 && g.n_vertices <= INT_MAX &&
           g.n_arcs <= SIZE_MAX / sizeof(Arc) && (!g.n_arcs || g.arcs_list);
}
static int valid_arc(Arc a, size_t n) {
    return a.from >= 0 && (size_t)a.from < n && a.to >= 0 && (size_t)a.to < n &&
           (a.cost == 0 || a.cost == 1) && a.capacity >= 0;
}
static int check_view(NetworkView g) {
    if (!valid_shape(g)) return RES_INVALID;
    for (size_t i = 0; i < g.n_arcs; ++i)
        if (!valid_arc(g.arcs_list[i], g.n_vertices)) return RES_INVALID;
    return 0;
}

static size_t *make_offsets(NetworkView g, int reverse) {
    size_t *off = array_zero(g.n_vertices + 1, sizeof(size_t));
    if (!off) return NULL;
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (!a.capacity || a.from == a.to) continue;
        ++off[a.from + 1];
        if (reverse) ++off[a.to + 1];
    }
    for (size_t v = 0; v < g.n_vertices; ++v) off[v+1] += off[v];
    return off;
}

/* via[v] encodes predecessor u as -1-u for a cost-one arc. */
static int bfs_checked(NetworkView g, PaidArcs *paid) {
    int n = (int)g.n_vertices;
    size_t *off = make_offsets(g, 0), *write = array_alloc(n, sizeof(size_t));
    Neighbor *adj = off ? array_alloc(off[n], sizeof *adj) : NULL;
    int *dist = array_alloc(n, sizeof(int)), *prev = array_alloc(n, sizeof(int));
    int *next = array_alloc(n, sizeof(int));
    int *via = paid ? array_alloc(n, sizeof(int)) : NULL;
    int result = RES_NOMEM;
    if (!off || !write || !adj || !dist || !prev || !next || (paid && !via)) goto done;
    memcpy(write, off, n * sizeof(size_t));
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (a.capacity && a.from != a.to) adj[write[a.from]++] = (Neighbor){a.to,a.cost};
    }
    for (int i = 0; i < n; ++i) { dist[i] = INT_MAX; prev[i] = -2; }
    int front = 0, back = 0;
    dist[0] = 0; prev[0] = next[0] = -1;
    result = RES_INFEASIBLE;
    while (front != -1) {
        int u = front;
        if (u == n - 1) { result = dist[u]; break; }
        front = next[u];
        if (front < 0) back = -1;
        else prev[front] = -1;
        prev[u] = -2; /* outside deque */
        for (size_t i = off[u]; i < off[u+1]; ++i) {
            int v = adj[i].to, d = dist[u] + adj[i].cost;
            if (d >= dist[v]) continue;
            dist[v] = d;
            if (via) via[v] = adj[i].cost ? -1 - u : u;
            if (prev[v] != -2) {
                int p = prev[v], q = next[v];
                if (p < 0) front = q; else next[p] = q;
                if (q < 0) back = p; else prev[q] = p;
            }
            if (!adj[i].cost) {
                prev[v] = -1; next[v] = front;
                if (front >= 0) prev[front] = v; else back = v;
                front = v;
            } else {
                next[v] = -1; prev[v] = back;
                if (back >= 0) next[back] = v; else front = v;
                back = v;
            }
        }
    }
    if (paid && result >= 0) {
        PaidArc *list = array_alloc(result, sizeof *list);
        if (!list) result = RES_NOMEM;
        else {
            size_t k = 0;
            for (int v = n - 1; v; ) {
                int u = via[v];
                if (u < 0) { u = -1 - u; list[k++] = (PaidArc){u, v, 1}; }
                v = u;
            }
            *paid = (PaidArcs){list, k};
        }
    }
done:
    free(off); free(write); free(adj); free(dist); free(prev); free(next); free(via);
    return result;
}

int zero_one_bfs(NetworkView g) {
    int err = check_view(g);
    return err ? err : bfs_checked(g, NULL);
}
int zero_one_bfs_paid(NetworkView g, PaidArcs *paid) {
    if (!paid) return RES_INVALID;
    *paid = (PaidArcs){0};
    int err = check_view(g);
    return err ? err : bfs_checked(g, paid);
}

static int build_residual(NetworkView g, int tau, Residual *r) {
    r->n = (int)g.n_vertices;
    r->offset = make_offsets(g, 1);
    if (!r->offset) return RES_NOMEM;
    r->edge = array_alloc(r->offset[r->n], sizeof(Edge));
    size_t *write = array_alloc(r->n, sizeof(size_t));
    if (!write || !r->edge) { free(write); return RES_NOMEM; }
    memcpy(write, r->offset, r->n * sizeof(size_t));
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (!a.capacity || a.from == a.to) continue;
        size_t f = write[a.from]++, b = write[a.to]++;
        r->edge[f] = (Edge){b, a.to, a.cost, a.capacity < tau ? a.capacity : tau};
        r->edge[b] = (Edge){f, a.from, -a.cost, 0};
    }
    free(write);
    return 0;
}

static void push(Residual *r, size_t i, int units) {
    r->edge[i].cap -= units;
    r->edge[r->edge[i].reverse].cap += units;
}

typedef struct { int *level, *queue; size_t *current, *path; } Blocking;
static int tight(const int64_t *price, int u, Edge e) {
    return !price || price[e.to] == price[u] + e.cost;
}

/* With prices, Dinic uses only tight arcs. */
static int send_blocking(Residual *r, Blocking *b, const int64_t *price, int demand) {
    int n = r->n, t = n - 1, sent = 0;
    while (sent < demand) {
        for (int v = 0; v < n; ++v) b->level[v] = -1;
        int head = 0, tail = 0;
        b->queue[tail++] = 0; b->level[0] = 0;
        while (head < tail && b->level[t] < 0) {
            int u = b->queue[head++];
            for (size_t i = r->offset[u]; i < r->offset[u+1]; ++i) {
                Edge e = r->edge[i];
                if (e.cap && b->level[e.to] < 0 && tight(price,u,e)) {
                    b->level[e.to] = b->level[u] + 1;
                    b->queue[tail++] = e.to;
                }
            }
        }
        if (b->level[t] < 0) break;
        memcpy(b->current, r->offset, n * sizeof(size_t));
        int depth = 0, u = 0;
        for (;;) {
            if (u == t) {
                int units = demand - sent, prefix = depth;
                for (int j = 0; j < depth; ++j) {
                    int cap = r->edge[b->path[j]].cap;
                    if (cap < units) units = cap;
                }
                for (int j = 0; j < depth; ++j) {
                    size_t i = b->path[j];
                    push(r, i, units);
                    if (!r->edge[i].cap && j < prefix) prefix = j;
                }
                sent += units;
                if (sent == demand) return sent;
                depth = prefix;
                u = r->edge[r->edge[b->path[depth]].reverse].to;
                continue;
            }
            size_t i = b->current[u], end = r->offset[u+1];
            while (i < end) {
                Edge e = r->edge[i];
                if (e.cap && b->level[e.to] == b->level[u] + 1 && tight(price,u,e)) break;
                ++i;
            }
            b->current[u] = i;
            if (i < end) { b->path[depth++] = i; u = r->edge[i].to; }
            else {
                b->level[u] = -1;
                if (!depth) break;
                i = b->path[--depth];
                u = r->edge[r->edge[i].reverse].to;
                ++b->current[u];
            }
        }
    }
    return sent;
}

typedef struct { int *nodes, *at, length; int64_t *dist; } Heap;
static void decrease(Heap *h, int v) {
    int i = h->at[v];
    if (i < 0) i = h->length++;
    while (i) {
        int parent = (i-1)/2, p = h->nodes[parent];
        if (h->dist[p] <= h->dist[v]) break;
        h->nodes[i] = p; h->at[p] = i; i = parent;
    }
    h->nodes[i] = v; h->at[v] = i;
}
static int pop_min(Heap *h) {
    int root = h->nodes[0], v = h->nodes[--h->length], i = 0;
    while (i < h->length/2) {
        int j = 2*i+1;
        if (j+1 < h->length && h->dist[h->nodes[j+1]] < h->dist[h->nodes[j]]) ++j;
        int child = h->nodes[j];
        if (h->dist[v] <= h->dist[child]) break;
        h->nodes[i] = child; h->at[child] = i; i = j;
    }
    if (h->length) { h->nodes[i] = v; h->at[v] = i; }
    h->at[root] = -1;
    return root;
}

static int primal_dual(Residual *r, Blocking *b, int tau, int64_t *price) {
    int n = r->n, t = n - 1, sent = 0, status = 0;
    Heap h = {b->queue, b->level, 0, array_alloc(n, sizeof(int64_t))};
    if (!h.dist) return RES_NOMEM;
    while (sent < tau) {
        for (int v = 0; v < n; ++v) { h.dist[v] = INT64_MAX; h.at[v] = -1; }
        h.length = 0; h.dist[0] = 0; decrease(&h,0);
        while (h.length) {
            int u = pop_min(&h);
            if (u == t) break;
            for (size_t i = r->offset[u]; i < r->offset[u+1]; ++i) {
                Edge e = r->edge[i];
                if (!e.cap) continue;
                int64_t d = h.dist[u] + e.cost + price[u] - price[e.to];
                if (d < h.dist[e.to]) { h.dist[e.to] = d; decrease(&h, e.to); }
            }
        }
        if (h.dist[t] == INT64_MAX) { status = RES_INFEASIBLE; break; }
        for (int v = 0; v < n; ++v)
            if (h.dist[v] < h.dist[t]) price[v] += h.dist[v] - h.dist[t];
        sent += send_blocking(r, b, price, tau - sent);
    }
    free(h.dist);
    return status;
}

/* Scaling costs by |V|+1 makes 1-optimality exclude negative residual cycles. */
static int cost_scaling(Residual *r, Blocking *b, int tau, int64_t *price) {
    int n = r->n;
    if (send_blocking(r, b, NULL, tau) != tau) return RES_INFEASIBLE;
    int64_t *excess = array_zero(n, sizeof(int64_t));
    if (!excess) return RES_NOMEM;
    int64_t scale = (int64_t)n + 1, epsilon = scale;
    int status = 0;
    while (epsilon > 1) {
        epsilon = (epsilon + 3) / 4;
        for (int u = 0; u < n; ++u) {
            for (size_t i = r->offset[u]; i < r->offset[u+1]; ++i) {
                Edge e = r->edge[i];
                if (e.cap && scale * e.cost + price[u] - price[e.to] < 0) {
                    push(r, i, e.cap);
                    excess[u] -= e.cap;
                    excess[e.to] += e.cap;
                }
            }
        }
        int active = 0;
        for (int u = 0; u < n; ++u) {
            if (excess[u] > 0) b->queue[active++] = u;
            b->current[u] = r->offset[u];
        }
        while (active) {
            int u = b->queue[--active];
            while (excess[u] > 0) {
                size_t i = b->current[u], end = r->offset[u+1];
                for (; i < end; ++i) {
                    Edge e = r->edge[i];
                    if (!e.cap || scale * e.cost + price[u] - price[e.to] >= 0) continue;
                    int units = excess[u] < e.cap ? (int)excess[u] : e.cap;
                    push(r, i, units);
                    int64_t before = excess[e.to];
                    excess[e.to] += units;
                    excess[u] -= units;
                    if (before <= 0 && excess[e.to] > 0) b->queue[active++] = e.to;
                    if (!excess[u]) break;
                }
                b->current[u] = i;
                if (excess[u] == 0) break;
                int64_t best = INT64_MIN;
                size_t best_arc = r->offset[u];
                for (i = r->offset[u]; i < end; ++i) {
                    Edge e = r->edge[i];
                    int64_t candidate = price[e.to] - scale * e.cost;
                    if (e.cap && candidate > best) { best = candidate; best_arc = i; }
                }
                if (best < INT64_MIN / 2 + epsilon) { status = RES_OVERFLOW; goto done; }
                price[u] = best - epsilon;
                b->current[u] = best_arc;
            }
        }
    }
done:
    free(excess);
    return status;
}

static int list_paid(const Residual *r, PaidArcs *paid) {
    size_t count = 0, k = 0;
    for (size_t i = 0; i < r->offset[r->n]; ++i)
        count += r->edge[i].cost == 1 && r->edge[r->edge[i].reverse].cap;
    PaidArc *list = array_alloc(count, sizeof *list);
    if (!list) return RES_NOMEM;
    for (int u = 0; u < r->n; ++u) {
        for (size_t i = r->offset[u]; i < r->offset[u+1]; ++i) {
            Edge e = r->edge[i];
            int units = r->edge[e.reverse].cap;
            if (e.cost == 1 && units) list[k++] = (PaidArc){u, e.to, units};
        }
    }
    *paid = (PaidArcs){list, k};
    return 0;
}

static int64_t solve_checked(NetworkView g, int tau, int scaling, PaidArcs *paid) {
    int status = 0;
    if (tau == 0) return 0;
    if (tau == 1) return bfs_checked(g, paid);
    if (scaling && g.n_arcs > (uint64_t)INT64_MAX / (unsigned)tau) return RES_OVERFLOW;
    Residual r = {0};
    Blocking b = {0};
    int64_t *price = NULL, answer = 0;
    status = build_residual(g, tau, &r);
    if (status) goto done;
    b.level = array_alloc(r.n, sizeof(int)); b.queue = array_alloc(r.n, sizeof(int));
    b.current = array_alloc(r.n, sizeof(size_t)); b.path = array_alloc(r.n, sizeof(size_t));
    price = array_zero(r.n, sizeof(int64_t));
    if (!b.level || !b.queue || !b.current || !b.path || !price) { status = RES_NOMEM; goto done; }
    status = scaling ? cost_scaling(&r, &b, tau, price) : primal_dual(&r, &b, tau, price);
    if (!status) {
        for (size_t i = 0; i < r.offset[r.n]; ++i)
            if (r.edge[i].cost == 1) answer += r.edge[r.edge[i].reverse].cap;
        if (paid) status = list_paid(&r, paid);
    }
done:
    free(r.offset); free(r.edge); free(b.level); free(b.queue);
    free(b.current); free(b.path); free(price);
    return status ? status : answer;
}

int64_t min_cost_tau_flow_scaling(NetworkView g, int tau) {
    if (tau < 0 || check_view(g)) return RES_INVALID;
    return solve_checked(g, tau, 1, NULL);
}
int64_t min_cost_tau_flow_primal_dual(NetworkView g, int tau) {
    if (tau < 0 || check_view(g)) return RES_INVALID;
    return solve_checked(g, tau, 0, NULL);
}
static int64_t solve_paid(NetworkView g, int tau, int scaling, PaidArcs *paid) {
    if (!paid) return RES_INVALID;
    *paid = (PaidArcs){0};
    if (tau < 0 || check_view(g)) return RES_INVALID;
    return solve_checked(g, tau, scaling, paid);
}
int64_t min_cost_tau_flow_scaling_paid(NetworkView g, int tau, PaidArcs *paid) {
    return solve_paid(g, tau, 1, paid);
}
int64_t min_cost_tau_flow_primal_dual_paid(NetworkView g, int tau, PaidArcs *paid) {
    return solve_paid(g, tau, 0, paid);
}
void free_paid_arcs(PaidArcs paid) { free(paid.arcs_list); }

/* If vertex order gives no certificate for saturation, fall back to the solver. */
static int certify_saturation(NetworkView g, int tau, int64_t *cost) {
    int n = (int)g.n_vertices;
    int *right = array_zero(n, sizeof(int));
    int64_t *balance = array_zero(n, sizeof(int64_t));
    int proven = 0;
    if (!right || !balance) goto done;
    int64_t total = 0;
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (!a.capacity || a.from == a.to) continue;
        if (a.cost) {
            if (total > INT64_MAX - a.capacity) goto done;
            total += a.capacity;
            balance[a.from] -= a.capacity;
            balance[a.to] += a.capacity;
        } else if (a.to > right[a.from]) right[a.from] = a.to;
    }
    if (balance[0] != -(int64_t)tau || balance[n-1] != tau) goto done;
    for (int v = 1; v < n-1; ++v) if (balance[v]) goto done;

    /* Nondecreasing prices must be constant across each forward zero-cost arc. */
    int end = -1, price = 0;
    for (int u = 0; u < n; ++u) {
        if (u > end) ++price;
        if (right[u] > end) end = right[u];
        right[u] = price;
    }
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (a.capacity && a.cost && a.from != a.to && right[a.to] <= right[a.from]) goto done;
    }
    *cost = total;
    proven = 1;
done:
    free(right); free(balance);
    return proven;
}

int64_t min_cost_tau_flow(NetworkView g, int tau) {
    if (tau < 0 || !valid_shape(g)) return RES_INVALID;
    int sink = (int)g.n_vertices - 1;
    int64_t direct[2] = {0}, paid_out = 0;
    int free_exit = 0, free_entry = 0;
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        if (!valid_arc(a, g.n_vertices)) return RES_INVALID;
        if (!a.capacity || a.from == a.to) continue;
        if (a.from == 0) {
            if (a.cost && paid_out <= tau) paid_out += a.capacity;
            if (a.to == sink && direct[a.cost] < tau) direct[a.cost] += a.capacity;
            if (!a.cost && a.to != sink) free_exit = 1;
        }
        if (!a.cost && a.to == sink && a.from != 0) free_entry = 1;
    }
    if (direct[0] >= tau) return 0;
    if ((!free_exit || !free_entry) && direct[0] + direct[1] >= tau)
        return tau - direct[0];
    int64_t cost;
    if (tau > 1 && paid_out == tau && certify_saturation(g,tau,&cost)) return cost;
    return solve_checked(g, tau, 0, NULL);
}
