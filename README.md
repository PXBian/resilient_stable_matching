# Preference Resilience for Stable Matchings

This repository contains the implementations used in our experimental evaluation of RPP and $\tau$-RPP.

[Extended version of the paper (PDF)](Preference%20Resilience%20for%20Stable%20Matchings_extended.pdf)

## Requirements

- GNU/Linux
- A C11-compatible compiler
- A C++17-compatible compiler
- GNU Make
- [CMake](https://cmake.org/) 3.13 or later

## Setup

The Makefile builds LEMON 1.3.1 automatically from the included archive. To build it separately, run

```bash
sh pre-install.sh
```

## Experimental Data

The datasets with complete preferences are available [here](https://u-drive.unipi.it/index.php/s/rfK2HCcXPJJLtjW).

Files are named `<prefix>_<n>_instance.txt` or `<prefix>_<n>_instance.txt.gz`, where `<n>` is the number of agents on each side.

| File prefix | Dataset |
|---|---|
| `FOOD` | Food |
| `BIKE` | Bike |
| `TAXI_new` | Taxi |
| `RAP` | RAP |
| `ADM_new` | NOR |
| `random` | Hard |

The data and scripts for the incomplete preference experiments on Hard and LibimSeTi are available [here](https://www.dropbox.com/scl/fo/h5jpe7mbg99xq80aku2lc/AJFusr5L4zZf4FdsdWi3tIQ?rlkey=i2brjg9etxysvz2cbwpgseolm&st=uzyl9613&dl=0).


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

From the repository root, run `make` for complete preferences or `make -C incomplete` for incomplete preferences.

## Input Format

An instance with $n$ agents on each side contains $2n+1$ lines.

- The first line contains $n$.
- The next $n$ lines contain the preference lists of the first side.
- The last $n$ lines contain the preference lists of the second side.
- List distinct partner IDs in the range `0` to `n-1`, most preferred first. Complete lists contain every ID exactly once.
- Incomplete lists may omit partners. Use `-` for an empty list. If the sides differ in size, pad the smaller side with empty lists.

The repository includes `updated/examples/profile7.txt`, for which $n=7$.

The downloaded complete datasets omit the first line. Decompress any `.gz` files and prepend $n$.

## Usage

Use the arguments listed above. For incomplete preferences, replace `updated/` with `incomplete/` in the commands below.

```bash
./updated/build/experiment <arguments>
./updated/build/experiment_cpp <arguments>
```

- `<input_file>` is the path to the preference instance.
- `<tau>` is an integer from `1` to the number of pairs in a stable matching ($n$ for complete preferences). Use `1` for RPP.
- For RPP, FFK, and the three exact $\tau$-RPP solvers, append `--witness` to compute a minimum witness set and report its size and extraction time. Use `--witness=<file>` to also save the pairs.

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

Run RPP, FFK, and $\tau$-RPP-LNS with witness recovery.

```bash
./updated/build/experiment lpn 1 updated/examples/profile7.txt bfs --witness=rpp.txt
./updated/build/experiment gpg 1 updated/examples/profile7.txt bfs --witness=ffk.txt
./updated/build/experiment_cpp lpn 6 updated/examples/profile7.txt lns --witness=tau_rpp.txt
```

Run $\tau$-RPP on the incomplete example with $\tau=2$.

```bash
make -C incomplete
./incomplete/build/experiment_cpp lpn 2 incomplete/examples/incomplete.txt lns
```

Remove the compiled binaries with

```bash
make clean
make -C incomplete clean
```

