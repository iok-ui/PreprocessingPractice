#!/usr/bin/env python3
"""
Create visual T1w QC montages from a BIDS dataset.

Default behaviour
-----------------
Without --subject, creates one multi-page PDF containing all available
subject-session T1w images. Each PDF page has:
- 3 sagittal cuts
- 3 coronal cuts
- 3 axial cuts

Optional behaviour
------------------
With --subject, creates a PDF only for that participant/session.

Examples
--------
All available T1w scans:
    python code/render_t1w_qc.py

One subject:
    python code/render_t1w_qc.py --subject PAZ013 --session ses-01
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
import nibabel as nib
import numpy as np
from matplotlib.backends.backend_pdf import PdfPages


HOME = Path.home()

PROJECT_ROOT = (
    HOME
    / "OnDevice"
    / "Preprocessing"
    / "Romania3T_BIDS_Project"
)

BIDS_DIR = PROJECT_ROOT / "bids"
QC_DIR = PROJECT_ROOT / "derivatives" / "t1w_qc"


@dataclass(frozen=True)
class T1wScan:
    """One BIDS T1w scan selected for QC rendering."""

    subject: str
    session: str
    path: Path


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create T1w visual QC PDF(s)."
    )

    parser.add_argument(
        "--subject",
        default=None,
        help=(
            "Participant label without 'sub-' prefix. "
            "If omitted, render all available T1w scans."
        ),
    )

    parser.add_argument(
        "--session",
        default=None,
        help=(
            "BIDS session label, for example ses-01. "
            "Used only together with --subject."
        ),
    )

    return parser.parse_args()


def find_t1w_files(
    subject: str | None,
    session: str | None,
) -> list[T1wScan]:
    """
    Find T1w files in the BIDS dataset.

    If subject is omitted, inspect all subject/session folders.
    If multiple T1w files exist for one session, use the first one and warn.
    """
    scans: list[T1wScan] = []

    if subject is not None:
        subject = subject.upper()

        subject_dirs = [BIDS_DIR / f"sub-{subject}"]

        if not subject_dirs[0].is_dir():
            raise FileNotFoundError(
                "Subject folder not found:\n"
                f"{subject_dirs[0]}"
            )
    else:
        subject_dirs = sorted(
            path
            for path in BIDS_DIR.glob("sub-*")
            if path.is_dir()
        )

    for subject_dir in subject_dirs:
        subject_label = subject_dir.name.removeprefix("sub-")

        if session is not None:
            session_dirs = [subject_dir / session]
        else:
            session_dirs = sorted(
                path
                for path in subject_dir.glob("ses-*")
                if path.is_dir()
            )

        for session_dir in session_dirs:
            if not session_dir.is_dir():
                print(
                    "WARNING: Session folder not found, skipped:\n"
                    f"  {session_dir}"
                )
                continue

            anat_dir = session_dir / "anat"

            t1w_files = sorted(anat_dir.glob("*_T1w.nii.gz"))

            if not t1w_files:
                t1w_files = sorted(anat_dir.glob("*_T1w.nii"))

            if not t1w_files:
                print(
                    "WARNING: No T1w file found, skipped:\n"
                    f"  {anat_dir}"
                )
                continue

            if len(t1w_files) > 1:
                print(
                    "WARNING: Multiple T1w files found. "
                    f"Using the first for sub-{subject_label} "
                    f"{session_dir.name}:"
                )

                for file_path in t1w_files:
                    print(f"  {file_path.name}")

            scans.append(
                T1wScan(
                    subject=subject_label,
                    session=session_dir.name,
                    path=t1w_files[0],
                )
            )

    if not scans:
        raise FileNotFoundError(
            "No T1w images were found in:\n"
            f"{BIDS_DIR}"
        )

    return scans


def robust_intensity_limits(data: np.ndarray) -> tuple[float, float]:
    """Choose stable display limits while excluding background."""
    nonzero_data = data[data > 0]

    if nonzero_data.size == 0:
        nonzero_data = data.ravel()

    lower = float(np.percentile(nonzero_data, 1))
    upper = float(np.percentile(nonzero_data, 99))

    return lower, upper


def nonzero_bounds(data: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Find image bounds excluding zero-valued background."""
    mask = data > 0

    if not np.any(mask):
        return np.array([0, 0, 0]), np.array(data.shape) - 1

    coordinates = np.argwhere(mask)

    return coordinates.min(axis=0), coordinates.max(axis=0)


def choose_cut_indices(
    lower: int,
    upper: int,
    number_of_cuts: int = 3,
) -> list[int]:
    """Choose evenly spaced central cuts."""
    fractions = np.linspace(0.25, 0.75, number_of_cuts)

    return [
        int(round(lower + fraction * (upper - lower)))
        for fraction in fractions
    ]


def extract_slice(
    data: np.ndarray,
    view: str,
    index: int,
) -> np.ndarray:
    """
    Extract one anatomical slice from an RAS+ canonical image.

    After nib.as_closest_canonical():
    - axis 0: left-right
    - axis 1: posterior-anterior
    - axis 2: inferior-superior
    """
    if view == "sagittal":
        return data[index, :, :].T

    if view == "coronal":
        return data[:, index, :].T

    if view == "axial":
        return data[:, :, index].T

    raise ValueError(f"Unknown view: {view}")


def get_display_aspect(
    voxel_sizes: tuple[float, float, float],
    view: str,
) -> float:
    """Return the physical aspect ratio for the displayed slice."""
    x_size, y_size, z_size = voxel_sizes

    if view == "sagittal":
        return z_size / y_size

    if view == "coronal":
        return z_size / x_size

    if view == "axial":
        return y_size / x_size

    raise ValueError(f"Unknown view: {view}")


def render_scan_page(
    scan: T1wScan,
) -> plt.Figure:
    """Create one 3 x 3 QC page for a T1w scan."""
    image = nib.load(scan.path)
    image = nib.as_closest_canonical(image)

    data = image.get_fdata(dtype=np.float32)

    if data.ndim != 3:
        raise ValueError(
            "Expected a 3D T1w image, but found:\n"
            f"{scan.path}\n"
            f"Shape: {data.shape}"
        )

    voxel_sizes = tuple(
        float(value)
        for value in image.header.get_zooms()[:3]
    )

    vmin, vmax = robust_intensity_limits(data)
    lower_bounds, upper_bounds = nonzero_bounds(data)

    views = {
        "sagittal": {
            "axis": 0,
            "title": "Sagittal",
        },
        "coronal": {
            "axis": 1,
            "title": "Coronal",
        },
        "axial": {
            "axis": 2,
            "title": "Axial",
        },
    }

    figure, axes = plt.subplots(
        nrows=3,
        ncols=3,
        figsize=(11.7, 11.7),
    )

    figure.suptitle(
        f"Structural MRI QC: sub-{scan.subject}, {scan.session}\n"
        f"{scan.path.name} | "
        f"shape={data.shape} | "
        f"voxel size={voxel_sizes} mm",
        fontsize=13,
    )

    for row_index, (view, view_info) in enumerate(views.items()):
        axis_number = view_info["axis"]

        cut_indices = choose_cut_indices(
            lower=int(lower_bounds[axis_number]),
            upper=int(upper_bounds[axis_number]),
            number_of_cuts=3,
        )

        for column_index, cut_index in enumerate(cut_indices):
            slice_image = extract_slice(
                data=data,
                view=view,
                index=cut_index,
            )

            axis = axes[row_index, column_index]

            axis.imshow(
                slice_image,
                cmap="gray",
                origin="lower",
                vmin=vmin,
                vmax=vmax,
                aspect=get_display_aspect(
                    voxel_sizes=voxel_sizes,
                    view=view,
                ),
            )

            axis.set_title(
                f"{view_info['title']} — cut {column_index + 1}",
                fontsize=10,
            )

            axis.axis("off")

    figure.tight_layout(rect=(0, 0, 1, 0.94))

    return figure


def write_qc_pdf(
    scans: list[T1wScan],
    output_pdf: Path,
) -> None:
    """Write one page per subject-session into a single PDF."""
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    with PdfPages(output_pdf) as pdf:
        for index, scan in enumerate(scans, start=1):
            print(
                f"[{index}/{len(scans)}] Rendering "
                f"sub-{scan.subject} {scan.session}"
            )

            try:
                figure = render_scan_page(scan)
                pdf.savefig(figure, bbox_inches="tight")
                plt.close(figure)

            except Exception as error:
                print(
                    "WARNING: Could not render "
                    f"sub-{scan.subject} {scan.session}:\n"
                    f"{error}"
                )

    print("\nFinished.")
    print(f"PDF written to:\n{output_pdf}")


def main() -> None:
    arguments = parse_arguments()

    scans = find_t1w_files(
        subject=arguments.subject,
        session=arguments.session,
    )

    if arguments.subject is None:
        output_pdf = QC_DIR / "Romania3T_all_subjects_T1w_QC.pdf"

    else:
        subject = arguments.subject.upper()

        if arguments.session is None:
            output_pdf = (
                QC_DIR
                / f"sub-{subject}_all_sessions_T1w_QC.pdf"
            )
        else:
            output_pdf = (
                QC_DIR
                / f"sub-{subject}_{arguments.session}_T1w_QC.pdf"
            )

    print(f"T1w scans selected: {len(scans)}")

    write_qc_pdf(
        scans=scans,
        output_pdf=output_pdf,
    )


if __name__ == "__main__":
    main()