Stable matching resilience

Build the C11 library and experiment runner with make. Run make check to verify
the build. The public API is in resilience.h. See ai_readme.txt for the graph
construction flags, shortest-path and flow calls, heuristic, timing conventions
and reproducible examples. examples/profile7.txt contains the original debug
profile in the experiment runner's input format.

The original benchmark.py and plots.ipynb measure rotation-digraph construction
with either dependencies only or stable pairs only. Use build/experiment to
measure ordinary resilience, exact tau-resilience or the degree heuristic.
