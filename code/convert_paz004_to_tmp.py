#!/usr/bin/env python3
"""
Convert one scanner-exported DICOM session into temporary NIfTI/JSON files.

This script:
- keeps the original DICOM archive untouched;
- converts only relevant raw MRI series;
- skips localisers and scanner-generated diffusion derivatives;
- writes temporary outputs to tmp_dcm2niix/ for inspection;
- does NOT yet create final BIDS names.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

HOME = Path.home()

SOURCE_ROOT = (
    HOME
    / "OnDevice"
    / "Preprocessing"
    / "ReceivedData"
    / "RomaniaProject_RubenNechifor"
    / "Handled"
    / "Romania_Tidy_ScannerExport"
)

PROJECT_ROOT = (
    HOME
    / "OnDevice"
    / "Preprocessing"
    / "Romania3T_BIDS_Project"
)

# ---------------------------------------------------------------------
# Select one participant/session for the pilot conversion
# ---------------------------------------------------------------------

SUBJECT_ID = "PAZ039"
SESSION_FOLDER = "PAZ039 20260611171721"

SESSION_SOURCE = (
    SOURCE_ROOT
    / "Romain3T"
    / SESSION_FOLDER
    / "01_Ruben PNRR-JOANA"
)

TMP_DIR = PROJECT_ROOT / "tmp_dcm2niix" / SUBJECT_ID
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / f"{SUBJECT_ID}_dcm2niix.log"


# ---------------------------------------------------------------------
# Scanner series that should not be treated as raw analysis inputs
# ---------------------------------------------------------------------

SKIP_TOKENS = (
    "localizer",
    "_adc",
    "_tracew",
    "_fa",
    "_colfa",
    "_tensor",
)


def run_command(command: list[str]) -> None:
    """Run a command, print output, and append it to the conversion log."""

    print("\nRunning:")
    print(" ".join(command))
    print()

    result = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )

    print(result.stdout)

    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write("\n")
        log.write("=" * 80)
        log.write("\nCOMMAND:\n")
        log.write(" ".join(command))
        log.write("\n\nOUTPUT:\n")
        log.write(result.stdout)
        log.write("\n")

    if result.returncode != 0:
        raise RuntimeError(
            f"dcm2niix failed with exit code {result.returncode}. "
            f"See log file: {LOG_FILE}"
        )


def main() -> None:
    """Convert relevant DICOM series into temporary NIfTI/JSON files."""

    if shutil.which("dcm2niix") is None:
        sys.exit(
            "ERROR: dcm2niix was not found.\n"
            "Install it with:\n"
            "brew install dcm2niix"
        )

    if not SESSION_SOURCE.is_dir():
        sys.exit(
            "ERROR: DICOM session folder was not found:\n"
            f"{SESSION_SOURCE}"
        )

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    LOG_FILE.write_text(
        "DICOM conversion log\n"
        f"Subject: {SUBJECT_ID}\n"
        f"Source: {SESSION_SOURCE}\n"
        f"Output: {TMP_DIR}\n",
        encoding="utf-8",
    )

    series_folders = sorted(
        item
        for item in SESSION_SOURCE.iterdir()
        if item.is_dir()
        and not any(token in item.name.lower() for token in SKIP_TOKENS)
    )

    if not series_folders:
        sys.exit(
            "ERROR: No eligible series folders were found in:\n"
            f"{SESSION_SOURCE}"
        )

    print("== DICOM → temporary NIfTI conversion ==")
    print(f"Subject: {SUBJECT_ID}")
    print(f"Source:  {SESSION_SOURCE}")
    print(f"Output:  {TMP_DIR}")

    print("\nSeries that will be converted:")
    for series_dir in series_folders:
        print(f"  - {series_dir.name}")

    for series_dir in series_folders:
        print("\n" + "=" * 80)
        print(f"Converting: {series_dir.name}")

        command = [
            "dcm2niix",
            "-b",
            "y",          # Create JSON metadata sidecars
            "-ba",
            "y",          # Remove supported identifying header information
            "-z",
            "y",          # Compress NIfTI files to .nii.gz
            "-f",
            "%p_%s",      # Filename: protocol name + series number
            "-o",
            str(TMP_DIR),
            str(series_dir),
        ]

        run_command(command)

    print("\n== Conversion finished ==")
    print(f"Temporary outputs: {TMP_DIR}")
    print(f"Log file:          {LOG_FILE}")
    print("\nInspect files with:")
    print(f'ls -1 "{TMP_DIR}" | sort')


if __name__ == "__main__":
    main()