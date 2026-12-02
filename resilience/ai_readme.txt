Stable matching resilience | C11 experiment guide
=================================================

Quick start
-----------

From the resilience directory, run

    make
    make check
    ./build/experiment lpn 1 examples/profile7.txt bfs
    ./build/experiment gpg 6 examples/profile7.txt
    ./build/experiment heuristic 6 examples/profile7.txt
    ./build/experiment packing 1 examples/profile7.txt

These four commands return 2, 15, 16 and 2 on the seven-person profile from
the original debug program. At tau = 6 the LPN also returns 15. At tau = 7
both exact methods and the heuristic return 20, the number of stable pairs.

The library and experiment runner require a C11 compiler and make. The build
produces build/libresilience.a and a shared library (.so on Linux, .dylib on
macOS). Include resilience.h in C or C++ clients. A static-link example is

    cc -std=c11 -O3 -I. my_experiment.c build/libresilience.a -o my_experiment

This C distribution replaces the Cargo build. The existing C struct layouts,
constructor names, flags and free functions are preserved. Recompile clients
against the supplied header. The existing Python/C++ debug and benchmark
drivers now use the same C library. Python 3 is needed for make check and the
benchmark scripts. The library itself has no external solver dependency.

Running on a preference file
----------------------------

    ./build/experiment lpn|gpg TAU PROFILE [auto|bfs|pd|scaling]
    ./build/experiment heuristic TAU PROFILE
    ./build/experiment packing 1 PROFILE

PROFILE is a whitespace-delimited file. Use '-' to read standard input. Give n,
then n rows of men's rankings, then n rows of women's rankings. Each row lists
all IDs 0 through n-1 once, best first. The runner validates the rows and
converts women's lists into position maps. TAU is in [0,n]. 'bfs' and 'packing'
compute ordinary resilience and take TAU = 1. The default 'auto' computes exact
tau-resilience. 'pd' and 'scaling' select the individual exact algorithms.

Each invocation writes a CSV header and one row. 'value' is the result. Both
time columns are process CPU milliseconds. 'build_cpu_ms' covers rotation
and network construction as required by the selected method. 'solve_cpu_ms'
covers the solver, including its working memory allocation and release and any
exact shortcut. Input parsing is outside both timers. Packing works directly
on the profile, so its entire computation is in 'solve_cpu_ms'. The runner
uses zero in the vertices/arcs columns for methods that do not build a network.

C API and ownership
-------------------

RankingListMatrix men and PositionMapMatrix women store n by n row-major int
arrays. men.data[m*n+j] is the woman at rank j for man m. women.data[w*n+m]
is man m's rank for woman w. Use invert_matrix(women_rankings,n) once if the
women's input is in ranking order. This legacy void function inverts in place,
allocates one temporary row, and sets errno on failure. Library callers supply
valid complete strict permutations, equally many men and women, and n >= 1.

get_rotation_digraph(men, women, find_dependencies, find_pairs) supports

    Flags     Materialized data                          Typical use
    1, 0      dependencies only                          LPN
    0, 1      stable pairs only                          heuristic
    1, 1      dependencies, indexed pairs and removals   GPG or all methods
    0, 0      dependencies only                          legacy default

The source rotation is 0 and the sink rotation is n_rotations-1. In the full
digraph, rotation r introduces pairs_list[starting_indexes[r] through
starting_indexes[r+1]-1], sorted by man. The sink introduces no pairs and its
starting index equals n_pairs. Each pair's rem_rotation is its removal rotation.
Pairs-only mode sets rem_rotation to 0 and leaves starting_indexes null.
Dependencies can be consumed in any order. A dependency's capacity is its
number of linking pairs, possibly zero.

A complete calling sequence using already prepared matrices is

    RotationDigraph d = get_rotation_digraph(men, women, 1, 1);
    LinkingPairNetwork l = get_linking_pair_network(d, men.n);
    GirlPathGraph g = get_girl_path_graph(d, women);
    if (d.n_rotations && l.n_rotations && g.n_vertices) {
        int r_lpn = zero_one_bfs(lpn_view(l));
        int r_gpg = zero_one_bfs(gpg_view(g));
        int r_packing = resilience_via_packing(men, women);
        int64_t exact_lpn = min_cost_tau_flow(lpn_view(l), tau);
        int64_t exact_gpg = min_cost_tau_flow(gpg_view(g), tau);
        int64_t upper = tau_resilience_heuristic(d, tau);
        /* Consume the values here and check for negative status codes. */
    }
    free_girl_path_graph(g);
    free_linking_pair_network(l);
    free_rotation_digraph(d);

Constructors allocate their own output arrays. On failure a constructor
returns a zero-filled struct and sets errno. Passing a zero-filled result to
its free function is safe. Free each successful result exactly once through
the library that constructed it. A constructed network is independent of the
digraph and input matrices. The two view helpers borrow the arc arrays without
copying them. A view remains valid until its owner is freed. Solvers borrow
their inputs read-only, and each call starts with fresh residual capacities.

NetworkView has fields n_vertices, arcs_list and n_arcs, in that order. The
source is vertex 0 and the sink is n_vertices-1. Generic networks can contain
parallel, antiparallel, zero-capacity and self arcs. Supply directed arcs with
nonnegative int capacities and costs in {0,1}. A disconnected sink is valid.
For stable-matching graphs use tau in [0,n]. On a custom NetworkView, tau is
any nonnegative int demand. The exact API returns its minimum total cost for
exactly tau units. A zero demand costs zero on a valid graph.

Numeric functions return a nonnegative value on success. The negative codes are

    RES_INVALID       -1    Invalid argument or required pairs list absent
    RES_INFEASIBLE    -2    Sink unreachable or demand exceeds feasible flow
    RES_NOMEM         -3    Working allocation failed
    RES_OVERFLOW      -4    Arithmetic limit encountered

Vertex IDs, person IDs, capacities, pair offsets and tau use int. Array
lengths use size_t. Exact flow costs and the heuristic use int64_t. Use
PRId64 from inttypes.h when printing them. The constructors require the
numbers of rotations, stable pairs and graph vertex IDs to fit the index types.

Changes to the four existing methods
------------------------------------

* Rotation digraph. A single iterative successor walk records stable partners
  and rotations. Monotone proposal cursors and indexed stack positions replace
  temporary hash tables. For dependencies, a woman's ordered partner history
  locates the rotation at which she first preferred her incumbent to a skipped
  man. Lists longer than 16 entries have a directory at 64-rank intervals.
  Counts per predecessor combine parallel dependencies in one pass per target
  rotation. Full pair slices are filled in man order by following partner
  chains. Pairs-only mode writes directly into its output buffer.
* Linking Pair Network. Each dependency produces a zero-cost backward arc of
  capacity n. A positive linking-pair count produces a cost-one forward arc
  of that capacity. An exact-size allocation holds the finished network.
* Girl Path Graph. Successive stable partners of a woman are linked in one
  pass. The minimum-matching computation streams one woman's information
  through the rotation DAG at a time. Chronological introduction IDs order
  her stable partners. This removes two rotations-by-n work tables and
  repeated searches inside rotation slices. The graph still contains the
  explicit parallel arcs of the GPG. Multiple fixed pairs share one
  source-to-sink arc of the corresponding capacity. Its reverse has cost 0,
  correcting the original cost 1. Noninitial pair i has vertex i-n+1.
* Maximum disjoint matchings. Packing and the rotation constructor use the
  same proposal routine. Packing reuses proposal cursors, incumbents and
  round markers across rounds. Each man proposes to a woman at most once.
  Packing takes O(n^2) worst-case time and O(n) additional space.

In both constructors and solvers the public result arrays have one owner.
The C header can be included from multiple translation units. The earlier
Rust/C differences in flag and packing-return widths and allocation/free
capacity bookkeeping are removed by the C implementation.

Shortest path, exact flow and heuristic
---------------------------------------

zero_one_bfs(view) uses contiguous adjacency and a deque of vertex IDs. A
zero-cost relaxation goes to the front, a unit-cost relaxation to the back.
It skips exhausted arcs and stops when the sink is settled. Time and working
space are O(V+A) for V vertices and A arcs, including adjacency construction.

min_cost_tau_flow_primal_dual(view,tau) uses successive shortest-path prices
and a blocking flow. Dijkstra computes nonnegative reduced-cost distances.
The solver then sends as much flow as possible on the tight residual arcs
before repeating the price computation. Paired residual arcs allow earlier
units to be rerouted. Sending a blocking flow batches equal marginal costs.

min_cost_tau_flow_scaling(view,tau) first finds a feasible flow of the requested
value, then minimizes its cost using Goldberg-Tarjan epsilon scaling. It uses
push/relabel discharge, current-arc cursors, and a scaling factor of four.
Integer costs are multiplied by V+1. At final epsilon 1, a negative-cost
residual cycle would have scaled cost at most -(V+1), whereas a simple cycle
can have at most V arcs of reduced cost at least -1. This certifies optimality.

min_cost_tau_flow(view,tau) is the default. It uses the primal-dual solver
with two cheap optimality checks. Direct arcs sometimes meet the entire
demand at a certified lower bound. For demand equal to the source's outgoing
paid capacity, saturating all paid arcs can also be optimal. The latter check
verifies every vertex balance and a feasible residual price assignment before
returning the cost. If a check is inconclusive, the general solver runs. Both
general backends use O(V+A) additional memory, iterative path stacks and a
0-1 BFS specialization for tau=1. Use the explicitly named backend calls for
comparisons that bypass the default's two checks.

tau_resilience_heuristic(d,tau) counts each stable pair once for its man and
once for its woman. Degree histograms give the sum of the tau smallest counts
for each side, and the function returns the smaller sum. The list of stable
pairs must be complete. Both pairs-only and full digraphs are accepted. It
takes O(n+P) time and O(n) extra space for P stable pairs. Selecting tau men
covers tau distinct pairs in every stable matching. Selecting tau women gives
the same guarantee, so either sum is an upper bound. A zero tau returns 0.
A tau outside [0,n] returns RES_INVALID.

Experiments and verification
----------------------------

    python3 debug.py
    python3 tests/check.py build/libresilience.so --exhaustive
    python3 tests/bench_flow.py build/libresilience.so > my_flow_timings.csv

On macOS substitute build/libresilience.dylib. The exhaustive option checks
every strict profile for n=3 (46,656 profiles). The ordinary test suite also
covers every n=2 profile, random profiles up to n=7, the original example,
and cyclic profiles. An independent enumerator checks stable pairs, rotation
ideals and maximum disjoint packing. Small instances also use a brute-force
minimum tau-cover. The tests compare the explicit GPG arc set against a
definition using full minimum matchings. Bellman-Ford augmentation checks
both exact solvers on arbitrary networks. Other cases cover a long stable
list, reverse-arc rerouting, partially feasible demand and costs above INT_MAX.

tests/flow_timings.csv records the measured run. The benchmark uses one seeded
uniform profile at each of n=256 and 1024, one cyclic profile at n=64 and
16 independent cyclic groups at n=256. Each graph is built once. For each
graph and demand, solver columns give the median of five wall-clock calls,
including allocation of solver workspace. Construction columns are single
wall-clock observations. All three calls must agree on the objective value.

The two general solvers were compared on 24 graph/demand combinations. The
primal-dual implementation was faster than the cost-scaling implementation
on every combination in this run (Linux x86-64, AMD EPYC 9V74, GCC 14.2,
-O3). This is the basis for the default on these matching networks. The
comparison covers synthetic profiles and these implementations. For example,
at n=1024 and tau=256 on a GPG with 2,384,921 arcs, all methods returned 471.
Median times were 116 ms for auto, 110 ms for pd and 6,903 ms for scaling.
The graph-construction timings describe the C port. For the
general empirical comparison of minimum-cost flow solvers see Kiraly and
Kovacs, Efficient implementations of minimum-cost flow algorithms (2012).
https://arxiv.org/abs/1207.6381

The original benchmark.py still writes the CSV consumed by plots.ipynb.
Its 'lpn' and 'heuristic' labels time dependencies-only and pairs-only
rotation construction respectively. Its peak-memory column is the difference
between process high-water marks before and after the timed call. Use the C
runner above for end-to-end solver experiments.
