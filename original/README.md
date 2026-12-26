# Preference Resilience for Stable Matching

This directory contains the original implementations of RPP and $\tau$-RPP from
commit `f0fe53e` (7 September 2026). The C++ and Rust sources are unchanged.
The Makefile and examples use the data and LEMON archive shared with the
[revised implementations](../README.md).

## Requirements

- GNU/Linux
- GNU g++ with C++17 support
- GNU Make
- [Rust and Cargo](https://www.rust-lang.org/tools/install) with Rust 2024 edition support
- [CMake](https://cmake.org/) 3.13 or later, `tar` and `gzip`

## Setup

From the repository root, enter the archive and build all five programs.

```bash
cd original
make
```

The Makefile builds the Rust library in `rotation_poset/` offline and builds
LEMON 1.3.1 from the bundled archive if needed. Run the remaining commands
from `original/`.

## Experimental Data

The [full experimental datasets](https://u-drive.unipi.it/index.php/s/rfK2HCcXPJJLtjW)
are available for download. The shared [data directory](../data/) contains
the test case and six compressed instances with $n=5{,}000$. Decompress the
`.gz` files before passing them to these programs.

Files are named `<prefix>_<n>_instance.txt`, where `<n>` is the number of agents on each side. The table lists the prefixes used in the original experiments.

| File prefix | Dataset |
|---|---|
| `FOOD` | Food |
| `BIKE` | Bike |
| `TAXI` | Taxi |
| `RAP` | RAP |
| `ADM` | NOR |
| `random` | Hard |

## Implementations

| Algorithm | Source and binary | Build target | Arguments |
|---|---|---|---|
| RPP-SSP / $\tau$-RPP-SSP | `ssp_dijkstra.cpp` / `ssp_dijkstra` | `make ssp_dijkstra` | `<input_file> <n> <tau>` |
| RPP-LCS / $\tau$-RPP-LCS | `capacity_scaling.cpp` / `capacity_scaling` | `make capacity_scaling` | `<input_file> <n> <tau>` |
| RPP-LNS / $\tau$-RPP-LNS | `network_simplex.cpp` / `network_simplex` | `make network_simplex` | `<input_file> <n> <tau>` |
| $\tau$-RPP-H | `heuristic.cpp` / `heuristic` | `make heuristic` | `<input_file> <n> <tau>` |
| FFK | `competitor.cpp` / `competitor` | `make competitor` | `<input_file> <n>` |

For historical reproducibility, the archived SSP code retains its original
potential update. The [revised C++ driver](../updated/experiment_cpp.cpp)
offers `ssp` with a corrected update for vertices that Dijkstra's search has
yet to settle.

## Input Format

An instance with $n$ agents on each side contains $2n$ lines. Supply $n$ on the command line and omit the header from the file.

- The first $n$ lines contain the preference lists of the first side.
- The next $n$ lines contain the preference lists of the second side.
- Each line is a permutation of `0, 1, ..., n-1`, ordered from most preferred to least preferred.

The repository includes [`../data/test_case.txt`](../data/test_case.txt), for which $n=7$.

## Usage

The RPP and $\tau$-RPP programs accept the following arguments.

```bash
./ssp_dijkstra <input_file> <n> <tau>
./capacity_scaling <input_file> <n> <tau>
./network_simplex <input_file> <n> <tau>
./heuristic <input_file> <n> <tau>
```

- `<input_file>` is the path to the preference instance.
- `<n>` is the number of agents on each side.
- `<tau>` is an integer threshold with `1 <= tau <= n`. Use `1` for RPP.

FFK only supports RPP.

```bash
./competitor <input_file> <n>
```

## Examples Using the Test Case

Run all five implementations for RPP.

```bash
./ssp_dijkstra ../data/test_case.txt 7 1
./capacity_scaling ../data/test_case.txt 7 1
./network_simplex ../data/test_case.txt 7 1
./heuristic ../data/test_case.txt 7 1
./competitor ../data/test_case.txt 7
```

Run the four $\tau$-RPP implementations with $\tau=3$.

```bash
./ssp_dijkstra ../data/test_case.txt 7 3
./capacity_scaling ../data/test_case.txt 7 3
./network_simplex ../data/test_case.txt 7 3
./heuristic ../data/test_case.txt 7 3
```

To remove the five programs and the Rust build artifacts, run

```bash
make clean
```
