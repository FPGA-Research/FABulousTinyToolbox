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

Traces shortest PIP routes between BEL ports (`TILE.BEL.PORT`) or raw routing wires (`TILE.WIRE`) through a FABulous `pips.txt` graph. Automatically reads `bel.v2.txt` or `bel.txt` when present, supports simultaneous conflict-free multi-route solving (via negotiated congestion), avoids wires from previous traces or full `.fasm` bitstreams, and exports valid `.fasm`. Running without arguments prints full usage help.

Usage (routing):

```bash
python3 pip_trace/pip_trace.py [fabulous_dir] <route>... [options]
python3 pip_trace/pip_trace.py [fabulous_dir] --routes-file <file> [options]
```

Usage (discovery):

```bash
python3 pip_trace/pip_trace.py [fabulous_dir] --list-ports [filter] [options]
python3 pip_trace/pip_trace.py [fabulous_dir] --list-wires [filter] [options]
python3 pip_trace/pip_trace.py [fabulous_dir] --inspect <port_or_wire> [options]
```

`<fabulous_dir>` may point either to `.FABulous/` or to a FABulous project root containing `.FABulous/` (omit when using `--pips`). Each `<route>` is `SRC DST` (single route), `SRC:DST`, or `SRC->DST`, with endpoints as `TILE.BEL.PORT` or `TILE.WIRE`.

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

Examples:

```bash
# Discover BEL ports (fabric overview or a single BEL)
python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports
python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports X1Y1.A

# Route BEL port -> BEL port, save as .fasm, then route another around it
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.A.O:X2Y1.B.I0 --out r1.fasm
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.B.O:X2Y1.A.I0 --avoid r1.fasm

# Solve multiple conflict-free routes at once
python3 pip_trace/pip_trace.py path/to/.FABulous X1Y1.A.O:X2Y1.B.I0 X1Y1.B.O:X2Y1.A.I0
```

## Walkthrough (Standard FABulous Fabric)

Discover the available BELs and port names on a standard FABulous fabric (`FABULOUS_LC`, `MULADD`, `RegFile_32x4`, IO, and BRAM pass tiles):

```bash
$ python3 pip_trace/pip_trace.py path/to/.FABulous --list-ports
Fabric BEL Port Overview — 168 BEL tiles, 1,240 routable BELs (bel.txt)

  FABULOUS_LC  [X1Y1..X9Y16 (112 tiles) | 8/tile: A..H]
    syntax: <TILE>.<A..H>.<PORT>  (e.g. X1Y1.A.<PORT>)  [wire: LA_<PORT>]
    out (  2): Co, O
    in  (  7): Ci, EN, I[0..3], SR

  MUX8LUT_frame_config  [X1Y1..X9Y16 (112 tiles) | 1/tile: I]
    syntax: <TILE>.I.<PORT>  (e.g. X1Y1.I.<PORT>)
    out (  4): M_AB, M_AD, M_AH, M_EF
    in  ( 12): A, B, C, D, E, F, G, H, S[0..3]

  OutPass4_frame_config  [X10Y1..X10Y16 (16 tiles) | 7/tile: E..K]
    syntax: <TILE>.<E..K>.<PORT>  (e.g. X10Y1.E.<PORT>)  [wire: FAB2RAM_D0_<PORT>]
    in  (  4): I[0..3]

  InPass4_frame_config  [X10Y1..X10Y16 (16 tiles) | 4/tile: A..D]
    syntax: <TILE>.<A..D>.<PORT>  (e.g. X10Y1.A.<PORT>)  [wire: RAM2FAB_D0_<PORT>]
    out (  4): O[0..3]

  IO_1_bidirectional_frame_config_pass  [X0Y1..X0Y16 (16 tiles) | 2/tile: A, B]
    syntax: <TILE>.<A, B>.<PORT>  (e.g. X0Y1.A.<PORT>)  [wire: A_<PORT>]
    out (  2): O, Q
    in  (  2): I, T

  RegFile_32x4  [X3Y1..X3Y16 (16 tiles) | 1/tile: A]
    syntax: <TILE>.A.<PORT>  (e.g. X3Y1.A.<PORT>)
    out (  8): AD[0..3], BD[0..3]
    in  ( 20): A_ADR[0..4], B_ADR[0..4], D[0..3], W_ADR[0..4], W_en

  MULADD  [X7Y2..X7Y16 (8 tiles) | 1/tile: A]
    syntax: <TILE>.A.<PORT>  (e.g. X7Y2.A.<PORT>)
    out ( 20): Q[0..19]
    in  ( 37): A[0..7], B[0..7], C[0..19], clr
```

Plug an output BEL port (`X6Y1.A.O` on `FABULOUS_LC`) and an input BEL port (`X7Y2.A.A0` on `MULADD`) directly into `pip_trace.py`:

```bash
$ python3 pip_trace/pip_trace.py path/to/.FABulous X6Y1.A.O X7Y2.A.A0
Route 1: X6Y1.A.O -> X7Y2.A.A0  (11 hops, delay 88, 5 mux, 2 cross-tile, 4 fixed)
   0  X6Y1.A.O  (X6Y1.LA_O | FABULOUS_LC out)
      ├─[mux, d=8]   X6Y1.LA_O.JN2BEG2
   1  X6Y1.JN2BEG2
      ├─[fix, d=8]   X6Y1.JN2BEG2.JN2END2
   2  X6Y1.JN2END2
      ├─[mux, d=8]   X6Y1.JN2END2.E1BEG3
   3  X6Y1.E1BEG3
      ├─[wire, d=8]  X6Y1.E1BEG3.E1END3
   4  X7Y1.E1END3
      ├─[mux, d=8]   X7Y1.E1END3.JS2BEG6
   5  X7Y1.JS2BEG6
      ├─[fix, d=8]   X7Y1.JS2BEG6.JS2END6
   6  X7Y1.JS2END6
      ├─[fix, d=8]   X7Y1.JS2END6.S2BEG6
   7  X7Y1.S2BEG6
      ├─[wire, d=8]  X7Y1.S2BEG6.S2MID6
   8  X7Y2.S2MID6
      ├─[mux, d=8]   X7Y2.S2MID6.J2MID_ABa_BEG0
   9  X7Y2.J2MID_ABa_BEG0
      ├─[fix, d=8]   X7Y2.J2MID_ABa_BEG0.J2MID_ABa_END0
  10  X7Y2.J2MID_ABa_END0
      └─[mux, d=8]   X7Y2.J2MID_ABa_END0.A0
  11  X7Y2.A.A0  (X7Y2.A0 | MULADD in)
```
