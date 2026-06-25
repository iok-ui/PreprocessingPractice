#!/usr/bin/env python3
"""
Audit MRI protocol availability for all detected PAZ sessions.

For sessions with multiple scanner-export folders, such as:
    01_Ruben PNRR-JOANA
    02_Ruben PNRR-JOANA

the script selects the folder with the largest number of MRI-series folders.

This script does not convert or modify imaging data.
It writes:
    logs/protocol_audit.tsv
"""

from __future__ import annotations

import csv
import re
from pathlib import Path


HOME = Path.home()

SOURCE_ROOT = (
    HOME
    / "OnDevice"
    / "Preprocessing"
    / "ReceivedData"
    / "RomaniaProject_RubenNechifor"
    / "Handled"
    / "Romania_Tidy_ScannerExport"
    / "Romain3T"
)

PROJECT_ROOT = (
    HOME
    / "OnDevice"
    / "Preprocessing"
    / "Romania3T_BIDS_Project"
)

OUTPUT_FILE = PROJECT_ROOT / "logs" / "protocol_audit.tsv"

SESSION_PATTERN = re.compile(
    r"^(PAZ\d+)\s+(\d{14})$",
    flags=re.IGNORECASE,
)

EXPECTED_PROTOCOLS = {
    "T1w": "t1_mprage",
    "FLAIR": "t2_tirm",
    "T2w": "t2_tse",
    "BOLD_rest_PA": "restingstate_pa",
    "GRE_fieldmap": "gre_field_mapping",
    "DTI_60dir": "60dir_dti",
    "DWI_multishell": "multishell",
}

DERIVED_DIFFUSION_TOKENS = (
    "_adc",
    "_tracew",
    "_fa",
    "_colfa",
    "_tensor",
)


def count_series_folders(folder: Path) -> int:
    """Count direct child folders representing scanner series."""
    return sum(
        1
        for item in folder.iterdir()
        if item.is_dir()
    )


def find_best_scanner_folder(session_dir: Path) -> Path | None:
    """
    Select the most complete PNRR-JOANA folder within one scan session.

    Example:
    - 01_Ruben PNRR-JOANA: 2 localiser folders
    - 02_Ruben PNRR-JOANA: 19 full-protocol folders

    The latter is selected.
    """
    candidates = sorted(
        item
        for item in session_dir.iterdir()
        if item.is_dir()
        and "pnrr-joana" in item.name.lower()
    )

    if not candidates:
        return None

    return max(
        candidates,
        key=lambda folder: (
            count_series_folders(folder),
            folder.name,
        ),
    )


def find_raw_protocol_matches(
    series_names: list[str],
    token: str,
) -> list[str]:
    """
    Find series matching a protocol token.

    For DTI and multi-shell DWI, exclude scanner-generated ADC/FA/tensor/etc.
    """
    matches = [
        name
        for name in series_names
        if token in name
    ]

    if token in {"60dir_dti", "multishell"}:
        matches = [
            name
            for name in matches
            if not any(
                derived_token in name
                for derived_token in DERIVED_DIFFUSION_TOKENS
            )
        ]

    return sorted(matches)


def main() -> None:
    if not SOURCE_ROOT.is_dir():
        raise SystemExit(
            "ERROR: Source root not found:\n"
            f"{SOURCE_ROOT}"
        )

    records: list[dict[str, str]] = []

    for session_dir in sorted(SOURCE_ROOT.iterdir()):
        if not session_dir.is_dir():
            continue

        match = SESSION_PATTERN.match(session_dir.name)

        if match is None:
            continue

        participant, timestamp = match.groups()
        participant = participant.upper()

        scanner_dir = find_best_scanner_folder(session_dir)

        if scanner_dir is None:
            print(
                "WARNING: No PNRR-JOANA scanner folder found for:\n"
                f"  {session_dir}"
            )
            continue

        series_names = sorted(
            item.name.lower()
            for item in scanner_dir.iterdir()
            if item.is_dir()
        )

        row = {
            "participant": f"sub-{participant}",
            "timestamp": timestamp,
            "source_folder": session_dir.name,
            "selected_scanner_folder": scanner_dir.name,
            "number_of_series": str(len(series_names)),
        }

        for label, token in EXPECTED_PROTOCOLS.items():
            matches = find_raw_protocol_matches(series_names, token)

            row[label] = "YES" if matches else "NO"
            row[f"{label}_series"] = " | ".join(matches)

        records.append(row)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    columns = [
        "participant",
        "timestamp",
        "source_folder",
        "selected_scanner_folder",
        "number_of_series",
        *EXPECTED_PROTOCOLS.keys(),
        *[f"{name}_series" for name in EXPECTED_PROTOCOLS],
    ]

    with OUTPUT_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=columns,
            delimiter="\t",
        )
        writer.writeheader()
        writer.writerows(records)

    print("== Protocol audit complete ==")
    print(f"Sessions audited: {len(records)}")
    print(f"Report written to:\n{OUTPUT_FILE}")


if __name__ == "__main__":
    main()