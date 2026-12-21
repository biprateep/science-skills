"""Record manim's own outputs as JSON fixtures for the web library's tests.

    python gen_fixtures.py <out.json>

Runs 3b1b's manim (manimgl, MIT) headlessly: no window, no rendering, only
the pure functions and mobject point arithmetic the web library ports. The
fixtures pin the library to manim's numbers, not to a re-derivation of
them. Regenerate after a manim upgrade and review the diff.
"""

import difflib
from importlib import metadata
import json
import pathlib
import sys
import warnings

import manimlib
from manimlib.mobject.svg import svg_mobject
from manimlib.utils import bezier
from manimlib.utils import paths
from manimlib.utils import rate_functions as rf
import numpy as np
import svgelements

warnings.filterwarnings("ignore")
T = [round(x, 4) for x in np.linspace(0, 1, 21)]


def pts(mob):
    return np.round(np.asarray(mob.get_points())[:, :2], 9).tolist()


def rate_functions():
    named = {
        "linear": rf.linear,
        "smooth": rf.smooth,
        "rush_into": rf.rush_into,
        "rush_from": rf.rush_from,
        "slow_into": rf.slow_into,
        "double_smooth": rf.double_smooth,
        "there_and_back": rf.there_and_back,
        "there_and_back_with_pause": rf.there_and_back_with_pause,
        "running_start": rf.running_start,
        "overshoot": rf.overshoot,
        "wiggle": rf.wiggle,
        "lingering": rf.lingering,
        "exponential_decay": rf.exponential_decay,
        "not_quite_there": rf.not_quite_there(),
        "squish_smooth_0.2_0.6": rf.squish_rate_func(rf.smooth, 0.2, 0.6),
    }
    return {
        "t": T,
        "values": {k: [float(f(t)) for t in T] for k, f in named.items()},
    }


def sub_alphas():
    cases = []
    for lag in (0.0, 0.05, 0.1, 0.5, 1.0):
        for n in (1, 3, 7):
            anim = manimlib.Animation(manimlib.Mobject(), lag_ratio=lag)
            cases.append(
                {
                    "lag_ratio": lag,
                    "n": n,
                    "values": [
                        [float(anim.get_sub_alpha(a, i, n)) for i in range(n)]
                        for a in T
                    ],
                }
            )
    return {"t": T, "cases": cases}


def group_timings():
    cases = []
    for run_times, lag in (
        ([1, 1, 1], 0.0),
        ([1, 2, 0.5], 0.5),
        ([2, 1], 1.0),
        ([1] * 5, 0.1),
    ):
        group = manimlib.AnimationGroup(
            *[
                manimlib.Animation(manimlib.Mobject(), run_time=r)
                for r in run_times
            ],
            lag_ratio=lag,
        )
        cases.append(
            {
                "run_times": run_times,
                "lag_ratio": lag,
                "timings": [[s, e] for _, s, e in group.anims_with_timings],
                "run_time": group.run_time,
            }
        )
    lagged = manimlib.LaggedStart(
        *[manimlib.Animation(manimlib.Mobject()) for _ in range(4)]
    )
    cases.append(
        {
            "run_times": [1] * 4,
            "lag_ratio": "LaggedStart default",
            "timings": [[s, e] for _, s, e in lagged.anims_with_timings],
            "run_time": lagged.run_time,
        }
    )
    return cases


def integer_interpolations():
    rows = []
    for n in (2, 5):
        for a in T:
            rows.append([a, *bezier.integer_interpolate(0, n, a)])
    return rows


def write_defaults():
    out = []
    for n in (1, 5, 14, 15, 40):
        w = manimlib.Write(
            manimlib.VGroup(*[manimlib.Square() for _ in range(n)])
        )
        out.append({"n": n, "run_time": w.run_time, "lag_ratio": w.lag_ratio})
    return out


def write_schedule():
    """Records a real Write on a group of filled squares.

    Per glyph: the phase (0 = tracing the outline, 1 = filling) and its
    progress, and the glyph's fill opacity and stroke width after
    Write.interpolate(alpha).
    """
    cases = []
    for n in (3, 12):
        group = manimlib.VGroup(
            *[manimlib.Square().set_fill(opacity=1.0) for _ in range(n)]
        )
        w = manimlib.Write(group)
        w.begin()
        members = len(w.families)
        glyph_index = [
            i for i, fam in enumerate(w.families) if fam[0].has_points()
        ]
        rows = []
        for a in T:
            w.interpolate(a)
            row = []
            for i in glyph_index:
                phase, sub = bezier.integer_interpolate(
                    0, 2, w.get_sub_alpha(a, i, members)
                )
                glyph = w.families[i][0]
                row.append(
                    [
                        phase,
                        sub,
                        float(glyph.get_fill_opacity()),
                        float(glyph.get_stroke_width()),
                    ]
                )
            rows.append(row)
        cases.append(
            {
                "n": n,
                "family_size": members,
                "glyph_family_index": glyph_index,
                "lag_ratio": w.lag_ratio,
                "schedule": rows,
            }
        )
    return {"t": T, "cases": cases}


def shapes():
    return {
        "circle": pts(manimlib.Circle()),
        "circle_r2": pts(manimlib.Circle(radius=2)),
        "square": pts(manimlib.Square()),
        "square_s3": pts(manimlib.Square(side_length=3)),
        "rectangle_4x2": pts(manimlib.Rectangle(width=4, height=2)),
        "line": pts(manimlib.Line(manimlib.LEFT, manimlib.RIGHT)),
        "line_diag": pts(
            manimlib.Line(manimlib.ORIGIN, manimlib.UP + 2 * manimlib.RIGHT)
        ),
        "arc_quarter": pts(manimlib.Arc(start_angle=0, angle=np.pi / 2)),
        "arc_neg": pts(
            manimlib.Arc(
                start_angle=np.pi / 4, angle=-3 * np.pi / 4, radius=1.5
            )
        ),
        "triangle": pts(
            manimlib.Polygon(manimlib.ORIGIN, manimlib.RIGHT, manimlib.UP)
        ),
        "hexagon": pts(manimlib.RegularPolygon(6)),
        "dot": pts(manimlib.Dot()),
        "dot_width": manimlib.Dot().get_width(),
        "arrow": pts(manimlib.Arrow(manimlib.LEFT, manimlib.RIGHT)),
        "arrow_long": pts(
            manimlib.Arrow(2 * manimlib.LEFT, 2 * manimlib.RIGHT + manimlib.UP)
        ),
        "annulus": pts(manimlib.Annulus()),
        "surrounding_square_buff": manimlib.SurroundingRectangle(
            manimlib.Square()
        ).get_width(),
    }


def insert_curves():
    circle = manimlib.Circle().get_points()
    line = manimlib.Line(manimlib.LEFT, manimlib.RIGHT).get_points()
    helper = manimlib.VMobject()
    out = []
    for name, src in (("circle", circle), ("line", line)):
        for n in (0, 1, 3, 7):
            points = helper.insert_n_curves_to_point_list(n, src)[:, :2]
            out.append(
                {
                    "source": name,
                    "n": n,
                    "points": np.round(points, 9).tolist(),
                }
            )
    return out


def alignments():
    cases = []
    pairs = {
        "square_to_circle": (manimlib.Square(), manimlib.Circle()),
        "line_to_square": (
            manimlib.Line(manimlib.LEFT, manimlib.RIGHT),
            manimlib.Square(),
        ),
        "annulus_to_square": (manimlib.Annulus(), manimlib.Square()),
        "triangle_to_hexagon": (
            manimlib.Polygon(manimlib.ORIGIN, manimlib.RIGHT, manimlib.UP),
            manimlib.RegularPolygon(6),
        ),
    }
    for name, (a, b) in pairs.items():
        src, dst = pts(a), pts(b)
        a.align_points(b)
        cases.append(
            {
                "name": name,
                "source": src,
                "target": dst,
                "aligned_source": pts(a),
                "aligned_target": pts(b),
            }
        )
    return cases


def family_alignment():
    cases = []
    for n1, n2 in ((2, 5), (3, 3), (4, 1), (1, 6)):
        g1 = manimlib.VGroup(
            *[manimlib.Square().shift(i * manimlib.RIGHT) for i in range(n1)]
        )
        g2 = manimlib.VGroup(
            *[manimlib.Circle().shift(i * manimlib.UP) for i in range(n2)]
        )
        before = [id(m) for m in g1.submobjects]
        g1.align_family(g2)
        mapping = [
            before.index(id(m)) if id(m) in before else None
            for m in g1.submobjects
        ]
        invisible = [
            bool(m.get_stroke_opacity() == 0 and m.get_fill_opacity() == 0)
            for m in g1.submobjects
        ]
        cases.append(
            {
                "n1": n1,
                "n2": n2,
                "length": len(g1.submobjects),
                "originals": mapping,
                "invisible_copy": invisible,
            }
        )
    return cases


def partials():
    circle = manimlib.Circle()
    out = []
    for a, b in ((0, 0.3), (0.2, 0.7), (0.5, 1.0), (0.0, 1.0), (0.13, 0.14)):
        part = circle.copy()
        part.pointwise_become_partial(circle, a, b)
        out.append({"a": a, "b": b, "points": pts(part)})
    sq = manimlib.Square()
    for a, b in ((0, 0.5), (0.3, 0.9)):
        part = sq.copy()
        part.pointwise_become_partial(sq, a, b)
        out.append({"shape": "square", "a": a, "b": b, "points": pts(part)})
    return out


def arcs():
    start = np.array([[0.0, 0, 0], [1, 0, 0], [-1, 2, 0]])
    end = np.array([[3.0, 1, 0], [1, 4, 0], [2, -1, 0]])
    out = []
    for angle in (np.pi / 4, np.pi / 2, -np.pi / 3, np.pi):
        f = paths.path_along_arc(angle)
        out.append(
            {
                "angle": angle,
                "start": start[:, :2].tolist(),
                "end": end[:, :2].tolist(),
                "alphas": [0.0, 0.25, 0.5, 0.75, 1.0],
                "points": [
                    np.round(f(start, end, a)[:, :2], 9).tolist()
                    for a in (0.0, 0.25, 0.5, 0.75, 1.0)
                ],
            }
        )
    return out


def cubic_approximations():
    cubics = [
        [[0, 0], [1, 2], [3, 2], [4, 0]],
        [[0, 0], [2, 3], [2, -3], [4, 0]],
        [[0, 0], [0, 1], [1, 1], [1, 0]],
        [[124, 129], [124, 153], [129, 186], [139, 227]],
    ]
    out = []
    for c in cubics:
        arr = [np.array([*p, 0.0]) for p in c]
        quads = bezier.get_quadratic_approximation_of_cubic(*arr)
        out.append(
            {"cubic": c, "quadratics": np.round(quads[:, :2], 9).tolist()}
        )
    return out


def svg_paths():
    d_strings = {
        "mathjax_e": (
            "M124 129C124 153 129 186 139 227L188 227C253 227 303 235 339"
            " 250C372 264 394 284 405 309C412 326 415 342 415 355C415 410"
            " 363 442 307 442C268 442 229 432 190 412C113 372 46 281 46 1"
            "71C46 69 105-11 204-11C257-11 304 2 345 27C379 48 404 69 420"
            " 90C427 99 430 106 430 109C430 120 425 126 414 126C409 126 4"
            "04 122 398 114C365 70 324 42 277 30C246 22 223 18 206 18C149"
            " 18 124 72 124 129M375 355C375 289 311 256 182 256L147 256C1"
            "66 322 194 366 232 387C262 404 287 413 307 413C343 413 375 3"
            "91 375 355Z"
        ),
        "square_lines": "M0 0L10 0L10 10L0 10Z",
        "two_subpaths": "M0 0L4 0L4 4Z M10 0L14 0L14 4Z",
        "quadratic": "M0 0Q5 10 10 0",
        "open_cubic": "M0 0C0 5 10 5 10 0",
        "relative": "m1 1l3 0l0 3z",
    }
    out = {}
    for name, d in d_strings.items():
        out[name] = {
            "d": d,
            "points": pts(svg_mobject.VMobjectFromSVGPath(svgelements.Path(d))),
        }
    return out


def matching_blocks():
    """Manim's TransformMatchingStrings grouping loop, on symbol lists."""
    cases = [
        (list("a+b=c"), list("c=a+b")),
        (list("e^{i}+1=0"), list("e^{i}=-1")),
        (
            ["x", "^", "2", "+", "y", "^", "2"],
            ["y", "^", "2", "+", "x", "^", "2"],
        ),
        (list("abcabc"), list("cba")),
    ]
    out = []
    for s1, s2 in cases:
        syms1, syms2, blocks = list(s1), list(s2), []
        while True:
            m = difflib.SequenceMatcher(None, syms1, syms2).find_longest_match(
                0, len(syms1), 0, len(syms2)
            )
            if m.size == 0:
                break
            blocks.append([m.a, m.b, m.size])
            for i in range(m.size):
                syms1[m.a + i] = "Null1"
                syms2[m.b + i] = "Null2"
        out.append({"source": s1, "target": s2, "blocks": blocks})
    return out


def flashes():
    flash = manimlib.ShowPassingFlash(
        manimlib.Line(manimlib.LEFT, manimlib.RIGHT), time_width=0.1
    )
    bounds = [list(flash.get_bounds(a)) for a in T]
    vflash = manimlib.VShowPassingFlash(
        manimlib.Line(manimlib.LEFT, manimlib.RIGHT),
        time_width=0.3,
        taper_width=0.05,
    )
    widths = np.full(11, 4.0)
    kernel = [vflash.taper_kernel(x) for x in np.linspace(0, 1, 11)]
    gauss = []
    for a in (0.0, 0.3, 0.5, 1.0):
        tw = vflash.time_width
        sigma, mu = tw / 6, (1 - a) * (-tw / 2) + a * (1 + tw / 2)
        xs = np.linspace(0, 1, 11)
        g = np.exp(-0.5 * ((xs - mu) / sigma) ** 2)
        g[abs(xs - mu) > 3 * sigma] = 0
        gauss.append((widths * np.array(kernel) * g).round(9).tolist())
    return {
        "t": T,
        "passing_bounds": bounds,
        "vflash_taper": kernel,
        "vflash_widths": gauss,
    }


def interpolation():
    a = manimlib.Circle(color="#FC6255", stroke_width=4)
    b = manimlib.Square(color="#58C4DD", stroke_width=8).shift(
        2 * manimlib.RIGHT
    )
    a.align_points(b)
    m = a.copy()
    m.interpolate(a, b, 0.5)
    ind = manimlib.Indicate(manimlib.Square())
    target = ind.create_target()
    return {
        "half_points": pts(m),
        "half_stroke_rgba": np.round(m.data["stroke_rgba"][0], 6).tolist(),
        "half_stroke_width": float(m.data["stroke_width"][0][0]),
        "indicate_target_width": target.get_width(),
        "indicate_target_color": target.get_color(),
        "yellow": manimlib.YELLOW,
    }


def coordinates():
    axes = manimlib.Axes(
        x_range=(-2, 5, 1), y_range=(-1, 3, 1), width=7, height=4
    )
    line = manimlib.NumberLine((-3, 3, 1), big_tick_numbers=[0], unit_size=1.5)
    square = np.array(
        [[1, 1, 0], [-1, 1, 0], [-1, -1, 0], [1, -1, 0], [1, 1, 0]], float
    )
    wave = np.array([[x, np.sin(x), 0] for x in np.linspace(0, 3, 7)])
    return {
        "handles_closed": np.round(
            bezier.approx_smooth_quadratic_bezier_handles(square)[:, :2], 9
        ).tolist(),
        "handles_open": np.round(
            bezier.approx_smooth_quadratic_bezier_handles(wave)[:, :2], 9
        ).tolist(),
        "sine_graph": pts(manimlib.FunctionGraph(np.sin, x_range=(-3, 3, 0.5))),
        "number_line": {
            "points": pts(line),
            "ticks": [pts(t) for t in line.ticks],
        },
        "axes": {
            "x_axis": pts(axes.x_axis),
            "y_axis": pts(axes.y_axis),
            "c2p": [
                axes.c2p(x, y)[:2].tolist()
                for x, y in ((0, 0), (1, 2), (-2, -1), (5, 3))
            ],
            "x_ticks": [t.get_center()[:2].tolist() for t in axes.x_axis.ticks],
            "graph": pts(axes.get_graph(lambda x: x**2 / 4, x_range=(-2, 3))),
        },
    }


def main():
    out = pathlib.Path(sys.argv[1])

    fixtures = {
        "_source": "3b1b/manim (manimgl), MIT; generated by gen_fixtures.py",
        "_manim_version": metadata.version("manimgl"),
        "rate_functions": rate_functions(),
        "sub_alphas": sub_alphas(),
        "group_timings": group_timings(),
        "integer_interpolate": integer_interpolations(),
        "write_defaults": write_defaults(),
        "write_schedule": write_schedule(),
        "shapes": shapes(),
        "insert_curves": insert_curves(),
        "alignments": alignments(),
        "family_alignment": family_alignment(),
        "partials": partials(),
        "arcs": arcs(),
        "cubic_approximations": cubic_approximations(),
        "svg_paths": svg_paths(),
        "matching_blocks": matching_blocks(),
        "flashes": flashes(),
        "interpolation": interpolation(),
        "coordinates": coordinates(),
    }
    out.write_text(json.dumps(fixtures, indent=None, separators=(",", ":")))
    size = out.stat().st_size / 1024
    print(f"wrote {out}: {size:.0f} KB, {len(fixtures) - 2} groups")


if __name__ == "__main__":
    main()
