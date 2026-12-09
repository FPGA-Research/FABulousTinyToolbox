#!/usr/bin/env python3
"""Trace and route conflict-free PIP paths between BEL ports or wires in FABulous fabrics."""

from __future__ import annotations

import argparse
import difflib
import heapq
import math
import os
import re
import signal
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

RESET = "\033[0m"
DIM = "\033[38;2;92;100;114m"
BOLD = "\033[1m"
CYAN = "\033[38;2;100;175;230m"
GREEN = "\033[38;2;95;205;165m"
YELLOW = "\033[38;2;225;205;95m"
ORANGE = "\033[38;2;235;145;75m"
RED = "\033[38;2;235;90;85m"

TILE_RE = re.compile(r"^X(\d+)Y(\d+)$", re.IGNORECASE)
TILE_BEL_RE = re.compile(r"^(X\d+Y\d+)\.([A-Za-z0-9_]+)$", re.IGNORECASE)
WIRE_RE = re.compile(r"^X\d+Y\d+\..+$", re.IGNORECASE)
BUS_NUM_RE = re.compile(r"^(.*?)(\d+)$")


@dataclass(frozen=True)
class Edge:
    dst: int
    delay: int
    kind: str  # "mux", "fix", or "wire"
    fasm_pip: str


@dataclass(frozen=True)
class BelPort:
    tile: str
    bel_letter: str
    bel_type: str
    port: str
    wire: str
    direction: str  # "O" (drives fabric), "I" (driven by fabric), or "?"

    @property
    def bel_port_name(self) -> str:
        return f"{self.tile}.{self.bel_letter}.{self.port}"


@dataclass
class BelInfo:
    tile: str
    letter: str
    bel_type: str
    prefix: str
    outputs: list[BelPort] = field(default_factory=list)
    inputs: list[BelPort] = field(default_factory=list)
    other: list[BelPort] = field(default_factory=list)

    @property
    def all_ports(self) -> list[BelPort]:
        return self.outputs + self.inputs + self.other


@dataclass
class BelCatalog:
    source_path: Path | None = None
    tile_bels: dict[str, list[BelInfo]] = field(default_factory=lambda: defaultdict(list))
    bel_lookup: dict[tuple[str, str], BelInfo] = field(default_factory=dict)
    wire_to_port: dict[str, BelPort] = field(default_factory=dict)
    port_to_wire: dict[str, str] = field(default_factory=dict)
    tile_port_to_wires: dict[tuple[str, str], list[str]] = field(default_factory=lambda: defaultdict(list))

    @property
    def has_bels(self) -> bool:
        return bool(self.bel_lookup)

    def register_bel(self, bel: BelInfo) -> None:
        self.tile_bels[bel.tile].append(bel)
        self.bel_lookup[(bel.tile, bel.letter)] = bel
        for bp in bel.all_ports:
            self.wire_to_port[bp.wire] = bp
            self.port_to_wire[bp.bel_port_name] = bp.wire
            raw_pin = bp.wire.split(".", 1)[1]
            self.port_to_wire[f"{bp.tile}.{bp.bel_letter}.{raw_pin}"] = bp.wire
            self.tile_port_to_wires[(bp.tile, bp.port)].append(bp.wire)

    def tile_summary(self, tile: str) -> list[str]:
        bels = self.tile_bels.get(tile)
        if not bels:
            return []
        counts = Counter(b.bel_type for b in bels)
        return [f"{cnt}x {bt}" for bt, cnt in counts.most_common()]


@dataclass(frozen=True)
class ResolvedEndpoint:
    input_text: str
    wire_name: str
    node_id: int
    bel_port: BelPort | None

    @property
    def display_name(self) -> str:
        if self.bel_port is not None:
            return self.bel_port.bel_port_name
        return self.wire_name


@dataclass
class RouteResult:
    index: int
    src: ResolvedEndpoint
    dst: ResolvedEndpoint
    nodes: list[int]
    edges: list[Edge]

    @property
    def hops(self) -> int:
        return len(self.edges)

    @property
    def total_delay(self) -> int:
        return sum(e.delay for e in self.edges)


class PipGraph:
    def __init__(self) -> None:
        self.name_to_id: dict[str, int] = {}
        self.id_to_name: list[str] = []
        self.node_xy: list[tuple[int, int]] = []
        self.adj: list[list[Edge]] = []
        self.rev_adj: list[list[tuple[int, int, str, str]]] = []
        self.in_deg: list[int] = []
        self.fasm_to_edge: dict[str, tuple[int, int]] = {}
        self.tile_wires: dict[str, list[str]] = defaultdict(list)
        self.min_delay_per_manhattan: float = 0.0
        self.max_hop_span: int = 1
        self.edge_count: int = 0

    def get_or_add(self, tile: str, wire: str, xy_cache: dict[str, tuple[int, int]]) -> int:
        full = f"{tile}.{wire}"
        nid = self.name_to_id.get(full)
        if nid is not None:
            return nid
        nid = len(self.id_to_name)
        self.name_to_id[full] = nid
        self.id_to_name.append(full)
        xy = xy_cache.get(tile)
        if xy is None:
            m = TILE_RE.match(tile)
            xy = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            xy_cache[tile] = xy
        self.node_xy.append(xy)
        self.adj.append([])
        self.rev_adj.append([])
        self.in_deg.append(0)
        self.tile_wires[tile].append(full)
        return nid


def enable_windows_vt() -> None:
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


def resolve_pips_path(fabulous_dir: Path | None, pips_override: str | None) -> Path:
    if pips_override:
        p = Path(pips_override)
        if not p.is_file():
            raise FileNotFoundError(f"PIPs file not found: '{p}'")
        return p

    if fabulous_dir is None:
        raise FileNotFoundError(
            "No .FABulous directory provided. Pass a .FABulous directory (or project root), or --pips FILE."
        )

    if fabulous_dir.is_file():
        return fabulous_dir

    if fabulous_dir.is_dir():
        if (fabulous_dir / "pips.txt").is_file():
            return fabulous_dir / "pips.txt"
        if (fabulous_dir / ".FABulous" / "pips.txt").is_file():
            return fabulous_dir / ".FABulous" / "pips.txt"

    raise FileNotFoundError(f"Could not find pips.txt inside '{fabulous_dir}' or '{fabulous_dir / '.FABulous'}'")


def resolve_bel_path(pips_path: Path, fabulous_dir: Path | None, bel_override: str | None) -> Path | None:
    if bel_override:
        p = Path(bel_override)
        if not p.is_file():
            raise FileNotFoundError(f"BEL file not found: '{p}'")
        return p

    search_dirs: list[Path] = [pips_path.parent]
    if fabulous_dir is not None and fabulous_dir.is_dir():
        search_dirs.append(fabulous_dir)
        search_dirs.append(fabulous_dir / ".FABulous")

    seen: set[Path] = set()
    for d in search_dirs:
        if d in seen:
            continue
        seen.add(d)
        for fname in ("bel.v2.txt", "bel.txt"):
            cand = d / fname
            if cand.is_file():
                return cand
    return None


def load_graph(pips_path: Path, need_reverse: bool = False) -> PipGraph:
    graph = PipGraph()
    xy_cache: dict[str, tuple[int, int]] = {}
    same_dst_count: dict[tuple[str, str], int] = defaultdict(int)
    raw_edges: list[tuple[int, int, int, bool, str, str, str]] = []

    min_dpm = math.inf
    max_span = 1

    with open(pips_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line:
                continue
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
            st, sw, dt, dw, d_str, pname = parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
            try:
                delay = int(d_str)
            except ValueError:
                delay = 1
            if delay < 0:
                delay = 0

            u = graph.get_or_add(st, sw, xy_cache)
            v = graph.get_or_add(dt, dw, xy_cache)
            is_same = st == dt
            if is_same:
                same_dst_count[(dt, dw)] += 1
            else:
                x1, y1 = graph.node_xy[u]
                x2, y2 = graph.node_xy[v]
                span = abs(x2 - x1) + abs(y2 - y1)
                if span > 0:
                    if span > max_span:
                        max_span = span
                    ratio = delay / span
                    if ratio < min_dpm:
                        min_dpm = ratio

            fasm_pip = f"{st}.{pname}"
            raw_edges.append((u, v, delay, is_same, dt, dw, fasm_pip))

    for u, v, delay, is_same, dt, dw, fasm_pip in raw_edges:
        if not is_same:
            kind = "wire"
        elif same_dst_count[(dt, dw)] > 1:
            kind = "mux"
        else:
            kind = "fix"
        edge = Edge(dst=v, delay=delay, kind=kind, fasm_pip=fasm_pip)
        graph.adj[u].append(edge)
        graph.in_deg[v] += 1
        graph.fasm_to_edge[fasm_pip] = (u, v)
        if need_reverse:
            graph.rev_adj[v].append((u, delay, kind, fasm_pip))

    graph.edge_count = len(raw_edges)
    graph.max_hop_span = max_span
    graph.min_delay_per_manhattan = 0.0 if math.isinf(min_dpm) else min_dpm
    return graph


def infer_pin_direction(graph: PipGraph, wire: str) -> str:
    nid = graph.name_to_id.get(wire)
    if nid is None:
        return "?"
    n_in = graph.in_deg[nid]
    n_out = len(graph.adj[nid])
    if n_in == 0 and n_out > 0:
        return "O"
    if n_in > 0 and n_out == 0:
        return "I"
    return "?"


def is_bel_v2_file(path: Path) -> bool:
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s[0] == "#":
                continue
            return s.startswith("BelBegin,")
    return False


def load_bel_catalog(bel_path: Path | None, graph: PipGraph) -> BelCatalog:
    catalog = BelCatalog(source_path=bel_path)
    if bel_path is None or not bel_path.is_file():
        return catalog

    if is_bel_v2_file(bel_path):
        cur: BelInfo | None = None
        with open(bel_path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                if not s or s[0] == "#":
                    continue
                if s.startswith("BelBegin,"):
                    parts = s.split(",")
                    if len(parts) >= 4:
                        tile = parts[1].strip()
                        letter = parts[2].strip()
                        bel_type = parts[3].strip()
                        prefix = parts[4].strip() if len(parts) >= 5 else ""
                        cur = BelInfo(tile=tile, letter=letter, bel_type=bel_type, prefix=prefix)
                elif s == "BelEnd":
                    if cur is not None:
                        catalog.register_bel(cur)
                        cur = None
                elif cur is not None and (s.startswith("I,") or s.startswith("O,")):
                    parts = s.split(",")
                    if len(parts) >= 3:
                        direction = parts[0]
                        port = parts[1].strip()
                        wire = parts[2].strip()
                        bp = BelPort(
                            tile=cur.tile,
                            bel_letter=cur.letter,
                            bel_type=cur.bel_type,
                            port=port,
                            wire=wire,
                            direction=direction,
                        )
                        if direction == "O":
                            cur.outputs.append(bp)
                        else:
                            cur.inputs.append(bp)
        if cur is not None:
            catalog.register_bel(cur)
        return catalog

    # Classic bel.txt CSV format: Tile,X,Y,Letter,BelType,Pin1,Pin2,...
    raw_by_tile: dict[str, list[tuple[str, str, list[str]]]] = defaultdict(list)
    with open(bel_path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            s = raw.strip()
            if not s or s[0] == "#":
                continue
            parts = s.split(",")
            if len(parts) < 5:
                continue
            tile = parts[0].strip()
            letter = parts[3].strip()
            bel_type = parts[4].strip()
            pins = [p.strip() for p in parts[5:] if p.strip()]
            raw_by_tile[tile].append((letter, bel_type, pins))

    def common_underscore_prefix(names: list[str]) -> str:
        if len(names) < 2:
            return ""
        cp = os.path.commonprefix(names)
        idx = cp.rfind("_")
        return cp[: idx + 1] if idx >= 0 else ""

    for tile, entries in raw_by_tile.items():
        by_type: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)
        for letter, bel_type, pins in entries:
            by_type[bel_type].append((letter, pins))

        prefix_by_letter: dict[str, str] = {}
        for bel_type, group in by_type.items():
            if len(group) >= 2:
                cps = {letter: common_underscore_prefix(pins) for letter, pins in group}
                non_empty = [p for p in cps.values() if p]
                if len(non_empty) == len(group) and len(set(non_empty)) >= 2:
                    prefix_by_letter.update(cps)

        for letter, bel_type, pins in entries:
            prefix = prefix_by_letter.get(letter, "")
            bel = BelInfo(tile=tile, letter=letter, bel_type=bel_type, prefix=prefix)
            for pin in pins:
                port = pin[len(prefix) :] if (prefix and pin.startswith(prefix) and len(pin) > len(prefix)) else pin
                wire = f"{tile}.{pin}"
                direction = infer_pin_direction(graph, wire)
                bp = BelPort(
                    tile=tile,
                    bel_letter=letter,
                    bel_type=bel_type,
                    port=port,
                    wire=wire,
                    direction=direction,
                )
                if direction == "O":
                    bel.outputs.append(bp)
                elif direction == "I":
                    bel.inputs.append(bp)
                else:
                    bel.other.append(bp)
            catalog.register_bel(bel)

    return catalog


def normalize_token(token: str) -> str:
    t = token.strip()
    if "," in t and "." not in t:
        parts = [p.strip() for p in t.split(",")]
        if len(parts) in (2, 3):
            t = ".".join(parts)
    dot = t.find(".")
    if dot > 0:
        head = t[:dot]
        if TILE_RE.match(head):
            t = head.upper() + t[dot:]
    return t


def resolve_endpoint(token: str, graph: PipGraph, catalog: BelCatalog) -> ResolvedEndpoint:
    norm = normalize_token(token)

    nid = graph.name_to_id.get(norm)
    if nid is not None:
        return ResolvedEndpoint(
            input_text=token,
            wire_name=norm,
            node_id=nid,
            bel_port=catalog.wire_to_port.get(norm),
        )

    wire = catalog.port_to_wire.get(norm)
    if wire is not None:
        nid = graph.name_to_id.get(wire)
        if nid is not None:
            return ResolvedEndpoint(
                input_text=token,
                wire_name=wire,
                node_id=nid,
                bel_port=catalog.wire_to_port.get(wire),
            )

    parts = norm.split(".")
    if len(parts) == 2 and catalog.has_bels:
        tile, port = parts[0], parts[1]
        cand_wires = catalog.tile_port_to_wires.get((tile, port), [])
        if len(cand_wires) == 1:
            w = cand_wires[0]
            nid = graph.name_to_id.get(w)
            if nid is not None:
                return ResolvedEndpoint(
                    input_text=token,
                    wire_name=w,
                    node_id=nid,
                    bel_port=catalog.wire_to_port.get(w),
                )
        elif len(cand_wires) > 1:
            bp_names = [catalog.wire_to_port[w].bel_port_name for w in cand_wires if w in catalog.wire_to_port]
            span = f"{bp_names[0]} .. {bp_names[-1]}" if len(bp_names) > 3 else ", ".join(bp_names)
            raise ValueError(
                f"Endpoint '{token}' matches {len(cand_wires)} BELs on {tile} ({span}); "
                f"include the BEL letter (e.g. {bp_names[0]})."
            )

    raise ValueError(f"Endpoint '{token}' not found.{suggest_endpoint(graph, catalog, norm)}")


def suggest_endpoint(graph: PipGraph, catalog: BelCatalog, norm: str) -> str:
    parts = norm.split(".")
    if len(parts) >= 2 and TILE_RE.match(parts[0]):
        tile = parts[0]
        if len(parts) == 3 and catalog.has_bels:
            letter = parts[1]
            bel = catalog.bel_lookup.get((tile, letter))
            if bel is not None:
                cands = [bp.bel_port_name for bp in bel.all_ports]
                close = difflib.get_close_matches(norm, cands, n=5, cutoff=0.4)
                if close:
                    return " Did you mean: " + ", ".join(close) + "?"
                sample = ", ".join(cands[:6])
                return f" BEL {tile}.{letter} ({bel.bel_type}) ports include: {sample}."
            tile_bels = catalog.tile_bels.get(tile, [])
            if tile_bels:
                letters = ", ".join(f"{b.letter} ({b.bel_type})" for b in tile_bels[:6])
                return f" Tile '{tile}' has BELs: {letters}."
        else:
            port_cands = [bp.bel_port_name for b in catalog.tile_bels.get(tile, []) for bp in b.all_ports]
            wire_cands = graph.tile_wires.get(tile, [])
            close = difflib.get_close_matches(norm, port_cands + wire_cands, n=5, cutoff=0.45)
            if close:
                return " Did you mean: " + ", ".join(close) + "?"
            if port_cands:
                return f" Tile '{tile}' exists (run '--list-ports {tile}' to view BEL ports)."
            if wire_cands:
                return f" Tile '{tile}' exists (run '--list-wires {tile}' to view wires)."
        return f" Tile '{tile}' not found in fabric."
    return " Expected TILE.BEL.PORT (e.g. X1Y1.A.AY4) or TILE.WIRE (e.g. X1Y1.LA_AY4)."


def load_avoid_wires(
    graph: PipGraph,
    catalog: BelCatalog,
    avoid_files: list[str],
    avoid_wires: list[str],
) -> tuple[set[int], list[str]]:
    blocked: set[int] = set()
    warnings: list[str] = []

    for fpath in avoid_files:
        p = Path(fpath)
        if not p.is_file():
            raise FileNotFoundError(f"Avoid FASM file not found: '{p}'")
        matched = 0
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s or s[0] == "#":
                    continue
                lhs = s.split("=", 1)[0].strip()
                uv = graph.fasm_to_edge.get(lhs)
                if uv is not None:
                    blocked.add(uv[0])
                    blocked.add(uv[1])
                    matched += 1
        if matched == 0:
            warnings.append(f"Warning: no PIPs from '{p}' matched pips.txt.")

    for w in avoid_wires:
        try:
            ep = resolve_endpoint(w, graph, catalog)
            blocked.add(ep.node_id)
        except ValueError:
            warnings.append(f"Warning: --avoid-wire '{w}' not found.")

    return blocked, warnings


def parse_route_spec(spec: str) -> tuple[str, str]:
    s = spec.strip()
    if "->" in s:
        a, b = s.split("->", 1)
        return normalize_token(a), normalize_token(b)
    if ":" in s:
        a, b = s.split(":", 1)
        return normalize_token(a), normalize_token(b)
    parts = [p.strip() for p in s.split(",") if p.strip()]
    if len(parts) == 4 and TILE_RE.match(parts[0]) and TILE_RE.match(parts[2]):
        return normalize_token(f"{parts[0]}.{parts[1]}"), normalize_token(f"{parts[2]}.{parts[3]}")
    if len(parts) == 6 and TILE_RE.match(parts[0]) and TILE_RE.match(parts[3]):
        return normalize_token(f"{parts[0]}.{parts[1]}.{parts[2]}"), normalize_token(
            f"{parts[3]}.{parts[4]}.{parts[5]}"
        )
    raise ValueError(
        f"Invalid route '{spec}'. Use 'SRC:DST', 'SRC->DST', or two arguments 'SRC DST' "
        "(e.g. X1Y1.A.AY4:X2Y1.B.A0 or X1Y1.LA_AY4:X2Y1.LB_A0)."
    )


def load_routes_file(path_str: str) -> list[tuple[str, str]]:
    p = Path(path_str)
    if not p.is_file():
        raise FileNotFoundError(f"Routes file not found: '{p}'")
    routes: list[tuple[str, str]] = []
    with open(p, encoding="utf-8", errors="replace") as f:
        for lineno, line in enumerate(f, 1):
            s = line.split("#", 1)[0].strip()
            if not s:
                continue
            if ":" in s or "->" in s or s.count(",") in (3, 5):
                routes.append(parse_route_spec(s))
            else:
                toks = s.split()
                if len(toks) == 2:
                    routes.append((normalize_token(toks[0]), normalize_token(toks[1])))
                else:
                    raise ValueError(f"{p}:{lineno}: cannot parse route '{s}'")
    return routes


def split_positional_args(
    items: list[str],
    has_pips_override: bool,
    no_route_mode: bool,
) -> tuple[Path | None, list[tuple[str, str]]]:
    if not items:
        return None, []

    fab_dir: Path | None = None
    rem = list(items)

    def looks_like_route_token(tok: str) -> bool:
        if ":" in tok or "->" in tok:
            return True
        if WIRE_RE.match(tok):
            return True
        parts = tok.split(",")
        if len(parts) == 4 and TILE_RE.match(parts[0]) and TILE_RE.match(parts[2]):
            return True
        if len(parts) == 6 and TILE_RE.match(parts[0]) and TILE_RE.match(parts[3]):
            return True
        return False

    if not has_pips_override:
        first_p = Path(rem[0])
        last_p = Path(rem[-1])
        if first_p.exists() and not looks_like_route_token(rem[0]):
            fab_dir = first_p
            rem = rem[1:]
        elif len(rem) > 1 and last_p.exists() and not looks_like_route_token(rem[-1]):
            fab_dir = last_p
            rem = rem[:-1]
        elif not looks_like_route_token(rem[0]):
            fab_dir = first_p
            rem = rem[1:]
        elif len(rem) > 1 and not looks_like_route_token(rem[-1]):
            fab_dir = last_p
            rem = rem[:-1]
    else:
        if len(rem) >= 1 and Path(rem[0]).is_dir():
            fab_dir = Path(rem[0])
            rem = rem[1:]

    if no_route_mode:
        if rem:
            raise ValueError(f"Unexpected extra arguments: {' '.join(rem)}")
        return fab_dir, []

    routes: list[tuple[str, str]] = []
    if (
        len(rem) == 2
        and not (":" in rem[0] or "->" in rem[0] or rem[0].count(",") in (3, 5))
        and not (":" in rem[1] or "->" in rem[1] or rem[1].count(",") in (3, 5))
    ):
        routes.append((normalize_token(rem[0]), normalize_token(rem[1])))
    else:
        for tok in rem:
            routes.append(parse_route_spec(tok))

    return fab_dir, routes


def astar_route(
    graph: PipGraph,
    src: int,
    dst: int,
    min_hops: bool,
    blocked: set[int],
    hist_cost: list[float] | None,
    other_occ: list[int] | None,
    own_tree: set[int] | None,
    pres_fac: float,
) -> tuple[list[int], list[Edge]] | None:
    if src in blocked or dst in blocked:
        return None
    if src == dst:
        return [src], []

    adj = graph.adj
    node_xy = graph.node_xy
    dx_t, dy_t = node_xy[dst]
    h_scale = (1.0 / graph.max_hop_span) if min_hops else graph.min_delay_per_manhattan

    g_score: dict[int, float] = {src: 0.0}
    parent_node: dict[int, int] = {}
    parent_edge: dict[int, Edge] = {}

    sx, sy = node_xy[src]
    h0 = (abs(sx - dx_t) + abs(sy - dy_t)) * h_scale
    heap: list[tuple[float, float, int]] = [(h0, 0.0, src)]

    while heap:
        _, g_u, u = heapq.heappop(heap)
        if g_u > g_score.get(u, math.inf):
            continue
        if u == dst:
            nodes = [dst]
            edges: list[Edge] = []
            cur = dst
            while cur != src:
                edges.append(parent_edge[cur])
                cur = parent_node[cur]
                nodes.append(cur)
            nodes.reverse()
            edges.reverse()
            return nodes, edges

        for edge in adj[u]:
            v = edge.dst
            if v in blocked:
                continue

            base = 1.0 if min_hops else float(max(edge.delay, 1))
            if own_tree is not None and v in own_tree:
                step = 0.01
            else:
                step = base
                if hist_cost is not None:
                    h_pen = hist_cost[v]
                    o_pen = other_occ[v] if other_occ is not None else 0
                    if h_pen > 0.0 or o_pen > 0:
                        step = base * (1.0 + h_pen) * (1.0 + pres_fac * o_pen)

            ng = g_u + step
            if ng < g_score.get(v, math.inf):
                g_score[v] = ng
                parent_node[v] = u
                parent_edge[v] = edge
                vx, vy = node_xy[v]
                h = (abs(vx - dx_t) + abs(vy - dy_t)) * h_scale
                heapq.heappush(heap, (ng + h, ng, v))

    return None


def solve_routes(
    graph: PipGraph,
    endpoints: list[tuple[ResolvedEndpoint, ResolvedEndpoint]],
    min_hops: bool,
    blocked: set[int],
    max_iters: int,
) -> tuple[list[RouteResult | None], dict[int, set[int]], int]:
    """Solve single or multi-net routing via A* with negotiated congestion."""
    n_nodes = len(graph.id_to_name)
    n_routes = len(endpoints)

    if n_routes == 1:
        src_ep, dst_ep = endpoints[0]
        res = astar_route(graph, src_ep.node_id, dst_ep.node_id, min_hops, blocked, None, None, None, 0.0)
        if res is None:
            return [None], {}, 1
        nodes, edges = res
        return [RouteResult(1, src_ep, dst_ep, nodes, edges)], {}, 1

    # Group routes sharing the exact same source into fanout nets (allowed to share trunks)
    net_of_route: list[int] = []
    src_to_net: dict[int, int] = {}
    for src_ep, _ in endpoints:
        nid = src_to_net.get(src_ep.node_id)
        if nid is None:
            nid = len(src_to_net)
            src_to_net[src_ep.node_id] = nid
        net_of_route.append(nid)

    # Detect distinct nets sharing a fixed endpoint (impossible to make vertex-disjoint)
    endpoint_nets: dict[int, set[int]] = defaultdict(set)
    for idx, (src_ep, dst_ep) in enumerate(endpoints):
        nid = net_of_route[idx]
        endpoint_nets[src_ep.node_id].add(nid)
        endpoint_nets[dst_ep.node_id].add(nid)
    hard_conflicts = {w: nets for w, nets in endpoint_nets.items() if len(nets) > 1}
    if hard_conflicts:
        return [None] * n_routes, hard_conflicts, 0

    results: list[RouteResult | None] = [None] * n_routes
    hist_cost = [0.0] * n_nodes
    wire_net_counts: list[dict[int, int]] = [{} for _ in range(n_nodes)]
    wire_num_nets = [0] * n_nodes

    def add_route_occ(net_id: int, nodes: list[int]) -> None:
        for w in nodes:
            d = wire_net_counts[w]
            prev = d.get(net_id, 0)
            if prev == 0:
                wire_num_nets[w] += 1
            d[net_id] = prev + 1

    def remove_route_occ(net_id: int, nodes: list[int]) -> None:
        for w in nodes:
            d = wire_net_counts[w]
            prev = d.get(net_id, 0)
            if prev <= 1:
                if net_id in d:
                    del d[net_id]
                    wire_num_nets[w] -= 1
            else:
                d[net_id] = prev - 1

    def get_own_wires(net_id: int) -> set[int]:
        own: set[int] = set()
        for r_idx, rr in enumerate(results):
            if rr is not None and net_of_route[r_idx] == net_id:
                own.update(rr.nodes)
        return own

    # Route longer-distance nets first on the initial pass
    order = sorted(
        range(n_routes),
        key=lambda i: -(
            abs(graph.node_xy[endpoints[i][0].node_id][0] - graph.node_xy[endpoints[i][1].node_id][0])
            + abs(graph.node_xy[endpoints[i][0].node_id][1] - graph.node_xy[endpoints[i][1].node_id][1])
        ),
    )

    pres_fac = 0.5
    hist_inc = 0.5
    iters_used = 0
    conflicts: dict[int, set[int]] = {}

    for it in range(1, max_iters + 1):
        iters_used = it
        any_failed = False

        for r_idx in order:
            src_ep, dst_ep = endpoints[r_idx]
            net_id = net_of_route[r_idx]

            prev_res = results[r_idx]
            if prev_res is not None:
                remove_route_occ(net_id, prev_res.nodes)
                results[r_idx] = None

            own_tree = get_own_wires(net_id)
            other_occ = [
                wire_num_nets[w] - (1 if net_id in wire_net_counts[w] else 0) if wire_num_nets[w] > 0 else 0
                for w in range(n_nodes)
            ]

            res = astar_route(
                graph,
                src_ep.node_id,
                dst_ep.node_id,
                min_hops,
                blocked,
                hist_cost if it > 1 else None,
                other_occ,
                own_tree if own_tree else None,
                pres_fac,
            )
            if res is None:
                any_failed = True
                continue
            nodes, edges = res
            rr = RouteResult(r_idx + 1, src_ep, dst_ep, nodes, edges)
            results[r_idx] = rr
            add_route_occ(net_id, nodes)

        conflicts = {
            w: set(wire_net_counts[w].keys()) for w in range(n_nodes) if wire_num_nets[w] > 1
        }
        if not conflicts and not any_failed:
            break

        for w, nets in conflicts.items():
            hist_cost[w] += hist_inc * (len(nets) - 1)
        pres_fac = min(pres_fac * 1.6, 1e6)

    return results, conflicts, iters_used


def route_failure_hint(graph: PipGraph, catalog: BelCatalog, src: ResolvedEndpoint, dst: ResolvedEndpoint) -> str:
    hints: list[str] = []
    src_out = len(graph.adj[src.node_id])
    src_in = graph.in_deg[src.node_id]
    dst_in = graph.in_deg[dst.node_id]
    dst_out = len(graph.adj[dst.node_id])

    if src_out == 0:
        if src.bel_port is not None:
            hints.append(
                f"{src.display_name} ({src.wire_name}, {src.bel_port.bel_type}) is a BEL input (fan-out=0, cannot drive a route)."
            )
        else:
            hints.append(f"{src.wire_name} has fan-out=0 (sink wire, cannot drive a route).")
        m = TILE_BEL_RE.match(src.input_text)
        if m and (m.group(1).upper(), m.group(2)) in catalog.bel_lookup:
            bel = catalog.bel_lookup[(m.group(1).upper(), m.group(2))]
            if bel.outputs:
                hints.append(
                    f"If you meant BEL {bel.tile}.{bel.letter} ({bel.bel_type}), specify an output port such as {bel.outputs[0].bel_port_name}."
                )

    if dst_in == 0:
        if dst.bel_port is not None:
            hints.append(
                f"{dst.display_name} ({dst.wire_name}, {dst.bel_port.bel_type}) is a BEL output (fan-in=0, cannot be driven)."
            )
        else:
            hints.append(f"{dst.wire_name} has fan-in=0 (source wire, cannot be driven).")

    if src_out == 0 and src_in > 0 and dst_in == 0 and dst_out > 0:
        hints.append(f"Did you mean the reverse direction: {dst.display_name} -> {src.display_name}?")

    return " " + " ".join(hints) if hints else ""


def format_ep_tag(ep: ResolvedEndpoint) -> str:
    if ep.bel_port is not None:
        return f"{ep.bel_port.bel_port_name} ({ep.wire_name})"
    return ep.wire_name


def format_fasm_output(results: list[RouteResult | None]) -> str:
    lines: list[str] = []
    emitted: set[str] = set()
    for r in results:
        if r is None:
            continue
        lines.append(
            f"# route {r.index}: {format_ep_tag(r.src)} -> {format_ep_tag(r.dst)} "
            f"(hops={r.hops}, delay={r.total_delay})"
        )
        for edge in r.edges:
            if edge.fasm_pip not in emitted:
                lines.append(edge.fasm_pip)
                emitted.add(edge.fasm_pip)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def format_human_route(graph: PipGraph, catalog: BelCatalog, r: RouteResult, compact: bool, use_color: bool) -> str:
    kind_counts = Counter(e.kind for e in r.edges)
    kind_summary = ", ".join(
        f"{kind_counts[k]} {lbl}"
        for k, lbl in (("mux", "mux"), ("wire", "cross-tile"), ("fix", "fixed"))
        if kind_counts[k]
    )
    hdr = f"Route {r.index}: {r.src.display_name} -> {r.dst.display_name}  ({r.hops} hops, delay {r.total_delay}" + (
        f", {kind_summary})" if kind_summary else ")"
    )
    out = [f"{BOLD}{hdr}{RESET}" if use_color else hdr]

    if compact:
        parts: list[str] = []
        for i, n in enumerate(r.nodes):
            wn = graph.id_to_name[n]
            bp = catalog.wire_to_port.get(wn)
            if bp is not None and i in (0, len(r.nodes) - 1):
                parts.append(f"{bp.bel_port_name} ({wn})")
            else:
                parts.append(wn)
        out.append("  " + " -> ".join(parts))
        return "\n".join(out)

    kind_colors = {"mux": YELLOW, "wire": CYAN, "fix": DIM}
    step_w = len(str(len(r.nodes) - 1))
    for i, nid in enumerate(r.nodes):
        wname = graph.id_to_name[nid]
        bp = catalog.wire_to_port.get(wname)
        idx_str = f"{i:>{step_w}}"

        is_end = i in (0, len(r.nodes) - 1)
        if bp is not None and is_end:
            dir_lbl = "out" if bp.direction == "O" else ("in" if bp.direction == "I" else "port")
            main_txt = bp.bel_port_name
            meta_txt = f"({wname} | {bp.bel_type} {dir_lbl})"
        else:
            main_txt = wname
            meta_txt = ""

        if use_color:
            styled = f"{GREEN}{main_txt}{RESET}" if is_end else main_txt
            meta = f"  {DIM}{meta_txt}{RESET}" if meta_txt else ""
            out.append(f"  {DIM}{idx_str}{RESET}  {styled}{meta}")
        else:
            meta = f"  {meta_txt}" if meta_txt else ""
            out.append(f"  {idx_str}  {main_txt}{meta}")

        if i < len(r.edges):
            e = r.edges[i]
            branch = "└─" if i == len(r.edges) - 1 else "├─"
            tag = f"[{e.kind}, d={e.delay}]"
            if use_color:
                col = kind_colors.get(e.kind, "")
                out.append(f"  {' ' * step_w}  {DIM}{branch}{RESET}{col}{tag:<12}{RESET} {DIM}{e.fasm_pip}{RESET}")
            else:
                out.append(f"  {' ' * step_w}  {branch}{tag:<12} {e.fasm_pip}")

    return "\n".join(out)


def natural_sort_key(text: str) -> list[int | str]:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def compress_wire_bus(tile_prefix: str, wire_names: list[str], collapse_threshold: int = 5) -> list[str]:
    """Compress indexed wire/port families (e.g. A0..A7 -> A[0..7]) when count >= collapse_threshold."""
    grouped: dict[str, list[tuple[int, str]]] = defaultdict(list)
    singles: list[str] = []

    for w in sorted(wire_names, key=natural_sort_key):
        m = BUS_NUM_RE.match(w)
        if m and m.group(1):
            grouped[m.group(1)].append((int(m.group(2)), w))
        else:
            singles.append(w)

    tokens: list[str] = [f"{tile_prefix}{w}" for w in singles]
    for stem in sorted(grouped.keys(), key=natural_sort_key):
        entries = sorted(grouped[stem], key=lambda t: t[0])
        if len(entries) >= collapse_threshold:
            nums = [n for n, _ in entries]
            ranges: list[str] = []
            start = prev = nums[0]
            for n in nums[1:]:
                if n == prev + 1:
                    prev = n
                else:
                    ranges.append(f"{start}..{prev}" if prev > start else str(start))
                    start = prev = n
            ranges.append(f"{start}..{prev}" if prev > start else str(start))
            tokens.append(f"{tile_prefix}{stem}[{','.join(ranges)}]")
        else:
            for _, w in entries:
                tokens.append(f"{tile_prefix}{w}")

    return sorted(tokens, key=natural_sort_key)


def wrap_tokens(tokens: list[str], indent: str = "    ", max_width: int = 100) -> list[str]:
    lines: list[str] = []
    cur = indent
    for tok in tokens:
        sep = "" if cur == indent else "  "
        if len(cur) + len(sep) + len(tok) > max_width and cur != indent:
            lines.append(cur)
            cur = indent + tok
        else:
            cur += sep + tok
    if cur != indent:
        lines.append(cur)
    return lines


def format_letter_span(letters: list[str]) -> str:
    if len(letters) == 1:
        return letters[0]
    if len(letters) <= 3:
        return ", ".join(letters)
    if all(len(x) == 1 and x.isalpha() for x in letters):
        ords = [ord(x) for x in letters]
        if ords == list(range(ords[0], ords[0] + len(ords))):
            return f"{letters[0]}..{letters[-1]}"
    return f"{letters[0]}..{letters[-1]} ({len(letters)})"


def print_list_ports(graph: PipGraph, catalog: BelCatalog, query: str, use_color: bool) -> int:
    q = query.strip()

    if not catalog.has_bels:
        print(
            "Note: no bel.v2.txt or bel.txt found alongside pips.txt; showing raw pips.txt endpoints instead.\n",
            file=sys.stderr,
        )
        return print_list_wires(graph, catalog, q, use_color)

    # Fabric BEL overview grouped by BEL type and port signature
    if not q:
        groups: dict[
            tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]],
            list[tuple[str, str, str]],
        ] = defaultdict(list)

        for tile, bels in catalog.tile_bels.items():
            for b in bels:
                if not b.all_ports:
                    continue
                outs = tuple(compress_wire_bus("", [p.port for p in b.outputs], collapse_threshold=4))
                ins = tuple(compress_wire_bus("", [p.port for p in b.inputs], collapse_threshold=4))
                others = tuple(compress_wire_bus("", [p.port for p in b.other], collapse_threshold=4))
                groups[(b.bel_type, outs, ins, others)].append((tile, b.letter, b.prefix))

        src_label = catalog.source_path.name if catalog.source_path else "bel.txt"
        total_bels = sum(len(v) for v in groups.values())
        hdr = f"Fabric BEL Port Overview — {len(catalog.tile_bels)} BEL tiles, {total_bels:,} routable BELs ({src_label})"
        print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

        ordered = sorted(
            groups.items(),
            key=lambda kv: (-len(kv[1]), natural_sort_key(kv[1][0][0]), kv[0][0]),
        )
        for (bel_type, outs, ins, others), instances in ordered:
            tiles_sorted = sorted({t for t, _, _ in instances}, key=natural_sort_key)
            per_tile_letters = sorted({lt for _, lt, _ in instances}, key=natural_sort_key)
            letter_span = format_letter_span(per_tile_letters)
            if len(tiles_sorted) <= 4:
                tile_span = ", ".join(tiles_sorted)
            else:
                tile_span = f"{tiles_sorted[0]}..{tiles_sorted[-1]} ({len(tiles_sorted)} tiles)"
            per_tile_cnt = len(instances) // len(tiles_sorted)
            title = f"\n  {bel_type}  [{tile_span} | {per_tile_cnt}/tile: {letter_span}]"
            print(f"{BOLD}{title}{RESET}" if use_color else title)

            sample_tile, sample_letter, sample_prefix = sorted(
                instances, key=lambda x: (natural_sort_key(x[0]), natural_sort_key(x[1]))
            )[0]
            if len(tiles_sorted) == 1 and len(per_tile_letters) == 1:
                fmt = f"{sample_tile}.{sample_letter}.<PORT>"
            elif len(per_tile_letters) == 1:
                fmt = f"<TILE>.{sample_letter}.<PORT>  (e.g. {sample_tile}.{sample_letter}.<PORT>)"
            else:
                fmt = f"<TILE>.<{letter_span}>.<PORT>  (e.g. {sample_tile}.{sample_letter}.<PORT>)"
            if sample_prefix:
                fmt += f"  [wire: {sample_prefix}<PORT>]"
            print(f"    {DIM}syntax: {fmt}{RESET}" if use_color else f"    syntax: {fmt}")

            if outs:
                n_out = len(catalog.bel_lookup[(sample_tile, sample_letter)].outputs)
                shown = ", ".join(outs[:10]) + (f" (+{len(outs) - 10} more)" if len(outs) > 10 else "")
                tag = f"{GREEN}out ({n_out:>3}){RESET}" if use_color else f"out ({n_out:>3})"
                print(f"    {tag}: {shown}")
            if ins:
                n_in = len(catalog.bel_lookup[(sample_tile, sample_letter)].inputs)
                shown = ", ".join(ins[:10]) + (f" (+{len(ins) - 10} more)" if len(ins) > 10 else "")
                tag = f"{CYAN}in  ({n_in:>3}){RESET}" if use_color else f"in  ({n_in:>3})"
                print(f"    {tag}: {shown}")
            if others:
                shown = ", ".join(others[:10]) + (f" (+{len(others) - 10} more)" if len(others) > 10 else "")
                print(f"    port     : {shown}")

        hint = (
            "Tip: run '--list-ports X1Y1' for all BELs on a tile, '--list-ports X1Y1.A' for one BEL's exact ports,\n"
            "     '--list-ports <substring>' to search ports/BELs, or '--list-wires <TILE>' for switchbox wires."
        )
        print(f"\n{DIM}{hint}{RESET}" if use_color else f"\n{hint}")
        return 0

    # Exact tile (e.g. X1Y1, X0Y10, X7Y2)
    if TILE_RE.match(q):
        tile = q.upper()
        bels = catalog.tile_bels.get(tile)
        if not bels:
            if tile in graph.tile_wires:
                print(f"Tile {tile} has no BELs in {catalog.source_path.name if catalog.source_path else 'bel.txt'} (routing/termination tile).")
                print(f"Use '--list-wires {tile}' to view its routing wires.")
                return 0
            sample = ", ".join(sorted(catalog.tile_bels.keys(), key=natural_sort_key)[:8])
            print(f"Error: tile '{tile}' not found (BEL tile examples: {sample}).", file=sys.stderr)
            return 1

        hdr = f"Tile {tile} — {', '.join(catalog.tile_summary(tile))}"
        print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

        # Group BELs on the same tile that share the exact same type and port lists
        grouped_bels: list[tuple[tuple[str, tuple[str, ...], tuple[str, ...]], list[BelInfo]]] = []
        sig_index: dict[tuple[str, tuple[str, ...], tuple[str, ...]], int] = {}
        for b in bels:
            sig = (b.bel_type, tuple(p.port for p in b.outputs), tuple(p.port for p in b.inputs))
            idx = sig_index.get(sig)
            if idx is None:
                sig_index[sig] = len(grouped_bels)
                grouped_bels.append((sig, [b]))
            else:
                grouped_bels[idx][1].append(b)

        for (_, _, _), grp in grouped_bels:
            rep = grp[0]
            letters = [b.letter for b in grp]
            lspan = format_letter_span(letters)
            if not rep.all_ports:
                msg = f"\n  {lspan}  {rep.bel_type}  (no routable pins)"
                print(f"{DIM}{msg}{RESET}" if use_color else msg)
                continue

            if len(grp) == 1:
                prefix_hint = f"{tile}.{rep.letter}.<PORT>"
                if rep.prefix:
                    prefix_hint += f"  (wire: {tile}.{rep.prefix}<PORT>)"
                else:
                    prefix_hint += f"  (wire: {tile}.<PORT>)"
            else:
                prefixes = [b.prefix for b in grp if b.prefix]
                prefix_hint = f"{tile}.<{lspan}>.<PORT>"
                if len(prefixes) == len(grp):
                    prefix_hint += f"  (wires: {prefixes[0]}* .. {prefixes[-1]}*)"
            title = f"\n  {lspan}  {rep.bel_type}  — {prefix_hint}"
            print(f"{BOLD}{title}{RESET}" if use_color else title)

            if rep.outputs:
                lbl = f"    {GREEN}out ({len(rep.outputs)}):{RESET}" if use_color else f"    out ({len(rep.outputs)}):"
                print(lbl)
                for ln in wrap_tokens(
                    compress_wire_bus("", [p.port for p in rep.outputs], collapse_threshold=5),
                    indent="      ",
                ):
                    print(ln)
            if rep.inputs:
                lbl = f"    {CYAN}in  ({len(rep.inputs)}):{RESET}" if use_color else f"    in  ({len(rep.inputs)}):"
                print(lbl)
                for ln in wrap_tokens(
                    compress_wire_bus("", [p.port for p in rep.inputs], collapse_threshold=5),
                    indent="      ",
                ):
                    print(ln)
            if rep.other:
                print(f"    port ({len(rep.other)}):")
                for ln in wrap_tokens(
                    compress_wire_bus("", [p.port for p in rep.other], collapse_threshold=5),
                    indent="      ",
                ):
                    print(ln)

        return 0

    # Exact TILE.BEL (e.g. X1Y1.A, X0Y10.A, X7Y2.A)
    m_tb = TILE_BEL_RE.match(q)
    if m_tb:
        tile, letter = m_tb.group(1).upper(), m_tb.group(2)
        bel = catalog.bel_lookup.get((tile, letter))
        if bel is not None:
            hdr = f"BEL {tile}.{letter} — {bel.bel_type}  ({len(bel.outputs)} out, {len(bel.inputs)} in)"
            print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

            def print_section(title: str, col: str, ports: list[BelPort]) -> None:
                if not ports:
                    return
                print(f"  {col}{title}:{RESET}" if use_color else f"  {title}:")
                for bp in sorted(ports, key=lambda x: natural_sort_key(x.port)):
                    nid = graph.name_to_id.get(bp.wire)
                    deg_info = ""
                    if nid is not None:
                        deg_info = f"in={graph.in_deg[nid]:<3} out={len(graph.adj[nid]):<3}"
                    if use_color:
                        print(f"    {bp.bel_port_name:<34} {DIM}({bp.wire:<30} {deg_info}){RESET}")
                    else:
                        print(f"    {bp.bel_port_name:<34} ({bp.wire:<30} {deg_info})")

            print_section("Outputs (valid route starts)", GREEN, bel.outputs)
            print_section("Inputs (valid route ends)", CYAN, bel.inputs)
            print_section("Other ports", YELLOW, bel.other)
            return 0

    # Substring search across BEL port names, underlying wires, and BEL types
    needle = normalize_token(q).upper()
    matches: list[BelPort] = []
    for tile in sorted(catalog.tile_bels.keys(), key=natural_sort_key):
        for b in catalog.tile_bels[tile]:
            type_hit = needle in b.bel_type.upper()
            for bp in b.all_ports:
                if type_hit or needle in bp.bel_port_name.upper() or needle in bp.wire.upper():
                    matches.append(bp)

    if not matches:
        print(f"No BEL ports matching '{q}' found. Try '--list-wires {q}' to search routing wires.", file=sys.stderr)
        return 1

    limit = 80
    hdr = f"BEL ports matching '{q}' ({len(matches)} found" + (
        f", showing first {limit})" if len(matches) > limit else ")"
    )
    print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)
    for bp in matches[:limit]:
        role = "out" if bp.direction == "O" else ("in " if bp.direction == "I" else " ? ")
        col = GREEN if bp.direction == "O" else (CYAN if bp.direction == "I" else YELLOW)
        if use_color:
            print(f"  {bp.bel_port_name:<34} {col}[{role}]{RESET}  {DIM}{bp.wire:<30} {bp.bel_type}{RESET}")
        else:
            print(f"  {bp.bel_port_name:<34} [{role}]  {bp.wire:<30} {bp.bel_type}")

    if len(matches) > limit:
        print(f"  ... ({len(matches) - limit} more; narrow by tile or BEL, e.g. '--list-ports X1Y1.A')")
    return 0


def print_list_wires(graph: PipGraph, catalog: BelCatalog, query: str, use_color: bool) -> int:
    q = query.strip()

    if not q:
        groups: dict[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], list[str]] = defaultdict(list)
        for tile, full_wires in graph.tile_wires.items():
            srcs: list[str] = []
            sinks: list[str] = []
            for fw in full_wires:
                nid = graph.name_to_id[fw]
                w = fw.split(".", 1)[1]
                n_in = graph.in_deg[nid]
                n_out = len(graph.adj[nid])
                if n_in == 0 and n_out > 0:
                    srcs.append(w)
                elif n_in > 0 and n_out == 0:
                    sinks.append(w)
            bel_sig = tuple(catalog.tile_summary(tile))
            src_sig = tuple(compress_wire_bus("", srcs, collapse_threshold=3))
            sink_sig = tuple(compress_wire_bus("", sinks, collapse_threshold=3))
            groups[(bel_sig, src_sig, sink_sig)].append(tile)

        hdr = f"Fabric Wire Overview — {len(graph.tile_wires)} tiles, {len(graph.id_to_name):,} wires"
        print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

        ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), natural_sort_key(kv[1][0])))
        for (bel_sig, src_sig, sink_sig), tiles in ordered:
            tiles_sorted = sorted(tiles, key=natural_sort_key)
            sample_tile = tiles_sorted[0]
            if len(tiles_sorted) <= 4:
                tile_span = ", ".join(tiles_sorted)
            else:
                tile_span = f"{tiles_sorted[0]}..{tiles_sorted[-1]} ({len(tiles_sorted)} tiles)"
            label = ", ".join(bel_sig) if bel_sig else "Routing / Termination tile"
            title = f"  {label}  [{tile_span}]"
            print(f"{BOLD}{title}{RESET}" if use_color else title)
            if src_sig:
                sample_s = ", ".join(f"{sample_tile}.{s}" for s in src_sig[:5])
                more = f" (+{len(src_sig) - 5} more)" if len(src_sig) > 5 else ""
                tag = f"{GREEN}sources{RESET}" if use_color else "sources"
                print(f"    {tag}: {sample_s}{more}")
            if sink_sig:
                sample_k = ", ".join(f"{sample_tile}.{s}" for s in sink_sig[:5])
                more = f" (+{len(sink_sig) - 5} more)" if len(sink_sig) > 5 else ""
                tag = f"{CYAN}sinks  {RESET}" if use_color else "sinks  "
                print(f"    {tag}: {sample_k}{more}")
            if not src_sig and not sink_sig:
                print(
                    f"    {DIM}(routing pass-through wires only){RESET}"
                    if use_color
                    else "    (routing pass-through wires only)"
                )

        hint = (
            "Tip: run '--list-ports' for BEL ports only, '--list-wires X1Y1' for all wires on a tile, "
            "or '--list-wires <substring>' to search."
        )
        print(f"\n{DIM}{hint}{RESET}" if use_color else f"\n{hint}")
        return 0

    if TILE_RE.match(q):
        tile = q.upper()
        full_wires = graph.tile_wires.get(tile)
        if not full_wires:
            sample = ", ".join(sorted(graph.tile_wires.keys(), key=natural_sort_key)[:8])
            print(f"Error: tile '{tile}' not found in pips.txt (examples: {sample}).", file=sys.stderr)
            return 1

        srcs: list[str] = []
        sinks: list[str] = []
        rtgs: list[str] = []
        for fw in full_wires:
            nid = graph.name_to_id[fw]
            w = fw.split(".", 1)[1]
            n_in = graph.in_deg[nid]
            n_out = len(graph.adj[nid])
            if n_in == 0 and n_out > 0:
                srcs.append(w)
            elif n_in > 0 and n_out == 0:
                sinks.append(w)
            else:
                rtgs.append(w)

        bel_sum = catalog.tile_summary(tile)
        bel_info = f" — {', '.join(bel_sum)}" if bel_sum else ""
        hdr = f"Tile {tile}{bel_info}  ({len(srcs)} sources, {len(sinks)} sinks, {len(rtgs)} routing)"
        print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

        prefix = f"{tile}."
        if srcs:
            lbl = (
                f"  {GREEN}Sources (fan-in=0):{RESET}"
                if use_color
                else "  Sources (fan-in=0):"
            )
            print(lbl)
            for ln in wrap_tokens(compress_wire_bus(prefix, srcs, collapse_threshold=6)):
                print(ln)
        if sinks:
            lbl = (
                f"  {CYAN}Sinks (fan-out=0):{RESET}"
                if use_color
                else "  Sinks (fan-out=0):"
            )
            print(lbl)
            for ln in wrap_tokens(compress_wire_bus(prefix, sinks, collapse_threshold=6)):
                print(ln)
        if rtgs:
            lbl = (
                f"  {YELLOW}Routing / switchbox wires:{RESET}"
                if use_color
                else "  Routing / switchbox wires:"
            )
            print(lbl)
            for ln in wrap_tokens(compress_wire_bus(prefix, rtgs, collapse_threshold=4)):
                print(ln)
        return 0

    needle = normalize_token(q).upper()
    matches = [fw for fw in graph.id_to_name if needle in fw.upper()]
    matches.sort(key=natural_sort_key)

    if not matches:
        print(f"No wires matching '{q}' found in pips.txt.", file=sys.stderr)
        return 1

    limit = 80
    hdr = f"Wires matching '{q}' ({len(matches)} found" + (
        f", showing first {limit})" if len(matches) > limit else ")"
    )
    print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)
    for fw in matches[:limit]:
        nid = graph.name_to_id[fw]
        n_in = graph.in_deg[nid]
        n_out = len(graph.adj[nid])
        if n_in == 0 and n_out > 0:
            role, col = "src ", GREEN
        elif n_in > 0 and n_out == 0:
            role, col = "sink", CYAN
        else:
            role, col = "rtg ", YELLOW
        bp = catalog.wire_to_port.get(fw)
        bp_note = f"  ({bp.bel_port_name})" if bp is not None else ""
        if use_color:
            print(f"  {fw:<36} {col}[{role}]{RESET}  {DIM}in={n_in:<3} out={n_out:<3}{bp_note}{RESET}")
        else:
            print(f"  {fw:<36} [{role}]  in={n_in:<3} out={n_out:<3}{bp_note}")

    if len(matches) > limit:
        print(f"  ... ({len(matches) - limit} more; narrow the pattern, e.g. prefix with a tile like 'X1Y1.')")
    return 0


def print_inspect(graph: PipGraph, catalog: BelCatalog, target_arg: str, use_color: bool) -> int:
    try:
        ep = resolve_endpoint(target_arg, graph, catalog)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    inc = graph.rev_adj[ep.node_id]
    outg = graph.adj[ep.node_id]
    if ep.bel_port is not None:
        dir_lbl = "out" if ep.bel_port.direction == "O" else ("in" if ep.bel_port.direction == "I" else "port")
        hdr = (
            f"BEL Port {ep.bel_port.bel_port_name}  "
            f"(wire {ep.wire_name} | {ep.bel_port.bel_type} {dir_lbl}, fan-in={len(inc)}, fan-out={len(outg)})"
        )
    else:
        hdr = f"Wire {ep.wire_name}  (fan-in={len(inc)}, fan-out={len(outg)})"
    print(f"{BOLD}{hdr}{RESET}" if use_color else hdr)

    def fmt_neighbor(wname: str) -> str:
        bp = catalog.wire_to_port.get(wname)
        return f"{wname} ({bp.bel_port_name})" if bp is not None else wname

    print("  Incoming (drivers):")
    if not inc:
        print("    (none)")
    else:
        for src_id, delay, kind, fasm_pip in sorted(inc, key=lambda t: (t[2], graph.id_to_name[t[0]])):
            print(f"    <- {fmt_neighbor(graph.id_to_name[src_id]):<32} [{kind:<4}, d={delay:<2}]  {fasm_pip}")

    print("  Outgoing (sinks):")
    if not outg:
        print("    (none)")
    else:
        for e in sorted(outg, key=lambda x: (x.kind, graph.id_to_name[x.dst])):
            print(f"    -> {fmt_neighbor(graph.id_to_name[e.dst]):<32} [{e.kind:<4}, d={e.delay:<2}]  {e.fasm_pip}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pip_trace.py",
        description=(
            "Trace shortest PIP routes between BEL ports (TILE.BEL.PORT) or raw wires (TILE.WIRE) "
            "in a FABulous routing graph. Supports single routes, simultaneous conflict-free "
            "multi-route solving (via negotiated congestion), avoiding previous traces or full "
            ".fasm bitstreams, and exporting valid .fasm."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 pip_trace.py path/to/.FABulous --list-ports\n"
            "  python3 pip_trace.py path/to/.FABulous --list-ports X1Y1\n"
            "  python3 pip_trace.py path/to/.FABulous --list-ports X1Y1.A\n"
            "  python3 pip_trace.py path/to/.FABulous X1Y1.A.AY4 X2Y1.B.A0\n"
            "  python3 pip_trace.py path/to/.FABulous X1Y1.A.AY4:X2Y1.B.A0 --out r1.fasm\n"
            "  python3 pip_trace.py path/to/.FABulous X1Y1.B.AY4:X2Y1.A.A0 --avoid r1.fasm\n"
            "  python3 pip_trace.py path/to/.FABulous X1Y1.A.AY4:X2Y1.B.A0 X1Y1.B.AY4:X2Y1.A.A0\n"
            "  python3 pip_trace.py --pips custom/pips.txt --bel custom/bel.txt X1Y1.A.AY4:X2Y1.B.A0 --fasm\n"
            "  python3 pip_trace.py path/to/.FABulous --inspect X1Y1.A.AY4\n"
            "  python3 pip_trace.py path/to/.FABulous --list-wires X1Y1"
        ),
    )

    parser.add_argument(
        "items",
        nargs="*",
        metavar="[fabulous_dir] ROUTE...",
        help="Path to .FABulous directory (or project root) and one or more routes "
        "('SRC DST', 'SRC:DST', or 'SRC->DST' using TILE.BEL.PORT or TILE.WIRE)",
    )

    io_grp = parser.add_argument_group("input / output")
    io_grp.add_argument("--pips", metavar="FILE", default=None, help="Override path to pips.txt")
    io_grp.add_argument("--bel", metavar="FILE", default=None, help="Override path to bel.v2.txt or bel.txt")
    io_grp.add_argument(
        "--routes-file",
        metavar="FILE",
        default=None,
        help="Read routes from a text file (one 'SRC:DST', 'SRC->DST', or 'SRC DST' per line)",
    )
    io_grp.add_argument(
        "--out",
        metavar="FILE",
        default=None,
        help="Write routed PIPs to FILE as valid .fasm (reusable with --avoid or heatmap.py)",
    )

    disc_grp = parser.add_argument_group("BEL port and wire discovery")
    disc_grp.add_argument(
        "--list-ports",
        "--ports",
        "--list-bels",
        "--bels",
        dest="list_ports",
        nargs="?",
        const="",
        default=None,
        metavar="TILE_OR_FILTER",
        help="List BEL ports without switchbox clutter: omit value for a fabric BEL overview, "
        "pass a tile (e.g. X1Y1) or BEL (e.g. X1Y1.A), or pass a substring (e.g. RVALID, MULADD)",
    )
    disc_grp.add_argument(
        "--list-wires",
        "--wires",
        dest="list_wires",
        nargs="?",
        const="",
        default=None,
        metavar="TILE_OR_FILTER",
        help="List raw pips.txt wires including switchbox routing wires (fabric overview, tile, or substring)",
    )
    disc_grp.add_argument(
        "--inspect",
        metavar="PORT_OR_WIRE",
        default=None,
        help="Inspect direct fan-in and fan-out PIPs of a BEL port or wire and exit",
    )

    avoid_grp = parser.add_argument_group("conflict avoidance")
    avoid_grp.add_argument(
        "--avoid",
        metavar="FASM",
        action="append",
        default=[],
        help="Avoid all wires used by PIPs in FASM (may be repeated; accepts previous --out or full design.fasm)",
    )
    avoid_grp.add_argument(
        "--avoid-wire",
        metavar="PORT_OR_WIRE",
        action="append",
        default=[],
        help="Avoid a specific BEL port or wire node (may be repeated)",
    )

    route_grp = parser.add_argument_group("routing and display")
    route_grp.add_argument("--min-hops", action="store_true", help="Minimize hop count instead of total PIP delay")
    route_grp.add_argument(
        "--max-iters",
        type=int,
        default=50,
        help="Maximum negotiated-congestion iterations for multi-route solving (default: 50)",
    )
    route_grp.add_argument("--fasm", action="store_true", help="Print pure .fasm PIP lines to stdout")
    route_grp.add_argument("--compact", action="store_true", help="Print one-line arrow chains instead of hop-by-hop detail")
    route_grp.add_argument("--no-color", action="store_true", help="Disable ANSI color escape sequences")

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

    list_ports = args.list_ports
    list_wires = args.list_wires
    items = list(args.items)

    # Allow both '<dir> --list-ports' and '--list-ports <dir>' cleanly
    for attr_name in ("list_ports", "list_wires"):
        val = list_ports if attr_name == "list_ports" else list_wires
        if (
            val
            and not items
            and args.pips is None
            and Path(val).exists()
            and not TILE_RE.match(val)
            and not TILE_BEL_RE.match(val)
        ):
            items = [val]
            if attr_name == "list_ports":
                list_ports = ""
            else:
                list_wires = ""

    disc_flags = sum(x is not None for x in (list_ports, list_wires, args.inspect))
    if disc_flags > 1:
        print("Error: use only one of --list-ports, --list-wires, or --inspect at a time.", file=sys.stderr)
        return 1

    discovery_mode = disc_flags == 1

    try:
        fab_dir, routes = split_positional_args(
            items,
            has_pips_override=args.pips is not None,
            no_route_mode=discovery_mode,
        )
        if args.routes_file:
            routes.extend(load_routes_file(args.routes_file))
        pips_path = resolve_pips_path(fab_dir, args.pips)
        bel_path = resolve_bel_path(pips_path, fab_dir, args.bel)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not discovery_mode and not routes:
        print(
            "Error: no routes specified. Pass 'SRC DST', 'SRC:DST', --routes-file, --list-ports, --list-wires, or --inspect.",
            file=sys.stderr,
        )
        return 1

    use_color = (not args.no_color) and (not args.fasm) and ("NO_COLOR" not in os.environ)
    if use_color:
        enable_windows_vt()

    graph = load_graph(pips_path, need_reverse=(args.inspect is not None))
    catalog = load_bel_catalog(bel_path, graph)

    if list_ports is not None:
        return print_list_ports(graph, catalog, list_ports, use_color)

    if list_wires is not None:
        return print_list_wires(graph, catalog, list_wires, use_color)

    if args.inspect is not None:
        return print_inspect(graph, catalog, args.inspect, use_color)

    try:
        blocked, warnings = load_avoid_wires(graph, catalog, args.avoid, args.avoid_wire)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for w in warnings:
        print(w, file=sys.stderr)

    endpoints: list[tuple[ResolvedEndpoint, ResolvedEndpoint]] = []
    for src_tok, dst_tok in routes:
        try:
            src_ep = resolve_endpoint(src_tok, graph, catalog)
            dst_ep = resolve_endpoint(dst_tok, graph, catalog)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if src_ep.node_id in blocked:
            print(f"Error: start endpoint '{src_ep.display_name}' ({src_ep.wire_name}) is blocked by --avoid.", file=sys.stderr)
            return 1
        if dst_ep.node_id in blocked:
            print(f"Error: end endpoint '{dst_ep.display_name}' ({dst_ep.wire_name}) is blocked by --avoid.", file=sys.stderr)
            return 1
        endpoints.append((src_ep, dst_ep))

    results, conflicts, iters_used = solve_routes(
        graph, endpoints, args.min_hops, blocked, max(1, args.max_iters)
    )

    if conflicts:
        print(
            f"Error: could not resolve {len(conflicts)} wire conflict(s) across {len(endpoints)} routes "
            f"after {iters_used} iteration(s):",
            file=sys.stderr,
        )
        for wid in sorted(conflicts)[:10]:
            wname = graph.id_to_name[wid]
            bp = catalog.wire_to_port.get(wname)
            label = f"{bp.bel_port_name} ({wname})" if bp is not None else wname
            print(f"  conflict on {label}", file=sys.stderr)
        return 2

    failed = [i + 1 for i, r in enumerate(results) if r is None]
    if failed:
        for idx in failed:
            src_ep, dst_ep = endpoints[idx - 1]
            hint = route_failure_hint(graph, catalog, src_ep, dst_ep)
            print(f"Error: no route found for route {idx}: {src_ep.display_name} -> {dst_ep.display_name}.{hint}", file=sys.stderr)
        return 2

    fasm_text = format_fasm_output(results)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(fasm_text, encoding="utf-8")

    if args.fasm:
        print(fasm_text, end="")
        return 0

    blocks: list[str] = []
    if len(results) > 1 or blocked:
        tot_hops = sum(r.hops for r in results if r is not None)
        tot_delay = sum(r.total_delay for r in results if r is not None)
        unique_wires = len({w for r in results if r is not None for w in r.nodes})
        mode_lbl = "min-hops" if args.min_hops else "min-delay"
        status = f"{GREEN}conflict-free{RESET}" if use_color else "conflict-free"
        summary = (
            f"pip_trace — {len(results)} route(s) ({status}, {mode_lbl}, {iters_used} iter) | "
            f"total hops={tot_hops}, total delay={tot_delay}, unique wires={unique_wires}"
        )
        if blocked:
            summary += f", avoided={len(blocked)} wires"
        blocks.append(f"{BOLD}{summary}{RESET}" if use_color else summary)

    for r in results:
        if r is not None:
            blocks.append(format_human_route(graph, catalog, r, args.compact, use_color))

    if args.out:
        note = f"Saved FASM trace to: {args.out}  (reuse with --avoid {args.out} or heatmap.py)"
        blocks.append(f"{DIM}{note}{RESET}" if use_color else note)

    try:
        print("\n\n".join(blocks))
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
