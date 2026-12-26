#include "resilience.h"

#include <lemon/list_graph.h>
#include <lemon/smart_graph.h>
#include <lemon/maps.h>  // LEMON 1.3.1 needs RangeMap before capacity_scaling.h.
#include <lemon/capacity_scaling.h>
#include <lemon/network_simplex.h>

#include <algorithm>
#include <cerrno>
#include <cinttypes>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <functional>
#include <queue>
#include <utility>
#include <vector>

namespace {

// Arc order affects solver runtime. Preserve the benchmark order by tail, then head.
void sort_by_from_to(Arc *arcs, size_t n_arcs, size_t n_vertices) {
    std::vector<Arc> buffer(n_arcs);
    std::vector<size_t> next(n_vertices + 1, 0);
    for (size_t i = 0; i < n_arcs; ++i) ++next[arcs[i].to + 1];
    for (size_t v = 0; v < n_vertices; ++v) next[v + 1] += next[v];
    for (size_t i = 0; i < n_arcs; ++i) buffer[next[arcs[i].to]++] = arcs[i];

    std::fill(next.begin(), next.end(), 0);
    for (size_t i = 0; i < n_arcs; ++i) ++next[buffer[i].from + 1];
    for (size_t v = 0; v < n_vertices; ++v) next[v + 1] += next[v];
    for (size_t i = 0; i < n_arcs; ++i) arcs[next[buffer[i].from]++] = buffer[i];
}

template <template <class...> class Algorithm, class Graph = lemon::ListDigraph>
int64_t lemon_min_cost_tau_flow(LinkingPairNetwork &lpn, int tau, bool release_input = false,
                                std::vector<PaidArc> *paid = nullptr) {
    using Solver = Algorithm<Graph, int, int>;
    Graph graph;
    graph.reserveNode((int)lpn.n_rotations);
    graph.reserveArc((int)lpn.n_arcs);
    std::vector<typename Graph::Node> nodes(lpn.n_rotations);
    for (auto &node : nodes) node = graph.addNode();
    for (size_t i = 0; i < lpn.n_arcs; ++i)
        graph.addArc(nodes[lpn.arcs_list[i].from], nodes[lpn.arcs_list[i].to]);

    // Without deletions, LEMON node and arc IDs match their insertion indices.
    typename Graph::template ArcMap<int> cost(graph), capacity(graph);
    for (size_t i = 0; i < lpn.n_arcs; ++i) {
        auto arc = graph.arcFromId((int)i);
        cost[arc] = lpn.arcs_list[i].cost;
        capacity[arc] = lpn.arcs_list[i].capacity;
    }
    if (release_input) {
        // Free the C copy before NetworkSimplex allocates its working arrays.
        free_linking_pair_network(lpn);
        lpn = {};
    }
    typename Graph::template NodeMap<int> supply(graph, 0);
    supply[nodes.front()] = tau;
    supply[nodes.back()] = -tau;

    Solver solver(graph);
    solver.costMap(cost).upperMap(capacity).supplyMap(supply);
    typename Solver::ProblemType status = solver.run();
    if (status == Solver::INFEASIBLE) return RES_INFEASIBLE;
    if (status != Solver::OPTIMAL) return RES_INVALID;
    if (paid) {
        for (typename Graph::ArcIt arc(graph); arc != lemon::INVALID; ++arc) {
            int units = solver.flow(arc);
            if (cost[arc] == 1 && units > 0)
                paid->push_back({graph.id(graph.source(arc)), graph.id(graph.target(arc)), units});
        }
    }
    return solver.template totalCost<int64_t>();
}

struct Edge {
    int to;
    int rev;  // Index of the reverse edge in G[to].
    int cost;
    int cap;
};
const int INF = 1e9;

void addEdge(std::vector<std::vector<Edge>> &G, int u, int v, int cap, int cost) {
    Edge fwd{v, static_cast<int>(G[v].size()), cost, cap};
    Edge rev{u, static_cast<int>(G[u].size()), -cost, 0};
    G[u].push_back(fwd);
    G[v].push_back(rev);
}

bool dijkstraWithPotentials(std::vector<std::vector<Edge>> &G, int s, int t,
                            std::vector<int> &potential, std::vector<int> &dist,
                            std::vector<int> &parent, std::vector<int> &parent_edge) {
    int graph_size = G.size();
    dist.assign(graph_size, INF);
    parent.assign(graph_size, -1);
    parent_edge.assign(graph_size, -1);

    std::priority_queue<std::pair<int, int>, std::vector<std::pair<int, int>>,
                        std::greater<std::pair<int, int>>> pq;
    dist[s] = 0;
    pq.push({0, s});

    while (!pq.empty()) {
        auto [d, u] = pq.top();
        pq.pop();

        if (d > dist[u]) continue;
        if (u == t) break;

        for (int i = 0; i < (int)G[u].size(); ++i) {
            Edge &e = G[u][i];
            if (e.cap <= 0) continue;

            int v = e.to;
            int reduced_cost = e.cost + potential[u] - potential[v];
            int new_dist = dist[u] + reduced_cost;
            if (new_dist < dist[v]) {
                dist[v] = new_dist;
                parent[v] = u;
                parent_edge[v] = i;
                pq.push({new_dist, v});
            }
        }
    }
    return dist[t] < INF;
}

int64_t ssp_min_cost_tau_flow(NetworkView g, int tau) {
    std::vector<std::vector<Edge>> G(g.n_vertices);
    for (size_t i = 0; i < g.n_arcs; ++i) {
        Arc a = g.arcs_list[i];
        addEdge(G, a.from, a.to, a.capacity, a.cost);
    }
    int s = 0, t = (int)g.n_vertices - 1;
    int graph_size = G.size();
    int total_flow = 0;
    int64_t total_cost = 0;
    std::vector<int> potential(graph_size, 0);
    std::vector<int> dist(graph_size), parent(graph_size), parent_edge(graph_size);

    while (total_flow < tau) {
        if (!dijkstraWithPotentials(G, s, t, potential, dist, parent, parent_edge)) break;

        int path_flow = tau - total_flow;
        int path_cost = 0;
        for (int v = t; v != s; v = parent[v]) {
            int u = parent[v];
            path_flow = std::min(path_flow, G[u][parent_edge[v]].cap);
            path_cost += G[u][parent_edge[v]].cost;
        }
        total_flow += path_flow;
        total_cost += (int64_t)path_flow * path_cost;

        for (int v = t; v != s; v = parent[v]) {
            int u = parent[v];
            Edge &e = G[u][parent_edge[v]];
            e.cap -= path_flow;
            G[v][e.rev].cap += path_flow;
        }

        // Dijkstra stops at t. Cap tentative distances at dist[t] to keep reduced costs nonnegative.
        for (int v = 0; v < graph_size; ++v) potential[v] += std::min(dist[v], dist[t]);
    }
    return total_flow < tau ? (int64_t)RES_INFEASIBLE : total_cost;
}

int read_rankings(FILE *in, int *matrix, size_t n, int *seen, int inverse) {
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            long long x;
            if (fscanf(in, "%lld", &x) != 1 || x < 0 || (size_t)x >= n || seen[x] == (int)i + 1)
                return 0;
            if (inverse) matrix[i * n + (size_t)x] = (int)j;
            else matrix[i * n + j] = (int)x;
            seen[x] = (int)i + 1;
        }
    }
    return 1;
}

double elapsed_ms(clock_t start) {
    return 1000.0 * (double)(clock() - start) / CLOCKS_PER_SEC;
}

void usage(const char *name) {
    fprintf(stderr, "Usage: %s lpn TAU PROFILE lns|lcs|ssp [--stats]\n"
            "       %s lpn TAU PROFILE lns|lcs [--stats] [--witness[=FILE]]\n"
            "PROFILE is a text file or - for stdin, in the format of updated/build/experiment.\n",
            name, name);
}

bool write_witness(const char *path, Witness w) {
    FILE *out = fopen(path, "w");
    if (!out) return false;
    fprintf(out, "Minimum size: %zu\nF_BEGIN\n", w.n_pairs);
    for (size_t i = 0; i < w.n_pairs; ++i)
        fprintf(out, "%d %d\n", w.pairs_list[i].man, w.pairs_list[i].woman);
    fputs("F_END\n", out);
    bool failed = ferror(out);
    return !fclose(out) && !failed;
}

}

int main(int argc, char **argv) {
    int stats = 0;
    const char *witness = NULL;
    while (argc > 5) {
        const char *last = argv[argc - 1];
        if (!stats && !strcmp(last, "--stats")) stats = 1;
        else if (!witness && (!strcmp(last, "--witness") || !strncmp(last, "--witness=", 10)))
            witness = last;
        else break;
        --argc;
    }
    if (argc != 5) { usage(argv[0]); return 1; }
    const char *kind = argv[1], *solver = argv[4];
    int is_lns = !strcmp(solver, "lns"), is_lcs = !strcmp(solver, "lcs"), is_ssp = !strcmp(solver, "ssp");
    char *end;
    errno = 0;
    long tau_arg = strtol(argv[2], &end, 10);
    if (strcmp(kind, "lpn") || (!is_lns && !is_lcs && !is_ssp) || *end || end == argv[2] ||
        errno || tau_arg < 0 || tau_arg > INT_MAX ||
        (witness && (is_ssp || !strcmp(witness, "--witness=")))) {
        usage(argv[0]); return 1;
    }
    int tau = (int)tau_arg, rc = 1;
    FILE *in = !strcmp(argv[3], "-") ? stdin : fopen(argv[3], "r");
    if (!in) { perror(argv[3]); return 1; }

    long long header;
    int *men = NULL, *women = NULL, *seen = NULL;
    RotationDigraph d = {};
    LinkingPairNetwork lpn = {};
    Witness chosen = {};
    do {
        if (fscanf(in, "%lld", &header) != 1 || header <= 0 || header > INT_MAX ||
            (uint64_t)header > SIZE_MAX / sizeof(int) / (uint64_t)header || tau > header) {
            fputs("Invalid n or tau outside [0,n].\n", stderr); break;
        }
        size_t n = (size_t)header;
        men = (int *)malloc(n * n * sizeof(int));
        women = (int *)malloc(n * n * sizeof(int));
        seen = (int *)calloc(n, sizeof(int));
        if (!men || !women || !seen) { perror("profile allocation"); break; }
        if (!read_rankings(in, men, n, seen, 0)) { fputs("Invalid men's ranking lists.\n", stderr); break; }
        memset(seen, 0, n * sizeof(int));
        if (!read_rankings(in, women, n, seen, 1)) { fputs("Invalid women's ranking lists.\n", stderr); break; }
        RankingListMatrix mr = {men, n};
        PositionMapMatrix wp = {women, n};

        clock_t start = clock();
        d = get_rotation_digraph(mr, wp, 1, witness != NULL);
        if (!d.n_rotations) { perror("rotation digraph"); break; }
        lpn = get_linking_pair_network(d, n);
        const size_t vertices = lpn.n_rotations, arcs = lpn.n_arcs;
        if (!vertices) { perror("network"); break; }
        // NetworkSimplex sizes its internal arc arrays as m + 2*v using int.
        if (is_lns && (arcs > INT_MAX || vertices > (INT_MAX - arcs) / 2)) {
            fputs("Network too large for LEMON NetworkSimplex arc indices.\n", stderr); break;
        }
        double build_ms = elapsed_ms(start);

        start = clock();
        sort_by_from_to(lpn.arcs_list, lpn.n_arcs, lpn.n_rotations);
        int64_t answer;
        std::vector<PaidArc> paid;
        std::vector<PaidArc> *paid_out = witness ? &paid : nullptr;
        if (is_lns) answer = lemon_min_cost_tau_flow<lemon::NetworkSimplex, lemon::SmartDigraph>(lpn, tau, true, paid_out);
        else if (is_lcs) answer = lemon_min_cost_tau_flow<lemon::CapacityScaling>(lpn, tau, false, paid_out);
        else answer = ssp_min_cost_tau_flow(lpn_view(lpn), tau);
        double solve_ms = elapsed_ms(start);
        if (answer < 0) { fprintf(stderr, "Solver status %" PRId64 "\n", answer); break; }

        double witness_ms = 0;
        if (witness) {
            start = clock();
            chosen = get_witness(d, PaidArcs{paid.data(), paid.size()});
            witness_ms = elapsed_ms(start);
            if (!chosen.pairs_list || (int64_t)chosen.n_pairs != answer) {
                fputs("Witness extraction failed.\n", stderr); break;
            }
        }

        fputs("method,solver,n,tau,vertices,arcs,value,build_cpu_ms,solve_cpu_ms", stdout);
        if (stats) fputs(",rotations,dependencies,stable_pairs,forced_pairs", stdout);
        puts(witness ? ",witness_pairs,witness_cpu_ms" : "");
        printf("%s,%s,%zu,%d,%zu,%zu,%" PRId64 ",%.3f,%.3f", kind, solver, n, tau,
               vertices, arcs, answer, build_ms, solve_ms);
        if (stats) {
            size_t stable_pairs = 0, forced_pairs = 0;
            for (size_t i = 0; i < d.n_dependencies; ++i) {
                Dependency dep = d.dependencies_list[i];
                stable_pairs += (size_t)dep.capacity;
                if (dep.from == 0 && (size_t)dep.to == d.n_rotations - 1)
                    forced_pairs += (size_t)dep.capacity;
            }
            printf(",%zu,%zu,%zu,%zu", d.n_rotations, d.n_dependencies, stable_pairs, forced_pairs);
        }
        if (witness) printf(",%zu,%.3f", chosen.n_pairs, witness_ms);
        putchar('\n');
        rc = 0;
        if (witness && witness[9] && !write_witness(witness + 10, chosen)) { perror(witness + 10); rc = 1; }
    } while (0);

    free_witness(chosen);
    free_linking_pair_network(lpn); free_rotation_digraph(d);
    free(men); free(women); free(seen);
    if (in != stdin) fclose(in);
    return rc;
}
