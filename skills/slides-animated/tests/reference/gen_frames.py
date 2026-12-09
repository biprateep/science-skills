# %% [markdown]
# # Reference frames from manim
#
# Renders each case in tests/reference/frames.mjs with real manimgl, at
# 1920x1080 on black, so compare_frames.py can diff the two renderers
# pixel by pixel. A case is a static scene or an animation frozen at a
# given alpha; the JavaScript side builds the same scene with the same
# calls.
#
# Usage (inside an environment with manimgl installed):
#   python gen_frames.py OUT_DIR

# %%
import pathlib
import sys

import manimlib

# %%
EULER = r"e^{i\pi} + 1 = \frac{a}{b}"


def static_shapes(scene: manimlib.Scene) -> None:
    """Strokes, fills, an arrow tip, a dot and a hexagon."""
    scene.add(
        manimlib.Circle(),
        manimlib.Square()
        .shift(2.5 * manimlib.RIGHT)
        .set_fill(manimlib.BLUE, 0.5),
        manimlib.Arrow(3 * manimlib.LEFT, manimlib.LEFT + manimlib.UP),
        manimlib.Dot(3 * manimlib.LEFT + 2 * manimlib.DOWN),
        manimlib.Line(
            3 * manimlib.DOWN, 3 * manimlib.DOWN + 4 * manimlib.RIGHT
        ),
        manimlib.RegularPolygon(6).shift(4.5 * manimlib.LEFT + 2 * manimlib.UP),
        manimlib.Triangle()
        .set_fill(manimlib.GREEN, 1)
        .shift(4.5 * manimlib.RIGHT + 2 * manimlib.UP),
    )


def highlights(scene: manimlib.Scene) -> None:
    """SurroundingRectangle, Underline and a backstroked square."""
    square = manimlib.Square(side_length=1.5).set_fill(manimlib.TEAL, 1)
    scene.add(
        square,
        manimlib.SurroundingRectangle(square),
        manimlib.Underline(square),
        manimlib.Square()
        .shift(3 * manimlib.RIGHT)
        .set_fill(manimlib.RED, 1)
        .set_backstroke(manimlib.WHITE, 12),
    )


def camera_zoom(scene: manimlib.Scene) -> None:
    """Strokes keep their screen width as the camera zooms in."""
    scene.add(
        manimlib.Circle(), manimlib.Square(side_length=1).shift(manimlib.RIGHT)
    )
    scene.frame.scale(0.5).shift(0.5 * manimlib.RIGHT)


ANIMATIONS = {
    "transform_half": (
        lambda: manimlib.Transform(manimlib.Circle(), manimlib.Square()),
        0.5,
    ),
    "create_partial": (
        lambda: manimlib.ShowCreation(manimlib.Circle(radius=2)),
        0.4,
    ),
    "fadein_shift": (
        lambda: manimlib.FadeIn(
            manimlib.Square().set_fill(manimlib.BLUE, 1), shift=manimlib.UP
        ),
        0.5,
    ),
    "indicate_peak": (
        lambda: manimlib.Indicate(manimlib.Square().set_fill(manimlib.BLUE, 1)),
        0.5,
    ),
    "write_early": (
        lambda: manimlib.Write(
            manimlib.VGroup(
                *(
                    manimlib.Square(0.8).set_fill(manimlib.WHITE, 1)
                    for _ in range(6)
                )
            ).arrange(manimlib.RIGHT)
        ),
        0.3,
    ),
    "write_late": (
        lambda: manimlib.Write(
            manimlib.VGroup(
                *(
                    manimlib.Square(0.8).set_fill(manimlib.WHITE, 1)
                    for _ in range(6)
                )
            ).arrange(manimlib.RIGHT)
        ),
        0.7,
    ),
    "lagged_fadein": (
        lambda: manimlib.LaggedStartMap(
            manimlib.FadeIn,
            manimlib.VGroup(
                *(manimlib.Circle(radius=0.5) for _ in range(5))
            ).arrange(manimlib.RIGHT),
            shift=manimlib.UP,
        ),
        0.4,
    ),
    "flash_around": (lambda: manimlib.FlashAround(manimlib.Square()), 0.5),
    "tex_write": (
        lambda: manimlib.Write(
            manimlib.Tex(EULER, template="basic", font_size=96)
        ),
        0.5,
    ),
    "arc_transform": (
        lambda: manimlib.Transform(
            manimlib.Square().shift(3 * manimlib.LEFT),
            manimlib.Circle().shift(3 * manimlib.RIGHT),
            path_arc=manimlib.PI / 2,
        ),
        0.5,
    ),
}


def tex_static(scene: manimlib.Scene) -> None:
    """A formula at two sizes, one part coloured."""
    scene.add(
        manimlib.Tex(
            EULER, template="basic", t2c={r"\pi": manimlib.YELLOW}
        ).shift(manimlib.UP),
        manimlib.Tex(r"\int_0^1 x^2\,dx", template="basic", font_size=96).shift(
            2 * manimlib.DOWN
        ),
    )


STATIC = {
    "tex_static": tex_static,
    "static_shapes": static_shapes,
    "highlights": highlights,
    "camera_zoom": camera_zoom,
}


# %%
def render(name: str, out_dir: pathlib.Path) -> None:
    """Renders one case to OUT_DIR/name.png.

    Args:
      name: A key of STATIC or ANIMATIONS.
      out_dir: Directory the PNG is written to.
    """
    scene = manimlib.Scene(
        window=None,
        skip_animations=True,
        camera_config={"background_color": manimlib.BLACK},
    )
    if name in STATIC:
        STATIC[name](scene)
    else:
        make, alpha = ANIMATIONS[name]
        animation = make()
        scene.begin_animations([animation])
        animation.interpolate(alpha)
        scene.update_mobjects(0)
    scene.camera.capture(*scene.mobjects)
    scene.camera.get_image().save(out_dir / f"{name}.png")


def main() -> None:
    out_dir = pathlib.Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in [*STATIC, *ANIMATIONS]:
        render(name, out_dir)
        print(name)


if __name__ == "__main__":
    main()
