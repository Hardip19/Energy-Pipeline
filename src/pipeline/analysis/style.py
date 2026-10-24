"""Shared chart style (matplotlib).

Colours are the validated reference palette (light mode): categorical slots
are used in fixed order, magnitude uses one blue ramp, polarity uses
blue <-> red around a neutral grey, and status colours are only used for run
status, always next to a text label. One y-axis per chart, 2 px lines and a
recessive grid.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # no display needed; charts are only written to files
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SURFACE, TEXT, TEXT_2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
STATUS = {"success": "#0ca30c", "warning": "#fab219", "failed": "#d03b3b", "abandoned": "#ec835a", "skipped": "#a3a29b",
          "running": "#2a78d6"}
SEQUENTIAL = LinearSegmentedColormap.from_list(
    "blue", ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"])
DIVERGING = LinearSegmentedColormap.from_list(
    "blue_red", ["#184f95", "#6da7ec", "#f0efec", "#ee8a84", "#b32d2d"])

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2, "axes.titlecolor": TEXT,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.axisbelow": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "xtick.color": TEXT_2, "ytick.color": TEXT_2,
    "text.color": TEXT, "lines.linewidth": 2, "font.size": 10, "axes.titlesize": 12,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "legend.frameon": False,
    "figure.dpi": 110,
})


def new_figure(width: float = 8, height: float = 4.5, **kwargs):
    """Create a figure and axes with the shared style."""
    return plt.subplots(figsize=(width, height), **kwargs)


def finish(fig, path: Path, title: str, subtitle: str | None = None) -> None:
    """Add title and subtitle above the plot area, then save and close the figure.

    Positions are computed in inches so the spacing is the same at any figure height.
    """
    height = fig.get_figheight()
    title_y = 1 - 0.12 / height
    fig.text(0.01, title_y, title, ha="left", va="top", fontsize=13, fontweight="bold", color=TEXT)
    header = 0.45
    if subtitle:
        fig.text(0.01, 1 - 0.45 / height, subtitle, ha="left", va="top", fontsize=9.5, color=TEXT_2)
        header = 0.75
    fig.tight_layout(rect=(0, 0, 1, 1 - header / height))
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def legend_above(ax, ncol: int) -> None:
    """Legend in one row above the plot, so it never covers data."""
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=ncol, borderaxespad=0.2, handlelength=1.5)


def label_line_end(ax, x, y, text: str, color: str) -> None:
    """Direct label at the right end of a line (text in text colour, marker in series colour)."""
    ax.plot([x], [y], "o", color=color, markersize=5)
    ax.annotate(text, (x, y), xytext=(6, 0), textcoords="offset points", va="center", fontsize=9, color=TEXT)
