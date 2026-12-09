xing and This projects is a collection of small helper scripts for working with FABulous.

# PathFinder

PathFinder is a simple router to find a route from one PIP to another in a FABulous pips.txt file.
It can be compiled for Linux or Windows.

Usage (Windows):

'.\\Pathfinder.exe \<PROJECT\_DIRECTORY\> PATH' in powershell

Usage (Linux):

'./PathfinderLinux \<PROJECT\_DIRECTORY\> PATH' in bash

Path example: 'X1Y1,LA\_O,X1Y1,LH\_I0'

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
