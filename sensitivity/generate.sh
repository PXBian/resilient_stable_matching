#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work="$here/../build/sensitivity"
raw=${RAW_DIR:-"$work/raw"}
workers=${WORKERS:-8}
n=5000
export OPENBLAS_NUM_THREADS=1

bike="$raw/metro-trips-2025-q4.csv"
if [[ ! -r "$bike" ]]; then
    echo "Missing $bike. See sensitivity/README.md." >&2
    exit 1
fi
expected=982841d251f2c44da11532eb828344a243447f6d26e1460121e8dad1624b6ab7
printf '%s  %s\n' "$expected" "$bike" | sha256sum -c -

mkdir -p "$work/profiles"

generate_profile() {
    local dataset=$1 temperature=$2 seed=$3
    local tag="T$temperature" generator
    local -a options
    case "$dataset" in
        NOR)
            local pct=${4:-100}
            local count=$((n * pct / 100))
            if (( pct < 100 )); then tag="real${count}_${pct}pct"; fi
            generator=gen_instance_ADM_augmented_new.py
            options=(--max-real "$count")
            ;;
        BIKE)
            local scale=${4:-1}
            if [[ $scale != 1 ]]; then tag="jit$scale"; fi
            generator=gen_instance_BIKE_augmented.py
            options=(--csv "$bike" --sample-bikes --augment true
                     --individual-noise 0.4 --jitter-scale "$scale")
            ;;
        *) echo "Unknown dataset: $dataset" >&2; exit 1 ;;
    esac

    local instance="${dataset}_${tag}_s${seed}_${n}"
    local output="$work/profiles/${instance}_instance.txt"
    echo "Generating $instance"
    python3 "$here/$generator" -n "$n" --seed "$seed" \
        --temp-x "$temperature" --temp-y "$temperature" --workers "$workers" \
        --out-txt "$output.tmp" "${options[@]}"
    mv -- "$output.tmp" "$output"
}

# Tables 6a and 6b share the profile at T=0.9 and seed 42.
for dataset in NOR BIKE; do
    for temperature in 0.01 0.3 0.9 2 100; do
        generate_profile "$dataset" "$temperature" 42
    done
    for seed in 41 43 44 45; do
        generate_profile "$dataset" 0.9 "$seed"
    done
done

# Tables 6c and 6d vary the retained percentage and noise multiplier.
for pct in 50 20 10 5 2 1; do
    generate_profile NOR 0.9 42 "$pct"
done
for scale in 0 0.5 2 4; do
    generate_profile BIKE 0.9 42 "$scale"
done
