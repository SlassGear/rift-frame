"""Compare Rift Frame pixel & postprocess pipelines on a folder of RGBA frames.

Writes `qa-report.json` and a side-by-side zoomed `compare.png` contact sheet into `--output`,
prints a concise summary table, and exits non-zero if `--fail-on-gate` is set and any gate fails.

    PYTHONPATH=src .venv/bin/python examples/tools/pixel_qa.py \
        --frames path/to/frames --master path/to/master.png --output output/pixel-qa
"""
import argparse
import json
from pathlib import Path
import sys

from PIL import Image

from rift_frame.studio import pixel_qa

DEFAULT_PIPELINES = (
    "box",
    "box_stabilize",
    "box_postprocess",
    "post_crisp_pixel",
    "post_edge_pixel",
    "post_clean_key",
)

ALL_PIPELINES = (
    "nearest",
    "box",
    "box_stabilize",
    "box_postprocess",
    "box_stabilize_postprocess",
    "post_auto",
    "post_crisp_pixel",
    "post_edge_pixel",
    "post_clean_key",
)


def _load_frames(folder, limit=None):
    paths = sorted(Path(folder).glob("*.png"))
    if limit is not None:
        paths = paths[:limit]
    if not paths:
        raise ValueError(f"No PNG frames found in {folder}")
    frames = []
    for path in paths:
        with Image.open(path) as img:
            frames.append(img.convert("RGBA"))
    return frames, paths


def _parse_pipelines(values):
    if not values:
        return list(DEFAULT_PIPELINES)
    names = []
    for item in values:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if part == "all":
                for name in ALL_PIPELINES:
                    if name not in names:
                        names.append(name)
            elif part not in names:
                names.append(part)
    unknown = [n for n in names if n not in ALL_PIPELINES]
    if unknown:
        valid = ", ".join((*ALL_PIPELINES, "all"))
        raise ValueError(f"Unknown pipeline(s): {', '.join(unknown)} (choose from {valid})")
    return names


def _sample_indices(count, max_cols=6):
    if count <= max_cols:
        return list(range(count))
    step = (count - 1) / (max_cols - 1)
    return sorted({int(round(i * step)) for i in range(max_cols)})


def _print_table(results):
    header = (
        f"{'pipeline':26} {'ms':>7} {'colors':>6} {'iou':>6} {'oklab':>6} "
        f"{'quiet':>7} {'flk/f':>6} {'spill':>5} {'mixel':>6} {'gate':>6}"
    )
    print(header)
    print("-" * len(header))
    for name, row in results.items():
        m = row["metrics"]
        sil, col, tmp, sp, mx = m["silhouette"], m["color"], m["temporal"], m["spill"], m["mixel"]
        status = "PASS" if row["gates"]["passed"] else "FAIL"
        print(
            f"{name:26} {row['elapsed_ms']:7.1f} {col['unique_colors']:6d} "
            f"{sil.get('min_alpha_iou', 1.0):6.3f} {col.get('mean_oklab_err', 0.0):6.2f} "
            f"{tmp['quiet_third_changed_px']:7.1f} {tmp['one_frame_flicker_per_frame']:6.1f} "
            f"{sp['active_boundary_spill_px']:5d} {mx['uneven_run_score']:6.3f} {status:>6}"
        )


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--frames", type=Path, required=True, help="Directory of RGBA PNG source frames")
    parser.add_argument("--master", type=Path, default=None, help="Master reference PNG (defaults to first frame)")
    parser.add_argument("--output", type=Path, required=True, help="Directory for qa-report.json and compare.png")
    parser.add_argument("--size", type=int, default=128, choices=(64, 128, 256), help="Target sprite size")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of frames to process")
    parser.add_argument(
        "--pipelines",
        nargs="+",
        default=None,
        help=(
            "Pipelines to compare (space or comma separated, or 'all'; "
            f"defaults to {','.join(DEFAULT_PIPELINES)})"
        ),
    )
    parser.add_argument(
        "--gate-preset",
        default="pixel",
        choices=("strict", "pixel", "anime"),
        help="Quantitative gate preset",
    )
    parser.add_argument(
        "--key-family",
        default="none",
        choices=("green", "magenta", "none"),
        help="Chroma-key family to check for boundary spill",
    )
    parser.add_argument("--loop", action="store_true", help="Treat the clip as a seamless loop for stabilization")
    parser.add_argument("--fail-on-gate", action="store_true", help="Exit with code 1 if any pipeline fails a gate")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    selected = _parse_pipelines(args.pipelines)
    raw_frames, paths = _load_frames(args.frames, limit=args.limit)
    if args.master is not None:
        with Image.open(args.master) as img:
            master = img.convert("RGBA")
    else:
        master = raw_frames[0]

    all_pipes = pixel_qa.builtin_pipelines(master, loop=args.loop)
    pipelines = {name: all_pipes[name] for name in selected}

    comparison = pixel_qa.compare_pipelines(
        raw_frames,
        master,
        pipelines,
        target_size=args.size,
        key_family=args.key_family,
        gates=args.gate_preset,
    )

    args.output.mkdir(parents=True, exist_ok=True)
    report = {
        "frames_dir": str(args.frames),
        "frame_files": [p.name for p in paths],
        "master": str(args.master) if args.master is not None else paths[0].name,
        "target_size": args.size,
        "gate_preset": args.gate_preset,
        "key_family": args.key_family,
        "loop": args.loop,
        "results": comparison["results"],
    }
    report_path = args.output / "qa-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    indices = _sample_indices(len(raw_frames))
    title = f"Pixel QA ({args.size}px, {args.gate_preset}, key={args.key_family})"
    pixel_qa.render_contact_sheet(title, comparison["outputs"], indices, args.output / "compare.png")

    _print_table(comparison["results"])

    all_passed = all(row["gates"]["passed"] for row in comparison["results"].values())
    if args.fail_on_gate and not all_passed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
