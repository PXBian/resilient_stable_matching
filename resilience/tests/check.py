"""Independent correctness checks. Only the Python standard library is needed."""
import ctypes as C
import itertools as it
from pathlib import Path
import random
import sys

lib = C.CDLL(str(Path(sys.argv[1]).resolve()))
I, Z, P = C.c_int, C.c_size_t, C.POINTER
class Matrix(C.Structure):
    _fields_ = [('data', P(I)), ('n', Z)]
class Pair(C.Structure):
    _fields_ = [(s, I) for s in ('man', 'woman', 'rem')]
class Dep(C.Structure):
    _fields_ = [(s, I) for s in ('u', 'v', 'cap')]
class Arc(C.Structure):
    _fields_ = [(s, I) for s in ('u', 'v', 'cost', 'cap')]
class RD(C.Structure):
    _fields_ = [('start', P(I)), ('r', Z), ('pairs', P(Pair)), ('p', Z),
                ('deps', P(Dep)), ('d', Z)]
class Graph(C.Structure):
    _fields_ = [('n', Z), ('arcs', P(Arc)), ('e', Z)]

def bind(name, args, result):
    f = getattr(lib, name)
    f.argtypes, f.restype = args, result
    return f

rotation = bind('get_rotation_digraph', [Matrix, Matrix, I, I], RD)
lpn = bind('get_linking_pair_network', [RD, Z], Graph)
gpg = bind('get_girl_path_graph', [RD, Matrix], Graph)
free_rd = bind('free_rotation_digraph', [RD], None)
free_lpn = bind('free_linking_pair_network', [Graph], None)
free_gpg = bind('free_girl_path_graph', [Graph], None)
packing = bind('resilience_via_packing', [Matrix, Matrix], I)
heur = bind('tau_resilience_heuristic', [RD, I], C.c_int64)
bfs = bind('zero_one_bfs', [Graph], I)
flows = [bind('min_cost_tau_flow' + suffix, [Graph, I], C.c_int64)
         for suffix in ('', '_primal_dual', '_scaling')]
invert = bind('invert_matrix', [P(I), Z], None)
rng = random.Random(247)
def matrix(rows):
    return Matrix((I * sum(map(len, rows)))(*it.chain.from_iterable(rows)), len(rows))

def stable_matchings(men, women):
    n = len(men)
    mr = [[r.index(w) for w in range(n)] for r in men]
    wr = [[r.index(m) for m in range(n)] for r in women]
    return [a for a in it.permutations(range(n))
            if all(wr[w][a.index(w)] < wr[w][m]
                   for m in range(n) for w in men[m][:mr[m][a[m]]])]

def disjoint(matchings):
    best = 0
    def visit(i, used, count):
        nonlocal best
        best = max(best, count)
        for j in range(i, len(matchings)):
            if count + len(matchings) - j <= best: return
            s = matchings[j]
            if s.isdisjoint(used): visit(j+1, used | s, count+1)
    visit(0, set(), 0)
    return best

def hitting_cost(matchings, pairs, tau):
    if tau == 0: return 0
    if tau == len(matchings[0]): return len(pairs)
    for k in range(tau, len(pairs)+1):
        for combo in it.combinations(pairs, k):
            chosen = set(combo)
            if all(len(chosen & a) >= tau for a in matchings): return k
    raise AssertionError('no cover')

def graph_arcs(g):
    return [(a.u, a.v, a.cost, a.cap) for a in g.arcs[:g.e]]

def check_gpg_arcs(d, g, wp):
    # Direct definition: store a complete minimum matching at every rotation.
    n = wp.n
    pairs, starts, deps = d.pairs[:d.p], d.start[:d.r], d.deps[:d.d]
    vtx = lambda i: max(0, i - n + 1)
    intro = [{pairs[i].woman: i for i in range(lo, hi)} for lo, hi in zip(starts, starts[1:])] + [{}]
    arcs, fixed = set(), 0
    for i, p in enumerate(pairs):
        j = intro[p.rem].get(p.woman, d.p) if p.rem < d.r-1 else d.p
        a, b = vtx(i), vtx(j)
        if (a,b) == (0,g.n-1): fixed += 1
        else: arcs.update([(a,b,1,1), (b,a,0,n)])
    if fixed: arcs.update([(0,g.n-1,1,fixed), (g.n-1,0,0,n)])
    best = [dict(x) for x in intro]
    for r in range(1,d.r-1):
        for dep in deps:
            if dep.v != r: continue
            for w,i in best[dep.u].items():
                j = best[r].get(w)
                if j is None or wp.data[w*n+pairs[i].man] < wp.data[w*n+pairs[j].man]:
                    best[r][w] = i
        for i in intro[r].values():
            for j in best[r].values():
                if vtx(i) != vtx(j): arcs.add((vtx(i),vtx(j),0,n))
    assert len(arcs) == g.e and arcs == set(graph_arcs(g))

def check_profile(men, women):
    n = len(men)
    m, w = matrix(men), matrix(women)
    invert(w.data,n)
    d, po, dep, fallback = [rotation(m,w,a,b) for a,b in [(1,1),(0,1),(1,0),(0,0)]]
    a, b, c = lpn(d,n), gpg(d,w), lpn(dep,n)
    try:
        ms = [set(enumerate(x)) for x in stable_matchings(men, women)]
        pairs = set.union(*ms)
        assert d.r == dep.r == po.r == fallback.r
        assert not dep.start and not dep.pairs and not po.start and not po.deps
        assert not lpn(po,n).n and not gpg(dep,w).n
        get_deps = lambda x: {(e.u,e.v,e.cap) for e in x.deps[:x.d]}
        assert get_deps(d) == get_deps(dep) == get_deps(fallback)
        assert d.p == po.p == len(pairs)
        assert {(p.man,p.woman) for p in d.pairs[:d.p]} == pairs
        assert {(p.man,p.woman) for p in po.pairs[:po.p]} == pairs
        assert all(p.rem == 0 for p in po.pairs[:po.p])
        starts = d.start[:d.r]
        for r,(lo,hi) in enumerate(zip(starts,starts[1:])):
            ps = d.pairs[lo:hi]
            assert [p.man for p in ps] == sorted(p.man for p in ps)
            assert all(r < p.rem < d.r for p in ps)
        # Enumerate ideals and reconstruct matchings from pair lifetimes.
        recovered = set()
        for real in it.product([False,True], repeat=d.r-2):
            inside = (True,*real,False)
            if any(inside[v] and not inside[u] for u,v,_ in get_deps(d)): continue
            x = frozenset((p.man,p.woman) for r,(lo,hi) in enumerate(zip(starts,starts[1:]))
                          if inside[r] for p in d.pairs[lo:hi] if not inside[p.rem])
            recovered.add(x)
        assert recovered == set(map(frozenset,ms))
        assert graph_arcs(a) == graph_arcs(c)
        check_gpg_arcs(d,b,w)
        assert bfs(a) == bfs(b) == packing(m,w) == disjoint(ms)
        degrees = [sorted(sum(p[k] == i for p in pairs) for i in range(n)) for k in (0,1)]
        for tau in range(n+1):
            h = min(sum(side[:tau]) for side in degrees)
            assert heur(d,tau) == heur(po,tau) == h
            vals = [f(g,tau) for g in (a,b) for f in flows]
            assert len(set(vals)) == 1 and 0 <= vals[0] <= h, (tau,vals,h)
            if n <= 4 or len(pairs) <= 11 or tau in (0,n):
                assert vals[0] == hitting_cost(ms,pairs,tau)
        assert all(f(a,n+1) == -2 for f in flows)
        assert heur(d,n+1) == heur(dep,1) == -1
    finally:
        free_lpn(a); free_gpg(b); free_lpn(c)
        for x in (d,po,dep,fallback): free_rd(x)

def reference_flow(n, arcs, limit):
    # Bellman-Ford on all forward AND reverse residual arcs, one unit per pass.
    residual = []
    for u,v,c,k in arcs:
        residual.extend([[u,v,c,k], [v,u,-c,0]])
    costs = [0]
    for _ in range(limit):
        dist, pred = [float('inf')]*n, [-1]*n
        dist[0] = 0
        for _ in range(n-1):
            changed = False
            for i,(u,v,c,k) in enumerate(residual):
                if k and dist[u]+c < dist[v]:
                    dist[v], pred[v], changed = dist[u]+c, i, True
            if not changed: break
        if pred[-1] == -1: break
        v = n-1
        while v:
            i = pred[v]
            residual[i][3] -= 1
            residual[i^1][3] += 1
            v = residual[i][0]
        costs.append(costs[-1]+dist[-1])
    return costs + [-2]*(limit+1-len(costs))

def check_manual(n, arcs, tau=6):
    arr = (Arc * len(arcs))(*(Arc(*x) for x in arcs))
    g = Graph(n,arr,len(arr))
    expected = reference_flow(n,arcs,tau)
    assert bfs(g) == expected[1]
    for k,want in enumerate(expected):
        for f in flows: assert f(g,k) == want, (n,arcs,k,want,f.__name__)
    assert all(f(g,-1) == -1 for f in flows)
    assert graph_arcs(g) == arcs

def check_large_labels():
    # Two cyclic groups. Preferences interleave agents from the other group
    # on one side of each group. This exercises rank-directory boundaries.
    k = 80
    n = 2*k
    A, B = list(range(k)), list(range(k,n))
    men = [[(m+j)%k for j in A]+B for m in A]
    men += [list(it.chain.from_iterable(zip(A,[k+(m+j)%k for j in A]))) for m in B]
    women = [list(it.chain.from_iterable(zip([(w+j+1)%k for j in A],B))) for w in A]
    women += [[k+(w+j+1)%k for j in A]+A for w in B]
    m, w = matrix(men), matrix(women)
    invert(w.data,n)
    d = rotation(m,w,1,1)
    try:
        starts = d.start[:d.r]
        by_woman = [[] for _ in range(n)]
        by_man = [[] for _ in range(n)]
        for r,(lo,hi) in enumerate(zip(starts,starts[1:])):
            for p in d.pairs[lo:hi]:
                by_woman[p.woman].append((w.data[p.woman*n+p.man],r))
                by_man[p.man].append((p.woman,r,p.rem))
        assert max(len(x) for x in by_woman) > 64
        deps = {}
        for m,partners in enumerate(by_man):
            for woman,source,target in partners:
                deps[source,target] = deps.get((source,target),0)+1
            for (old,_,_), (new,target,_) in zip(partners, partners[1:]):
                r = men[m]
                for other in r[r.index(old)+1:r.index(new)]:
                    labels = by_woman[other]
                    rank = w.data[other*n+m]
                    if labels[-1][0] <= rank <= labels[0][0]:
                        source = next(s for pos,s in labels if pos<=rank)
                        deps.setdefault((source,target),0)
        assert deps == {(e.u,e.v):e.cap for e in d.deps[:d.d]}
    finally: free_rd(d)

def main():
    sample = Path(__file__).resolve().parents[1] / 'examples' / 'profile7.txt'
    lines = sample.read_text().splitlines()
    n = int(lines[0])
    rows = [list(map(int, line.split())) for line in lines[1:]]
    check_profile(rows[:n], rows[n:])
    trials = 1
    for rows in it.product(list(it.permutations(range(2))),repeat=4):
        check_profile(rows[:2],rows[2:]); trials += 1
    for n,count in [(1,1),(3,100),(4,100),(5,80),(6,50),(7,10)]:
        for _ in range(count):
            lists = [rng.sample(range(n),n) for _ in range(2*n)]
            check_profile(lists[:n],lists[n:]); trials += 1
    # Cyclic profile has n matchings and n stable partners per agent.
    for n in (3,4):
        check_profile([[(m+j)%n for j in range(n)] for m in range(n)],
                      [[(w+j+1)%n for j in range(n)] for w in range(n)])
        trials += 1
    check_manual(6,[(0,1,0,1),(0,2,0,1),(1,3,0,1),(1,4,1,1),
                    (2,3,1,1),(3,5,0,1),(4,5,0,1)])
    for _ in range(1000):
        n = rng.randrange(2,10)
        arcs = [(rng.randrange(n),rng.randrange(n),rng.randrange(2),rng.randrange(4))
                for _ in range(rng.randrange(40))]
        check_manual(n,arcs)
    # Costs beyond 32 bits without billions of augmentations.
    cap = 2**31-1
    arr = (Arc*2)(Arc(0,1,1,cap),Arc(1,2,1,cap))
    assert all(f(Graph(3,arr,2),cap) == 2*cap for f in flows)
    for bad in [Arc(-1,1,0,1),Arc(0,2,0,1),Arc(0,1,2,1),Arc(0,1,0,-1)]:
        g=Graph(2,C.pointer(bad),1)
        assert bfs(g) == -1 and all(f(g,0) == -1 for f in flows)
    check_large_labels()
    if '--exhaustive' in sys.argv[2:]:
        rows = list(it.permutations(range(3)))
        for profile in it.product(rows, repeat=6):
            check_profile(profile[:3], profile[3:])
            trials += 1
    print(f'Passed {trials} preference profiles, 1001 residual-network cases, a long stable-list profile, and API boundary checks.')

if __name__ == '__main__': main()
