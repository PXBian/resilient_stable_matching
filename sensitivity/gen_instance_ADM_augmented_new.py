#!/usr/bin/env python3
"""NOR preferences from admissions records. See generate.sh for the experimental settings."""

import argparse
import csv
import hashlib
import io
import math
import multiprocessing as mp
import random
from typing import List, Dict, Tuple, Optional
import numpy as np

# ---------------- Base functions ----------------

def open_csv_reader(path: str, delim: Optional[str] = None):
    f = open(path, newline="")
    if delim is not None:
        reader = csv.reader(f, delimiter=delim)
        return reader, f
    head = f.read(4096)
    f.seek(0)
    try:
        dialect = csv.Sniffer().sniff(head, delimiters=",;\t|")
        reader = csv.reader(f, dialect)
    except csv.Error:
        reader = csv.reader(f, delimiter=",")
    return reader, f


def normalize_header(header: List[str]) -> List[str]:
    return [" ".join(h.strip().lower().split()) for h in header]


def find_cols(header: List[str], variants: Dict[str, List[str]]) -> Dict[str, int]:
    index = {h: i for i, h in enumerate(header)}
    out: Dict[str, int] = {}
    for logical, opts in variants.items():
        hit = None
        for name in opts:
            key = " ".join(name.strip().lower().split())
            if key in index:
                hit = index[key]
                break
        if hit is None:
            raise ValueError(
                f"Missing a column for '{logical}'. Found headers: {list(index.keys())}"
            )
        out[logical] = hit
    return out


def zscore(xs: List[float]) -> List[float]:
    finite = [x for x in xs if math.isfinite(x)]
    if not finite:
        return [0.0] * len(xs)
    mu = sum(finite) / len(finite)
    var = sum((x - mu) ** 2 for x in finite) / len(finite)
    sd = math.sqrt(var) if var > 0 else 1.0
    def norm(x: float) -> float:
        if not math.isfinite(x):
            return -10.0 if x < 0 else 10.0
        return (x - mu) / sd
    return [norm(x) for x in xs]


def verify_complete_no_ties(
    x_prefs: Dict[str, List[str]],
    y_prefs: Dict[str, List[str]],
    x_ids: List[str],
    y_ids: List[str],
) -> Dict[str, bool]:
    def is_complete(pref_dict, other_side):
        exp = set(other_side)
        return all(len(lst) == len(other_side) and set(lst) == exp for lst in pref_dict.values())
    def has_ties(pref_dict):
        return any(len(lst) != len(set(lst)) for lst in pref_dict.values())
    return {
        "complete_x_over_y": is_complete(x_prefs, y_ids),
        "complete_y_over_x": is_complete(y_prefs, x_ids),
        "no_ties_x_over_y": not has_ties(x_prefs),
        "no_ties_y_over_x": not has_ties(y_prefs),
    }


_ADM_POOL_CTX = None


def _stable_seed(*parts: object) -> int:
    payload = "||".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")


def gumbel(rng: Optional[random.Random] = None) -> float:
    if rng is None:
        u = random.random()
    else:
        u = rng.random()
    return -math.log(-math.log(max(u, 1e-12)))


def pl_permutation(scores: List[float], temperature: float, rng: Optional[random.Random] = None) -> List[int]:
    if temperature <= 0:
        raise ValueError("temperature must be > 0")
    noisy = [(i, scores[i] / temperature + gumbel(rng)) for i in range(len(scores))]
    noisy.sort(key=lambda t: (-t[1], t[0]))
    return [i for (i, _) in noisy]


def _init_adm_pool(ctx):
    global _ADM_POOL_CTX
    _ADM_POOL_CTX = ctx

# ---------------- Data Augmentation ----------------

def generate_synthetic_scores(
    existing_pri_scores: List[float],
    existing_acc_scores: List[float],
    target_count: int,
    seed: int,
) -> Tuple[List[float], List[float]]:
    """
    Generate synthetic priority and accepted_ratio scores based on existing distribution.

    Uses bootstrap resampling with added noise to maintain diversity and prevent
    score concentration that would reduce rotation count.
    """
    random.seed(seed)
    np.random.seed(seed)

    # Compute std of existing scores for noise scaling
    pri_array = np.array(existing_pri_scores)
    acc_array = np.array([x for x in existing_acc_scores if math.isfinite(x)])

    pri_std = np.std(pri_array) if len(pri_array) > 1 else 1.0

    if len(acc_array) > 0:
        acc_std = np.std(acc_array) if len(acc_array) > 1 else 1.0
    else:
        acc_std = 0.2

    # Generate synthetic scores
    n_needed = target_count - len(existing_pri_scores)
    if n_needed > 0:
        # Vectorized bootstrap resampling with noise
        indices = np.random.randint(0, len(existing_pri_scores), size=n_needed)
        base_pri_arr = np.array(existing_pri_scores)[indices]
        base_acc_arr = np.array(existing_acc_scores)[indices]

        pri_noise = np.random.normal(0, pri_std * 0.15, size=n_needed)
        synthetic_pri = (base_pri_arr + pri_noise).tolist()

        # For acc: only add noise where finite; keep -inf as is
        acc_finite_mask = np.isfinite(base_acc_arr)
        acc_noise = np.where(acc_finite_mask,
                             np.random.normal(0, acc_std * 0.15, size=n_needed),
                             0.0)
        synthetic_acc_arr = np.where(acc_finite_mask,
                                     np.clip(base_acc_arr + acc_noise, -1.0, 2.0),
                                     base_acc_arr)
        synthetic_acc = synthetic_acc_arr.tolist()

        return list(existing_pri_scores) + synthetic_pri, list(existing_acc_scores) + synthetic_acc

    return existing_pri_scores, existing_acc_scores

# ---------------- Enhanced Data Loading ----------------

def load_rows_augmented(
    path: Optional[str],
    n: int,
    sample_rows: bool,
    delim: Optional[str],
    augment: bool = True,
    seed: int = 0,
    max_real: Optional[int] = None,
) -> Tuple[List[float], List[float]]:
    """
    Load rows with augmentation support.
    Returns two aligned score lists of length n:
      - pri_scores: for ranking Y as seen by X (invert so lower Priority => higher score)
      - acc_scores: for ranking X as seen by Y (Accepted Offer / Admission Offer)
    """
    if path is None:
        # The order of the DBH export matters for both the baseline and the bootstrap.
        fh = io.StringIO("Priority,Admission Offer,Accepted Offer\n" + "\n".join(NOR_ROWS.split()))
        reader = csv.reader(fh)
    else:
        reader, fh = open_csv_reader(path, delim)
    try:
        header = next(reader)
    except StopIteration:
        fh.close()
        raise ValueError("Empty file.")

    header_norm = normalize_header(header)

    # Accept common header variants
    idx = find_cols(
        header_norm,
        {
            "priority": ["priority"],
            "accepted_offer": ["accepted offer", "accepted_offer"],
            "admission_offer": ["admission offer", "admission_offer"],
        },
    )
    ip = idx["priority"]
    iao = idx["accepted_offer"]
    iadm = idx["admission_offer"]

    rows: List[Tuple[float, float]] = []
    for row in reader:
        # Skip bad rows
        if max(ip, iao, iadm) >= len(row):
            continue
        try:
            pr_raw = row[ip]
            acc_raw = row[iao]
            adm_raw = row[iadm]
            # Handle thousand separators or spaces if present
            pr = float(str(pr_raw).replace(",", "").strip())
            acc = float(str(acc_raw).replace(",", "").strip())
            adm = float(str(adm_raw).replace(",", "").strip())
        except Exception:
            continue

        # NaN check
        if not (pr == pr and acc == acc and adm == adm):
            continue

        # Convert to scores:
        # Priority: smaller is better -> score = -priority (larger score = better)
        pri_score = -pr

        # Accepted ratio: handle zero/neg admissions robustly
        acc_ratio = (acc / adm) if adm > 0 else float("-inf")

        rows.append((pri_score, acc_ratio))

    fh.close()

    # Bootstrap-sensitivity runs: keep a random subset of max_real of the n real rows a
    # default run would use, and bootstrap the rest of n from that subset.
    if max_real is not None and max_real < min(n, len(rows)):
        rows = random.Random(seed).sample(rows[:n], max_real)

    if len(rows) < n:
        if augment:
            print(f"Augmenting data: have {len(rows)} valid rows, need {n}")
            # Use all available rows, then generate synthetic
            pri_scores = [a for (a, _) in rows]
            acc_scores = [b for (_, b) in rows]

            # Generate synthetic scores
            pri_scores, acc_scores = generate_synthetic_scores(
                pri_scores, acc_scores, n, seed
            )
            print(f"  Generated {n - len(rows)} synthetic rows")
            return pri_scores, acc_scores
        else:
            raise ValueError(f"Only {len(rows)} valid rows; requested n={n}.")

    if sample_rows and len(rows) > n:
        rows = random.sample(rows, n)
    else:
        rows = rows[:n]

    pri_scores = [a for (a, _) in rows]
    acc_scores = [b for (_, b) in rows]
    return pri_scores, acc_scores

# ---------------- Latent Factor Model (Multi-dimensional signals) ----------------

def generate_latent_factors(
    n: int,
    latent_dim: int,
    seed: int
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Generate latent factor vectors for X and Y agents.
    Each agent gets a unique multi-dimensional feature vector.
    This increases signal dimensionality from 1D to latent_dim dimensions.

    Similar to how RAP uses topics and FOOD uses locations - but for ADM,
    we generate synthetic factors since the raw data only has 1D signals.
    """
    np.random.seed(seed)

    # Generate factor vectors: each agent has a unique vector in latent_dim space
    # Use normal distribution with unit variance for diversity
    x_factors = np.random.normal(0, 1.0, size=(n, latent_dim)).astype(np.float32)
    y_factors = np.random.normal(0, 1.0, size=(n, latent_dim)).astype(np.float32)

    # Normalize to unit length for stable dot products
    x_norms = np.linalg.norm(x_factors, axis=1, keepdims=True)
    x_norms = np.where(x_norms > 0, x_norms, 1.0)
    x_factors = x_factors / x_norms

    y_norms = np.linalg.norm(y_factors, axis=1, keepdims=True)
    y_norms = np.where(y_norms > 0, y_norms, 1.0)
    y_factors = y_factors / y_norms

    return x_factors, y_factors

def auto_scale_latent_dim(n: int, user_specified: int) -> int:
    """
    Auto-scale latent dimension based on n, similar to gen_rotation_max.py.
    This ensures good diversity for large n without requiring user to tune.

    If user_specified == 0: disable latent factors
    If user_specified == 8 (default): auto-scale based on n
    If user_specified > 0 and != 8: use user's value
    """
    if user_specified == 0:
        return 0  # User explicitly disabled

    if user_specified != 8:
        return user_specified  # User explicitly set a custom value

    # Auto-scale: sqrt(n) / 100, clamped to [4, 16]
    # For n ≤ 160000: floor dominates, always returns 4
    # For n=1000000: returns 10; for n=2560000: returns 16 (ceiling)
    auto_dim = max(4, min(16, int(np.sqrt(n) / 100)))
    return auto_dim

# ---------------- Optimized Preference Building ----------------

def _x_pref_task(i: int) -> Tuple[str, List[str]]:
    ctx = _ADM_POOL_CTX
    x_ids = ctx["x_ids"]
    y_ids = ctx["y_ids"]
    scores = np.array(ctx["pri_scores"], dtype=np.float64)

    if ctx["x_factors"] is not None and ctx["y_factors"] is not None:
        factor_similarity = np.dot(ctx["x_factors"][i], ctx["y_factors"].T)
        scores += ctx["latent_weight"] * factor_similarity.astype(np.float64)

    if ctx["individual_noise_scale"] > 0:
        for j in range(ctx["n"]):
            pair_hash = _stable_seed("pair_noise_x_y", x_ids[i], y_ids[j])
            pair_rng = random.Random(pair_hash)
            scores[j] += pair_rng.gauss(0, ctx["individual_noise_scale"])

    scores_norm = zscore(scores.tolist())
    row_rng = random.Random(_stable_seed("pl_row_x", ctx["seed"], i))
    order = pl_permutation(scores_norm, ctx["temp_x"], rng=row_rng)
    return x_ids[i], [y_ids[j] for j in order]


def _y_pref_task(j: int) -> Tuple[str, List[str]]:
    ctx = _ADM_POOL_CTX
    x_ids = ctx["x_ids"]
    y_ids = ctx["y_ids"]
    scores = np.array(ctx["acc_scores"], dtype=np.float64)

    if ctx["x_factors"] is not None and ctx["y_factors"] is not None:
        factor_similarity = np.dot(ctx["y_factors"][j], ctx["x_factors"].T)
        scores += ctx["latent_weight"] * factor_similarity.astype(np.float64)

    if ctx["individual_noise_scale"] > 0:
        for i in range(ctx["n"]):
            pair_hash = _stable_seed("pair_noise_y_x", y_ids[j], x_ids[i])
            pair_rng = random.Random(pair_hash)
            scores[i] += pair_rng.gauss(0, ctx["individual_noise_scale"])

    scores_norm = zscore(scores.tolist())
    row_rng = random.Random(_stable_seed("pl_row_y", ctx["seed"], j))
    order = pl_permutation(scores_norm, ctx["temp_y"], rng=row_rng)
    return y_ids[j], [x_ids[i] for i in order]


def build_preferences_individual_optimized(
    pri_scores: List[float],
    acc_scores: List[float],
    temp_x: float,
    temp_y: float,
    individual_noise_scale: float = 0.0,
    latent_dim: int = 0,
    latent_weight: float = 1.0,
    seed: int = 0,
    workers: int = 1,
) -> Tuple[List[str], List[str], Dict[str, List[str]], Dict[str, List[str]]]:
    """
    Optimized version with batch processing for large n.

    Enhanced with multi-dimensional signals:
    1. Latent factor model: each agent has a unique feature vector
    2. Pair-wise matching scores based on factor similarity
    3. Individual noise for additional diversity

    Without latent factors all agents share the same global score vector and thus
    produce near-identical preferences. Latent factors give each agent a unique
    feature vector so inner products xᵢ·yⱼ differ per pair, breaking the shared
    ranking and enriching the rotation poset structure.
    """
    random.seed(seed)
    np.random.seed(seed)

    n = len(pri_scores)
    x_ids = [f"x{i+1}" for i in range(n)]
    y_ids = [f"y{i+1}" for i in range(n)]

    x_factors = None
    y_factors = None
    if latent_dim > 0:
        print(f"  Generating {latent_dim}-dimensional latent factors for {n} agents...")
        x_factors, y_factors = generate_latent_factors(n, latent_dim, seed)
        print(f"  Using latent weight: {latent_weight}")

    print(f"Building X preferences (institutions → students) for {n} agents...")
    if individual_noise_scale > 0:
        print(f"  Using individual noise scale: {individual_noise_scale}")

    effective_workers = max(1, workers)
    pool_ctx = {
        "pri_scores": pri_scores,
        "acc_scores": acc_scores,
        "x_ids": x_ids,
        "y_ids": y_ids,
        "x_factors": x_factors,
        "y_factors": y_factors,
        "latent_weight": latent_weight,
        "individual_noise_scale": individual_noise_scale,
        "temp_x": temp_x,
        "temp_y": temp_y,
        "seed": seed,
        "n": n,
    }

    x_prefs: Dict[str, List[str]] = {}
    if effective_workers == 1:
        _init_adm_pool(pool_ctx)
        for i in range(n):
            key, pref = _x_pref_task(i)
            x_prefs[key] = pref
    else:
        print(f"  Parallel workers: {effective_workers}")
        try:
            with mp.Pool(processes=effective_workers, initializer=_init_adm_pool, initargs=(pool_ctx,)) as pool:
                for key, pref in pool.imap(_x_pref_task, range(n), chunksize=1):
                    x_prefs[key] = pref
        except (PermissionError, OSError) as exc:
            print(f"  Warning: parallel execution unavailable ({exc}); falling back to single worker.")
            _init_adm_pool(pool_ctx)
            for i in range(n):
                key, pref = _x_pref_task(i)
                x_prefs[key] = pref

    print(f"Building Y preferences (students → institutions) for {n} agents...")
    y_prefs: Dict[str, List[str]] = {}
    if effective_workers == 1:
        _init_adm_pool(pool_ctx)
        for j in range(n):
            key, pref = _y_pref_task(j)
            y_prefs[key] = pref
    else:
        try:
            with mp.Pool(processes=effective_workers, initializer=_init_adm_pool, initargs=(pool_ctx,)) as pool:
                for key, pref in pool.imap(_y_pref_task, range(n), chunksize=1):
                    y_prefs[key] = pref
        except (PermissionError, OSError) as exc:
            print(f"  Warning: parallel execution unavailable ({exc}); falling back to single worker.")
            _init_adm_pool(pool_ctx)
            for j in range(n):
                key, pref = _y_pref_task(j)
                y_prefs[key] = pref

    return x_ids, y_ids, x_prefs, y_prefs

# ---------- CLI ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="Optional admissions CSV/TSV instead of the 5,000 DBH rows used in the paper.")
    ap.add_argument("-n", type=int, required=True, help="Number of agents per side.")
    ap.add_argument("--seed", type=int, default=0, help="RNG seed for reproducibility.")
    ap.add_argument("--sample-rows", action="store_true", help="Sample which rows to use (vs take first n).")
    ap.add_argument("--temp-x", type=float, default=0.9, help="Temperature for X (higher = more rotation, default: 0.9).")
    ap.add_argument("--temp-y", type=float, default=0.9, help="Temperature for Y (higher = more rotation, default: 0.9).")
    ap.add_argument("--individual-noise", type=float, default=0.0,
                    help="Scale of individual noise for preference diversity (higher = more rotation, default: 0.0 = disabled)")
    ap.add_argument("--latent-dim", type=int, default=8,
                    help="Dimension of latent factors for multi-dimensional signals (0 = disabled, default: 8, auto-scaled with n)")
    ap.add_argument("--latent-weight", type=float, default=1.0,
                    help="Weight of latent factor matching scores (default: 1.0, usually no need to change)")
    ap.add_argument("--delim", default=None,
                    help="Override delimiter (e.g. ',' or '\\t'). If omitted, we auto-detect.")
    ap.add_argument("--out-txt", required=True, help="Output text file (required)")
    ap.add_argument("--augment", type=lambda x: x.lower() in ['true', '1', 'yes'], default=True,
                    help="Enable data augmentation for large n (default: True)")
    ap.add_argument("--workers", type=int, default=1,
                    help="Number of parallel workers for preference building (default: 1; >1 is experimental)")
    ap.add_argument("--max-real", type=int, default=None,
                    help="Keep a random subset of this many of the n real rows and bootstrap the rest (default: all)")
    args = ap.parse_args()

    random.seed(args.seed)

    pri_scores, acc_scores = load_rows_augmented(
        args.csv, args.n, sample_rows=args.sample_rows,
        delim=args.delim, augment=args.augment, seed=args.seed,
        max_real=args.max_real,
    )

    effective_latent_dim = auto_scale_latent_dim(args.n, args.latent_dim)
    if effective_latent_dim > 0:
        if args.latent_dim == 8:  # Using default, show auto-scaling
            print(f"Using {effective_latent_dim}-dimensional latent factors (auto-scaled for n={args.n})")
        else:
            print(f"Using {effective_latent_dim}-dimensional latent factors")
    else:
        print("Latent factors disabled (using 1D signals only)")

    x_ids, y_ids, x_prefs_ids, y_prefs_ids = build_preferences_individual_optimized(
        pri_scores, acc_scores, args.temp_x, args.temp_y,
        individual_noise_scale=args.individual_noise,
        latent_dim=effective_latent_dim,
        latent_weight=args.latent_weight,
        seed=args.seed,
        workers=args.workers,
    )

    check = verify_complete_no_ties(x_prefs_ids, y_prefs_ids, x_ids, y_ids)

    if not all(check.values()):
        print("Warning: Verification failed!")
        for k, v in check.items():
            if not v:
                print(f"  {k}: {v}")

    # Build index mappings (always use 0-based indices)
    x_to_idx = {x: i for i, x in enumerate(x_ids)}
    y_to_idx = {y: j for j, y in enumerate(y_ids)}

    # Convert prefs to indices (0-based)
    X_prefs = [[y_to_idx[y] for y in x_prefs_ids[x]] for x in x_ids]
    Y_prefs = [[x_to_idx[x] for x in y_prefs_ids[y]] for y in y_ids]

    # Output: simple format - first n lines are X side, next n lines are Y side
    with open(args.out_txt, "w") as f:
        # X side: n lines, each with n integers (0-based indices)
        for pref_list in X_prefs:
            f.write(" ".join(str(x) for x in pref_list) + "\n")
        # Y side: n lines, each with n integers (0-based indices)
        for pref_list in Y_prefs:
            f.write(" ".join(str(x) for x in pref_list) + "\n")
    print(f"Wrote TXT: {args.out_txt} ({len(X_prefs)} + {len(Y_prefs)} = {len(X_prefs) + len(Y_prefs)} lines)")

# Aggregate admissions data from HK-dir/DBH, table 379 (NLOD 2.0).
# https://dbh.hkdir.no/dbhapiklient  https://data.norge.no/nlod/en/2.0
# First 5,000 records in the original export order. Each whitespace-separated
# triple is priority,admission_offers,accepted_offers. All other fields were removed.
NOR_ROWS = """
1,7,7 2,0,0 3,0,0 1,8,7 2,0,0 5,0,0 5,0,0 2,0,0 1,3,3 3,3,0 4,0,0 6,0,0 5,0,0 1,18,14 2,0,0 3,0,0
2,0,0 9,0,0 2,4,0 7,0,0 6,0,0 1,0,0 5,0,0 1,0,0 2,0,0 1,4,4 2,0,0 4,0,0 2,3,3 4,0,0 4,0,0 1,0,0
1,0,0 1,0,0 4,0,0 2,0,0 7,0,0 6,0,0 7,0,0 3,0,0 6,0,0 2,0,0 7,0,0 5,0,0 1,7,4 1,19,19 4,0,0 2,0,0
1,14,9 7,0,0 9,0,0 2,0,0 4,0,0 3,0,0 9,0,0 8,0,0 1,10,7 7,0,0 6,0,0 8,0,0 4,0,0 9,0,0 3,0,0 4,0,0
8,0,0 2,0,0 3,0,0 3,0,0 1,4,4 1,4,0 6,0,0 1,12,8 2,0,0 5,0,0 11,0,0 2,0,0 3,0,0 2,13,9 4,0,0 4,0,0
4,0,0 1,4,4 3,0,0 2,0,0 10,0,0 1,0,0 1,5,4 5,0,0 1,0,0 5,0,0 1,0,0 4,0,0 4,0,0 1,0,0 5,0,0 3,0,0
3,0,0 7,0,0 3,0,0 3,0,0 4,0,0 1,11,11 1,21,19 1,3,3 1,3,0 4,0,0 1,28,26 3,4,4 4,0,0 1,8,8 2,0,0
2,0,0 1,39,33 2,0,0 2,0,0 6,0,0 7,0,0 1,0,0 5,0,0 2,3,0 2,0,0 8,0,0 6,0,0 1,3,0 4,0,0 6,0,0 5,0,0
2,0,0 1,0,0 3,0,0 2,3,3 1,3,0 2,3,0 2,0,0 9,0,0 4,0,0 3,0,0 3,0,0 1,6,4 1,4,3 2,0,0 3,0,0 1,12,10
2,0,0 3,3,3 4,0,0 3,0,0 5,0,0 1,19,13 1,8,7 3,0,0 3,0,0 2,0,0 8,0,0 4,0,0 1,0,0 1,6,3 2,0,0 2,0,0
2,0,0 2,0,0 3,0,0 3,0,0 5,0,0 5,0,0 1,0,0 2,3,0 3,0,0 1,10,10 3,0,0 4,0,0 2,3,0 1,0,0 2,0,0 2,6,6
2,7,5 1,6,3 10,0,0 4,0,0 2,0,0 2,0,0 3,0,0 2,0,0 1,9,7 2,48,38 4,0,0 1,18,14 8,0,0 1,62,49 4,0,0
7,0,0 5,0,0 3,0,0 2,0,0 5,0,0 3,0,0 3,0,0 6,0,0 2,0,0 6,0,0 8,0,0 3,5,4 5,0,0 3,0,0 4,0,0 2,0,0
4,0,0 3,0,0 2,5,4 3,0,0 1,0,0 3,0,0 2,4,3 1,17,15 7,0,0 5,0,0 5,0,0 12,0,0 6,0,0 3,0,0 2,3,0 1,0,0
2,8,6 9,0,0 4,0,0 1,6,4 3,9,4 3,0,0 4,3,0 5,0,0 2,5,4 7,0,0 2,0,0 4,0,0 1,17,12 6,0,0 2,0,0
1,13,13 2,4,4 1,16,12 1,4,3 7,0,0 4,0,0 3,4,3 1,0,0 1,4,0 5,0,0 4,0,0 4,0,0 3,4,4 1,10,10 6,0,0
2,10,8 5,0,0 4,4,3 1,0,0 5,5,0 2,0,0 1,6,5 4,0,0 1,0,0 10,0,0 5,0,0 5,0,0 1,0,0 1,0,0 2,0,0
1,25,24 1,10,9 2,0,0 1,3,3 2,0,0 1,25,17 9,0,0 1,211,126 3,10,3 5,0,0 2,19,7 3,4,0 4,3,0 6,3,0
8,0,0 2,6,0 10,0,0 1,42,31 3,5,0 6,0,0 7,0,0 7,0,0 2,8,5 2,15,8 3,0,0 1,47,33 3,11,3 9,0,0 10,0,0
3,4,0 1,61,34 3,0,0 8,0,0 1,247,203 10,0,0 6,0,0 2,6,3 1,27,27 3,0,0 2,3,0 9,0,0 3,0,0 4,4,0 5,0,0
1,17,11 7,0,0 10,0,0 5,6,4 5,3,0 3,0,0 4,4,0 6,3,0 2,0,0 1,59,47 2,5,3 8,0,0 8,0,0 7,0,0 4,0,0
2,8,4 1,116,74 2,0,0 1,22,19 9,0,0 1,12,12 1,10,10 1,15,15 1,6,6 8,0,0 1,236,169 9,0,0 4,10,0
29,0,0 1,69,45 7,4,0 23,12,0 4,10,3 24,7,0 10,0,0 7,0,0 2,16,3 9,0,0 10,0,0 3,0,0 7,0,0 27,0,0
1,33,27 10,0,0 5,6,0 3,0,0 3,12,0 2,0,0 10,0,0 8,0,0 1,368,257 3,5,0 5,0,0 2,102,49 6,5,0 23,12,4
2,13,9 1,58,41 24,11,6 6,4,0 8,0,0 2,29,12 23,11,0 2,6,0 4,7,3 21,36,19 5,3,0 26,3,0 22,13,0 7,0,0
24,6,0 8,0,0 3,10,0 25,4,0 1,81,53 5,5,0 25,4,0 10,0,0 27,3,0 2,35,16 6,3,0 28,0,0 4,9,0 8,0,0
28,0,0 21,18,10 9,0,0 3,10,4 6,0,0 22,22,0 1,31,22 1,12,6 8,0,0 4,24,12 7,7,4 10,0,0 2,0,0 2,0,0
5,0,0 6,0,0 1,33,33 9,0,0 7,0,0 10,0,0 1,27,17 3,0,0 2,0,0 3,13,6 9,0,0 2,27,12 8,0,0 1,92,60
1,21,21 3,19,6 3,0,0 3,0,0 4,3,0 2,5,4 22,28,9 6,3,0 3,50,21 7,0,0 21,131,98 25,3,0 9,3,0 6,9,4
30,0,0 5,22,12 9,0,0 26,7,0 5,0,0 4,0,0 27,0,0 29,0,0 1,57,37 28,0,0 1,15,8 1,141,111 1,199,157
1,78,64 23,8,0 25,0,0 3,10,0 22,9,0 5,0,0 4,6,3 26,0,0 5,11,4 22,21,0 2,9,3 29,0,0 22,0,0 6,0,0
1,26,15 3,0,0 28,4,0 2,19,10 30,0,0 27,0,0 8,0,0 3,0,0 24,6,0 9,0,0 21,11,8 29,0,0 23,9,0 24,0,0
22,10,0 5,0,0 7,0,0 23,0,0 2,18,8 4,14,4 1,599,464 28,0,0 1,36,23 9,0,0 29,0,0 10,0,0 2,5,0
1,36,26 25,0,0 8,0,0 10,0,0 26,0,0 7,0,0 26,5,0 27,0,0 8,0,0 21,13,6 4,0,0 3,11,3 23,12,0 10,5,0
24,3,0 24,12,0 1,20,7 5,0,0 27,0,0 6,3,0 26,5,0 2,14,6 3,8,3 27,5,0 4,0,0 8,0,0 30,0,0 9,0,0 5,0,0
25,5,0 6,0,0 30,0,0 1,32,20 7,0,0 21,16,7 21,35,16 25,3,0 2,16,3 7,0,0 3,0,0 2,6,0 28,0,0 4,12,0
25,7,0 2,14,8 8,3,0 10,0,0 9,0,0 6,0,0 23,10,0 5,5,3 28,3,0 29,0,0 26,0,0 8,17,3 6,0,0 9,0,0 3,0,0
9,0,0 1,31,14 1,19,11 4,3,0 7,3,0 10,0,0 21,39,25 24,7,0 27,3,0 30,3,0 7,0,0 1,45,27 3,0,0
21,39,17 8,0,0 28,5,0 3,9,4 1,28,17 10,0,0 2,0,0 9,0,0 24,6,0 1,20,15 3,3,0 6,0,0 4,0,0 10,0,0
22,28,0 22,16,3 27,4,0 4,14,6 6,0,0 29,3,0 7,0,0 2,7,0 9,0,0 3,14,7 30,0,0 5,6,0 29,0,0 2,10,0
10,0,0 8,0,0 7,16,7 6,18,9 3,3,0 5,10,0 1,60,60 1,68,68 1,97,97 1,99,82 1,21,18 1,6,6 2,3,3 2,0,0
2,8,0 4,0,0 1,94,86 2,0,0 1,11,10 4,0,0 1,21,18 1,114,87 2,0,0 1,70,67 3,0,0 2,17,13 2,0,0 3,0,0
2,0,0 1,8,7 4,0,0 2,0,0 3,3,0 27,0,0 10,0,0 23,0,0 25,0,0 3,7,0 23,3,0 8,0,0 8,0,0 2,5,0 3,0,0
26,0,0 28,0,0 6,0,0 1,25,16 1,26,15 21,0,0 5,0,0 6,0,0 21,5,0 3,0,0 9,0,0 27,0,0 4,0,0 26,0,0
25,0,0 29,0,0 2,7,0 6,0,0 9,0,0 22,3,0 7,0,0 29,0,0 7,0,0 4,3,0 5,0,0 9,0,0 22,3,0 1,16,14 10,0,0
7,0,0 10,0,0 3,0,0 21,13,4 1,176,132 23,5,0 22,5,0 7,0,0 8,0,0 22,0,0 1,4,0 1,26,11 8,0,0 10,0,0
3,3,0 10,0,0 22,0,0 25,0,0 4,3,0 4,0,0 3,3,0 5,0,0 23,0,0 2,0,0 2,0,0 2,0,0 24,0,0 27,0,0 6,0,0
8,0,0 26,0,0 5,0,0 5,0,0 25,0,0 6,0,0 30,0,0 9,0,0 4,0,0 21,0,0 8,0,0 1,14,9 28,0,0 9,0,0 23,0,0
1,11,8 7,0,0 24,0,0 28,3,0 1,61,25 24,4,0 1,63,50 2,14,0 21,0,0 4,4,0 26,3,0 25,0,0 2,3,0 27,0,0
1,102,93 5,0,0 24,4,0 7,0,0 22,4,0 2,0,0 2,3,0 30,0,0 2,16,7 5,0,0 5,0,0 21,0,0 29,0,0 22,3,0
26,0,0 23,0,0 10,0,0 2,0,0 8,0,0 10,0,0 7,0,0 8,0,0 5,0,0 8,0,0 30,0,0 9,0,0 7,0,0 4,0,0 5,0,0
2,0,0 4,0,0 1,0,0 6,0,0 26,0,0 10,0,0 2,0,0 24,0,0 1,8,5 25,0,0 3,0,0 4,0,0 1,17,11 9,0,0 26,0,0
4,0,0 10,0,0 27,0,0 21,5,0 3,0,0 21,3,0 1,14,13 3,0,0 7,0,0 3,0,0 1,13,12 24,0,0 6,0,0 27,0,0
8,0,0 6,0,0 10,0,0 6,0,0 26,0,0 3,0,0 9,0,0 30,0,0 7,0,0 9,0,0 2,0,0 9,0,0 22,0,0 6,0,0 2,4,3
2,0,0 1,15,10 1,84,64 2,3,0 4,0,0 2,0,0 1,21,14 1,16,13 3,0,0 1,80,64 3,0,0 1,66,56 1,21,16 1,7,6
2,0,0 3,0,0 3,0,0 2,0,0 4,0,0 2,9,5 2,7,0 3,0,0 1,22,9 1,11,9 2,0,0 1,72,54 2,0,0 3,0,0 4,0,0
2,13,9 3,0,0 1,77,67 1,12,7 2,0,0 4,0,0 3,0,0 2,6,5 3,0,0 3,0,0 3,0,0 2,11,7 1,12,11 1,85,72 2,4,0
1,27,22 2,4,0 2,3,3 1,55,38 1,121,67 22,19,0 3,0,0 4,0,0 4,9,0 3,0,0 5,0,0 2,0,0 2,49,13 6,0,0
21,42,10 10,0,0 4,0,0 3,0,0 10,0,0 3,10,0 2,0,0 1,22,10 28,6,0 25,6,0 2,8,3 1,29,14 4,0,0 24,17,6
9,0,0 2,0,0 23,31,13 29,0,0 3,0,0 5,0,0 23,4,0 27,7,0 29,7,0 5,0,0 26,12,0 1,65,41 5,0,0 25,10,3
26,0,0 30,0,0 1,19,14 28,0,0 3,0,0 4,0,0 8,0,0 28,6,3 8,0,0 1,18,10 4,0,0 3,21,5 1,64,29 2,0,0
4,0,0 2,3,0 2,20,11 4,0,0 2,0,0 6,6,0 4,0,0 1,6,0 3,0,0 22,72,26 22,5,0 10,0,0 7,0,0 3,0,0 4,0,0
26,0,0 6,0,0 2,0,0 25,0,0 3,0,0 27,0,0 2,3,0 7,0,0 29,0,0 9,0,0 9,0,0 28,0,0 2,0,0 30,0,0 5,0,0
10,0,0 1,49,35 3,0,0 3,0,0 7,0,0 3,0,0 21,4,0 8,0,0 2,8,0 21,254,176 6,0,0 3,0,0 10,0,0 6,0,0
24,0,0 2,6,4 1,85,40 1,3,3 1,35,23 3,12,0 9,0,0 24,12,0 2,5,0 27,0,0 7,0,0 6,9,0 8,0,0 23,13,0
3,0,0 1,127,96 4,0,0 8,0,0 27,5,0 9,0,0 22,0,0 26,7,0 29,0,0 4,0,0 2,9,4 1,15,10 30,0,0 2,3,0
25,0,0 29,3,0 4,5,0 1,14,8 5,4,0 4,0,0 3,0,0 21,8,3 28,0,0 1,110,61 7,0,0 4,0,0 8,0,0 1,12,8
23,7,0 24,3,0 3,4,0 25,6,0 5,7,5 7,7,3 25,0,0 10,0,0 2,17,8 3,3,0 4,9,0 22,4,0 7,0,0 4,0,0 22,14,4
23,0,0 21,3,0 2,5,0 28,0,0 29,0,0 22,0,0 24,0,0 6,0,0 21,3,0 8,0,0 9,0,0 9,0,0 24,0,0 21,23,14
27,0,0 24,7,0 4,0,0 1,19,14 28,0,0 1,242,186 26,0,0 10,4,0 23,8,0 1,76,48 30,0,0 2,0,0 2,0,0 1,6,3
1,3,0 2,0,0 3,0,0 7,0,0 10,0,0 7,0,0 1,105,68 7,0,0 2,9,4 8,0,0 10,0,0 4,0,0 9,0,0 4,0,0 3,8,0
2,0,0 1,49,33 2,0,0 4,7,0 8,0,0 7,0,0 4,0,0 10,0,0 5,3,0 6,0,0 9,0,0 6,0,0 2,32,13 10,0,0 2,11,5
1,36,14 1,44,28 5,0,0 1,15,14 5,0,0 8,0,0 1,24,19 3,0,0 9,0,0 6,3,0 8,0,0 3,13,0 3,8,3 5,4,0 6,0,0
9,0,0 1,4,3 2,0,0 1,0,0 2,0,0 2,0,0 1,4,0 1,0,0 1,0,0 3,0,0 2,0,0 1,7,4 2,4,0 2,0,0 2,0,0 2,0,0
3,0,0 1,25,22 1,3,3 3,0,0 1,3,0 2,0,0 1,28,21 1,49,33 1,34,23 2,8,6 3,0,0 2,0,0 3,0,0 1,0,0 3,0,0
4,0,0 2,5,3 2,0,0 4,0,0 3,0,0 2,0,0 1,0,0 1,4,3 2,0,0 1,0,0 3,0,0 1,0,0 2,0,0 3,0,0 4,0,0 3,0,0
1,68,61 1,9,5 4,0,0 2,4,0 1,7,4 2,0,0 4,0,0 3,0,0 2,0,0 1,3,0 2,0,0 2,0,0 3,0,0 3,0,0 3,0,0
1,60,52 2,0,0 3,0,0 1,4,3 2,5,3 1,3,0 3,0,0 2,0,0 1,33,25 1,4,4 4,0,0 3,0,0 1,0,0 3,0,0 1,4,0
4,0,0 4,0,0 3,0,0 1,4,3 3,0,0 2,3,0 3,0,0 1,26,19 2,8,6 2,0,0 2,0,0 2,0,0 3,0,0 1,84,74 4,0,0
1,0,0 1,0,0 1,16,10 2,10,4 7,0,0 2,0,0 2,0,0 10,0,0 5,0,0 3,5,0 8,0,0 9,0,0 9,0,0 6,0,0 6,0,0
3,5,0 2,4,0 21,5,3 4,0,0 4,0,0 2,0,0 25,0,0 23,5,0 22,4,0 29,0,0 2,0,0 1,87,65 24,0,0 21,7,4 2,9,4
26,0,0 1,18,16 4,0,0 3,0,0 3,0,0 4,0,0 1,24,17 2,5,0 1,18,12 5,3,0 3,0,0 23,0,0 1,0,0 2,0,0 3,0,0
27,0,0 9,0,0 22,3,0 5,0,0 27,0,0 1,0,0 4,0,0 9,0,0 1,72,55 3,0,0 25,0,0 8,0,0 1,9,4 2,8,3 3,0,0
8,0,0 4,0,0 3,0,0 28,0,0 1,32,22 4,0,0 3,0,0 9,0,0 2,5,4 2,0,0 1,46,22 21,11,6 4,0,0 2,0,0 6,0,0
1,9,5 1,18,9 2,0,0 4,0,0 1,93,72 2,0,0 4,0,0 22,0,0 2,3,0 4,0,0 24,4,0 6,0,0 3,0,0 2,0,0 7,0,0
2,0,0 1,8,7 3,0,0 1,29,18 26,0,0 10,0,0 1,11,7 1,6,0 3,0,0 5,0,0 24,0,0 23,0,0 7,0,0 1,0,0 28,0,0
26,0,0 4,0,0 3,0,0 30,0,0 2,0,0 24,0,0 3,0,0 3,4,0 4,0,0 7,0,0 3,0,0 3,5,0 1,32,16 7,0,0 21,9,4
8,0,0 1,5,4 10,0,0 24,0,0 2,3,0 3,0,0 10,0,0 2,26,16 2,0,0 4,0,0 1,6,0 1,38,18 3,0,0 25,15,7 4,0,0
29,0,0 1,38,30 28,4,0 1,121,85 1,37,37 2,0,0 6,0,0 2,0,0 3,0,0 1,24,16 5,0,0 7,0,0 1,8,7 4,0,0
26,4,0 3,0,0 2,0,0 1,15,8 3,4,0 22,57,13 3,0,0 1,27,12 2,0,0 4,0,0 2,0,0 3,0,0 4,0,0 28,0,0 4,0,0
6,0,0 1,20,16 25,0,0 1,15,11 1,66,28 2,9,9 4,0,0 1,15,12 3,0,0 23,24,5 22,7,0 2,11,6 1,88,66 3,0,0
2,0,0 4,0,0 1,36,33 2,3,0 28,0,0 2,16,6 2,3,0 2,0,0 9,0,0 6,0,0 1,117,93 8,0,0 4,0,0 1,23,19 2,0,0
5,0,0 2,0,0 29,0,0 4,0,0 22,0,0 1,15,10 3,0,0 2,4,0 25,0,0 3,0,0 3,0,0 2,0,0 10,0,0 4,0,0 21,9,0
10,0,0 30,0,0 21,6,5 2,0,0 3,0,0 22,3,0 6,0,0 1,15,13 2,0,0 9,0,0 24,0,0 5,0,0 29,0,0 25,3,0 9,0,0
4,0,0 2,4,0 1,20,18 27,3,0 8,0,0 2,0,0 3,5,0 23,4,0 3,0,0 2,0,0 2,0,0 3,0,0 22,3,0 5,0,0 1,34,11
7,0,0 3,0,0 29,0,0 4,0,0 3,0,0 6,0,0 7,0,0 4,0,0 10,0,0 4,0,0 23,4,0 3,0,0 3,0,0 9,0,0 1,51,25
1,9,4 2,0,0 3,0,0 1,23,6 1,5,0 3,0,0 5,0,0 1,25,13 4,0,0 2,8,0 5,0,0 2,4,0 4,0,0 1,19,10 8,0,0
4,0,0 7,0,0 1,40,17 8,0,0 3,0,0 7,0,0 1,30,16 2,6,0 2,0,0 1,23,17 1,13,4 3,0,0 4,0,0 6,0,0 3,0,0
9,0,0 27,7,0 4,0,0 3,3,0 21,0,0 1,13,9 1,36,16 2,0,0 4,0,0 24,15,3 1,305,257 21,40,25 1,63,36
30,3,0 1,35,20 2,0,0 4,0,0 2,0,0 1,24,12 10,0,0 2,3,0 1,130,84 1,0,0 2,16,7 1,20,20 3,0,0 1,0,0
3,0,0 1,6,6 1,3,3 1,216,160 3,0,0 1,26,25 2,9,3 1,27,26 2,3,3 1,28,28 2,0,0 2,0,0 1,42,35
1,200,157 1,4,3 2,0,0 2,0,0 1,21,21 3,0,0 1,76,71 1,3,3 2,0,0 2,0,0 2,0,0 1,681,498 1,88,47 8,0,0
2,83,29 1,220,163 2,10,3 3,14,3 2,16,11 1,68,36 6,9,3 3,0,0 2,0,0 1,37,30 2,85,41 3,0,0 2,0,0
5,22,3 9,0,0 2,12,7 7,0,0 3,0,0 1,224,123 3,5,3 4,22,9 1,47,30 1,101,63 3,50,30 1,52,33 2,16,5
8,0,0 1,89,52 2,29,14 1,189,98 6,0,0 2,5,4 4,0,0 1,78,42 10,0,0 2,17,5 5,0,0 3,0,0 10,3,0 2,35,15
1,157,115 7,3,0 3,5,3 9,0,0 4,0,0 2,46,31 1,10,7 1,0,0 1,3,3 1,0,0 2,0,0 2,0,0 2,0,0 2,0,0 2,39,17
6,0,0 2,6,0 1,48,33 3,16,3 8,0,0 3,17,7 9,0,0 9,0,0 8,3,0 10,0,0 1,69,38 8,3,0 2,29,8 4,16,5 9,0,0
1,53,32 1,171,108 1,59,31 10,0,0 7,3,0 5,5,0 7,0,0 3,23,10 2,31,17 4,5,0 1,43,32 1,32,19 2,3,0
2,0,0 1,42,31 10,0,0 3,0,0 3,0,0 6,3,0 4,8,3 6,3,0 5,0,0 2,16,6 5,8,3 7,3,0 1,218,131 2,0,0 10,0,0
3,8,0 2,40,22 2,9,5 8,0,0 1,61,31 7,4,0 1,35,19 9,3,0 1,69,43 4,13,0 1,50,33 2,0,0 2,0,0 1,35,27
2,0,0 1,39,28 1,38,27 10,0,0 23,4,0 3,0,0 2,22,6 5,4,0 2,3,0 4,8,3 5,9,0 3,0,0 26,0,0 5,11,0
2,12,3 4,7,4 1,149,111 2,34,19 1,59,38 6,5,0 1,56,24 28,0,0 24,3,0 2,4,0 3,11,0 1,54,19 2,17,4
9,0,0 3,0,0 7,5,0 1,85,57 25,0,0 21,19,8 10,0,0 7,0,0 1,118,85 6,6,3 8,0,0 4,3,0 9,0,0 22,5,0
8,0,0 5,3,0 1,72,32 2,31,11 9,0,0 10,0,0 6,0,0 6,0,0 3,14,5 3,25,11 7,4,0 8,0,0 2,4,3 29,0,0
1,25,22 10,0,0 1,0,0 2,0,0 1,3,3 2,0,0 2,0,0 1,3,3 1,82,65 1,3,3 1,96,68 1,16,13 1,3,3 4,0,0 2,0,0
2,0,0 3,0,0 1,0,0 1,42,35 1,39,38 2,0,0 1,32,30 2,0,0 1,0,0 2,0,0 2,0,0 1,11,9 1,8,5 2,10,5 4,4,0
28,0,0 1,3,3 23,14,0 4,17,6 1,130,80 1,191,142 29,0,0 1,47,27 1,66,40 7,4,0 2,0,0 4,0,0 21,28,11
30,0,0 3,0,0 7,0,0 24,0,0 8,0,0 9,0,0 2,3,3 27,0,0 2,3,0 3,0,0 21,86,47 30,0,0 2,31,17 24,3,0
1,119,93 5,5,0 7,0,0 2,3,0 26,5,0 1,18,18 2,4,0 2,42,15 10,0,0 2,0,0 29,0,0 22,26,6 3,12,0 1,0,0
9,0,0 2,0,0 5,0,0 3,3,0 8,0,0 25,4,0 6,0,0 7,0,0 4,3,0 26,0,0 6,6,0 1,23,13 8,0,0 5,6,0 27,0,0
8,5,0 23,8,0 3,21,8 9,0,0 6,0,0 6,0,0 3,0,0 3,3,0 10,0,0 2,25,14 10,0,0 7,0,0 4,0,0 4,0,0
1,251,191 1,54,30 4,4,0 1,0,0 2,7,3 2,0,0 28,0,0 9,0,0 10,0,0 1,45,21 6,0,0 1,38,21 9,0,0 1,44,30
22,16,0 6,0,0 5,0,0 2,0,0 1,57,48 9,0,0 8,0,0 5,0,0 1,102,89 10,0,0 1,30,19 7,0,0 3,0,0 5,0,0
6,0,0 8,0,0 7,0,0 5,0,0 4,0,0 8,0,0 10,0,0 3,12,5 10,0,0 3,0,0 2,0,0 8,0,0 7,0,0 9,0,0 5,0,0 6,0,0
25,0,0 2,8,0 3,0,0 9,4,0 1,280,211 3,7,0 2,4,0 2,0,0 2,3,3 1,10,6 1,32,25 3,0,0 1,37,28 2,4,0
1,22,22 1,28,27 2,0,0 1,24,23 1,24,18 3,0,0 2,15,10 2,0,0 1,99,71 30,0,0 21,7,0 5,0,0 30,0,0 7,0,0
4,3,0 1,13,3 23,4,0 27,0,0 1,37,36 23,7,0 2,20,6 24,0,0 8,0,0 4,0,0 10,0,0 29,0,0 7,0,0 3,7,0
10,0,0 10,0,0 26,0,0 2,4,0 30,0,0 29,0,0 25,3,0 2,13,0 8,0,0 5,0,0 5,3,0 23,8,0 5,3,0 21,15,6
6,0,0 8,0,0 28,4,0 3,0,0 3,6,0 9,0,0 2,19,5 2,25,8 1,41,22 2,0,0 8,0,0 24,7,0 2,0,0 4,7,0 5,0,0
1,44,44 3,6,3 10,0,0 7,0,0 1,10,9 9,0,0 24,3,0 3,0,0 22,7,3 25,3,0 2,0,0 27,3,0 6,0,0 6,0,0 9,0,0
29,0,0 2,5,0 23,0,0 1,57,33 22,7,0 9,0,0 21,14,9 26,0,0 25,4,0 4,0,0 1,13,13 10,0,0 10,0,0 4,0,0
1,22,19 28,0,0 7,0,0 1,40,17 2,3,0 8,0,0 22,4,0 22,0,0 1,40,19 25,3,0 7,0,0 1,53,17 3,0,0 1,9,8
21,6,0 24,4,0 3,3,0 7,0,0 4,0,0 1,57,32 9,0,0 6,5,0 8,0,0 5,3,0 2,8,0 3,3,0 6,0,0 6,0,0 1,53,27
9,0,0 29,0,0 26,0,0 26,0,0 3,0,0 1,117,96 1,92,74 1,134,127 1,88,64 3,0,0 2,0,0 2,0,0 2,4,3
1,189,166 2,4,0 1,44,37 1,6,6 2,3,0 3,0,0 2,10,8 2,4,0 1,40,38 1,221,133 3,3,0 2,0,0 1,54,26
2,10,4 1,11,11 3,0,0 1,23,21 1,40,40 1,11,9 1,16,16 1,38,34 1,36,35 1,48,22 1,15,14 1,12,12
1,101,58 2,0,0 1,30,30 1,14,13 2,6,4 3,0,0 7,0,0 8,0,0 2,0,0 1,53,49 4,0,0 9,0,0 6,0,0 3,4,0
1,12,9 10,0,0 1,51,49 2,0,0 1,41,40 22,5,0 1,16,16 2,0,0 1,102,98 28,0,0 21,29,12 26,3,0 1,32,27
25,0,0 1,6,6 3,0,0 2,0,0 1,25,20 1,9,8 1,96,54 1,33,31 1,19,9 24,4,0 2,0,0 1,44,40 1,48,38 7,0,0
4,0,0 2,0,0 30,0,0 2,13,4 5,0,0 21,18,14 1,152,147 1,23,20 1,13,13 2,5,0 1,4,4 2,0,0 27,0,0 29,0,0
26,0,0 30,0,0 6,0,0 23,8,0 24,0,0 9,0,0 1,57,56 25,0,0 23,8,3 8,0,0 1,55,50 22,15,5 5,0,0 2,0,0
10,0,0 1,57,38 22,4,0 25,0,0 10,0,0 6,0,0 27,0,0 28,0,0 23,0,0 23,0,0 22,0,0 9,0,0 1,12,12 25,0,0
1,88,52 23,0,0 26,4,0 21,6,0 8,0,0 1,8,4 21,5,0 2,3,3 4,0,0 24,0,0 3,3,0 2,0,0 3,0,0 1,0,0 3,0,0
5,0,0 3,0,0 1,5,5 9,0,0 2,0,0 5,0,0 6,0,0 26,0,0 8,0,0 21,6,0 22,4,3 7,0,0 24,0,0 9,0,0 4,0,0
6,0,0 1,16,8 10,0,0 27,0,0 25,0,0 1,9,4 10,0,0 7,0,0 8,0,0 7,0,0 4,0,0 5,0,0 2,3,0 1,0,0 2,15,6
1,3,3 1,189,175 1,36,36 2,0,0 1,113,97 2,0,0 2,15,9 1,16,13 1,125,107 2,0,0 2,38,33 1,0,0 2,0,0
2,30,17 1,4,4 3,7,6 2,0,0 1,24,23 1,0,0 1,0,0 1,23,23 1,0,0 1,182,149 4,0,0 2,0,0 1,26,26 3,0,0
2,0,0 1,6,5 1,31,31 1,0,0 1,0,0 1,126,107 2,11,6 1,134,115 2,0,0 2,0,0 2,0,0 2,0,0 2,35,20 1,0,0
1,18,18 3,6,6 1,5,5 1,240,171 1,167,131 25,0,0 2,23,16 1,5,5 2,68,31 1,0,0 7,0,0 3,13,6 3,0,0
5,9,5 9,0,0 5,0,0 1,51,42 10,0,0 6,5,0 2,8,5 10,0,0 4,0,0 2,0,0 6,0,0 21,10,6 8,0,0 2,0,0 8,0,0
1,10,8 9,0,0 29,0,0 24,0,0 21,0,0 28,0,0 1,159,107 23,3,0 7,0,0 3,8,0 3,8,5 9,0,0 4,4,3 26,0,0
10,0,0 5,0,0 9,0,0 7,0,0 1,94,72 3,3,0 27,0,0 8,0,0 8,0,0 2,16,4 10,0,0 4,5,3 2,6,4 1,38,23 3,0,0
3,0,0 6,0,0 9,0,0 7,0,0 6,0,0 9,0,0 3,5,4 4,0,0 6,0,0 5,5,3 5,0,0 25,3,0 26,0,0 4,0,0 3,0,0 10,0,0
2,8,6 23,0,0 29,0,0 1,112,58 2,24,11 22,6,0 1,99,86 7,0,0 22,9,0 5,7,6 25,0,0 4,10,5 2,0,0 2,22,16
4,15,10 2,3,0 24,0,0 21,11,5 21,0,0 27,0,0 7,4,4 5,0,0 10,0,0 25,0,0 2,4,3 22,0,0 5,0,0 1,29,9
28,0,0 1,64,40 8,0,0 8,0,0 28,0,0 7,0,0 23,3,0 1,14,8 22,0,0 6,0,0 4,0,0 26,5,0 3,0,0 25,0,0
24,5,0 1,20,13 27,0,0 4,4,0 5,0,0 3,9,6 6,3,0 4,0,0 9,0,0 22,5,0 8,0,0 10,0,0 3,0,0 1,461,296
26,0,0 24,6,0 23,10,0 26,0,0 5,0,0 2,3,0 3,0,0 21,31,25 1,38,35 22,7,0 27,0,0 10,0,0 5,0,0 24,3,0
22,3,0 3,0,0 6,0,0 9,0,0 5,0,0 4,0,0 10,0,0 9,0,0 8,0,0 5,4,0 8,0,0 1,51,29 25,3,0 30,0,0 9,0,0
23,3,0 6,0,0 7,0,0 3,11,3 26,0,0 4,0,0 28,0,0 6,0,0 1,20,15 2,0,0 21,12,8 1,94,66 8,0,0 7,0,0
4,11,0 2,0,0 10,0,0 7,0,0 1,41,24 23,5,0 2,23,13 28,0,0 3,0,0 21,8,6 2,3,0 1,12,12 2,0,0 3,0,0
1,24,24 1,13,12 1,25,25 2,0,0 4,7,3 1,91,76 2,8,3 23,3,0 10,0,0 8,3,0 25,0,0 4,0,0 5,11,5 22,0,0
29,0,0 8,0,0 1,13,3 2,34,12 1,26,26 6,0,0 5,0,0 7,0,0 28,0,0 7,3,0 2,6,0 25,4,0 25,3,0 5,0,0
26,3,0 22,14,0 9,0,0 1,4,3 6,3,0 23,7,0 8,0,0 29,0,0 5,0,0 26,0,0 21,13,6 2,0,0 9,0,0 9,0,0 3,7,0
1,54,26 3,19,7 1,28,28 7,0,0 26,5,0 1,53,31 8,0,0 4,14,9 4,0,0 9,0,0 1,19,14 23,7,0 4,0,0 7,4,0
7,0,0 24,0,0 10,0,0 10,0,0 3,0,0 10,0,0 6,0,0 3,0,0 4,10,0 21,16,5 9,4,0 5,4,0 1,100,71 27,3,0
6,3,0 30,0,0 3,5,4 8,0,0 3,22,9 24,0,0 10,0,0 1,45,9 2,18,6 2,17,11 3,9,5 6,0,0 22,5,0 2,0,0
21,4,0 24,0,0 27,0,0 1,8,6 3,0,0 2,6,4 1,4,3 1,47,42 2,0,0 2,9,4 2,0,0 1,20,17 2,0,0 1,20,19
29,0,0 8,0,0 21,4,0 8,0,0 7,0,0 10,0,0 2,15,12 4,5,5 4,3,0 7,0,0 3,0,0 1,61,49 4,6,3 8,0,0 2,0,0
2,6,0 7,0,0 26,0,0 25,0,0 1,24,21 6,0,0 9,0,0 5,0,0 4,0,0 23,0,0 22,3,0 24,0,0 3,8,6 6,0,0 2,0,0
5,0,0 9,0,0 7,0,0 10,0,0 10,0,0 3,9,3 10,0,0 6,0,0 22,6,0 22,4,0 2,0,0 3,0,0 10,0,0 26,0,0 2,4,0
25,0,0 1,16,16 1,79,60 2,12,8 6,0,0 7,0,0 9,0,0 21,12,5 9,0,0 21,6,4 5,0,0 29,0,0 10,0,0 4,0,0
2,12,6 23,0,0 24,3,0 8,0,0 8,0,0 8,0,0 7,0,0 23,6,0 26,0,0 29,0,0 1,82,55 25,0,0 2,0,0 8,0,0
1,19,13 5,0,0 2,8,4 6,0,0 1,0,0 5,0,0 3,5,0 24,4,0 9,0,0 1,22,16 9,0,0 6,0,0 27,0,0 1,36,24 4,3,0
7,0,0 10,0,0 1,24,22 28,0,0 22,6,0 2,9,8 5,0,0 4,5,0 1,29,26 1,40,19 24,3,0 3,0,0 3,5,3 9,0,0
21,5,4 6,0,0 23,4,0 5,0,0 25,0,0 28,0,0 3,3,3 1,36,30 1,40,30 1,0,0 1,10,10 1,181,152 2,0,0 2,3,0
2,8,3 2,9,0 2,0,0 1,17,16 2,8,5 1,151,150 1,3,3 1,23,19 1,156,138 2,0,0 2,30,6 30,0,0 1,104,71
23,4,0 3,0,0 21,3,0 3,0,0 4,0,0 26,0,0 7,0,0 29,0,0 10,0,0 21,10,5 3,0,0 24,0,0 6,0,0 3,11,4 9,0,0
6,6,0 2,0,0 9,0,0 1,82,62 4,12,4 24,3,0 27,6,0 30,0,0 22,9,0 25,3,0 28,0,0 4,5,0 7,6,0 10,3,0
6,10,4 29,0,0 3,16,4 9,0,0 5,6,0 4,13,0 1,29,21 10,0,0 28,0,0 7,0,0 2,0,0 8,0,0 24,3,0 25,3,0
6,5,0 2,9,3 1,61,46 4,10,3 7,8,0 2,16,4 25,0,0 9,0,0 22,3,0 7,0,0 3,10,4 10,0,0 27,0,0 5,7,0
3,20,4 7,0,0 25,0,0 10,0,0 26,0,0 1,28,17 2,4,3 8,0,0 23,6,0 10,0,0 23,3,0 1,32,26 3,6,4 10,0,0
3,26,4 2,25,11 10,4,0 2,10,5 21,10,6 26,0,0 4,0,0 8,5,0 2,16,8 3,4,0 5,3,0 3,31,6 7,10,0 1,37,16
2,5,0 23,0,0 1,38,32 5,20,3 27,3,0 8,0,0 2,0,0 1,36,18 28,0,0 25,0,0 2,62,13 21,16,13 3,13,3
1,26,26 8,9,0 25,0,0 22,6,0 8,0,0 26,0,0 10,6,0 23,4,0 8,0,0 1,118,90 2,15,7 3,0,0 5,0,0 6,0,0
26,0,0 7,0,0 4,0,0 5,0,0 6,0,0 8,0,0 9,0,0 2,37,6 29,0,0 10,0,0 2,0,0 8,0,0 2,22,6 2,0,0 7,0,0
5,9,0 2,5,0 3,4,0 3,0,0 3,47,26 3,0,0 1,18,8 10,0,0 1,59,44 5,0,0 6,0,0 1,24,13 7,6,0 2,0,0 24,3,0
2,88,56 1,61,27 8,0,0 9,0,0 2,3,0 10,0,0 1,46,29 27,0,0 5,13,4 4,9,0 1,67,37 1,5,5 5,0,0 6,5,0
1,121,52 2,0,0 8,3,0 7,0,0 4,0,0 6,0,0 28,0,0 9,0,0 3,4,0 5,0,0 1,31,20 10,0,0 1,192,138 9,0,0
1,19,11 2,25,11 6,0,0 2,42,21 21,18,11 1,101,51 4,14,6 2,0,0 3,22,5 5,5,0 9,0,0 5,10,4 1,31,11
4,28,0 7,0,0 22,7,0 6,4,0 8,0,0 4,0,0 8,0,0 8,7,0 21,5,3 10,0,0 22,7,3 2,3,0 10,0,0 7,0,0 2,0,0
6,7,0 3,16,7 6,5,0 8,0,0 9,0,0 24,4,0 7,0,0 9,0,0 5,13,6 22,0,0 3,0,0 6,0,0 10,0,0 9,0,0 9,5,0
2,0,0 5,0,0 4,13,0 3,5,3 7,0,0 9,0,0 1,5,5 9,5,0 2,16,7 1,31,16 9,0,0 4,0,0 6,0,0 1,6,6 6,0,0
1,116,35 8,0,0 5,0,0 1,9,8 1,100,89 7,0,0 4,0,0 4,18,4 6,0,0 10,0,0 2,0,0 4,0,0 9,0,0 25,0,0 4,0,0
30,0,0 3,0,0 8,0,0 5,0,0 7,0,0 6,0,0 28,0,0 7,0,0 21,0,0 23,0,0 9,0,0 22,8,4 10,0,0 4,0,0 22,0,0
10,0,0 24,0,0 26,0,0 4,0,0 5,0,0 21,13,9 1,0,0 7,0,0 25,0,0 5,0,0 3,0,0 1,8,8 8,0,0 24,4,3 10,0,0
1,23,12 22,0,0 2,8,0 5,3,0 2,0,0 3,6,3 27,0,0 1,9,5 4,4,0 3,0,0 2,6,0 8,0,0 5,0,0 6,0,0 7,0,0
1,7,0 7,0,0 6,0,0 22,6,0 21,5,3 2,0,0 3,0,0 10,0,0 4,0,0 10,0,0 9,0,0 28,0,0 27,0,0 5,0,0 6,0,0
1,0,0 7,0,0 23,0,0 2,0,0 3,0,0 21,66,32 8,0,0 29,0,0 21,4,0 10,0,0 8,0,0 5,0,0 6,0,0 21,56,45
3,0,0 4,0,0 24,0,0 30,0,0 23,0,0 25,0,0 9,0,0 22,0,0 6,0,0 7,0,0 27,0,0 1,35,25 26,0,0 28,0,0
22,0,0 23,0,0 9,0,0 10,0,0 30,0,0 1,44,35 21,9,4 3,0,0 22,4,0 26,0,0 1,8,0 8,0,0 2,0,0 4,0,0
24,0,0 22,12,0 3,14,4 2,12,4 1,59,39 2,8,5 21,31,16 23,7,0 25,0,0 6,3,0 25,0,0 4,6,0 5,6,0 3,7,0
26,0,0 7,0,0 1,41,24 9,0,0 28,0,0 24,3,0 8,0,0 6,0,0 29,0,0 10,0,0 4,4,0 23,3,0 9,0,0 27,3,0
28,0,0 5,0,0 5,0,0 21,14,8 7,0,0 26,0,0 9,0,0 9,0,0 22,10,0 8,0,0 1,26,21 1,22,22 1,12,11 1,10,7
25,0,0 10,0,0 29,0,0 4,0,0 7,0,0 8,0,0 6,0,0 24,0,0 28,0,0 7,0,0 8,0,0 24,0,0 2,0,0 9,0,0 27,0,0
27,0,0 5,0,0 23,0,0 2,0,0 27,0,0 21,7,3 1,17,17 8,0,0 26,0,0 25,0,0 3,0,0 22,9,0 6,0,0 26,0,0
23,4,0 23,10,3 8,3,0 1,40,39 1,5,5 9,0,0 3,0,0 6,0,0 5,0,0 25,0,0 22,20,4 3,5,0 10,0,0 22,0,0
7,0,0 9,0,0 8,0,0 29,0,0 4,3,0 9,0,0 10,0,0 3,0,0 1,12,4 24,7,0 2,0,0 3,7,0 8,0,0 7,0,0 29,0,0
3,0,0 1,36,27 25,3,0 28,0,0 5,0,0 9,0,0 21,35,24 3,5,0 23,5,0 2,0,0 22,15,0 2,6,4 21,67,44 2,12,6
6,0,0 21,8,4 4,0,0 26,3,0 22,0,0 22,4,0 2,0,0 1,5,4 10,0,0 21,4,0 10,0,0 2,5,3 25,0,0 2,17,6 8,0,0
3,0,0 22,0,0 1,5,4 8,0,0 8,0,0 10,0,0 7,0,0 10,0,0 9,0,0 1,62,46 1,60,38 28,0,0 7,0,0 10,0,0
30,0,0 7,0,0 4,0,0 27,0,0 3,5,0 6,0,0 2,6,0 21,3,0 6,0,0 10,0,0 24,3,0 30,0,0 6,0,0 3,0,0 5,3,0
2,0,0 1,130,86 3,0,0 30,0,0 1,66,48 9,0,0 6,0,0 28,0,0 2,0,0 4,3,0 22,8,0 2,0,0 4,0,0 3,6,0 9,0,0
5,4,0 5,0,0 7,0,0 4,3,0 7,0,0 1,13,11 1,3,0 1,85,54 21,3,0 6,0,0 4,4,0 22,0,0 9,0,0 21,6,0 8,0,0
3,6,0 2,26,6 5,0,0 28,0,0 21,3,0 5,3,0 8,0,0 2,5,0 28,3,0 6,0,0 22,0,0 5,0,0 21,19,16 9,0,0 24,6,0
26,0,0 1,62,40 5,0,0 23,0,0 4,0,0 4,0,0 8,0,0 1,48,30 2,24,6 25,3,0 1,10,4 1,5,5 24,0,0 27,0,0
26,0,0 21,24,20 6,0,0 21,8,8 3,0,0 22,0,0 10,0,0 23,5,0 1,36,25 29,0,0 7,0,0 3,3,0 2,0,0 7,0,0
2,21,13 3,9,4 2,21,8 2,40,18 1,114,97 2,16,12 1,46,37 1,173,163 1,29,25 2,19,8 3,15,6 2,20,10
1,53,43 3,7,3 1,52,41 2,0,0 21,85,81 3,0,0 21,18,14 2,37,18 3,3,0 3,0,0 21,0,0 3,9,5 21,35,24
22,0,0 3,0,0 22,0,0 2,8,3 3,0,0 21,9,8 22,5,3 2,0,0 21,15,13 2,0,0 2,0,0 22,0,0 2,10,5 1,50,12
2,0,0 2,23,13 1,87,72 3,0,0 1,147,82 22,8,5 3,0,0 1,100,50 22,0,0 22,0,0 21,0,0 2,6,5 21,4,3
1,49,28 1,106,88 3,0,0 1,25,19 1,21,16 1,116,92 1,42,34 3,8,0 1,20,16 3,6,0 22,0,0 2,0,0 3,0,0
1,21,18 22,0,0 21,0,0 2,0,0 1,0,0 1,0,0 1,3,3 1,6,6 1,7,7 1,48,15 21,6,0 2,28,16 9,0,0 5,0,0 3,0,0
8,0,0 2,5,0 26,0,0 6,0,0 24,0,0 23,0,0 21,9,6 10,0,0 3,0,0 2,13,5 22,0,0 2,5,0 6,0,0 6,0,0 10,0,0
3,15,7 3,4,0 2,5,0 3,8,7 2,0,0 7,0,0 3,3,0 21,0,0 1,43,32 1,221,175 28,0,0 1,25,17 7,0,0 27,0,0
5,0,0 1,28,12 10,0,0 30,0,0 8,0,0 4,0,0 21,16,8 9,0,0 5,0,0 3,0,0 4,0,0 1,0,0 23,9,0 24,0,0 25,0,0
26,0,0 2,4,0 28,0,0 29,0,0 22,20,3 1,13,0 24,0,0 22,23,0 4,0,0 25,8,0 21,71,42 22,0,0 1,48,31
3,5,0 2,9,0 4,9,3 7,0,0 8,0,0 22,0,0 29,0,0 23,7,0 1,17,10 26,0,0 27,3,0 9,0,0 4,0,0 30,0,0
21,12,11 1,47,44 2,26,11 1,62,55 1,51,44 2,34,22 2,22,13 2,41,20 1,74,56 22,4,0 22,0,0 1,0,0
21,9,8 9,0,0 23,0,0 8,0,0 1,72,53 22,0,0 22,0,0 5,3,0 3,0,0 6,3,0 3,0,0 1,64,48 1,129,89 22,0,0
2,33,17 4,7,0 4,9,4 3,19,10 10,0,0 21,13,12 2,4,0 21,20,20 1,105,86 6,0,0 3,0,0 3,0,0 1,69,47
2,0,0 21,16,14 22,0,0 10,0,0 1,73,52 2,14,9 1,37,21 5,0,0 1,29,14 9,0,0 3,0,0 3,9,0 3,0,0 7,0,0
2,4,0 2,6,4 3,0,0 3,10,4 7,0,0 2,38,21 6,0,0 8,5,0 9,0,0 1,33,24 21,15,14 5,6,3 3,0,0 2,0,0
1,70,50 1,0,0 2,0,0 4,3,0 2,0,0 8,3,0 22,0,0 2,16,7 1,61,48 21,8,5 7,0,0 10,0,0 1,41,36 1,41,37
2,0,0 2,0,0 2,13,11 3,11,9 1,78,66 1,6,6 1,17,16 24,0,0 2,0,0 23,0,0 1,21,21 1,16,13 21,3,3 9,0,0
21,3,0 3,0,0 5,5,0 4,4,0 7,0,0 21,23,17 24,0,0 8,0,0 3,8,0 23,3,0 10,0,0 3,0,0 1,92,66 8,0,0
10,0,0 22,0,0 7,0,0 6,3,0 27,0,0 26,3,0 3,3,0 28,3,0 24,6,0 3,0,0 21,10,5 23,13,0 29,0,0 25,4,0
22,7,0 21,4,3 23,0,0 10,0,0 27,0,0 24,0,0 3,0,0 1,16,9 30,0,0 2,0,0 2,4,0 6,0,0 5,0,0 6,0,0
1,30,23 9,0,0 7,0,0 4,3,0 27,0,0 26,0,0 10,0,0 2,0,0 9,0,0 8,0,0 4,0,0 24,0,0 4,0,0 2,0,0 5,0,0
8,0,0 1,55,35 22,0,0 4,11,0 5,0,0 6,4,3 28,0,0 3,0,0 7,0,0 8,4,0 2,4,0 5,8,0 10,0,0 2,20,10 3,0,0
1,79,62 29,0,0 7,0,0 5,0,0 4,0,0 9,0,0 10,0,0 5,4,3 3,16,4 22,0,0 6,0,0 2,9,7 7,0,0 23,0,0 2,16,9
8,0,0 1,61,39 1,28,17 1,65,36 2,21,12 9,0,0 22,5,0 3,10,0 25,0,0 4,5,0 9,0,0 6,0,0 4,0,0 1,18,13
21,13,5 21,11,9 1,58,38 1,5,4 1,0,0 1,59,45 24,0,0 9,0,0 21,0,0 24,0,0 1,14,7 2,5,0 3,0,0 6,0,0
21,0,0 3,16,0 7,0,0 6,0,0 21,5,0 9,0,0 10,0,0 9,4,0 7,0,0 3,0,0 2,0,0 1,5,0 1,7,5 22,0,0 21,3,3
4,0,0 10,0,0 23,0,0 3,0,0 2,0,0 4,0,0 25,0,0 3,0,0 2,0,0 23,0,0 26,0,0 22,0,0 1,8,5 28,0,0 2,3,3
26,0,0 3,0,0 3,0,0 22,0,0 8,0,0 1,66,35 3,0,0 7,0,0 2,14,5 1,76,48 10,0,0 5,11,5 4,9,0 3,0,0
1,32,18 1,11,5 1,3,3 21,0,0 2,0,0 22,0,0 3,0,0 25,0,0 21,0,0 6,0,0 21,0,0 3,0,0 21,0,0 21,4,4
22,0,0 2,0,0 22,0,0 30,0,0 1,8,6 8,0,0 5,0,0 2,0,0 4,0,0 5,0,0 2,0,0 1,18,18 2,0,0 8,0,0 27,0,0
2,3,0 4,0,0 1,14,7 1,16,14 21,28,23 1,11,11 1,10,10 3,8,3 1,35,35 10,0,0 26,0,0 3,3,0 29,0,0
22,10,0 7,3,0 6,0,0 4,17,5 26,3,0 9,0,0 6,0,0 10,0,0 7,0,0 1,136,96 23,4,0 30,0,0 30,0,0 27,0,0
7,0,0 8,0,0 24,8,0 5,9,3 21,24,14 4,6,0 28,0,0 1,35,20 1,59,45 10,0,0 25,3,0 5,0,0 2,8,0 4,8,0
25,3,0 28,3,0 29,0,0 9,0,0 2,13,6 22,15,3 2,36,21 8,0,0 27,0,0 21,30,14 3,29,11 23,8,0 9,3,0 6,6,4
8,8,0 5,13,4 1,0,0 1,0,0 2,0,0 1,0,0 1,4,4 2,0,0 1,7,6 2,4,0 1,0,0 21,9,4 1,0,0 1,58,33 2,0,0
21,63,48 1,375,294 2,4,4 2,0,0 1,35,34 21,21,15 1,11,9 1,33,31 3,0,0 1,40,39 1,23,11 1,77,38 3,0,0
2,4,0 1,5,5 21,8,3 21,0,0 3,0,0 21,0,0 3,0,0 1,9,8 1,6,3 2,0,0 1,57,51 21,6,5 22,0,0 21,7,0 3,0,0
1,11,11 1,45,26 22,0,0 1,34,33 21,0,0 21,0,0 22,0,0 2,0,0 1,65,62 23,0,0 1,10,10 22,0,0 21,0,0
2,4,0 1,5,5 21,0,0 21,6,0 1,81,51 2,0,0 21,0,0 21,0,0 21,0,0 21,10,5 2,3,0 1,27,6 1,26,20 23,0,0
6,0,0 1,41,33 9,0,0 2,14,8 3,8,0 10,0,0 5,4,0 4,0,0 1,27,15 6,0,0 8,0,0 2,0,0 7,0,0 4,0,0 3,0,0
5,0,0 24,4,0 10,0,0 29,0,0 7,0,0 21,0,0 8,0,0 5,0,0 21,18,4 7,0,0 23,4,0 4,3,0 23,9,0 22,0,0 4,0,0
2,0,0 2,0,0 1,17,16 1,195,142 22,14,4 5,0,0 8,0,0 3,7,3 8,0,0 24,0,0 3,6,0 3,0,0 1,27,25 3,0,0
3,4,3 23,0,0 10,0,0 25,0,0 9,0,0 9,0,0 21,57,47 24,5,0 8,0,0 1,41,23 28,0,0 9,0,0 2,0,0 24,6,0
2,0,0 21,0,0 4,0,0 2,13,7 2,17,7 5,0,0 27,0,0 5,0,0 24,0,0 27,0,0 29,0,0 28,0,0 1,16,9 4,0,0 4,0,0
25,4,0 3,0,0 5,4,0 6,0,0 7,0,0 28,0,0 6,0,0 8,0,0 9,0,0 10,0,0 7,0,0 22,5,0 6,0,0 6,0,0 4,0,0
1,99,63 6,0,0 25,0,0 10,0,0 26,3,0 25,3,0 23,3,0 23,7,0 22,0,0 10,0,0 21,51,33 9,0,0 22,25,4 7,0,0
4,0,0 10,0,0 3,0,0 2,3,3 3,0,0 26,0,0 7,0,0 21,0,0 1,31,20 7,0,0 10,0,0 1,5,4 1,46,30 28,0,0
22,5,0 2,0,0 1,23,16 9,0,0 2,0,0 26,0,0 10,0,0 4,0,0 6,0,0 28,0,0 23,0,0 9,0,0 6,0,0 25,0,0 7,0,0
8,0,0 8,0,0 22,0,0 9,0,0 30,0,0 1,47,22 21,6,0 4,0,0 2,5,0 6,0,0 1,31,17 22,3,0 3,3,0 2,4,3 24,0,0
2,9,4 5,0,0 21,5,0 4,0,0 6,0,0 24,0,0 23,3,0 1,27,21 23,0,0 26,0,0 3,0,0 5,0,0 4,0,0 5,0,0 8,0,0
6,0,0 1,9,7 3,0,0 2,0,0 3,0,0 8,7,0 2,36,18 4,0,0 3,25,13 1,56,31 5,0,0 2,5,0 6,0,0 6,31,17
1,68,67 4,30,11 5,27,13 9,0,0 7,11,6 3,0,0 2,0,0 10,0,0 1,122,91 3,5,0 5,0,0 9,0,0 5,4,0 5,3,0
8,0,0 8,0,0 4,0,0 6,0,0 10,0,0 9,0,0 2,23,13 1,59,59 2,0,0 4,0,0 8,0,0 3,16,8 2,27,9 9,0,0 7,0,0
23,8,0 1,52,40 3,3,0 10,0,0 6,4,0 1,20,13 9,0,0 1,84,63 26,0,0 3,0,0 23,5,0 2,8,0 21,25,8 24,0,0
1,176,138 2,10,5 2,13,8 4,0,0 2,10,8 5,0,0 3,6,3 7,0,0 6,0,0 4,3,0 5,0,0 1,53,51 2,0,0 10,0,0
1,155,122 2,0,0 7,0,0 8,0,0 4,11,0 21,12,7 6,0,0 26,0,0 5,3,0 3,0,0 27,3,0 3,4,0 7,8,4 24,0,0
2,3,0 9,0,0 25,6,0 3,0,0 1,51,28 6,0,0 10,0,0 5,6,0 5,0,0 5,0,0 28,0,0 2,6,5 4,0,0 2,0,0 22,13,0
8,0,0 22,13,0 2,7,4 1,94,69 5,0,0 3,0,0 3,0,0 1,37,33 2,14,5 25,0,0 1,69,44 4,6,0 1,27,23 6,0,0
6,0,0 8,0,0 4,6,0 7,0,0 29,0,0 4,0,0 1,145,137 10,0,0 3,7,4 21,30,16 1,35,14 9,0,0 6,0,0 24,10,0
28,0,0 9,0,0 3,0,0 4,0,0 2,0,0 21,19,12 6,0,0 1,19,15 3,0,0 6,0,0 7,0,0 5,0,0 6,0,0 4,5,0 6,0,0
5,0,0 30,0,0 10,0,0 3,0,0 10,0,0 7,0,0 9,0,0 3,0,0 2,10,0 3,10,0 23,9,0 2,6,0 10,0,0 23,8,0 6,0,0
22,10,0 25,4,0 6,0,0 1,23,22 1,40,25 8,0,0 1,40,24 3,0,0 6,0,0 4,0,0 5,3,0 28,0,0 4,0,0 7,0,0
4,0,0 2,15,9 1,24,19 5,0,0 8,0,0 22,6,0 3,6,4 10,0,0 4,0,0 5,0,0 4,0,0 2,6,0 26,6,0 5,0,0 24,5,0
7,0,0 9,0,0 1,19,13 25,0,0 29,0,0 8,3,0 4,3,0 28,0,0 2,0,0 2,0,0 3,0,0 1,190,182 4,0,0 1,76,75
1,35,34 1,14,14 2,0,0 3,0,0 1,48,35 2,0,0 1,19,19 1,42,32 2,0,0 1,133,117 4,10,3 1,200,111 10,0,0
7,0,0 9,0,0 4,4,0 1,32,24 10,0,0 1,32,24 2,29,8 4,0,0 4,0,0 2,0,0 9,0,0 5,4,0 2,7,0 6,0,0 2,24,11
6,0,0 3,11,6 3,10,0 3,9,0 3,0,0 6,0,0 7,0,0 3,0,0 2,27,7 4,0,0 1,89,60 1,138,86 2,25,8 3,0,0
1,23,22 1,181,144 5,4,0 9,0,0 5,0,0 2,143,69 8,0,0 10,0,0 5,5,0 6,3,0 4,7,0 4,12,3 5,0,0 2,12,5
2,20,17 8,0,0 9,3,0 3,8,0 7,0,0 8,0,0 5,0,0 1,26,24 5,0,0 7,4,0 2,4,0 6,0,0 3,14,5 5,0,0 6,0,0
2,9,9 8,0,0 10,0,0 2,0,0 9,0,0 6,5,0 8,0,0 6,0,0 5,0,0 8,0,0 1,25,21 2,24,13 2,15,8 9,0,0 1,48,37
9,0,0 1,62,41 3,0,0 4,0,0 5,0,0 5,5,0 3,0,0 1,15,14 23,3,0 2,46,26 3,11,4 3,0,0 3,25,10 2,36,29
2,0,0 2,6,0 26,0,0 25,0,0 9,0,0 1,36,32 22,6,0 23,7,0 2,0,0 29,0,0 1,15,15 6,0,0 5,0,0 21,5,0
3,0,0 2,19,12 4,0,0 4,9,3 10,0,0 3,6,3 21,27,14 3,0,0 1,12,4 7,0,0 7,0,0 1,34,26 24,0,0 4,0,0
10,0,0 10,0,0 23,0,0 27,0,0 27,0,0 30,0,0 21,7,3 26,0,0 1,154,123 2,0,0 1,23,14 1,75,43 7,0,0
26,0,0 9,0,0 22,11,3 25,0,0 6,0,0 1,138,116 10,0,0 3,0,0 22,5,0 9,0,0 4,0,0 2,0,0 6,0,0 25,3,0
2,7,0 4,0,0 27,0,0 5,4,0 6,5,0 4,0,0 10,0,0 3,15,10 8,0,0 7,0,0 6,0,0 1,67,61 6,0,0 5,0,0
1,258,257 5,0,0 1,360,270 10,0,0 2,9,7 4,7,0 8,0,0 1,47,31 8,0,0 8,0,0 4,0,0 5,5,0 5,4,0 7,0,0
1,115,72 4,0,0 3,12,5 7,0,0 8,0,0 28,0,0 10,0,0 4,14,10 24,4,0 3,13,11 2,5,0 9,0,0 3,44,14 1,64,42
7,0,0 6,0,0 3,8,4 5,38,21 9,0,0 9,5,0 8,0,0 2,5,3 8,0,0 5,0,0 2,17,10 22,14,0 1,34,24 28,3,0
1,36,30 25,0,0 10,0,0 22,10,0 28,0,0 7,0,0 2,4,0 3,0,0 25,0,0 27,0,0 3,38,19 24,0,0 4,7,0 21,12,7
1,34,29 6,18,7 2,30,21 21,14,11 24,4,0 4,3,0 21,15,5 5,0,0 7,0,0 4,0,0 2,14,8 2,16,3 24,5,0 5,0,0
8,0,0 10,0,0 3,0,0 9,0,0 5,0,0 7,31,14 6,0,0 1,18,8 25,0,0 5,0,0 10,0,0 9,0,0 4,35,17 3,6,0 27,0,0
8,0,0 22,6,3 2,5,0 4,4,0 28,0,0 8,0,0 10,0,0 7,0,0 10,0,0 23,6,0 23,0,0 27,0,0 1,66,54 30,0,0
3,0,0 23,9,0 29,0,0 4,0,0 29,0,0 1,242,188 26,0,0 1,52,43 26,5,0 6,0,0 4,0,0 9,0,0 7,0,0 6,3,0
1,13,5 5,0,0 3,0,0 29,0,0 1,14,14 3,0,0 3,0,0 2,0,0 1,36,26 2,0,0 1,0,0 2,0,0 3,0,0 3,0,0 1,60,59
2,3,0 1,28,23 2,0,0 2,6,0 1,28,12 4,0,0 1,15,14 1,38,37 2,0,0 3,0,0 4,0,0 1,35,30 2,0,0 1,20,18
2,0,0 4,0,0 2,0,0 3,0,0 2,0,0 1,19,19 1,42,42 2,0,0 1,24,10 4,0,0 1,111,62 1,15,15 4,0,0 2,0,0
1,37,31 3,0,0 1,79,75 4,0,0 3,0,0 2,5,3 2,8,0 3,0,0 3,0,0 1,35,26 3,0,0 1,0,0 3,0,0 2,0,0 1,27,24
1,36,35 4,0,0 2,0,0 3,0,0 5,0,0 1,11,8 2,0,0 5,0,0 2,0,0 4,0,0 5,0,0 1,42,24 4,0,0 2,0,0 2,0,0
4,0,0 5,0,0 3,0,0 4,0,0 1,27,23 3,0,0 2,0,0 3,3,0 6,0,0 7,0,0 9,0,0 10,0,0 1,185,126 5,3,0 4,6,0
4,0,0 2,26,12 1,58,51 5,0,0 2,7,4 5,0,0 6,0,0 2,25,11 6,0,0 6,0,0 8,0,0 4,0,0 5,0,0 2,11,9 3,9,4
1,53,37 2,18,10 1,82,61 4,0,0 4,0,0 8,0,0 7,0,0 1,111,82 10,0,0 4,0,0 3,0,0 7,0,0 6,0,0 10,0,0
1,110,71 8,0,0 5,0,0 9,0,0 3,3,0 5,0,0 1,107,80 4,0,0 6,0,0 9,0,0 10,0,0 7,0,0 3,3,0 5,0,0 8,0,0
9,0,0 2,18,10 4,0,0 3,7,0 3,0,0 2,6,0 6,0,0 3,6,3 1,230,173 3,0,0 3,0,0 4,0,0 1,146,102 2,24,9
2,12,11 5,0,0 2,0,0 5,0,0 1,59,42 4,0,0 22,13,0 23,5,0 2,16,10 2,0,0 5,5,0 26,6,0 9,0,0 8,0,0
6,0,0 4,10,0 23,0,0 1,70,33 8,3,0 7,7,0 9,0,0 5,12,0 10,0,0 3,8,5 3,0,0 1,40,24 2,4,0 5,3,0 9,0,0
6,4,0 2,25,18 30,0,0 7,0,0 5,0,0 6,0,0 3,0,0 9,0,0 2,3,0 4,0,0 23,12,0 7,0,0 10,0,0 10,0,0 22,15,0
3,9,3 6,0,0 1,3,0 9,0,0 2,7,0 29,0,0 21,19,12 3,0,0 5,3,0 1,18,6 1,58,38 27,5,0 4,6,0 7,0,0 25,4,0
24,7,0 21,19,10 28,0,0 4,0,0 1,24,18 24,3,0 30,0,0 7,0,0 10,0,0 3,8,0 2,20,7 30,0,0 7,0,0 4,0,0
27,0,0 24,3,0 6,3,3 2,13,3 21,19,8 3,3,0 1,17,11 5,0,0 29,0,0 1,6,0 24,3,0 6,0,0 2,6,3 25,0,0
21,0,0 3,0,0 4,7,4 2,6,0 3,0,0 1,174,100 28,0,0 27,4,0 10,3,0 8,0,0 9,0,0 6,0,0 7,0,0 5,0,0 10,0,0
21,10,9 4,5,0 2,0,0 24,0,0 7,0,0 23,0,0 22,0,0 1,21,18 3,0,0 25,0,0 5,0,0 9,0,0 8,0,0 23,9,0
26,0,0 1,5,4 5,3,0 10,0,0 6,13,0 25,5,0 4,3,0 26,4,0 22,11,3 3,21,10 1,42,21 29,0,0 28,0,0 2,0,0
10,0,0 9,0,0 8,0,0 7,3,0 6,0,0 26,0,0 8,0,0 9,0,0 4,10,4 2,17,7 3,7,0 4,0,0 10,0,0 8,0,0 25,0,0
6,0,0 1,38,33 8,0,0 8,0,0 5,0,0 22,4,0 3,0,0 1,15,11 3,0,0 3,22,11 6,6,0 1,104,74 4,24,9 9,0,0
4,0,0 4,15,5 6,0,0 1,82,63 4,8,0 10,0,0 2,3,0 8,8,0 5,0,0 5,0,0 1,122,91 7,8,3 2,24,11 1,118,93
10,0,0 4,0,0 3,12,0 6,0,0 1,151,119 5,9,3 2,44,30 2,43,21 3,32,9 6,8,0 3,20,7 5,6,3 2,32,14 3,3,0
8,0,0 4,0,0 6,8,3 9,0,0 8,3,0 5,0,0 9,0,0 3,0,0 3,0,0 2,0,0 4,5,0 6,0,0 1,106,78 5,0,0 1,92,66
3,0,0 8,0,0 5,0,0 2,9,0 10,0,0 4,0,0 5,11,7 2,0,0 2,23,12 1,112,84 4,0,0 7,0,0 5,0,0 2,0,0 10,0,0
9,0,0 7,0,0 1,47,40 4,0,0 3,10,4 7,4,0 1,10,9 2,4,0 2,0,0 3,0,0 1,19,19 4,0,0 2,6,0 3,0,0 1,21,16
1,0,0 3,0,0 1,0,0 1,11,3 2,0,0 1,22,20 1,12,4 3,0,0 4,0,0 1,0,0 3,0,0 2,19,7 1,18,13 1,0,0 2,0,0
1,18,16 2,0,0 1,0,0 1,48,24 4,0,0 2,0,0 25,5,0 2,34,14 8,0,0 22,19,5 5,9,3 8,0,0 24,9,0 4,0,0
5,0,0 1,25,14 2,5,0 22,0,0 9,0,0 7,0,0 28,0,0 23,0,0 10,0,0 27,4,0 1,129,79 2,16,12 21,32,15 4,0,0
5,3,0 6,4,0 3,21,7 23,15,0 26,3,0 24,0,0 28,0,0 9,3,0 1,55,46 27,3,0 31,0,0 8,0,0 21,0,0 29,0,0
8,6,0 23,5,0 1,3,0 6,0,0 4,0,0 3,7,5 1,10,10 1,108,69 9,0,0 10,0,0 6,0,0 7,0,0 6,0,0 28,0,0 4,0,0
29,0,0 30,0,0 22,21,6 23,0,0 23,17,6 3,0,0 25,10,0 1,40,31 26,4,0 3,0,0 4,3,3 1,65,44 6,0,0
1,30,22 5,0,0 6,0,0 1,27,26 1,6,5 25,3,0 3,0,0 6,0,0 10,0,0 2,5,5 3,4,0 3,0,0 7,0,0 5,0,0 8,0,0
5,0,0 2,0,0 5,0,0 2,9,3 23,0,0 3,0,0 7,0,0 1,94,54 1,9,7 4,5,0 6,0,0 1,40,30 1,46,44 4,0,0 3,9,6
28,0,0 5,0,0 3,3,0 4,0,0 5,0,0 1,21,17 9,0,0 8,0,0 2,0,0 6,0,0 1,3,0 3,0,0 8,0,0 5,0,0 5,0,0
2,30,7 2,6,0 3,0,0 5,0,0 2,0,0 1,18,13 2,0,0 1,8,7 2,3,0 4,0,0 2,4,3 9,0,0 10,0,0 6,0,0 22,12,3
9,0,0 5,0,0 30,0,0 2,3,0 5,4,0 2,10,6 27,0,0 5,0,0 30,0,0 1,59,46 24,0,0 2,0,0 27,3,0 7,0,0 3,0,0
4,0,0 29,0,0 2,0,0 1,48,38 6,0,0 7,4,0 10,3,0 26,0,0 3,0,0 4,7,0 5,0,0 28,3,0 8,0,0 7,0,0 25,0,0
9,0,0 2,4,0 10,0,0 23,0,0 4,0,0 25,0,0 5,0,0 1,89,86 26,0,0 7,0,0 2,0,0 2,20,4 10,0,0 25,0,0
24,6,0 27,0,0 3,4,0 22,4,0 2,0,0 27,0,0 8,0,0 6,0,0 25,0,0 5,0,0 2,5,4 1,137,131 9,0,0 28,3,0
1,32,32 5,0,0 3,14,4 4,0,0 22,24,5 6,0,0 8,0,0 25,5,0 22,4,0 2,0,0 2,8,5 3,0,0 30,0,0 3,0,0 28,0,0
3,0,0 6,0,0 2,0,0 5,0,0 2,0,0 4,0,0 1,23,17 21,7,5 6,0,0 9,0,0 3,0,0 1,49,38 1,21,14 6,0,0 4,0,0
24,0,0 2,0,0 21,75,37 1,44,29 4,6,4 4,0,0 8,0,0 2,0,0 21,15,6 5,0,0 24,10,0 1,70,44 2,0,0 3,0,0
1,45,39 9,0,0 24,0,0 2,4,0 2,21,6 2,4,3 5,0,0 2,0,0 10,0,0 4,4,0 3,0,0 7,0,0 1,59,52 4,0,0 1,23,18
22,4,0 1,15,12 23,0,0 2,0,0 10,3,0 4,0,0 3,4,0 24,0,0 5,0,0 4,0,0 26,0,0 5,0,0 22,14,0 1,31,28
1,24,20 27,0,0 3,0,0 3,0,0 10,0,0 3,0,0 25,3,0 4,0,0 4,0,0 3,10,3
"""


if __name__ == "__main__":
    main()
