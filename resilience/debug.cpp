#include <cinttypes>
#include <cstdio>
#include "resilience.h"

int main() {
    int men[] = {
        0,6,5,2,4,1,3, 6,1,4,5,0,2,3, 6,0,3,1,5,4,2, 3,2,0,1,4,6,5,
        1,2,0,3,4,5,6, 6,1,0,3,5,4,2, 2,5,0,6,4,3,1
    };
    int women[] = {
        2,1,6,4,5,3,0, 0,4,3,5,2,6,1, 2,5,0,4,3,1,6, 6,1,2,3,4,0,5,
        4,6,0,5,3,1,2, 3,1,2,6,5,4,0, 4,6,2,1,3,0,5
    };
    const size_t n = 7;
    invert_matrix(women,n);
    RankingListMatrix mr = {men,n};
    PositionMapMatrix wp = {women,n};
    RotationDigraph d = get_rotation_digraph(mr,wp,1,1);
    LinkingPairNetwork lpn = get_linking_pair_network(d,n);
    GirlPathGraph gpg = get_girl_path_graph(d,wp);
    bool ok = d.n_rotations && lpn.n_rotations && gpg.n_vertices;
    if (ok) {
        std::puts("Stable pairs in the rotations:");
        for (size_t i = 0; i < d.n_pairs; ++i)
            std::printf("%d %d\n",d.pairs_list[i].man,d.pairs_list[i].woman);
        int a = zero_one_bfs(lpn_view(lpn)), b = zero_one_bfs(gpg_view(gpg));
        int packed = resilience_via_packing(mr,wp);
        std::printf("Resilience via lpn: %d\nResilience via gpg: %d\nResilience via pkg: %d\n",a,b,packed);
        ok = a > 0 && a == b && a == packed;
        for (int tau = 0; tau <= (int)n; ++tau) {
            int64_t x = min_cost_tau_flow(lpn_view(lpn),tau);
            int64_t y = min_cost_tau_flow(gpg_view(gpg),tau);
            int64_t h = tau_resilience_heuristic(d,tau);
            std::printf("tau=%d LPN=%" PRId64 " GPG=%" PRId64 " heuristic=%" PRId64 "\n",tau,x,y,h);
            ok = ok && x >= 0 && x == y && x <= h;
        }
    }
    free_linking_pair_network(lpn);
    free_girl_path_graph(gpg);
    free_rotation_digraph(d);
    return ok ? 0 : 1;
}
