#!/usr/bin/env python3
"""
Discover all PAZ MRI sessions and select the most complete scanner-export folder.

For sessions with multiple folders such as:
    01_Ruben PNRR-JOANA
    02_Ruben PNRR-JOANA

the script selects the folder with the largest number of direct MRI-series folders.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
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

MANIFEST_FILE = PROJECT_ROOT / "code" / "detected_sessions.tsv"

SESSION_PATTERN = re.compile(
    r"^(PAZ\d+)\s+(\d{14})$",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class Session:
    participant: str
    timestamp: str
    source_folder: Path
    scanner_folder: Path
    bids_session: str
    number_of_series_folders: int


def count_series_folders(folder: Path) -> int:
    """Count direct child folders that likely represent MRI scanner series."""
    return sum(
        1
        for item in folder.iterdir()
        if item.is_dir()
    )


def find_best_scanner_folder(session_folder: Path) -> Path | None:
    """
    Find the most complete scanner-export folder.

    Candidate folders are direct children with names ending in PNRR-JOANA.
    The candidate with the largest number of child series folders is selected.
    """
    candidates = sorted(
        item
        for item in session_folder.iterdir()
        if item.is_dir()
        and "pnrr-joana" in item.name.lower()
    )

    if not candidates:
        return None

    ranked = sorted(
        candidates,
        key=lambda folder: (
            count_series_folders(folder),
            folder.name,
        ),
        reverse=True,
    )

    return ranked[0]


def discover_sessions() -> list[Session]:
    """Discover PAZ sessions and assign ses-01, ses-02, etc."""
    if not SOURCE_ROOT.is_dir():
        raise SystemExit(
            "ERROR: Source folder not found:\n"
            f"{SOURCE_ROOT}"
        )

    raw_records: list[tuple[str, str, Path, Path, int]] = []

    for item in sorted(SOURCE_ROOT.iterdir()):
        if not item.is_dir():
            continue

        match = SESSION_PATTERN.match(item.name)

        if match is None:
            continue

        participant, timestamp = match.groups()
        participant = participant.upper()

        scanner_folder = find_best_scanner_folder(item)

        if scanner_folder is None:
            print(
                "WARNING: No PNRR-JOANA scanner folder found for:\n"
                f"  {item}"
            )
            continue

        number_of_series = count_series_folders(scanner_folder)

        raw_records.append(
            (
                participant,
                timestamp,
                item,
                scanner_folder,
                number_of_series,
            )
        )

    if not raw_records:
        raise SystemExit(
            "ERROR: No PAZ sessions detected in:\n"
            f"{SOURCE_ROOT}"
        )

    sessions: list[Session] = []

    for participant in sorted({record[0] for record in raw_records}):
        participant_records = sorted(
            (
                record
                for record in raw_records
                if record[0] == participant
            ),
            key=lambda record: record[1],
        )

        for index, (
            _,
            timestamp,
            source_folder,
            scanner_folder,
            number_of_series,
        ) in enumerate(participant_records, start=1):
            sessions.append(
                Session(
                    participant=participant,
                    timestamp=timestamp,
                    source_folder=source_folder,
                    scanner_folder=scanner_folder,
                    bids_session=f"ses-{index:02d}",
                    number_of_series_folders=number_of_series,
                )
            )

    return sessions


def write_manifest(sessions: list[Session]) -> None:
    """Write a reviewable TSV manifest."""
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)

    with MANIFEST_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            delimiter="\t",
            fieldnames=[
                "participant_id",
                "session_id",
                "scanner_timestamp",
                "source_session_folder",
                "scanner_series_folder",
                "number_of_series_folders",
            ],
        )

        writer.writeheader()

        for session in sessions:
            writer.writerow(
                {
                    "participant_id": f"sub-{session.participant}",
                    "session_id": session.bids_session,
                    "scanner_timestamp": session.timestamp,
                    "source_session_folder": str(session.source_folder),
                    "scanner_series_folder": str(session.scanner_folder),
                    "number_of_series_folders": session.number_of_series_folders,
                }
            )


def main() -> None:
    sessions = discover_sessions()
    write_manifest(sessions)

    print("== Detected MRI sessions ==")
    print(f"Sessions found: {len(sessions)}")
    print()

    for session in sessions:
        print(
            f"sub-{session.participant} | "
            f"{session.bids_session} | "
            f"{session.number_of_series_folders:02d} series | "
            f"{session.scanner_folder.name}"
        )

    print()
    print("Manifest written to:")
    print(MANIFEST_FILE)


if __name__ == "__main__":
    main()