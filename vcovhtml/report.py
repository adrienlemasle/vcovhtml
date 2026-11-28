# -*- coding: utf-8 -*-
"""Build the JSON data island and assemble the self-contained HTML report."""
import json
import os

from . import __version__
from .covdat import Point
from .model import (
    build_code_tree,
    code_tallies,
    code_tallies_depth,
    build_du,
    build_covergroups,
    covergroups_by_module,
    cg_group_tally,
    cg_groups_tally,
    cg_item_tally,
    is_collapsed_hier,
    is_internal_point,
    iter_sort_key,
    splitHier,
    merge_parametrized_points,
    module_base,
    unescape_hier,
)
from .report_css import CSS
from .report_js import JS

# Display order for code-coverage type columns.
_CANON = ["line", "branch", "expr", "toggle", "fsm_state", "fsm_arc", "user"]


def _instance_label(p: Point) -> str:
    """Display label that identifies the record's instance.

    New-format dumps encode begin paths with ``__DOT__``/``__BRA__``
    markers, so the last real dot-segment *is* the whole begin path;
    old-format dumps carry a plain instance path, where the last
    segment alone loses the distinguishing prefix, so the whole path
    is used instead.
    """
    if not p.h:
        return ""
    last = p.h.split(".")[-1]
    if "__DOT__" in last or "__BRA__" in last:
        return unescape_hier(last)
    return p.h


def _point_json(p: Point) -> dict:
    # Memoized: both the tree and the per-unit views serialize every point.
    v = getattr(p, "_pjson", None)
    if v is None:
        # The last dot-segment of the raw h is the whole begin path (its
        # inner dots are written as __DOT__), so it distinguishes every
        # generate-for iteration; decode it for display.
        hseg = unescape_hier(p.h.split(".")[-1]) if p.h else ""
        v = {
            "t": p.t,
            "f": p.f,
            "l": p.l,
            "o": p.o,
            "h": hseg,
            "i": _instance_label(p),
            "tag": p.Fg or None,
            "count": p.count,
            "s": p.s,
            "covered": p.covered(),
        }
        p._pjson = v
    return v


def _entry(hit: int, total: int) -> dict:
    return {
        "hit": hit,
        "total": total,
        "score": (100.0 * hit / total) if total else None,
    }


def _cg_item_json(item) -> dict:
    i = cg_item_tally(item)
    bins = [{
        "name": b.name,
        "count": b.count,
        "atLeast": b.atLeast,
        "covered": b.covered(),
        "binType": b.binType,
    } for b in item.bins.values()]
    return {
        "name": item.name,
        "weight": item.weight,
        "hit": i["hit"],
        "total": i["total"],
        "score": i["score"],
        "illegalHit": i["illegalHit"],
        "bins": bins,
    }


def _cg_group_json(g) -> dict:
    gr = cg_group_tally(g)
    items = [_cg_item_json(it) for it in g.items.values()]
    return {
        "group": g.hier or g.page,
        "weight": g.weight,
        "hit": gr["hit"],
        "total": gr["total"],
        "score": gr["score"],
        "items": items,
    }


def summarize_points(points) -> dict:
    """Reduce points to the numbers every view reports.

    Shared by the report and the CLI-only mode so both print the same
    counts.  It collapses parametrization variants, drops runtime units and
    returns the per-type and per-design-unit totals; building the island
    and reading sources are the caller's job.
    """
    points = [p for p in merge_parametrized_points(points)
              if not is_internal_point(p)]

    groups = build_covergroups(points)
    by_module = covergroups_by_module(groups)
    module_func = {b: cg_groups_tally(gs) for b, gs in by_module.items()}
    overall = cg_groups_tally(list(groups.values()))

    ordered = []
    tallies = {}
    for p in points:
        if p.t == "covergroup":
            continue
        if p.t not in ordered:
            ordered.append(p.t)
        h, tot = tallies.get(p.t, (0, 0))
        tallies[p.t] = (h + (1 if p.count > 0 else 0), tot + 1)
    code_types = [t for t in _CANON if t in ordered] + \
                 [t for t in ordered if t not in _CANON]
    summary_code = {t: _entry(*tallies.get(t, (0, 0))) for t in code_types}

    du_map, du_ordered = build_du(points)
    du_types = [t for t in _CANON if any(k.rsplit("#", 1)[1] == t for k in du_map)] + \
               [t for t in du_ordered if t not in _CANON
                and any(k.rsplit("#", 1)[1] == t for k in du_map)]
    by_base = {}
    for p in points:
        if p.t == "covergroup":
            continue
        base = module_base(p.du_name())
        if not base:
            continue
        b = by_base.setdefault(base, {"variants": [], "points": []})
        duval = p.du_name()
        if duval not in b["variants"]:
            b["variants"].append(duval)
        b["points"].append(p)
    du_rows = []
    du_points = []
    for base in sorted(by_base):
        b = by_base[base]
        tally = {}
        for t in du_types:
            hv, tv = du_map.get(base + "#" + t, (0, 0))
            if tv:
                tally[t] = [hv, tv]
        du_rows.append({
            "name": base,
            "variants": b["variants"] if len(b["variants"]) > 1 else [],
            "tally": tally,
            "functional": module_func.get(base),
        })
        du_points.append(b["points"])

    return {
        "points": points,
        "codeTypes": code_types,
        "summaryCode": summary_code,
        "summaryFunctional": {"hit": overall["hit"], "total": overall["total"],
                              "score": overall["score"]},
        "duRows": du_rows,
        "duPoints": du_points,
        "byDesignUnit": bool(du_rows),
        "nPoints": len(points),
        "byModule": by_module,
    }


_MAX_SRC_FILE = 1 << 20  # 1 MiB; bigger files are never embedded


def fetch_source_lines(points, root):
    """Read the full referenced source files, if they resolve.

    The .dat stores each record's path (relative to where Verilator was
    run, or absolute) and line number -- no code.  Every distinct path
    that resolves under ``root`` and is at most ``_MAX_SRC_FILE`` bytes is
    read in one raw read, split into lines, and returned as a
    JSON-friendly map  path -> {"lines": [...]}.  Unreadable (or too
    large) paths are skipped: the report still renders, the UI shows
    "source unavailable" for those rows and leaves their line numbers
    unlinked.
    """
    want = set()
    for p in points:
        if p.t == "covergroup" or not p.f:
            continue
        want.add(p.f)
    out = {}
    for path in sorted(want):
        full = path if os.path.isabs(path) else os.path.join(root, path)
        try:
            size = os.path.getsize(full)
        except OSError:
            continue
        if size > _MAX_SRC_FILE:
            continue
        try:
            with open(full, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        lines = raw.decode("utf-8", "replace").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        out[path] = {"lines": lines}
    return out





def build_data(points, source: str, root: str = None) -> dict:
    """Reduce parsed Points to a JSON-serializable report payload."""
    summary = summarize_points(points)
    points = summary["points"]
    by_module = summary["byModule"]
    cg_json = {}
    module_cg = {}
    for b, gs in by_module.items():
        module_cg[b] = []
        for g in gs:
            j = _cg_group_json(g)
            cg_json[id(g)] = j
            module_cg[b].append(j)

    # -- source lines (optional): the .dat has no code; read the referenced
    # lines from disk when they resolve under root so each row can show
    # its source
    src = fetch_source_lines(points, root) if root else {}

    # One flat point table; the rows and design-unit rows store indexes into
    # it, so every record is serialized once (half the island on large dumps).
    flat = []
    pidx = {}
    for p in points:
        if p.t == "covergroup":
            continue
        pidx[id(p)] = len(flat)
        flat.append(_point_json(p))

    # -- code coverage: per-instance hierarchy tree -------------------
    tree, _ = build_code_tree(points)
    code_tallies(tree)
    code_tallies_depth(tree)

    # Functional coverage normally belongs to a module instance: the deepest
    # node that holds all of the module's points.  A covergroup declared in a
    # generate block has its own design unit (top.g[0].cg), so it attaches to
    # that block when the instance tree has it, else to the module instance.
    node_by_path = {}
    point_node = {}

    def _index(node):
        node_by_path[node.full] = node
        for p in node.points:
            point_node[id(p)] = node
        for c in node.children.values():
            _index(c)

    _index(tree)

    def _lca(nodes):
        parts = [n.full.split(".") if n.full else [] for n in nodes]
        common = []
        for same in zip(*parts):
            if all(s == same[0] for s in same):
                common.append(same[0])
            else:
                break
        return node_by_path[".".join(common)]

    module_lca = {}
    for row, pts in zip(summary["duRows"], summary["duPoints"]):
        if row["name"] in by_module and pts:
            module_lca[row["name"]] = _lca([point_node[id(p)] for p in pts])

    def _scope_node(group):
        # the covergroup's own hierarchy minus the covergroup name segment
        for scope in (group.hier, group.page.split("/", 1)[-1]):
            parts = splitHier(scope) if scope else []
            if len(parts) >= 2:
                node = node_by_path.get(".".join(parts[:-1]))
                if node is not None:
                    return node
        return None

    attached = {}
    for base, groups in by_module.items():
        for g in groups:
            node = _scope_node(g) or module_lca.get(base)
            if node is not None:
                attached.setdefault(id(node), []).append(g)

    node_cgs = {}

    def _collect(node):
        gs = list(attached.get(id(node), ()))
        for c in node.children.values():
            gs.extend(_collect(c))
        node_cgs[id(node)] = gs
        return gs

    _collect(tree)

    def _func_of(node):
        gs = node_cgs[id(node)]
        return cg_groups_tally(gs) if gs else None

    def _cgs_of(node):
        return [cg_json[id(g)] for g in node_cgs[id(node)]]

    rows = []

    def _walk(node):
        rows.append({
            "name": node.name or "design",
            "depth": node.depth,
            "collapsed": is_collapsed_hier(node.full),
            "tally": {t: list(v) for t, v in node.tally.items()},
            "points": [pidx[id(p)] for p in node.points],
            "functional": _func_of(node),
            "covergroups": _cgs_of(node),
            "hasChildren": bool(node.children),
        })
        # index-sorted, not in the .dat's emission order ([0], [10], ...)
        for c in sorted(node.children.values(), key=lambda n: iter_sort_key(n.name)):
            _walk(c)

    _walk(tree)

    # -- code coverage: per-design-unit (module) view ------------------
    for row, pts in zip(summary["duRows"], summary["duPoints"]):
        row["points"] = [pidx[id(p)] for p in pts]
        row["covergroups"] = module_cg.get(row["name"], [])

    return {
        "version": __version__,
        "source": source,
        "title": "Coverage Report",
        "codeTypes": summary["codeTypes"],
        "duRows": summary["duRows"],
        "byDesignUnit": summary["byDesignUnit"],
        "summaryCode": summary["summaryCode"],
        "summaryFunctional": summary["summaryFunctional"],
        "rows": rows,
        "points": flat,
        "src": src,
        "nPoints": summary["nPoints"],
    }


def render_html(data: dict) -> str:
    # Escape the less-than sign so a source line or comment containing a
    # closing script tag cannot close the data island early.
    # JSON decodes the escape back to the same text at parse time.
    payload = json.dumps(data, separators=(",", ":")).replace(chr(60), chr(92) + "u003c")
    return (
        "<!DOCTYPE html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Coverage Report</title><style>' + CSS + "</style></head><body>"
        '<script type="application/json" id="data">' + payload + '</script>'
        '<div id="app"></div><script>' + JS + "</script></body></html>"
    )


def write_report(data: dict, out_path: str) -> str:
    """Render a built report payload and write it to ``out_path``."""
    html = render_html(data)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path
