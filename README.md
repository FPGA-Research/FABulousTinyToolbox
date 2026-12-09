A collection of small helper scripts and utilities for working with FABulous eFPGA fabrics and bitstreams.

# HeatMap

Prints console utilization heatmaps for FABulous switch-matrix PIPs (unique configurable mux outputs), between-tile cross-tile routing channels, unified BEL utilization, and flip-flop (FF) utilization for a given `.fasm` bitstream. Defaults to relative (`%`) heatmaps; pass `--with-absolute` to also print absolute counts alongside them. Running without arguments prints full usage help.

Usage:

```bash
python3 heatmap/heatmap.py <fasm_file> [fabulous_dir] [options]
```

`<fabulous_dir>` may point either to `.FABulous/` or to a FABulous project root containing `.FABulous/`.

Options:
- `--pips FILE`: override path to `pips.txt`.
- `--bel FILE`: override path to `bel.txt`.
- `--with-absolute`: print absolute count heatmaps alongside relative (`%`) heatmaps (default: relative only).
- `--pip-only` / `--wire-only` / `--bel-only` / `--ff-only`: print only PIP, between-tile channel, BEL, or flop (FF) heatmaps.
- `--pips-mode {mux,routing,all}`: `mux` counts unique configurable switch-matrix muxes (default), `routing` excludes BEL-input muxes for pure interconnect congestion, `all` counts raw `pips.txt` edges.
- `--include-aux-bels`: include auxiliary helper BELs (e.g. `MUX8LUT_frame_config_mux`, `Config_access`) in the BEL utilization grid.
- `--scale {fixed,relative}`: color ramp for `%` heatmaps (`fixed` = 0–100%, `relative` = 0–max).
- `--bg`: shade cell backgrounds instead of coloring numbers.
- `--stack`: stack relative and absolute heatmaps vertically instead of side-by-side.
- `--no-summary`: omit the top summary and per-BEL-type breakdown.
- `--no-color`: disable ANSI escape codes.

# pip_trace

Traces shortest PIP routes between BEL ports (`TILE.BEL.PORT`, e.g. `X1Y1.A.AY4`) or raw routing wires (`TILE.WIRE`, e.g. `X1Y1.LA_AY4`) through a FABulous `pips.txt` graph. Automatically reads `bel.v2.txt` or `bel.txt` when present so you can browse and route directly by BEL port names, solve multiple conflict-free routes simultaneously (via negotiated congestion), avoid wires from previous traces or full `.fasm` bitstreams, and export valid `.fasm`. Running without arguments prints full usage help.

Usage:

```bash
# Discover valid BEL ports (fabric overview, single tile, single BEL, or substring search)
python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports
python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports X1Y1
python3 pip_trace.py path/to/.FABulous --list-ports X1Y1.A
python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports RVALID

# Single BEL-port-to-BEL-port route (raw TILE.WIRE also works)
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.A.AY4 X2Y1.B.A0

# Save a trace as valid .fasm, then route a second non-conflicting trace around it
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.A.AY4:X2Y1.B.A0 --out r1.fasm
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.B.AY4:X2Y1.A.A0 --avoid r1.fasm

# Solve multiple conflict-free routes at once
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.A.AY4:X2Y1.B.A0 X1Y1.B.AY4:X2Y1.A.A0

# Inspect a BEL port or wire's direct incoming/outgoing PIPs
python3 pip_trace/pip_trace.py path/to/.FABulous --inspect X1Y1.A.AY4

# Browse raw routing/switchbox wires on a tile when needed
python3 pip_trace/pip_trace.py path/to/.FABulous --list-wires X1Y1
```

Options:
- `--pips FILE`: override path to `pips.txt` (no `.FABulous` directory needed).
- `--bel FILE`: override path to `bel.v2.txt` or `bel.txt`.
- `--list-ports [TILE_OR_FILTER]` / `--ports` / `--list-bels` / `--bels`: list BEL ports without switchbox wire clutter (no value = fabric BEL overview, tile like `X1Y1` = tile BELs, `TILE.BEL` like `X1Y1.A` = exact port list, substring like `RVALID` or `MULADD` = search).
- `--list-wires [TILE_OR_FILTER]` / `--wires`: list raw `pips.txt` wires including switchbox routing wires.
- `--inspect PORT_OR_WIRE`: print direct fan-in and fan-out PIPs for a BEL port or wire.
- `--avoid FASM`: avoid all wires used by PIPs in `FASM` (repeatable; works with previous `--out` traces or full `design.fasm` bitstreams).
- `--avoid-wire PORT_OR_WIRE`: block a specific BEL port or wire node (repeatable).
- `--routes-file FILE`: load multiple routes from a text file (one `SRC:DST`, `SRC->DST`, or `SRC DST` per line).
- `--out FILE`: export routed PIPs as valid `.fasm` (reusable with `--avoid` or `heatmap.py`).
- `--fasm`: print pure `.fasm` PIP lines to stdout.
- `--min-hops`: minimize hop count instead of total PIP delay.
- `--compact`: print one-line arrow chains instead of hop-by-hop details.
- `--max-iters N`: maximum negotiated-congestion iterations for multi-route solving (default: `50`).
- `--no-color`: disable ANSI escape codes.
