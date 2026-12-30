# Sensitivity to preference construction

These scripts generate the 28 NOR and Bike preference profiles used in Section 6 and Appendix D (Table 6) of the extended paper. Each profile has $n=5{,}000$ agents per side. Tables 6a and 6b share the default profile for each dataset ($T=0.9$, seed 42).

| Table | Parameter | Settings |
|---|---|---|
| 6a | Plackett–Luce temperature on both sides | 0.01, 0.3, 0.9, 2, 100 |
| 6b | Random seed | 41, 42, 43, 44, 45 |
| 6c | Real records retained on NOR | 50%, 20%, 10%, 5%, 2%, 1% |
| 6d | Bootstrap noise multiplier on Bike | 0, 0.5, 2, 4 |

## Generate the profiles

Run from the repository root on GNU/Linux with Bash, Python 3.10, curl and unzip. The profiles require about 6.7 GB of disk space.

```bash
mkdir -p build/sensitivity/raw
python3 -m venv build/sensitivity/venv
. build/sensitivity/venv/bin/activate
python3 -m pip install numpy==1.26.2 pandas==2.1.3
curl -fL https://bikeshare.metro.net/wp-content/uploads/2026/01/metro-trips-2025-q4.zip -o build/sensitivity/bike.zip
unzip -o build/sensitivity/bike.zip -d build/sensitivity/raw
./sensitivity/generate.sh
```

The profiles in `build/sensitivity/profiles/` omit the size header. Prepend `5000` before using the [complete-preference solvers](../README.md#usage). For Table 6, use $\tau=4{,}000$ and `--stats` to report the stable and fixed pair counts.

## Data sources

- **NOR** uses aggregate admissions data from [HK-dir/DBH](https://dbh.hkdir.no/dbhapiklient) under [NLOD 2.0](https://data.norge.no/nlod/en/2.0). The records cover spring and autumn 2024 and spring 2025 (DBH API table 379). The [NOR generator](gen_instance_ADM_augmented_new.py) includes the priority, admission offers and accepted offers for the first 5,000 records in the original export order. This preserves the sample when the public table is reordered.
- **Bike** uses [Metro Bike Share trip data for 2025 Q4](https://bikeshare.metro.net/about/data/). The generation script checks the SHA-256 digest of the extracted CSV before processing it.
