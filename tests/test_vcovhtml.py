# -*- coding: utf-8 -*-
"""Tests for vcovhtml (stdlib unittest; run with `python -m unittest`)."""
import json
import os
import tempfile
import unittest

from vcovhtml.covdat import Point, unescape, parse_dat
from vcovhtml.model import (
    splitHier,
    is_collapsed_hier,
    unescape_hier,
    iter_sort_key,
    build_code_tree,
    code_tallies,
    merge_parametrized_points,
    build_covergroups,
    cg_item_tally,
    cg_group_tally,
    cg_groups_tally,
)
from vcovhtml.report import build_data, render_html


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


class TestUnescape(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(unescape("no escapes"), "no escapes")

    def test_specials(self):
        # printable escapes are decoded: '%' -> %25, '"' -> %22
        self.assertEqual(unescape("a%25b%22c"), "a%b\"c")
        self.assertEqual(unescape("x%41y"), "xAy")

    def test_lone_percent(self):
        self.assertEqual(unescape("99%"), "99%")

    def test_nonprintable_stays(self):
        # non-printable escapes (0x01/0x02) are kept as-is, matching C++ unescape
        self.assertEqual(unescape("%01%02"), "%01%02")


class TestSplitHier(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(splitHier("tb.dut.u_a"), ["tb", "dut", "u_a"])

    def test_param_spec_with_quotes(self):
        h = "mymod#(8'sh1,8'sh2).cg_x.cp.y"
        self.assertEqual(
            splitHier(h),
            ["mymod#(8'sh1,8'sh2)", "cg_x", "cp", "y"],
        )

    def test_nested_parens(self):
        self.assertEqual(splitHier("a#(b#c).d"), ["a#(b#c)", "d"])

    def test_escaped_identifier_with_dots(self):
        # a backslash-escaped region ends at the next space; its internal dots
        # do not split the hierarchy
        self.assertEqual(splitHier("a.\\b.c .d"), ["a", "\\b.c ", "d"])

    def test_empty(self):
        self.assertEqual(splitHier(""), [])


class TestCollapsed(unittest.TestCase):
    def test(self):
        self.assertTrue(is_collapsed_hier("tb.dut.*"))
        self.assertTrue(is_collapsed_hier("a?b"))
        self.assertFalse(is_collapsed_hier("tb.dut.u_a"))


class TestUnescapeHier(unittest.TestCase):
    def test_plain_unchanged(self):
        # no markers at all, or only an unrelated __-suffix
        self.assertEqual(unescape_hier("dut"), "dut")
        self.assertEqual(unescape_hier("some_unit__Pxyz"),
                         "some_unit__Pxyz")

    def test_dot_marker(self):
        # nested named begins (old dumps already carry these)
        self.assertEqual(
            unescape_hier("g_alpha__DOT__b_trans"),
            "g_alpha.b_trans",
        )

    def test_bra_ket_markers(self):
        # a generate-for iteration index
        self.assertEqual(
            unescape_hier("g_net_position_local_token_num__BRA__0__KET__"),
            "g_net_position_local_token_num[0]",
        )

    def test_nested_generate_for(self):
        h = ("g_net_position_local_token_num__BRA__0__KET____DOT__"
             "g_net_position_option_type__BRA__1__KET__")
        self.assertEqual(
            unescape_hier(h),
            "g_net_position_local_token_num[0].g_net_position_option_type[1]",
        )


class TestIterSortKey(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(iter_sort_key("genblk1"), [(0, 0)])

    def test_single_index(self):
        self.assertEqual(iter_sort_key("g[0]"), [(1, 0)])
        self.assertEqual(iter_sort_key("g[*]"), [(1, 10 ** 9)])

    def test_numeric_not_lexicographic(self):
        names = ["g[10]", "g[0]", "g[1]"]
        self.assertEqual(sorted(names, key=iter_sort_key),
                         ["g[0]", "g[1]", "g[10]"])

    def test_nested_path_order(self):
        names = ["a.g[0].h[1]", "a.g[1].h[0]", "a.g[0].h[0]"]
        self.assertEqual(sorted(names, key=iter_sort_key),
                         ["a.g[0].h[0]", "a.g[0].h[1]", "a.g[1].h[0]"])

    def test_plain_before_generated(self):
        self.assertEqual(sorted(["g[0]", "genblk1"], key=iter_sort_key),
                         ["genblk1", "g[0]"])


class TestParse(unittest.TestCase):
    def test_quote_in_param(self):
        fields = (
            "\x01t\x02covergroup"
            "\x01page\x02v_covergroup/m#(8'sh3,32'sh2).cg"
            "\x01f\x02file.sv"
            "\x01l\x0210"
            "\x01n\x025"
            "\x01B\x02b[0]"
            "\x01h\x02m#(8'sh3,32'sh2).cg.cp.b[0]"
        )
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.dat")
            _write(p, "# SystemC::Coverage-3\nC '" + fields + "' 7\n")
            pts, bad = parse_dat(p)
            self.assertEqual(bad, 0)
            self.assertEqual(len(pts), 1)
            pt = pts[0]
            self.assertEqual(pt.t, "covergroup")
            self.assertEqual(pt.B, "b[0]")
            self.assertEqual(pt.count, 7)
            self.assertEqual(pt.l, 10)
            self.assertTrue(pt.covered())
            self.assertIn("8'sh3", pt.h)

    def test_internal_units(self):
        # only the std namespace is runtime; ordinary module and instance
        # names (queue, self, process, ...) must survive
        from vcovhtml.model import is_internal_point

        internal = ["std", "std::process", "std::semaphore",
                    "dut.std.mod", "a.b.std"]
        for u in internal:
            pt = Point(t="line", f="a.v", l=1, page="v_line/" + u, h=u)
            self.assertTrue(is_internal_point(pt), "drops %r" % u)

        user = ["dut", "dut.foo", "m#(8'sh3).x", "top.mod__PB1",
                "queue", "dut.queue", "process", "dut.self", "condition"]
        for u in user:
            pt = Point(t="line", f="a.v", l=1, page="v_line/" + u, h=u)
            self.assertFalse(is_internal_point(pt), "keeps %r" % u)

    def test_types_filter(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.dat")
            _write(
                p,
                "# SystemC::Coverage-3\n"
                "C '\x01t\x02line\x01f\x02a.v\x01l\x021' 5\n"
                "C '\x01t\x02branch\x01f\x02a.v\x01l\x022' 0\n",
            )
            pts, _ = parse_dat(p, {"line"})
            self.assertEqual([p.t for p in pts], ["line"])


class TestCodeTree(unittest.TestCase):
    def test_rollup(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01h\x02a.b", count=1, t="line", h="a.b", s=0),
            Point(name="\x01t\x02line\x01h\x02a.b", count=0, t="line", h="a.b", s=0),
            Point(name="\x01t\x02line\x01h\x02a.c", count=3, t="line", h="a.c", s=0),
        ]
        root, ordered = build_code_tree(pts)
        code_tallies(root)
        self.assertEqual(ordered, ["line"])
        # a.b has 1 hit of 2; a.c has 1 of 1; node a = 2 hits of 3
        self.assertEqual(root.tally["line"], (2, 3))
        an = root.children["a"]
        self.assertEqual(an.tally["line"], (2, 3))
        self.assertEqual(an.children["b"].tally["line"], (1, 2))
        self.assertEqual(an.children["c"].tally["line"], (1, 1))

    def test_generate_for_iterations(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01h\x02a.b.g__BRA__0__KET____DOT__h__BRA__1__KET__",
                  count=1, t="line",
                  h="a.b.g__BRA__0__KET____DOT__h__BRA__1__KET__", s=1),
            Point(name="\x01t\x02line\x01h\x02a.b.g__BRA__0__KET____DOT__h__BRA__2__KET__",
                  count=0, t="line",
                  h="a.b.g__BRA__0__KET____DOT__h__BRA__2__KET__", s=1),
            Point(name="\x01t\x02line\x01h\x02a.b.g__BRA__1__KET____DOT__h__BRA__1__KET__",
                  count=2, t="line",
                  h="a.b.g__BRA__1__KET____DOT__h__BRA__1__KET__", s=1),
        ]
        root, ordered = build_code_tree(pts)
        code_tallies(root)
        # the begin levels become real tree levels with decoded names
        bn = root.children["a"].children["b"]
        self.assertEqual(list(bn.children), ["g[0]", "g[1]"])
        self.assertEqual(list(bn.children["g[0]"].children), ["h[1]", "h[2]"])
        self.assertEqual(bn.children["g[1]"].children["h[1]"].points, [pts[2]])
        # tallies roll up through the generated levels
        self.assertEqual(bn.tally["line"], (2, 3))
        self.assertEqual(bn.children["g[0]"].tally["line"], (1, 2))


class TestCovergroupTally(unittest.TestCase):
    def _bin(self, name, atLeast, Bt=""):
        parts = [
            "\x01t\x02covergroup",
            "\x01page\x02v_covergroup/m.cg",
            "\x01h\x02m.cg.cp." + name,
            "\x01B\x02" + name,
        ]
        if Bt:
            parts.append("\x01Bt\x02" + Bt)
        parts.append("\x01w\x022")
        parts.append("\x01s\x02%d" % atLeast)
        return "".join(parts)

    def _pt(self, name, count, atLeast, Bt=""):
        from vcovhtml.covdat import Point
        return Point(name=self._bin(name, atLeast, Bt), count=count,
                     t="covergroup", h="m.cg.cp." + name, B=name, w=2, s=atLeast)

    def test_weighted(self):
        pts = [
            self._pt("x", 5, 1),
            self._pt("y", 0, 1),
            self._pt("z", 9, 3),
        ]
        groups = build_covergroups(pts)
        self.assertEqual(len(groups), 1)
        g = list(groups.values())[0]
        item = g.items["m.cg.cp"]
        # 2 of 3 bins covered -> 66.67%
        it = cg_item_tally(item)
        self.assertEqual((it["hit"], it["total"]), (2, 3))
        self.assertAlmostEqual(it["score"], 100.0 * 2 / 3)
        gr = cg_group_tally(g)
        self.assertAlmostEqual(gr["score"], 100.0 * 2 / 3)
        overall = cg_groups_tally(list(groups.values()))
        self.assertAlmostEqual(overall["score"], 100.0 * 2 / 3)
        self.assertAlmostEqual(
            build_data(pts, "t")["summaryFunctional"]["score"], 100.0 * 2 / 3)

    def test_noncoverable_excluded(self):
        pts = [
            self._pt("a", 1, 1),
            self._pt("i", 1, 1, Bt="illegal"),
        ]
        groups = build_covergroups(pts)
        g = list(groups.values())[0]
        item = g.items["m.cg.cp"]
        # both bins kept; only 'a' counts toward the score: 1/1 = 100%
        self.assertEqual(len(item.bins), 2)
        it = cg_item_tally(item)
        self.assertEqual((it["hit"], it["total"]), (1, 1))
        self.assertAlmostEqual(it["score"], 100.0)
        # the illegal bin was hit -> reported
        self.assertEqual(it["illegalHit"], 1)
        bad = [b for b in item.bins.values() if b.name == "i"][0]
        self.assertEqual(bad.binType, "illegal")

    def test_illegal_not_hit(self):
        pts = [
            self._pt("a", 1, 1),
            self._pt("i", 0, 1, Bt="illegal"),
        ]
        groups = build_covergroups(pts)
        g = list(groups.values())[0]
        item = g.items["m.cg.cp"]
        it = cg_item_tally(item)
        self.assertEqual(it["illegalHit"], 0)
        # group score unaffected by the illegal bin
        self.assertAlmostEqual(cg_group_tally(g)["score"], 100.0)



class TestDataAndHtml(unittest.TestCase):
    def test_roundtrip(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01h\x02a.b\x01f\x02x.v\x01l\x023\x01o\x02stmt",
                  count=2, t="line", h="a.b", f="x.v", l=3, o="stmt", s=1),
            Point(name="\x01t\x02branch\x01h\x02a\x01f\x02x.v\x01l\x029\x01o\x02if",
                  count=0, t="branch", h="a", f="x.v", l=9, o="if", s=1),
        ]
        data = build_data(pts, "test.dat")
        self.assertEqual(data["codeTypes"], ["line", "branch"])
        html = render_html(data)
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertEqual(html.count("<script"), 2)
        i = html.find('id="data"') + len('id="data"')
        j = html.index("</script>", i)
        parsed = json.loads(html[i + 1:j])
        self.assertEqual(parsed["nPoints"], 2)
        self.assertEqual(len(parsed["rows"]), 3)  # root, a, a.b

    def test_tree_rows_sorted_by_index(self):
        from vcovhtml.covdat import Point
        # insertion order mimics the .dat's emission order: [0], [10], [1]
        pts = [
            Point(name="\x01t\x02line\x01h\x02a.g__BRA__0__KET__", count=1,
                  t="line", h="a.g__BRA__0__KET__", s=1),
            Point(name="\x01t\x02line\x01h\x02a.g__BRA__10__KET__", count=1,
                  t="line", h="a.g__BRA__10__KET__", s=1),
            Point(name="\x01t\x02line\x01h\x02a.g__BRA__1__KET__", count=1,
                  t="line", h="a.g__BRA__1__KET__", s=1),
        ]
        data = build_data(pts, "test.dat")
        self.assertEqual([r["name"] for r in data["rows"]],
                         ["design", "a", "g[0]", "g[1]", "g[10]"])

    def test_du_view_distinguishes_generate_for(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01f\x02x.v\x01l\x0210\x01o\x02block"
                      "\x01h\x02tb.dut.g__BRA__0__KET____DOT__h__BRA__1__KET__",
                  count=1, t="line", page="v_line/m", f="x.v", l=10, o="block",
                  h="tb.dut.g__BRA__0__KET____DOT__h__BRA__1__KET__", s=1),
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01f\x02x.v\x01l\x0210\x01o\x02block"
                      "\x01h\x02tb.dut.g__BRA__0__KET____DOT__h__BRA__2__KET__",
                  count=0, t="line", page="v_line/m", f="x.v", l=10, o="block",
                  h="tb.dut.g__BRA__0__KET____DOT__h__BRA__2__KET__", s=1),
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01f\x02x.v\x01l\x0210\x01o\x02block"
                      "\x01h\x02tb.dut.g__BRA__1__KET____DOT__h__BRA__1__KET__",
                  count=2, t="line", page="v_line/m", f="x.v", l=10, o="block",
                  h="tb.dut.g__BRA__1__KET____DOT__h__BRA__1__KET__", s=1),
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01f\x02x.v\x01l\x0211\x01o\x02block"
                      "\x01h\x02tb.dut",
                  count=3, t="line", page="v_line/m", f="x.v", l=11, o="block",
                  h="tb.dut", s=1),
        ]
        data = build_data(pts, "test.dat")
        row = [r for r in data["duRows"] if r["name"] == "m"][0]
        pts = [data["points"][i] for i in row["points"]]
        hs = sorted(p["h"] for p in pts)
        self.assertEqual(hs, ["dut", "g[0].h[1]", "g[0].h[2]", "g[1].h[1]"])
        # the display label keeps the begin path for generated records
        # and the whole instance path for plain (old-format) records
        i10 = sorted(p["i"] for p in pts if p["l"] == 10)
        self.assertEqual(i10, ["g[0].h[1]", "g[0].h[2]", "g[1].h[1]"])
        i11 = [p["i"] for p in pts if p["l"] == 11]
        self.assertEqual(i11, ["tb.dut"])
        # the tree carries one node per generated level
        self.assertEqual(len(data["rows"]), 8)  # root, tb, dut, g[0], h[1], h[2], g[1], h[1]
        html = render_html(data)
        self.assertIn("g[0].h[1]", html)
        self.assertIn("tb.dut", html)
        self.assertNotIn("__BRA__", html)
        self.assertNotIn("__DOT__", html)

    def test_user_type_canonical_ordering(self):
        from vcovhtml.covdat import Point
        # 'user' is a Verilator type (cover property / VL_COVER_INSERT);
        # it sorts with the canonical types, unknown types after them
        pts = [
            Point(name="\x01t\x02user\x01f\x02x.v\x01l\x027\x01o\x02prop",
                  count=1, t="user", f="x.v", l=7, o="prop", s=0),
            Point(name="\x01t\x02weird\x01f\x02x.v\x01l\x028\x01o\x02odd",
                  count=0, t="weird", f="x.v", l=8, o="odd", s=0),
            Point(name="\x01t\x02line\x01f\x02x.v\x01l\x023\x01o\x02stmt",
                  count=2, t="line", f="x.v", l=3, o="stmt", s=1),
        ]
        data = build_data(pts, "test.dat")
        self.assertEqual(data["codeTypes"], ["line", "user", "weird"])
        self.assertEqual(
            data["summaryCode"]["user"],
            {"hit": 1, "total": 1, "score": 100.0},
        )
        # the node-summary "Coverage by type" table is driven by the
        # data island's codeTypes, not a hard-coded list of six
        html = render_html(data)
        self.assertNotIn(
            '["line", "branch", "expr", "toggle", "fsm_state", "fsm_arc"]',
            html,
        )
        # the user detail page takes the line/branch group path: one row
        # per line + property, instances merged, expandable sub-table
        self.assertIn(
            'rows[0].type !== "line" && rows[0].type !== "branch" && '
            'rows[0].type !== "user"',
            html,
        )

    def test_points_serialized_once(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01h\x02a\x01f\x02x.v\x01l\x02%d" % i,
                  count=1, t="line", h="a", f="x.v", l=i, s=1)
            for i in (1, 2)
        ]
        data = build_data(pts, "t")
        # each record appears once in the island; both views use indexes
        self.assertEqual(len(data["points"]), 2)
        self.assertEqual(data["duRows"][0]["points"], [0, 1])
        self.assertEqual(data["rows"][-1]["points"], [0, 1])

    def test_script_tag_in_source_is_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            _write(os.path.join(d, "x.sv"),
                   '$display("</script><script>alert(1)</script>");\n')
            p = os.path.join(d, "c.dat")
            _write(p, "# SystemC::Coverage-3\n"
                     "C '\x01t\x02line\x01f\x02x.sv\x01l\x021' 5\n")
            pts, _ = parse_dat(p)
            html = render_html(build_data(pts, "c.dat", d))
            start = html.index('id="data"') + len('id="data">')
            end = html.index("</script>", start)
            parsed = json.loads(html[start:end])
            self.assertEqual(
                parsed["src"]["x.sv"]["lines"][0],
                '$display("</script><script>alert(1)</script>");')
            self.assertEqual(html.count("<script"), 2)

    def test_functional_attached_by_design_unit(self):
        from vcovhtml.covdat import Point
        pts = [
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01h\x02tb.u_x"
                       "\x01f\x02x.v\x01l\x021",
                  count=1, t="line", page="v_line/m", h="tb.u_x",
                  f="x.v", l=1, s=1),
            Point(name="\x01t\x02line\x01page\x02v_line/m\x01h\x02tb.u_x.sub"
                       "\x01f\x02x.v\x01l\x022",
                  count=1, t="line", page="v_line/m", h="tb.u_x.sub",
                  f="x.v", l=2, s=1),
            Point(name="\x01t\x02covergroup\x01page\x02v_covergroup/m.cg"
                       "\x01h\x02m.cg.cp.b[0]\x01B\x02b[0]"
                       "\x01s\x021\x01w\x021\x01Gw\x021",
                  count=1, t="covergroup", page="v_covergroup/m.cg",
                  h="m.cg.cp.b[0]", B="b[0]", s=1, w=1, Gw=1),
        ]
        data = build_data(pts, "t")
        rows = {r["name"]: r for r in data["rows"]}
        # the module's instance is u_x (the deepest common node): the score
        # rolls up to its ancestors but does not repeat on inner blocks
        self.assertEqual(rows["design"]["functional"]["score"], 100.0)
        self.assertEqual(rows["u_x"]["functional"]["score"], 100.0)
        self.assertIsNone(rows["sub"]["functional"])
        self.assertEqual(rows["u_x"]["covergroups"][0]["hit"], 1)

    def test_covergroup_in_generate_block(self):
        from vcovhtml.covdat import Point

        def line(h, l):
            return Point(
                name="\x01t\x02line\x01page\x02v_line/top\x01h\x02" + h +
                     "\x01f\x02x.v\x01l\x02%d" % l,
                count=1, t="line", page="v_line/top", h=h, f="x.v", l=l, s=1)

        def cg(unit, h, bin_):
            return Point(
                name=("\x01t\x02covergroup\x01page\x02v_covergroup/" + unit +
                      "\x01h\x02" + h + "\x01B\x02" + bin_ +
                      "\x01s\x021\x01w\x021\x01Gw\x021"),
                count=1, t="covergroup", page="v_covergroup/" + unit,
                h=h, B=bin_, s=1, w=1, Gw=1)

        pts = [
            line("top", 1),
            line("top.g[0]", 2),
            line("top.g[1]", 3),
            cg("top.g[0].cg", "top.g[0].cg.cp.b0", "b0"),
            cg("top.g[1].cg", "top.g[1].cg.cp.b0", "b0"),
        ]
        data = build_data(pts, "t")
        rows = {r["name"]: r for r in data["rows"]}
        # each generated covergroup lands on its own generate block
        self.assertEqual(rows["g[0]"]["functional"]["score"], 100.0)
        self.assertEqual(rows["g[1]"]["functional"]["score"], 100.0)
        # and the module node rolls both of them up
        self.assertEqual(rows["top"]["functional"]["hit"], 2)
        self.assertEqual(rows["top"]["functional"]["total"], 2)


class TestMergeParametrized(unittest.TestCase):
    def _pt(self, page, h, count, t="line", f="x.v", l=3, o="", B=""):
        name = ("\x01t\x02" + t + "\x01page\x02" + page + "\x01h\x02" + h +
                "\x01f\x02" + f + "\x01l\x02%d" % l)
        if o:
            name += "\x01o\x02" + o
        if B:
            name += "\x01B\x02" + B
        from vcovhtml.covdat import Point
        return Point(name=name, count=count, t=t, page=page, h=h, f=f, l=l, o=o, B=B)

    def test_variants_same_instance_merge(self):
        out = merge_parametrized_points([
            self._pt("v_line/m__pi1", "tb.dut.u", 2),
            self._pt("v_line/m__pi2", "tb.dut.u", 3),
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].count, 5)
        self.assertTrue(out[0].covered())

    def test_variants_different_instances_kept(self):
        out = merge_parametrized_points([
            self._pt("v_line/m__pi1", "tb.dut.u1", 2),
            self._pt("v_line/m__pi1", "tb.dut.u2", 0),
        ])
        self.assertEqual(len(out), 2)

    def test_distinct_records_same_instance_kept(self):
        out = merge_parametrized_points([
            self._pt("v_line/m", "a.b", 1, o="'block'"),
            self._pt("v_line/m", "a.b", 0, o="'elsif'"),
        ])
        self.assertEqual(len(out), 2)

    def test_covergroup_variants_merge_across_unit_prefix(self):
        out = merge_parametrized_points([
            self._pt("v_covergroup/m#(1).cg", "m#(1).cg.cp.b[0]", 4,
                     t="covergroup", B="b[0]"),
            self._pt("v_covergroup/m#(2).cg", "m#(2).cg.cp.b[0]", 6,
                     t="covergroup", B="b[0]"),
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].count, 10)

    def test_covergroup_different_bins_kept(self):
        out = merge_parametrized_points([
            self._pt("v_covergroup/m#(1).cg", "m#(1).cg.cp.b[0]", 4,
                     t="covergroup", B="b[0]"),
            self._pt("v_covergroup/m#(1).cg", "m#(1).cg.cp.b[1]", 0,
                     t="covergroup", B="b[1]"),
        ])
        self.assertEqual(len(out), 2)

    def test_build_data_collapses_variants(self):
        pts = [
            self._pt("v_line/m__pi1", "a", 2),
            self._pt("v_line/m__pi2", "a", 3),
        ]
        data = build_data(pts, "t")
        self.assertEqual(data["nPoints"], 1)
        self.assertEqual(data["summaryCode"]["line"]["hit"], 1)
        self.assertEqual(data["summaryCode"]["line"]["total"], 1)

    def test_merge_does_not_mutate_input(self):
        a = self._pt("v_line/m__pi1", "a", 2)
        b = self._pt("v_line/m__pi2", "a", 3)
        merged = merge_parametrized_points([a, b])
        self.assertEqual((a.count, b.count), (2, 3))
        self.assertEqual(merged[0].count, 5)

    def test_build_twice_same_counts(self):
        pts = [self._pt("v_line/m__pi1", "a", 2),
               self._pt("v_line/m__pi2", "a", 3)]
        one = build_data(pts, "t")
        two = build_data(pts, "t")
        self.assertEqual(one["points"][0]["count"], 5)
        self.assertEqual(two["points"][0]["count"], 5)
        self.assertEqual(one["summaryCode"], two["summaryCode"])

class TestSourceLines(unittest.TestCase):
    def test_payload_and_html(self):
        with tempfile.TemporaryDirectory() as d:
            sdir = os.path.join(d, "src")
            os.makedirs(sdir)
            _write(os.path.join(sdir, "x.sv"),
                   "module x;\n  int a;\n  a = 1;\nendmodule\n")
            p = os.path.join(d, "c.dat")
            _write(p, "# SystemC::Coverage-3\n"
                     "C '\x01t\x02line\x01f\x02src/x.sv\x01l\x023' 5\n"
                     "C '\x01t\x02branch\x01f\x02src/x.sv\x01l\x024' 0\n")
            pts, _ = parse_dat(p)
            data = build_data(pts, "c.dat", d)
            s = data["src"]["src/x.sv"]
            self.assertEqual(s["lines"],
                             ["module x;", "  int a;", "  a = 1;", "endmodule"])
            self.assertIn("a = 1;", render_html(data))

    def test_missing_sources_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.dat")
            _write(p, "# SystemC::Coverage-3\n"
                     "C '\x01t\x02line\x01f\x02src/nope.sv\x01l\x029' 5\n")
            pts, _ = parse_dat(p)
            data = build_data(pts, "c.dat", d)
            self.assertEqual(data["src"], {})
            self.assertTrue(render_html(data).startswith("<!DOCTYPE html>"))

    def test_absolute_paths(self):
        with tempfile.TemporaryDirectory() as d:
            sv = os.path.join(d, "abs.sv")
            _write(sv, "line one\nline two\n")
            p = os.path.join(d, "c.dat")
            _write(p, "# SystemC::Coverage-3\nC '\x01t\x02line\x01f\x02" + sv +
                   "\x01l\x022' 5\n")
            pts, _ = parse_dat(p)
            data = build_data(pts, "c.dat", "/nonexistent")
            self.assertEqual(data["src"][sv]["lines"], ["line one", "line two"])

    def test_size_cap(self):
        with tempfile.TemporaryDirectory() as d:
            sv = os.path.join(d, "big.sv")
            with open(sv, "w") as fh:
                fh.write("x" * ((1 << 20) + 1))
            p = os.path.join(d, "c.dat")
            _write(p, "# SystemC::Coverage-3\n"
                     "C '\x01t\x02line\x01f\x02big.sv\x01l\x021' 5\n")
            pts, _ = parse_dat(p)
            data = build_data(pts, "c.dat", d)
            self.assertEqual(data["src"], {})

class TestCliSummary(unittest.TestCase):
    def _run(self, argv):
        import contextlib
        import io
        from vcovhtml import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out),                 contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(argv)
        return rc, out.getvalue()

    def _dat(self, d):
        p = os.path.join(d, "c.dat")
        _write(p, "# SystemC::Coverage-3\n"
                 "C '\x01t\x02line\x01page\x02v_line/moda\x01f\x02a.v\x01l\x021' 5\n"
                 "C '\x01t\x02line\x01page\x02v_line/moda\x01f\x02a.v\x01l\x022' 0\n"
                 "C '\x01t\x02line\x01page\x02v_line/modb\x01f\x02b.v\x01l\x023' 7\n")
        return p

    def test_per_design_unit(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            rc, text = self._run([p, "-o", os.path.join(d, "r.html"),
                                  "--no-source", "--per-design-unit"])
            self.assertEqual(rc, 0)
            self.assertIn("Per design unit", text)
            self.assertIn("1/2 (50.0%)", text)
            self.assertIn("1/1 (100.0%)", text)
            self.assertIn("2/3 (66.7%)", text)

    def test_global_default(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            rc, text = self._run([p, "-o", os.path.join(d, "r.html"),
                                  "--no-source"])
            self.assertEqual(rc, 0)
            self.assertIn("Coverage summary", text)
            self.assertNotIn("Per design unit", text)

    def test_no_report_global(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            out = os.path.join(d, "r.html")
            rc, text = self._run([p, "-o", out, "--no-source", "--no-report"])
            self.assertEqual(rc, 0)
            self.assertIn("Coverage summary", text)
            self.assertIn("total points: 3", text)
            self.assertNotIn("wrote", text)
            self.assertFalse(os.path.exists(out))

    def test_no_report_per_design_unit(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            out = os.path.join(d, "r.html")
            rc, text = self._run([p, "-o", out, "--no-source", "--no-report",
                                  "--per-design-unit"])
            self.assertEqual(rc, 0)
            self.assertIn("Per design unit", text)
            self.assertIn("1/2 (50.0%)", text)
            self.assertFalse(os.path.exists(out))

    def test_no_report_matches_report(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            out = os.path.join(d, "r.html")
            rc, full = self._run([p, "-o", out, "--no-source"])
            self.assertEqual(rc, 0)
            rc2, only = self._run([p, "-o", out, "--no-source", "--no-report"])
            self.assertEqual(rc2, 0)
            self.assertEqual(full.split("wrote")[0], only)

    def _run_err(self, argv):
        import contextlib
        import io
        from vcovhtml import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_missing_input(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err = self._run_err([os.path.join(d, "nope.dat")])
            self.assertEqual(rc, 1)
            self.assertIn("no such file", err)

    def test_unknown_type(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            rc, _, err = self._run_err([p, "--no-report", "--types", "nosuch"])
            self.assertEqual(rc, 1)
            self.assertIn("unknown coverage type", err)

    def test_inputs_deduped(self):
        from vcovhtml.cli import _inputs
        with tempfile.TemporaryDirectory() as d:
            p = self._dat(d)
            self.assertEqual(_inputs([p, p]), [p])


if __name__ == "__main__":
    unittest.main()
