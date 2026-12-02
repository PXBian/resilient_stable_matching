"""Time graph construction and the two exact solvers. Run from the project root."""
from statistics import median
from time import perf_counter_ns
import sys
from check import matrix, rotation, invert, lpn, gpg, free_rd, free_lpn, free_gpg, flows, rng

def run():
    print('family,n,graph,vertices,arcs,tau,cost,rotation_ms,graph_ms,auto_ms,pd_ms,scaling_ms',flush=True)
    for family,n in [('random',256),('random',1024),('cyclic',64),('blocks',256)]:
        if family == 'random':
            lists = [rng.sample(range(n),n) for _ in range(2*n)]
        else:
            width = n if family == 'cyclic' else 16
            lists = []
            for side in (0,1):
                for i in range(n):
                    base = i//width*width
                    group = [base+(i+j+side)%width for j in range(width)]
                    lists.append(group + [j for j in range(n) if not base <= j < base+width])
        men, wp = matrix(lists[:n]), matrix(lists[n:])
        invert(wp.data,n)
        t = perf_counter_ns()
        d = rotation(men,wp,1,1)
        rotation_ms = (perf_counter_ns()-t)/1e6
        assert d.r
        for kind,build,release in [('LPN',lambda:lpn(d,n),free_lpn),('GPG',lambda:gpg(d,wp),free_gpg)]:
            t = perf_counter_ns()
            g = build()
            graph_ms = (perf_counter_ns()-t)/1e6
            assert g.n
            for tau in (2,n//4,n):
                values, times = [], []
                for f in flows:
                    elapsed = []
                    for _ in range(5):
                        t = perf_counter_ns()
                        val = f(g,tau)
                        elapsed.append((perf_counter_ns()-t)/1e6)
                    values.append(val); times.append(median(elapsed))
                assert values[0] >= 0 and len(set(values)) == 1, values
                print(f'{family},{n},{kind},{g.n},{g.e},{tau},{values[0]},{rotation_ms:.3f},'
                      f'{graph_ms:.3f},{times[0]:.3f},{times[1]:.3f},{times[2]:.3f}',flush=True)
            release(g)
        free_rd(d)
if __name__ == '__main__': run()
