#include "resilience.h"
#include <errno.h>
#include <limits.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static int read_rankings(FILE *in, int *matrix, size_t n, int *seen, int inverse) {
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            long long x;
            if (fscanf(in, "%lld", &x) != 1 || x < 0 || (size_t)x >= n || seen[x] == (int)i+1)
                return 0;
            if (inverse) matrix[i*n+(size_t)x] = (int)j;
            else matrix[i*n+j] = (int)x;
            seen[x] = (int)i+1;
        }
    }
    return 1;
}
static double elapsed_ms(clock_t start) {
    return 1000.0 * (double)(clock() - start) / CLOCKS_PER_SEC;
}
static void usage(const char *name) {
    fprintf(stderr, "Usage: %s lpn|gpg TAU PROFILE [auto|bfs|pd|scaling] [--stats]\n"
            "       %s lpn TAU PROFILE bfs|pd|scaling [--stats] [--witness[=FILE]]\n"
            "       %s gpg 1 PROFILE bfs [--stats] [--witness[=FILE]]\n"
            "       %s packing 1 PROFILE\n"
            "       %s heuristic TAU PROFILE\n"
            "PROFILE is a text file or - for stdin. See README.md in the repository root.\n",
            name, name, name, name, name);
}

static int write_witness(const char *path, Witness w) {
    FILE *out = fopen(path, "w");
    if (!out) return 0;
    fprintf(out, "Minimum size: %zu\nF_BEGIN\n", w.n_pairs);
    for (size_t i = 0; i < w.n_pairs; ++i)
        fprintf(out, "%d %d\n", w.pairs_list[i].man, w.pairs_list[i].woman);
    fputs("F_END\n", out);
    int failed = ferror(out);
    return !fclose(out) && !failed;
}
int main(int argc, char **argv) {
    int stats = 0;
    const char *witness = NULL;
    while (argc >= 5) {
        const char *last = argv[argc-1];
        if (!stats && !strcmp(last, "--stats")) stats = 1;
        else if (!witness && (!strcmp(last, "--witness") || !strncmp(last, "--witness=", 10)))
            witness = last;
        else break;
        --argc;
    }
    if (argc != 4 && argc != 5) { usage(argv[0]); return 1; }
    const char *kind = argv[1], *solver = argc == 5 ? argv[4] : "auto";
    int is_lpn = !strcmp(kind,"lpn"), is_gpg = !strcmp(kind,"gpg");
    int is_packing = !strcmp(kind,"packing"), is_heur = !strcmp(kind,"heuristic");
    int can_witness = (is_lpn && strcmp(solver,"auto")) || (is_gpg && !strcmp(solver,"bfs"));
    char *end;
    errno = 0;
    long tau_arg = strtol(argv[2], &end, 10);
    if ((!is_lpn && !is_gpg && !is_packing && !is_heur) || *end || end == argv[2] ||
        errno || tau_arg < 0 || tau_arg > INT_MAX || (is_packing && tau_arg != 1) ||
        ((is_packing || is_heur) && (argc == 5 || stats)) ||
        (!strcmp(solver,"bfs") && tau_arg != 1) ||
        (witness && (!can_witness || !strcmp(witness,"--witness="))) ||
        (strcmp(solver,"auto") && strcmp(solver,"bfs") && strcmp(solver,"pd") && strcmp(solver,"scaling"))) {
        usage(argv[0]); return 1;
    }
    int tau = (int)tau_arg, rc = 1;
    FILE *in = !strcmp(argv[3],"-") ? stdin : fopen(argv[3], "r");
    if (!in) { perror(argv[3]); return 1; }
    long long header;
    int *men = NULL, *women = NULL, *seen = NULL;
    RotationDigraph d = {0};
    LinkingPairNetwork lpn = {0};
    GirlPathGraph gpg = {0};
    PaidArcs paid = {0};
    Witness chosen = {0};
    if (fscanf(in,"%lld",&header) != 1 || header <= 0 || header > INT_MAX ||
        (uint64_t)header > SIZE_MAX / sizeof(int) / (uint64_t)header || tau > header) {
        fputs("Invalid n or tau outside [0,n].\n",stderr); goto done;
    }
    size_t n = (size_t)header;
    men = malloc(n*n*sizeof(int)); women = malloc(n*n*sizeof(int)); seen = calloc(n,sizeof(int));
    if (!men || !women || !seen) { perror("profile allocation"); goto done; }
    if (!read_rankings(in,men,n,seen,0)) { fputs("Invalid men's ranking lists.\n",stderr); goto done; }
    memset(seen,0,n*sizeof(int));
    if (!read_rankings(in,women,n,seen,1)) { fputs("Invalid women's ranking lists.\n",stderr); goto done; }
    RankingListMatrix mr = {men,n};
    PositionMapMatrix wp = {women,n};
    NetworkView view = {0};
    int64_t answer;
    double build_ms = 0, witness_ms = 0;
    clock_t start = clock();
    if (!is_packing) {
        d = get_rotation_digraph(mr,wp,!is_heur,!is_lpn || witness);
        if (!d.n_rotations) { perror("rotation digraph"); goto done; }
        if (is_lpn) { lpn = get_linking_pair_network(d,n); view = lpn_view(lpn); }
        if (is_gpg) { gpg = get_girl_path_graph(d,wp); view = gpg_view(gpg); }
        if ((is_lpn || is_gpg) && !view.n_vertices) { perror("network"); goto done; }
        build_ms = elapsed_ms(start);
    }
    start = clock();
    if (is_packing) answer = resilience_via_packing(mr,wp);
    else if (is_heur) answer = tau_resilience_heuristic(d,tau);
    else if (witness && !strcmp(solver,"bfs")) answer = zero_one_bfs_paid(view,&paid);
    else if (witness && !strcmp(solver,"pd")) answer = min_cost_tau_flow_primal_dual_paid(view,tau,&paid);
    else if (witness) answer = min_cost_tau_flow_scaling_paid(view,tau,&paid);
    else if (!strcmp(solver,"bfs")) answer = zero_one_bfs(view);
    else if (!strcmp(solver,"pd")) answer = min_cost_tau_flow_primal_dual(view,tau);
    else if (!strcmp(solver,"scaling")) answer = min_cost_tau_flow_scaling(view,tau);
    else answer = min_cost_tau_flow(view,tau);
    double solve_ms = elapsed_ms(start);
    if (answer < 0) { fprintf(stderr,"Solver status %" PRId64 "\n",answer); goto done; }
    if (witness) {
        start = clock();
        chosen = is_gpg ? get_gpg_witness(d,paid) : get_witness(d,paid);
        witness_ms = elapsed_ms(start);
        if (!chosen.pairs_list || (int64_t)chosen.n_pairs != answer) {
            fputs("Witness extraction failed.\n",stderr); goto done;
        }
    }
    fputs("method,solver,n,tau,vertices,arcs,value,build_cpu_ms,solve_cpu_ms",stdout);
    if (stats) fputs(",rotations,dependencies,stable_pairs,forced_pairs",stdout);
    puts(witness ? ",witness_pairs,witness_cpu_ms" : "");
    printf("%s,%s,%zu,%d,%zu,%zu,%" PRId64 ",%.3f,%.3f",kind,
           (is_packing || is_heur) ? kind : solver,n,tau,view.n_vertices,view.n_arcs,
           answer,build_ms,solve_ms);
    if (stats) {
        size_t stable_pairs = 0, forced_pairs = 0;
        for (size_t i = 0; i < d.n_dependencies; ++i) {
            Dependency dep = d.dependencies_list[i];
            stable_pairs += (size_t)dep.capacity;
            if (dep.from == 0 && (size_t)dep.to == d.n_rotations-1)
                forced_pairs += (size_t)dep.capacity;
        }
        printf(",%zu,%zu,%zu,%zu",d.n_rotations,d.n_dependencies,stable_pairs,forced_pairs);
    }
    if (witness) printf(",%zu,%.3f",chosen.n_pairs,witness_ms);
    putchar('\n');
    rc = 0;
    if (witness && witness[9] && !write_witness(witness+10,chosen)) { perror(witness+10); rc = 1; }
done:
    free_witness(chosen); free_paid_arcs(paid);
    free_linking_pair_network(lpn); free_girl_path_graph(gpg); free_rotation_digraph(d);
    free(men); free(women); free(seen);
    if (in != stdin) fclose(in);
    return rc;
}
