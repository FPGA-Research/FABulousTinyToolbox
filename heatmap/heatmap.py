#!/usr/bin/env python3
"""Console utilization heatmaps for FABulous eFPGA bitstreams (.fasm)."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

RESET = "\033[0m"
DIM = "\033[38;2;92;100;114m"
TILE_NODE = "\033[38;2;64;70;82m"
BOLD = "\033[1m"
ANSI_RE = re.compile(r"\033\[[0-9;]*m")
TILE_RE = re.compile(r"^X(\d+)Y(\d+)$")
FF_OUT_PIN_RE = re.compile(r"(?:^|_)(?:AQ\d+|FFO?\d*|Q\d*)$")
FF_CFG_NAMES = frozenset({"FF", "DFF", "USE_FF", "ENABLE_FF"})

# Soft, eye-friendly foreground palette for dark terminals
COLOR_STOPS_FG = (
    (0.00, (100, 175, 230)),
    (0.30, (95, 205, 165)),
    (0.60, (225, 205, 95)),
    (0.82, (235, 145, 75)),
    (1.00, (235, 90, 85)),
)

# Muted opt-in background palette (--bg)
COLOR_STOPS_BG = (
    (0.00, (36, 72, 108)),
    (0.30, (38, 108, 96)),
    (0.60, (132, 122, 42)),
    (0.82, (158, 86, 34)),
    (1.00, (148, 44, 44)),
)


@dataclass
class TileMetric:
    title: str
    used: list[list[int]]
    cap: list[list[int]] | None

    def summary(self) -> tuple[int, int, tuple[int, int, int, int, float] | None]:
        total_u = 0
        total_c = 0
        peak: tuple[int, int, int, int, float] | None = None
        if self.cap is None:
            for row in self.used:
                total_u += sum(row)
            return total_u, 0, None

        for y, (u_row, c_row) in enumerate(zip(self.used, self.cap)):
            for x, (u, c) in enumerate(zip(u_row, c_row)):
                total_u += u
                total_c += c
                if c > 0:
                    ratio = u / c
                    if peak is None or (ratio, u) > (peak[4], peak[2]):
                        peak = (x, y, u, c, ratio)
        return total_u, total_c, peak


@dataclass
class ChannelMetric:
    title: str
    width: int
    height: int
    h_used: list[list[int]]  # [height][width - 1]: edge (x, y) <-> (x + 1, y)
    h_cap: list[list[int]]
    v_used: list[list[int]]  # [height - 1][width]: edge (x, y) <-> (x, y + 1)
    v_cap: list[list[int]]
    non_adj_used: int = 0
    non_adj_cap: int = 0

    def summary(self):
        tot_u = 0
        tot_c = 0
        peak_h: tuple[int, int, int, int, float] | None = None
        peak_v: tuple[int, int, int, int, float] | None = None

        for y in range(self.height):
            for x in range(max(0, self.width - 1)):
                u = self.h_used[y][x]
                c = self.h_cap[y][x]
                tot_u += u
                tot_c += c
                if c > 0:
                    r = u / c
                    if peak_h is None or (r, u) > (peak_h[4], peak_h[2]):
                        peak_h = (x, y, u, c, r)

        for y in range(max(0, self.height - 1)):
            for x in range(self.width):
                u = self.v_used[y][x]
                c = self.v_cap[y][x]
                tot_u += u
                tot_c += c
                if c > 0:
                    r = u / c
                    if peak_v is None or (r, u) > (peak_v[4], peak_v[2]):
                        peak_v = (x, y, u, c, r)

        return tot_u, tot_c, peak_h, peak_v


def enable_windows_vt() -> None:
    """Enable VT100 ANSI escape processing on Windows consoles."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def parse_tile(coord: str) -> tuple[int, int] | None:
    match = TILE_RE.match(coord)
    return (int(match.group(1)), int(match.group(2))) if match else None


def is_aux_bel(bel_type: str) -> bool:
    """Identify auxiliary helper BELs co-located with primary tile BELs."""
    upper = bel_type.upper()
    if upper.startswith("MUX") or re.search(r"MUX\d*LUT", upper):
        return True
    return upper == "CONFIG_ACCESS"


def is_lut_bel(bel_type: str) -> bool:
    if is_aux_bel(bel_type):
        return False
    upper = bel_type.upper()
    return ("LUT" in upper) or upper.endswith("_LC") or upper == "LC"


def is_ff_capable_bel(bel_type: str) -> bool:
    if is_aux_bel(bel_type):
        return False
    if is_lut_bel(bel_type):
        return True
    upper = bel_type.upper()
    if "REGFILE" in upper:
        return False
    return ("DFF" in upper) or ("FLOP" in upper) or upper.endswith("_FF") or upper == "FF"


def interpolate_rgb(
    ratio: float,
    stops: tuple[tuple[float, tuple[int, int, int]], ...],
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, ratio))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            local = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return (
                int(round(c0[0] + (c1[0] - c0[0]) * local)),
                int(round(c0[1] + (c1[1] - c0[1]) * local)),
                int(round(c0[2] + (c1[2] - c0[2]) * local)),
            )
    return stops[-1][1]


def style_cell(text: str, ratio: float | None, used: int, use_color: bool, bg_mode: bool) -> str:
    if not use_color:
        return text
    if ratio is None:
        return f"{DIM}{text}{RESET}"
    if used == 0:
        if bg_mode:
            return f"\033[48;2;36;40;48m\033[38;2;135;145;160m{text}{RESET}"
        return f"\033[38;2;135;145;160m{text}{RESET}"

    if bg_mode:
        r, g, b = interpolate_rgb(ratio, COLOR_STOPS_BG)
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        fg = "\033[38;2;18;20;24m" if luma > 140 else "\033[38;2;235;238;242m"
        return f"\033[48;2;{r};{g};{b}m{fg}{text}{RESET}"

    r, g, b = interpolate_rgb(ratio, COLOR_STOPS_FG)
    return f"\033[38;2;{r};{g};{b}m{text}{RESET}"


def visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def resolve_inputs(
    fasm_arg: str,
    fabulous_dir_arg: str | None,
    pips_override: str | None,
    bel_override: str | None,
) -> tuple[Path, Path | None, Path | None]:
    fasm_path = Path(fasm_arg)
    fab_dir = Path(fabulous_dir_arg) if fabulous_dir_arg else None

    if fab_dir is not None and fasm_path.is_dir() and fab_dir.is_file():
        fasm_path, fab_dir = fab_dir, fasm_path

    if not fasm_path.is_file():
        raise FileNotFoundError(f"FASM file not found: '{fasm_path}'")

    resolved_fab_dir: Path | None = None
    if fab_dir is not None:
        if fab_dir.is_dir():
            if (fab_dir / ".FABulous").is_dir() and not (fab_dir / "pips.txt").is_file():
                resolved_fab_dir = fab_dir / ".FABulous"
            else:
                resolved_fab_dir = fab_dir
        else:
            raise FileNotFoundError(
                f"FABulous directory not found: '{fab_dir}' (use --pips / --bel to pass individual files)"
            )

    if pips_override:
        pips_path: Path | None = Path(pips_override)
        if not pips_path.is_file():
            raise FileNotFoundError(f"PIPs file not found: '{pips_path}'")
    elif resolved_fab_dir is not None:
        candidate = resolved_fab_dir / "pips.txt"
        pips_path = candidate if candidate.is_file() else None
    else:
        pips_path = None

    if bel_override:
        bel_path: Path | None = Path(bel_override)
        if not bel_path.is_file():
            raise FileNotFoundError(f"BEL file not found: '{bel_path}'")
    elif resolved_fab_dir is not None:
        candidate = resolved_fab_dir / "bel.txt"
        bel_path = candidate if candidate.is_file() else None
    else:
        bel_path = None

    if pips_path is None and bel_path is None:
        raise FileNotFoundError(
            "No pips.txt or bel.txt found. Pass a .FABulous directory (or project root), "
            "or specify --pips and/or --bel."
        )

    return fasm_path, pips_path, bel_path


def read_fasm(fasm_path: Path) -> tuple[list[tuple[str, str, str]], dict[str, set[str]], set[str]]:
    entries: list[tuple[str, str, str]] = []
    fasm_by_tile: dict[str, set[str]] = defaultdict(set)
    tiles: set[str] = set()

    with open(fasm_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s[0] == "#":
                continue
            lhs = s.split("=", 1)[0].strip()
            dot = lhs.find(".")
            if dot <= 0:
                continue
            tile = lhs[:dot]
            rest = lhs[dot + 1 :]
            dot2 = rest.find(".")
            letter = rest if dot2 < 0 else rest[:dot2]
            entries.append((tile, rest, letter))
            fasm_by_tile[tile].add(rest)
            tiles.add(tile)

    return entries, fasm_by_tile, tiles


def load_pips(pips_path: Path | None, fasm_by_tile: dict[str, set[str]]):
    matched_pips: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    dst_once: dict[str, set[str]] = defaultdict(set)
    dst_multi: dict[str, set[str]] = defaultdict(set)
    raw_pip_count: dict[str, int] = defaultdict(int)
    cross_pair_cap: dict[tuple[str, str], int] = defaultdict(int)
    extra_tiles: set[str] = set()

    if pips_path is None:
        return matched_pips, dst_multi, raw_pip_count, cross_pair_cap, set()

    prev_st = ""
    cur_once: set[str] = set()
    cur_multi: set[str] = set()
    cur_fasm_rests: set[str] | None = None
    cur_raw_count = 0

    with open(pips_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            c0 = line[0]
            if c0 == "#" or c0 == "\n" or c0 == "\r":
                continue
            if c0 == " " or c0 == "\t":
                line = line.lstrip()
                if not line or line[0] == "#":
                    continue

            parts = line.rstrip("\r\n").split(",")
            if len(parts) < 6:
                continue
            st = parts[0]
            sw = parts[1]
            dt = parts[2]
            dw = parts[3]
            pname = parts[5]

            if st != prev_st:
                if prev_st:
                    raw_pip_count[prev_st] += cur_raw_count
                prev_st = st
                cur_once = dst_once[st]
                cur_multi = dst_multi[st]
                cur_fasm_rests = fasm_by_tile.get(st)
                cur_raw_count = 0

            cur_raw_count += 1
            if st == dt:
                if dw not in cur_multi:
                    if dw in cur_once:
                        cur_multi.add(dw)
                    else:
                        cur_once.add(dw)
            else:
                cross_pair_cap[(st, dt)] += 1
                extra_tiles.add(dt)

            if cur_fasm_rests is not None and pname in cur_fasm_rests:
                matched_pips[(st, pname)] = (st, sw, dt, dw)

    if prev_st:
        raw_pip_count[prev_st] += cur_raw_count

    all_tiles = set(raw_pip_count.keys()) | extra_tiles
    return matched_pips, dst_multi, raw_pip_count, cross_pair_cap, all_tiles


def load_bels(bel_path: Path | None):
    tile_bels: dict[str, list[tuple[str, str]]] = defaultdict(list)
    pin_to_bel: dict[str, dict[str, str]] = defaultdict(dict)
    bel_type_lookup: dict[tuple[str, str], str] = {}
    tile_ff_cap: dict[str, int] = defaultdict(int)
    ff_pin_to_slot: dict[str, dict[str, str]] = defaultdict(dict)
    ff_cfg_bels: set[tuple[str, str]] = set()

    if bel_path is None:
        return tile_bels, pin_to_bel, bel_type_lookup, tile_ff_cap, ff_pin_to_slot, ff_cfg_bels, set()

    with open(bel_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s[0] == "#":
                continue
            parts = s.split(",")
            if len(parts) < 5:
                continue
            tile, letter, btype = parts[0], parts[3], parts[4]
            pins = [p for p in parts[5:] if p]
            tile_bels[tile].append((letter, btype))
            bel_type_lookup[(tile, letter)] = btype
            for pin in pins:
                pin_to_bel[tile][pin] = letter

            if is_ff_capable_bel(btype):
                ff_pins = [p for p in pins if FF_OUT_PIN_RE.search(p)]
                if ff_pins:
                    tile_ff_cap[tile] += len(ff_pins)
                    for pin in ff_pins:
                        ff_pin_to_slot[tile][pin] = f"{letter}:{pin}"
                else:
                    tile_ff_cap[tile] += 1
                    ff_cfg_bels.add((tile, letter))

    return (
        tile_bels,
        pin_to_bel,
        bel_type_lookup,
        tile_ff_cap,
        ff_pin_to_slot,
        ff_cfg_bels,
        set(tile_bels.keys()),
    )


def classify_fasm(
    entries: list[tuple[str, str, str]],
    matched_pips: dict[tuple[str, str], tuple[str, str, str, str]],
    dst_multi: dict[str, set[str]],
    pin_to_bel: dict[str, dict[str, str]],
    bel_type_lookup: dict[tuple[str, str], str],
    ff_pin_to_slot: dict[str, dict[str, str]],
    ff_cfg_bels: set[tuple[str, str]],
    has_pips_file: bool,
    has_bel_file: bool,
):
    used_mux_dsts: dict[str, set[str]] = defaultdict(set)
    used_routing_dsts: dict[str, set[str]] = defaultdict(set)
    used_raw_pips: Counter[str] = Counter()
    used_cross_edges: set[tuple[str, str, str, str]] = set()
    used_bels: dict[str, set[str]] = defaultdict(set)
    used_ffs: dict[str, set[str]] = defaultdict(set)

    for tile, rest, letter in entries:
        pip = matched_pips.get((tile, rest))
        if pip is not None:
            st, sw, dt, dw = pip
            used_raw_pips[st] += 1
            if st == dt:
                if dw in dst_multi[st]:
                    used_mux_dsts[st].add(dw)
                    if dw not in pin_to_bel[st]:
                        used_routing_dsts[st].add(dw)
            else:
                used_cross_edges.add(pip)
            if sw in pin_to_bel[st]:
                used_bels[st].add(pin_to_bel[st][sw])
            if dw in pin_to_bel[dt]:
                used_bels[dt].add(pin_to_bel[dt][dw])
            if sw in ff_pin_to_slot[st]:
                used_ffs[st].add(ff_pin_to_slot[st][sw])
            continue

        if has_bel_file:
            if (tile, letter) in bel_type_lookup:
                used_bels[tile].add(letter)
                feat = rest[len(letter) + 1 :] if len(rest) > len(letter) else ""
                if (tile, letter) in ff_cfg_bels and feat.upper() in FF_CFG_NAMES:
                    used_ffs[tile].add(f"{letter}:FF")
            elif not has_pips_file:
                parts = rest.split(".")
                if len(parts) == 2:
                    sw, dw = parts[0], parts[1]
                    if sw in pin_to_bel[tile]:
                        used_bels[tile].add(pin_to_bel[tile][sw])
                    if dw in pin_to_bel[tile]:
                        used_bels[tile].add(pin_to_bel[tile][dw])
                    if sw in ff_pin_to_slot[tile]:
                        used_ffs[tile].add(ff_pin_to_slot[tile][sw])
        elif has_pips_file:
            used_bels[tile].add(letter)
            feat = rest[len(letter) + 1 :] if len(rest) > len(letter) else ""
            if feat.upper() in FF_CFG_NAMES:
                used_ffs[tile].add(f"{letter}:FF")

    cross_pair_used: Counter[tuple[str, str]] = Counter()
    for st, _, dt, _ in used_cross_edges:
        cross_pair_used[(st, dt)] += 1

    return (
        used_mux_dsts,
        used_routing_dsts,
        used_raw_pips,
        cross_pair_used,
        used_bels,
        used_ffs,
    )


def build_channel_metric(
    width: int,
    height: int,
    cross_pair_cap: dict[tuple[str, str], int],
    cross_pair_used: Counter[tuple[str, str]],
) -> ChannelMetric:
    h_w = max(0, width - 1)
    v_h = max(0, height - 1)
    h_cap = [[0] * h_w for _ in range(height)]
    h_used = [[0] * h_w for _ in range(height)]
    v_cap = [[0] * width for _ in range(v_h)]
    v_used = [[0] * width for _ in range(v_h)]
    non_adj_cap = 0
    non_adj_used = 0

    for (st, dt), cap in cross_pair_cap.items():
        u = cross_pair_used.get((st, dt), 0)
        p1 = parse_tile(st)
        p2 = parse_tile(dt)
        if not p1 or not p2:
            continue
        x1, y1 = p1
        x2, y2 = p2
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) == 1 and dy == 0:
            ex = x1 if x1 < x2 else x2
            h_cap[y1][ex] += cap
            h_used[y1][ex] += u
        elif dx == 0 and abs(dy) == 1:
            ey = y1 if y1 < y2 else y2
            v_cap[ey][x1] += cap
            v_used[ey][x1] += u
        else:
            non_adj_cap += cap
            non_adj_used += u

    return ChannelMetric(
        title="Cross-Tile Channels (Between Tiles)",
        width=width,
        height=height,
        h_used=h_used,
        h_cap=h_cap,
        v_used=v_used,
        v_cap=v_cap,
        non_adj_used=non_adj_used,
        non_adj_cap=non_adj_cap,
    )


def format_tile_grid_lines(
    title: str,
    used_grid: list[list[int]],
    cap_grid: list[list[int]] | None,
    mode: str,
    use_color: bool,
    bg_mode: bool,
    rel_scale_mode: str,
) -> list[str]:
    height = len(used_grid)
    width = len(used_grid[0]) if height else 0
    y_label_w = len(f"Y{height - 1}")

    if mode == "rel":
        if cap_grid is None:
            raise ValueError(f"Cannot render relative heatmap for '{title}' without capacity data")
        cell_w = 4
        ratios = [
            [(u / c if c > 0 else None) for u, c in zip(u_row, c_row)]
            for u_row, c_row in zip(used_grid, cap_grid)
        ]
        max_ratio = max((v for row in ratios for v in row if v is not None), default=0.0)
    else:
        max_abs = max((u for row in used_grid for u in row), default=0)
        cell_w = max(3, len(str(max_abs)), len(f"X{width - 1}"))

    lines: list[str] = [f"{BOLD}{title}{RESET}" if use_color else title]
    x_headers = [f"{f'X{x}':>{cell_w}}" for x in range(width)]
    col_hdr = f"{' ' * y_label_w}  " + " ".join(x_headers)
    lines.append(f"{DIM}{col_hdr}{RESET}" if use_color else col_hdr)

    for y in range(height):
        row_cells = []
        for x in range(width):
            u = used_grid[y][x]
            c = cap_grid[y][x] if cap_grid is not None else None
            if c is not None and c == 0:
                txt = f"{'·':>{cell_w - 1}} " if cell_w >= 4 else f"{'·':^{cell_w}}"
                row_cells.append(style_cell(txt, None, 0, use_color, bg_mode))
                continue

            if mode == "rel":
                val = ratios[y][x]
                pct = int(round(val * 100.0))
                txt = f"{pct:>{cell_w - 1}}%"
                color_t = (val / max_ratio) if (rel_scale_mode == "relative" and max_ratio > 0) else val
                row_cells.append(style_cell(txt, color_t, u, use_color, bg_mode))
            else:
                txt = f"{u:>{cell_w}d}"
                color_t = (u / max_abs) if max_abs > 0 else 0.0
                row_cells.append(style_cell(txt, color_t, u, use_color, bg_mode))

        y_lbl = f"{f'Y{y}':>{y_label_w}}"
        prefix = f"{DIM}{y_lbl}{RESET}  " if use_color else f"{y_lbl}  "
        lines.append(prefix + " ".join(row_cells))

    return lines


def format_channel_grid_lines(
    channel: ChannelMetric,
    mode: str,
    use_color: bool,
    bg_mode: bool,
    rel_scale_mode: str,
) -> list[str]:
    width = channel.width
    height = channel.height
    y_label_w = len(f"Y{height - 1}")
    blank_prefix = " " * (y_label_w + 2)

    if mode == "rel":
        title = f"{channel.title} — Relative (%)"
        cell_w = 4
        h_ratios = [
            [(u / c if c > 0 else None) for u, c in zip(ur, cr)]
            for ur, cr in zip(channel.h_used, channel.h_cap)
        ]
        v_ratios = [
            [(u / c if c > 0 else None) for u, c in zip(ur, cr)]
            for ur, cr in zip(channel.v_used, channel.v_cap)
        ]
        all_r = [v for r in h_ratios for v in r if v is not None] + [v for r in v_ratios for v in r if v is not None]
        max_ratio = max(all_r, default=0.0)
    else:
        title = f"{channel.title} — Absolute (used)"
        all_u = [u for r in channel.h_used for u in r] + [u for r in channel.v_used for u in r]
        max_abs = max(all_u, default=0)
        cell_w = max(3, len(str(max_abs)))

    box_w = max(3, cell_w - 1)
    h_gap = cell_w
    stride = box_w + h_gap
    left_pad = cell_w - box_w
    v_gap = " " * (stride - cell_w)

    if use_color:
        box_str = f"{TILE_NODE}{'█' * box_w}{RESET}"
    else:
        box_str = "[" + (" " * (box_w - 2)) + "]"

    def render_edge(u: int, c: int, ratio: float | None, align_right: bool) -> str:
        if c == 0:
            txt = f"{'·':>{cell_w - 1}} " if (align_right and cell_w >= 4) else "·".center(cell_w)
            return style_cell(txt, None, 0, use_color, bg_mode)
        if mode == "rel":
            pct = int(round(ratio * 100.0))
            txt = f"{pct:>{cell_w - 1}}%" if align_right else f"{pct}%".center(cell_w)
            color_t = (ratio / max_ratio) if (rel_scale_mode == "relative" and max_ratio > 0) else ratio
            return style_cell(txt, color_t, u, use_color, bg_mode)
        txt = f"{u:>{cell_w}d}" if align_right else f"{u:d}".center(cell_w)
        color_t = (u / max_abs) if max_abs > 0 else 0.0
        return style_cell(txt, color_t, u, use_color, bg_mode)

    lines: list[str] = [f"{BOLD}{title}{RESET}" if use_color else title]

    hdr_cells = [f"{f'X{x}':>{cell_w}}" for x in range(width)]
    hdr_line = blank_prefix + v_gap.join(hdr_cells)
    lines.append(f"{DIM}{hdr_line}{RESET}" if use_color else hdr_line)

    box_indent = " " * left_pad

    for y in range(height):
        y_lbl = f"{f'Y{y}':>{y_label_w}}"
        y_prefix = f"{DIM}{y_lbl}{RESET}  " if use_color else f"{y_lbl}  "

        row_parts = [box_indent, box_str]
        for x in range(width - 1):
            u = channel.h_used[y][x]
            c = channel.h_cap[y][x]
            r = h_ratios[y][x] if mode == "rel" else None
            row_parts.append(render_edge(u, c, r, align_right=False))
            row_parts.append(box_str)
        lines.append(y_prefix + "".join(row_parts))

        if y < height - 1:
            v_cells = []
            for x in range(width):
                u = channel.v_used[y][x]
                c = channel.v_cap[y][x]
                r = v_ratios[y][x] if mode == "rel" else None
                v_cells.append(render_edge(u, c, r, align_right=True))
            lines.append(blank_prefix + v_gap.join(v_cells))

    return lines


def combine_side_by_side(
    rel_lines: list[str] | None,
    abs_lines: list[str] | None,
    stack: bool,
    term_width: int,
) -> str | None:
    if rel_lines and abs_lines:
        left_w = max(visible_len(line) for line in rel_lines)
        right_w = max(visible_len(line) for line in abs_lines)
        gap = 4
        if stack or (left_w + gap + right_w > term_width):
            return "\n".join(rel_lines) + "\n\n" + "\n".join(abs_lines)
        out = []
        for i in range(max(len(rel_lines), len(abs_lines))):
            l_txt = rel_lines[i] if i < len(rel_lines) else ""
            r_txt = abs_lines[i] if i < len(abs_lines) else ""
            pad = " " * (left_w - visible_len(l_txt) + gap)
            out.append(f"{l_txt}{pad}{r_txt}")
        return "\n".join(out)

    chosen = rel_lines or abs_lines
    return "\n".join(chosen) if chosen else None


def render_tile_metric(
    metric: TileMetric,
    show_rel: bool,
    show_abs: bool,
    use_color: bool,
    bg_mode: bool,
    rel_scale_mode: str,
    stack: bool,
    term_width: int,
) -> str | None:
    rel_lines = (
        format_tile_grid_lines(
            f"{metric.title} — Relative (%)",
            metric.used,
            metric.cap,
            "rel",
            use_color,
            bg_mode,
            rel_scale_mode,
        )
        if (show_rel and metric.cap is not None)
        else None
    )
    abs_lines = (
        format_tile_grid_lines(
            f"{metric.title} — Absolute (used)",
            metric.used,
            metric.cap,
            "abs",
            use_color,
            bg_mode,
            rel_scale_mode,
        )
        if show_abs
        else None
    )
    return combine_side_by_side(rel_lines, abs_lines, stack, term_width)


def render_channel_metric(
    channel: ChannelMetric,
    show_rel: bool,
    show_abs: bool,
    use_color: bool,
    bg_mode: bool,
    rel_scale_mode: str,
    stack: bool,
    term_width: int,
) -> str | None:
    rel_lines = (
        format_channel_grid_lines(channel, "rel", use_color, bg_mode, rel_scale_mode)
        if show_rel
        else None
    )
    abs_lines = (
        format_channel_grid_lines(channel, "abs", use_color, bg_mode, rel_scale_mode)
        if show_abs
        else None
    )
    return combine_side_by_side(rel_lines, abs_lines, stack, term_width)


def format_legend(use_color: bool, bg_mode: bool) -> str:
    if not use_color:
        return "Scale: 0% -> 100%  |  '·' = N/A  |  '[ ]' = tile (in channel map)"
    samples = (
        ("  · ", None, 0),
        (" 0% ", 0.0, 0),
        (" 20%", 0.20, 1),
        (" 40%", 0.40, 1),
        (" 60%", 0.60, 1),
        (" 80%", 0.80, 1),
        ("100%", 1.00, 1),
    )
    swatches = " ".join(style_cell(lbl, r, u, True, bg_mode) for lbl, r, u in samples)
    return f"Scale: {swatches}   ({DIM}·{RESET} = N/A, {TILE_NODE}███{RESET} = tile)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="heatmap.py",
        description=(
            "Print console utilization heatmaps for FABulous eFPGA bitstreams (.fasm). "
            "Defaults to relative (%) heatmaps for switch-matrix PIPs (unique configurable mux "
            "outputs), between-tile cross-tile channels, unified BELs, and flip-flops (FFs). "
            "Pass --with-absolute to print absolute counts alongside percentages."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 heatmap.py design.fasm path/to/.FABulous\n"
            "  python3 heatmap.py design.fasm path/to/.FABulous --with-absolute\n"
            "  python3 heatmap.py design.fasm path/to/.FABulous --wire-only\n"
            "  python3 heatmap.py design.fasm path/to/.FABulous --ff-only --with-absolute\n"
            "  python3 heatmap.py design.fasm path/to/.FABulous --pip-only --pips-mode routing\n"
            "  python3 heatmap.py design.fasm --pips custom_pips.txt --bel custom_bel.txt"
        ),
    )

    parser.add_argument("fasm", help="Path to the routed bitstream .fasm file")
    parser.add_argument(
        "fabulous_dir",
        nargs="?",
        default=None,
        help="Path to the .FABulous directory (or project root containing .FABulous/)",
    )

    io_grp = parser.add_argument_group("input overrides")
    io_grp.add_argument("--pips", metavar="FILE", default=None, help="Override path to pips.txt")
    io_grp.add_argument("--bel", metavar="FILE", default=None, help="Override path to bel.txt")

    val_grp = parser.add_argument_group("value display")
    val_grp.add_argument(
        "--with-absolute",
        action="store_true",
        help="Print absolute count heatmaps alongside relative (%%) heatmaps (default: relative only)",
    )

    res_grp = parser.add_argument_group("resource filter")
    res_mx = res_grp.add_mutually_exclusive_group()
    res_mx.add_argument("--pip-only", "--pips-only", dest="pip_only", action="store_true", help="Print PIP heatmaps only")
    res_mx.add_argument(
        "--wire-only", "--wires-only", dest="wire_only", action="store_true", help="Print between-tile channel heatmaps only"
    )
    res_mx.add_argument("--bel-only", "--bels-only", dest="bel_only", action="store_true", help="Print BEL heatmaps only")
    res_mx.add_argument(
        "--ff-only", "--flop-only", "--flops-only", dest="ff_only", action="store_true", help="Print flop (FF) heatmaps only"
    )

    opt_grp = parser.add_argument_group("formatting and calculation")
    opt_grp.add_argument(
        "--pips-mode",
        choices=("mux", "routing", "all"),
        default="mux",
        help="PIP counting mode: 'mux' = configurable switch-matrix muxes (default), "
        "'routing' = muxes excluding BEL input pins, 'all' = raw pips.txt edges",
    )
    opt_grp.add_argument(
        "--include-aux-bels",
        action="store_true",
        help="Include auxiliary helper BELs (e.g. MUX8LUT, Config_access) in the BEL utilization grid",
    )
    opt_grp.add_argument(
        "--scale",
        choices=("fixed", "relative"),
        default="fixed",
        help="Color ramp for relative %% maps: 'fixed' (0%%-100%%, default) or 'relative' (0-max)",
    )
    opt_grp.add_argument("--bg", action="store_true", help="Shade cell backgrounds instead of coloring numbers")
    opt_grp.add_argument("--stack", action="store_true", help="Stack relative and absolute grids vertically")
    opt_grp.add_argument("--no-summary", action="store_true", help="Omit the top summary and BEL type breakdown")
    opt_grp.add_argument("--no-color", action="store_true", help="Disable ANSI color escape sequences")

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    args_list = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    if not args_list:
        parser.print_help()
        return 0

    args = parser.parse_args(args_list)

    try:
        fasm_path, pips_path, bel_path = resolve_inputs(
            args.fasm, args.fabulous_dir, args.pips, args.bel
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    has_pips = pips_path is not None
    has_bel = bel_path is not None

    if (args.pip_only or args.wire_only) and not has_pips:
        print("Error: --pip-only / --wire-only requires pips.txt (via .FABulous directory or --pips).", file=sys.stderr)
        return 1
    if (args.bel_only or args.ff_only) and not has_bel and not args.with_absolute:
        print("Error: relative BEL/FF heatmaps require bel.txt (via .FABulous directory or --bel).", file=sys.stderr)
        return 1

    pips_mode = args.pips_mode
    if pips_mode == "routing" and not has_bel:
        print("Warning: bel.txt not found; falling back from --pips-mode routing to mux.", file=sys.stderr)
        pips_mode = "mux"

    use_color = (not args.no_color) and ("NO_COLOR" not in os.environ)
    if use_color:
        enable_windows_vt()
    bg_mode = args.bg

    fasm_entries, fasm_by_tile, fasm_tiles = read_fasm(fasm_path)
    matched_pips, dst_multi, raw_pip_count, cross_pair_cap, pip_tiles = load_pips(pips_path, fasm_by_tile)
    (
        tile_bels,
        pin_to_bel,
        bel_type_lookup,
        tile_ff_cap,
        ff_pin_to_slot,
        ff_cfg_bels,
        bel_tiles,
    ) = load_bels(bel_path)

    (
        used_mux_dsts,
        used_routing_dsts,
        used_raw_pips,
        cross_pair_used,
        used_bels,
        used_ffs,
    ) = classify_fasm(
        fasm_entries,
        matched_pips,
        dst_multi,
        pin_to_bel,
        bel_type_lookup,
        ff_pin_to_slot,
        ff_cfg_bels,
        has_pips,
        has_bel,
    )

    max_x, max_y = 0, 0
    for tile in pip_tiles | bel_tiles | fasm_tiles:
        xy = parse_tile(tile)
        if xy:
            if xy[0] > max_x:
                max_x = xy[0]
            if xy[1] > max_y:
                max_y = xy[1]

    width = max_x + 1
    height = max_y + 1

    pip_used = [[0] * width for _ in range(height)]
    pip_cap = [[0] * width for _ in range(height)]
    bel_used = [[0] * width for _ in range(height)]
    bel_cap = [[0] * width for _ in range(height)]
    ff_used = [[0] * width for _ in range(height)]
    ff_cap = [[0] * width for _ in range(height)]

    bel_type_totals: Counter[str] = Counter()
    bel_type_used: Counter[str] = Counter()

    for y in range(height):
        for x in range(width):
            tile = f"X{x}Y{y}"

            if has_pips:
                if pips_mode == "mux":
                    pip_cap[y][x] = len(dst_multi[tile])
                    pip_used[y][x] = len(used_mux_dsts[tile])
                elif pips_mode == "routing":
                    pins = pin_to_bel[tile]
                    pip_cap[y][x] = sum(1 for dw in dst_multi[tile] if dw not in pins)
                    pip_used[y][x] = len(used_routing_dsts[tile])
                else:
                    pip_cap[y][x] = raw_pip_count[tile]
                    pip_used[y][x] = used_raw_pips[tile]

            if has_bel:
                active = used_bels[tile]
                for letter, btype in tile_bels[tile]:
                    bel_type_totals[btype] += 1
                    is_active = letter in active
                    if is_active:
                        bel_type_used[btype] += 1
                    if args.include_aux_bels or not is_aux_bel(btype):
                        bel_cap[y][x] += 1
                        if is_active:
                            bel_used[y][x] += 1
                ff_cap[y][x] = tile_ff_cap[tile]
                ff_used[y][x] = len(used_ffs[tile])
            else:
                bel_used[y][x] = len(used_bels[tile])
                ff_used[y][x] = len(used_ffs[tile])

    pip_titles = {
        "mux": "Switch-Matrix PIPs (Configurable Muxes)",
        "routing": "Routing PIPs (Muxes excl. BEL Inputs)",
        "all": "Raw PIP Edges (All pips.txt Entries)",
    }

    pip_metric = TileMetric(pip_titles[pips_mode], pip_used, pip_cap if has_pips else None)
    channel_metric = build_channel_metric(width, height, cross_pair_cap, cross_pair_used)
    bel_metric = TileMetric("BEL Utilization", bel_used, bel_cap if has_bel else None)
    ff_metric = TileMetric("Flop (FF) Utilization", ff_used, ff_cap if has_bel else None)

    pip_u_tot, pip_c_tot, pip_peak = pip_metric.summary()
    ch_u_tot, ch_c_tot, ch_peak_h, ch_peak_v = channel_metric.summary()
    bel_u_tot, bel_c_tot, bel_peak = bel_metric.summary()
    ff_u_tot, ff_c_tot, ff_peak = ff_metric.summary()

    only_any = args.pip_only or args.wire_only or args.bel_only or args.ff_only
    show_rel = True
    show_abs = args.with_absolute
    show_pips = has_pips and (args.pip_only or not only_any)
    show_wires = has_pips and ch_c_tot > 0 and (args.wire_only or not only_any)
    show_bels = (args.bel_only or not only_any) and (bel_c_tot > 0 or not has_bel)
    show_ffs = (args.ff_only or not only_any) and (ff_c_tot > 0 or (not has_bel and ff_u_tot > 0))

    if args.wire_only and not show_wires:
        print("Error: no adjacent cross-tile wires found in pips.txt.", file=sys.stderr)
        return 1
    if args.ff_only and not show_ffs:
        print("Error: no flip-flop (FF) sites found in this fabric.", file=sys.stderr)
        return 1

    term_width = shutil.get_terminal_size((140, 40)).columns
    blocks: list[str] = []

    if not args.no_summary:
        hdr = f"FABulous Heatmap — {fasm_path.name} ({width}x{height} tiles)"
        s_lines = [f"{BOLD}{hdr}{RESET}" if use_color else hdr]
        if show_pips and pip_c_tot > 0:
            pk = (
                f" | peak X{pip_peak[0]}Y{pip_peak[1]}: {pip_peak[2]}/{pip_peak[3]} ({pip_peak[4]*100:.1f}%)"
                if pip_peak
                else ""
            )
            s_lines.append(
                f"  {pip_metric.title:<40}: {pip_u_tot:>7,d} / {pip_c_tot:<7,d} ({100.0 * pip_u_tot / pip_c_tot:5.1f}%){pk}"
            )
        if show_wires and ch_c_tot > 0:
            pks = []
            if ch_peak_h:
                pks.append(f"H X{ch_peak_h[0]}-X{ch_peak_h[0]+1} Y{ch_peak_h[1]}: {ch_peak_h[2]}/{ch_peak_h[3]} ({ch_peak_h[4]*100:.0f}%)")
            if ch_peak_v:
                pks.append(f"V X{ch_peak_v[0]} Y{ch_peak_v[1]}-Y{ch_peak_v[1]+1}: {ch_peak_v[2]}/{ch_peak_v[3]} ({ch_peak_v[4]*100:.0f}%)")
            pk = (" | peak " + ", ".join(pks)) if pks else ""
            s_lines.append(
                f"  {channel_metric.title:<40}: {ch_u_tot:>7,d} / {ch_c_tot:<7,d} ({100.0 * ch_u_tot / ch_c_tot:5.1f}%){pk}"
            )
            if channel_metric.non_adj_cap > 0:
                s_lines.append(
                    f"  {'  (+ non-adjacent super-tile links)':<40}: {channel_metric.non_adj_used:>7,d} / {channel_metric.non_adj_cap:<7,d} "
                    f"({100.0 * channel_metric.non_adj_used / channel_metric.non_adj_cap:5.1f}%)"
                )
        if has_bel and show_bels and bel_c_tot > 0:
            pk = (
                f" | peak X{bel_peak[0]}Y{bel_peak[1]}: {bel_peak[2]}/{bel_peak[3]} ({bel_peak[4]*100:.1f}%)"
                if bel_peak
                else ""
            )
            s_lines.append(
                f"  {'BELs':<40}: {bel_u_tot:>7,d} / {bel_c_tot:<7,d} ({100.0 * bel_u_tot / bel_c_tot:5.1f}%){pk}"
            )
        if has_bel and show_ffs and ff_c_tot > 0:
            pk = (
                f" | peak X{ff_peak[0]}Y{ff_peak[1]}: {ff_peak[2]}/{ff_peak[3]} ({ff_peak[4]*100:.1f}%)"
                if ff_peak
                else ""
            )
            s_lines.append(
                f"  {'Flops (FFs)':<40}: {ff_u_tot:>7,d} / {ff_c_tot:<7,d} ({100.0 * ff_u_tot / ff_c_tot:5.1f}%){pk}"
            )
        if has_bel and show_bels and bel_type_totals:
            s_lines.append("  BEL breakdown:")
            name_w = max(len(name) for name in bel_type_totals)
            for btype, tot in sorted(bel_type_totals.items(), key=lambda kv: (-kv[1], kv[0])):
                u = bel_type_used[btype]
                tag = " [aux]" if (is_aux_bel(btype) and not args.include_aux_bels) else ""
                s_lines.append(f"    {btype:<{name_w}}  {u:>6,d} / {tot:<6,d} ({100.0 * u / tot:5.1f}%){tag}")
        elif not has_bel and (show_bels or show_ffs):
            s_lines.append("  Note: bel.txt not found; showing FASM-only absolute counts.")
        s_lines.append("  " + format_legend(use_color, bg_mode))
        blocks.append("\n".join(s_lines))

    if show_pips:
        blk = render_tile_metric(pip_metric, show_rel, show_abs, use_color, bg_mode, args.scale, args.stack, term_width)
        if blk:
            blocks.append(blk)

    if show_wires:
        blk = render_channel_metric(channel_metric, show_rel, show_abs, use_color, bg_mode, args.scale, args.stack, term_width)
        if blk:
            blocks.append(blk)

    if show_bels:
        blk = render_tile_metric(
            bel_metric, show_rel, show_abs or (not has_bel), use_color, bg_mode, args.scale, args.stack, term_width
        )
        if blk:
            blocks.append(blk)

    if show_ffs:
        blk = render_tile_metric(
            ff_metric, show_rel, show_abs or (not has_bel), use_color, bg_mode, args.scale, args.stack, term_width
        )
        if blk:
            blocks.append(blk)

    try:
        print("\n\n".join(blocks))
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
