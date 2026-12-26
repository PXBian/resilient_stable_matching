# Preference Resilience for Stable Matchings

This repository contains the implementations used in our experimental evaluation of RPP and $\tau$-RPP.

## Requirements

- GNU/Linux
- A C11-compatible compiler
- A C++17-compatible compiler
- GNU Make
- [CMake](https://cmake.org/) 3.13 or later
- Bash and GNU Time (`/usr/bin/time`) for the experiment scripts

## Setup

The Makefile builds LEMON 1.3.1 automatically from the included archive. To build it separately, run

```bash
sh pre-install.sh
```

## Experimental Data

The full experimental datasets are available [here](https://u-drive.unipi.it/index.php/s/rfK2HCcXPJJLtjW).

Place the files in `data/` as `<prefix>_<n>_instance.txt` or `<prefix>_<n>_instance.txt.gz`, where `<n>` is the number of agents on each side. The experiment scripts use the following prefixes.

| File prefix | Dataset |
|---|---|
| `FOOD` | Food |
| `BIKE` | Bike |
| `TAXI_new` | Taxi |
| `RAP` | RAP |
| `ADM_new` | NOR |
| `random` | Hard |

## Implementations

| Algorithm | Build target | Arguments |
|---|---|---|
| RPP | `make -C updated build/experiment` | `lpn 1 <input_file> bfs` |
| FFK | `make -C updated build/experiment` | `gpg 1 <input_file> bfs` |
| GPNP | `make -C updated build/experiment` | `packing 1 <input_file>` |
| $\tau$-RPP-PD | `make -C updated build/experiment` | `lpn <tau> <input_file> pd` |
| $\tau$-RPP-SCALING | `make -C updated build/experiment` | `lpn <tau> <input_file> scaling` |
| $\tau$-RPP-LNS | `make -C updated build/experiment_cpp` | `lpn <tau> <input_file> lns` |
| $\tau$-RPP-H | `make -C updated build/experiment` | `heuristic <tau> <input_file>` |

Build every implementation from the repository root with

```bash
make
```

## Input Format

An instance with $n$ agents on each side contains $2n+1$ lines.

- The first line contains $n$.
- The next $n$ lines contain the preference lists of the first side.
- The last $n$ lines contain the preference lists of the second side.
- Each list is a permutation of `0, 1, ..., n-1`, ordered from most preferred to least preferred.

The repository includes `updated/examples/profile7.txt`, for which $n=7$.

The experimental datasets omit the first line. The scripts prepend $n$ automatically.

## Usage

Run an implementation with the arguments listed above.

```bash
./updated/build/experiment <arguments>
./updated/build/experiment_cpp <arguments>
```

- `<input_file>` is the path to the preference instance.
- `<tau>` is an integer threshold with `1 <= tau <= n`. Use `1` for RPP.

Run the full experiments with

```bash
bash whole_performance_large.sh          # All methods, value only
bash whole_performance_large_witness.sh  # RPP and FFK with witnesses
```

Results are written to `output_benchmark_large/run_*/runs.csv`.

## Examples Using the Test Case

Build and run all implementations for RPP.

```bash
make
./updated/build/experiment lpn 1 updated/examples/profile7.txt bfs
./updated/build/experiment gpg 1 updated/examples/profile7.txt bfs
./updated/build/experiment packing 1 updated/examples/profile7.txt
```

Run the four $\tau$-RPP implementations with $\tau=6$.

```bash
./updated/build/experiment lpn 6 updated/examples/profile7.txt pd
./updated/build/experiment lpn 6 updated/examples/profile7.txt scaling
./updated/build/experiment_cpp lpn 6 updated/examples/profile7.txt lns
./updated/build/experiment heuristic 6 updated/examples/profile7.txt
```

Remove the compiled binaries with

```bash
make clean
```
