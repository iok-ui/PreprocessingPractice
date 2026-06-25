#!/usr/bin/env python3
"""
Check NIfTI image dimensions and number of volumes.

Usage:
    python code/check_nifti_volumes.py PAZ039 restingstate_PA_7.nii.gz
"""

from __future__ import annotations

import gzip
import struct
import sys
from pathlib import Path


PROJECT_ROOT = (
    Path.home()
    / "OnDevice"
    / "Preprocessing"
    / "Romania3T_BIDS_Project"
)

TMP_ROOT = PROJECT_ROOT / "tmp_dcm2niix"


def read_nifti_dimensions(path: Path) -> tuple[int, ...]:
    """Read NIfTI dimensions directly from the image header."""

    opener = gzip.open if path.suffix == ".gz" else open

    with opener(path, "rb") as file:
        header = file.read(348)

    if len(header) < 348:
        raise ValueError(
            f"File is too small to be a valid NIfTI image:\n{path}"
        )

    dims = struct.unpack("<8h", header[40:56])

    number_of_dimensions = dims[0]

    if number_of_dimensions < 1 or number_of_dimensions > 7:
        raise ValueError(
            f"Unexpected NIfTI dimensionality value: {number_of_dimensions}\n"
            f"File: {path}"
        )

    return tuple(dims[1 : number_of_dimensions + 1])


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage:\n"
            "python code/check_nifti_volumes.py "
            "<subject_id> <filename.nii or filename.nii.gz>\n\n"
            "Example:\n"
            "python code/check_nifti_volumes.py "
            "PAZ039 restingstate_PA_7.nii.gz"
        )

    subject_id = sys.argv[1]
    filename = sys.argv[2]

    image_path = TMP_ROOT / subject_id / filename

    if not image_path.is_file():
        raise SystemExit(
            "ERROR: NIfTI file not found:\n"
            f"{image_path}\n\n"
            "Check available files with:\n"
            f'ls -1 "{TMP_ROOT / subject_id}" | sort'
        )

    dims = read_nifti_dimensions(image_path)

    x = dims[0] if len(dims) >= 1 else 1
    y = dims[1] if len(dims) >= 2 else 1
    z = dims[2] if len(dims) >= 3 else 1
    volumes = dims[3] if len(dims) >= 4 else 1

    print("== NIfTI dimension check ==")
    print(f"Subject: {subject_id}")
    print(f"File: {image_path.name}")
    print(f"Spatial dimensions: {x} × {y} × {z}")
    print(f"Number of volumes: {volumes}")

    if volumes > 10:
        print(
            "\nInterpretation: likely a true time-series acquisition, "
            "such as BOLD fMRI."
        )
    else:
        print(
            "\nInterpretation: likely a single-volume or short "
            "reference acquisition."
        )


if __name__ == "__main__":
    main()