#ifndef RESILIENCE_H
#define RESILIENCE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct { int from, to, capacity; } Dependency;
typedef struct { int man, woman, rem_rotation; } StablePair;
typedef struct {
    int *starting_indexes;
    size_t n_rotations;
    StablePair *pairs_list;
    size_t n_pairs;
    Dependency *dependencies_list;
    size_t n_dependencies;
} RotationDigraph;

/* Dense n-by-n matrices. Pad short ranking rows with trailing -1 entries.
   Position maps use -1 for unlisted IDs. invert_matrix converts rankings
   to positions in place. The text reader in profile.h also supports compact rows. */
typedef struct { int *data; size_t n; } RankingListMatrix;
typedef struct { int *data; size_t n; } PositionMapMatrix;
typedef struct { int from, to, cost, capacity; } Arc;
typedef struct { size_t n_rotations; Arc *arcs_list; size_t n_arcs; } LinkingPairNetwork;
typedef struct { size_t n_vertices; Arc *arcs_list; size_t n_arcs; } GirlPathGraph;
typedef struct { int from, to, units; } PaidArc;
typedef struct { PaidArc *arcs_list; size_t n_arcs; } PaidArcs;
typedef struct { int man, woman; } WitnessPair;
typedef struct { WitnessPair *pairs_list; size_t n_pairs; } Witness;

/* Constructors return a zeroed struct on error. Free each owned result once. */
RotationDigraph get_rotation_digraph(RankingListMatrix men, PositionMapMatrix women,
                                     int find_dependencies, int find_pairs);
void free_rotation_digraph(RotationDigraph graph);
LinkingPairNetwork get_linking_pair_network(RotationDigraph graph, size_t n);
void free_linking_pair_network(LinkingPairNetwork graph);
GirlPathGraph get_girl_path_graph(RotationDigraph graph, PositionMapMatrix women);
GirlPathGraph get_girl_path_graph_for_size(RotationDigraph graph, size_t n_agents);
void free_girl_path_graph(GirlPathGraph graph);
int resilience_via_packing(RankingListMatrix men, PositionMapMatrix women);
void invert_matrix(int *matrix, size_t n);

/* Solvers borrow their inputs. All successful numeric results are nonnegative. */
enum { RES_INVALID = -1, RES_INFEASIBLE = -2, RES_NOMEM = -3, RES_OVERFLOW = -4 };
typedef struct { size_t n_vertices; const Arc *arcs_list; size_t n_arcs; } NetworkView;
static inline NetworkView lpn_view(LinkingPairNetwork g) {
    NetworkView v = {g.n_rotations, g.arcs_list, g.n_arcs};
    return v;
}
static inline NetworkView gpg_view(GirlPathGraph g) {
    NetworkView v = {g.n_vertices, g.arcs_list, g.n_arcs};
    return v;
}

/* Source = 0, sink = n_vertices - 1. Ignore arcs with capacity zero. */
int zero_one_bfs(NetworkView graph);
int64_t min_cost_tau_flow(NetworkView graph, int tau);
int64_t min_cost_tau_flow_scaling(NetworkView graph, int tau);
int64_t min_cost_tau_flow_primal_dual(NetworkView graph, int tau);
int64_t tau_resilience_heuristic(RotationDigraph graph, int tau);

/* PaidArcs records positive flow on cost-1 arcs. Free it with free_paid_arcs. */
int zero_one_bfs_paid(NetworkView graph, PaidArcs *paid);
int64_t min_cost_tau_flow_scaling_paid(NetworkView graph, int tau, PaidArcs *paid);
int64_t min_cost_tau_flow_primal_dual_paid(NetworkView graph, int tau, PaidArcs *paid);
void free_paid_arcs(PaidArcs paid);

/* Both witnesses require digraph flags (1, 1). A null pairs_list indicates failure. */
Witness get_witness(RotationDigraph graph, PaidArcs paid);
/* For tau = 1, use the paid arcs returned by zero_one_bfs_paid on the GPG. */
Witness get_gpg_witness(RotationDigraph graph, PaidArcs paid);
void free_witness(Witness witness);

#ifdef __cplusplus
}
#endif
#endif
