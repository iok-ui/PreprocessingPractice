#!/usr/bin/env python3
"""
Convert the Romania 3T scanner-export cohort into BIDS.

Main principles
---------------
- Original DICOM folders are never modified.
- dcm2niix outputs are stored in tmp_dcm2niix/.
- Final BIDS files are copied into bids/.
- Scanner-generated diffusion derivatives are skipped.
- Only real multi-volume resting-state scans become BOLD files.
- Missing modalities are tolerated and reported.
- The most complete PNRR-JOANA folder is selected automatically.
- Existing BIDS files are never overwritten.

Run:
    python code/convert_cohort_to_bids.py
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import shutil
import struct
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


# =============================================================================
# Paths
# =============================================================================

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

TMP_ROOT = PROJECT_ROOT / "tmp_dcm2niix"
BIDS_DIR = PROJECT_ROOT / "bids"
LOG_DIR = PROJECT_ROOT / "logs"
CODE_DIR = PROJECT_ROOT / "code"

SESSION_PATTERN = re.compile(
    r"^(PAZ\d+)\s+(\d{14})$",
    flags=re.IGNORECASE,
)


# =============================================================================
# Rules
# =============================================================================

# Scanner-created products, not raw acquisitions for preprocessing.
SKIP_TOKENS = (
    "localizer",
    "_adc",
    "_tracew",
    "_fa",
    "_colfa",
    "_tensor",
)

# Resting-state-labelled series with <=10 volumes are treated as short EPI
# references, not full BOLD time-series.
MIN_BOLD_VOLUMES = 10

SIDECAR_EXTENSIONS = (
    ".nii.gz",
    ".nii",
    ".json",
    ".bval",
    ".bvec",
)


# =============================================================================
# Data classes
# =============================================================================

@dataclass(frozen=True)
class Session:
    participant: str
    session: str
    timestamp: str
    source_session_dir: Path
    scanner_series_dir: Path


@dataclass
class ConvertedSeries:
    stem: str
    json_path: Path
    nifti_path: Path | None
    metadata: dict
    volume_count: int | None


@dataclass
class BidsCandidate:
    source: ConvertedSeries
    datatype: str
    suffix: str
    run_group: str


# =============================================================================
# Session discovery
# =============================================================================

def count_series_folders(folder: Path) -> int:
    """Count direct child folders representing scanner series."""
    return sum(
        1
        for item in folder.iterdir()
        if item.is_dir()
    )


def find_scanner_series_folder(session_dir: Path) -> Path | None:
    """
    Select the most complete PNRR-JOANA scanner-export folder.

    This handles PAZ013-like sessions where one folder contains only
    localisers and another contains the full acquisition protocol.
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


def discover_sessions() -> list[Session]:
    """Automatically discover all PAZ subject sessions."""
    if not SOURCE_ROOT.is_dir():
        raise SystemExit(
            "ERROR: Source root does not exist:\n"
            f"{SOURCE_ROOT}"
        )

    raw_records: list[tuple[str, str, Path, Path]] = []

    for item in sorted(SOURCE_ROOT.iterdir()):
        if not item.is_dir():
            continue

        match = SESSION_PATTERN.match(item.name)

        if match is None:
            continue

        participant, timestamp = match.groups()
        participant = participant.upper()

        scanner_series_dir = find_scanner_series_folder(item)

        if scanner_series_dir is None:
            print(
                "WARNING: Could not identify scanner-series folder:\n"
                f"  {item}"
            )
            continue

        raw_records.append(
            (
                participant,
                timestamp,
                item,
                scanner_series_dir,
            )
        )

    if not raw_records:
        raise SystemExit(
            "ERROR: No PAZ sessions were discovered.\n"
            f"Checked: {SOURCE_ROOT}"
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

        for index, (_, timestamp, session_dir, scanner_dir) in enumerate(
            participant_records,
            start=1,
        ):
            sessions.append(
                Session(
                    participant=participant,
                    session=f"ses-{index:02d}",
                    timestamp=timestamp,
                    source_session_dir=session_dir,
                    scanner_series_dir=scanner_dir,
                )
            )

    return sessions


def session_tmp_dir(session: Session) -> Path:
    """Return temporary dcm2niix output folder for one session."""
    return TMP_ROOT / f"sub-{session.participant}" / session.session


def session_bids_dir(session: Session) -> Path:
    """Return BIDS output folder for one session."""
    return BIDS_DIR / f"sub-{session.participant}" / session.session


# =============================================================================
# General helpers
# =============================================================================

def normalise_text(value: object) -> str:
    """Return lower-case text suitable for matching."""
    if value is None:
        return ""

    if isinstance(value, list):
        return " ".join(str(item) for item in value).lower()

    return str(value).lower()


def run_command(command: list[str], log_file: Path) -> None:
    """Run an external command and append output to a log file."""
    print("\nRunning:")
    print(" ".join(command))

    result = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )

    print(result.stdout)

    with log_file.open("a", encoding="utf-8") as file:
        file.write("\n")
        file.write("=" * 80)
        file.write("\nCOMMAND:\n")
        file.write(" ".join(command))
        file.write("\n\nOUTPUT:\n")
        file.write(result.stdout)
        file.write("\n")

    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed with exit code {result.returncode}. "
            f"See log: {log_file}"
        )


# =============================================================================
# DICOM conversion
# =============================================================================

def convert_session(session: Session) -> None:
    """Convert all eligible raw DICOM series for one session."""
    tmp_dir = session_tmp_dir(session)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    log_file = (
        LOG_DIR
        / f"sub-{session.participant}_{session.session}_dcm2niix.log"
    )

    log_file.write_text(
        "DICOM conversion log\n"
        f"Participant: sub-{session.participant}\n"
        f"Session: {session.session}\n"
        f"Timestamp: {session.timestamp}\n"
        f"Source: {session.scanner_series_dir}\n"
        f"Temporary output: {tmp_dir}\n",
        encoding="utf-8",
    )

    series_dirs = sorted(
        item
        for item in session.scanner_series_dir.iterdir()
        if item.is_dir()
        and not any(token in item.name.lower() for token in SKIP_TOKENS)
    )

    if not series_dirs:
        print(
            f"WARNING: No eligible raw series found for "
            f"sub-{session.participant} {session.session}"
        )
        return

    print("\n" + "=" * 80)
    print(f"Converting sub-{session.participant} {session.session}")
    print(f"Source: {session.scanner_series_dir}")

    for series_dir in series_dirs:
        command = [
            "dcm2niix",
            "-b", "y",
            "-ba", "y",
            "-z", "y",
            "-f", "%p_%s",
            "-o", str(tmp_dir),
            str(series_dir),
        ]

        try:
            run_command(command, log_file)
        except RuntimeError as error:
            print(f"WARNING: Skipping failed series:\n{series_dir.name}")
            print(error)


# =============================================================================
# NIfTI utilities
# =============================================================================

def read_nifti_volume_count(path: Path) -> int:
    """Read the number of NIfTI volumes from the image header."""
    opener = gzip.open if path.suffix == ".gz" else open

    with opener(path, "rb") as file:
        header = file.read(348)

    if len(header) < 348:
        raise ValueError(f"Invalid NIfTI header: {path}")

    dims = struct.unpack("<8h", header[40:56])
    number_of_dimensions = dims[0]

    if number_of_dimensions < 1 or number_of_dimensions > 7:
        raise ValueError(f"Unexpected NIfTI dimensionality: {path}")

    return dims[4] if number_of_dimensions >= 4 else 1


def find_nifti_for_stem(tmp_dir: Path, stem: str) -> Path | None:
    """Return .nii.gz if available, otherwise .nii."""
    compressed = tmp_dir / f"{stem}.nii.gz"
    uncompressed = tmp_dir / f"{stem}.nii"

    if compressed.exists():
        return compressed

    if uncompressed.exists():
        return uncompressed

    return None


def load_converted_series(tmp_dir: Path) -> list[ConvertedSeries]:
    """Load all JSON sidecars and matching NIfTI files in one temp folder."""
    converted: list[ConvertedSeries] = []

    for json_path in sorted(tmp_dir.glob("*.json")):
        stem = json_path.name.removesuffix(".json")

        try:
            metadata = json.loads(json_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"WARNING: Invalid JSON skipped: {json_path.name}")
            continue

        nifti_path = find_nifti_for_stem(tmp_dir, stem)

        volume_count = None

        if nifti_path is not None:
            try:
                volume_count = read_nifti_volume_count(nifti_path)
            except ValueError as error:
                print(f"WARNING: Could not inspect NIfTI: {error}")

        converted.append(
            ConvertedSeries(
                stem=stem,
                json_path=json_path,
                nifti_path=nifti_path,
                metadata=metadata,
                volume_count=volume_count,
            )
        )

    return converted


# =============================================================================
# Automatic classification
# =============================================================================

def classify_series(series: ConvertedSeries) -> BidsCandidate | None:
    """
    Classify one converted series into a BIDS candidate.

    Returns None for:
    - files without NIfTI data;
    - short EPI references;
    - scanner products;
    - unrecognised acquisitions.
    """
    if series.nifti_path is None:
        return None

    protocol = normalise_text(series.metadata.get("ProtocolName"))
    description = normalise_text(series.metadata.get("SeriesDescription"))
    image_type = normalise_text(series.metadata.get("ImageType"))

    searchable = f"{series.stem.lower()} {protocol} {description}"

    # T1w MPRAGE
    if "t1_mprage" in searchable or "mprage" in searchable:
        return BidsCandidate(
            source=series,
            datatype="anat",
            suffix="T1w",
            run_group="T1w",
        )

    # FLAIR / TIRM
    if "t2_tirm" in searchable or "dark-fluid" in searchable:
        return BidsCandidate(
            source=series,
            datatype="anat",
            suffix="FLAIR",
            run_group="FLAIR",
        )

    # Standard T2-weighted TSE
    if "t2_tse" in searchable:
        return BidsCandidate(
            source=series,
            datatype="anat",
            suffix="T2w",
            run_group="T2w",
        )

    # GRE field maps
    if "gre_field_mapping" in searchable:
        if "phase" in image_type:
            return BidsCandidate(
                source=series,
                datatype="fmap",
                suffix="phasediff",
                run_group="phasediff",
            )

        if "magnitude" in image_type:
            return BidsCandidate(
                source=series,
                datatype="fmap",
                suffix="magnitude",
                run_group="magnitude",
            )

    # Diffusion: only include series that have bval and bvec files
    has_bval = series.json_path.with_suffix(".bval").exists()
    has_bvec = series.json_path.with_suffix(".bvec").exists()

    if has_bval and has_bvec:
        if "60dir" in searchable and "dti" in searchable:
            return BidsCandidate(
                source=series,
                datatype="dwi",
                suffix="acq-dti_dwi",
                run_group="acq-dti_dwi",
            )

        if "multishell" in searchable:
            return BidsCandidate(
                source=series,
                datatype="dwi",
                suffix="acq-multishell_dwi",
                run_group="acq-multishell_dwi",
            )

    # Resting-state BOLD: only true time series
    if "restingstate" in searchable or "resting_state" in searchable:
        if series.volume_count is None:
            return None

        if series.volume_count <= MIN_BOLD_VOLUMES:
            return None

        return BidsCandidate(
            source=series,
            datatype="func",
            suffix="task-rest_dir-PA_bold",
            run_group="task-rest_dir-PA_bold",
        )

    return None


# =============================================================================
# BIDS writing
# =============================================================================

def create_root_bids_files(sessions: list[Session]) -> None:
    """Create dataset-level BIDS files if they do not already exist."""
    BIDS_DIR.mkdir(parents=True, exist_ok=True)

    description_file = BIDS_DIR / "dataset_description.json"

    if not description_file.exists():
        description = {
            "Name": "Romania 3T MRI dataset",
            "BIDSVersion": "1.10.0",
            "DatasetType": "raw",
            "License": "Restricted access",
            "Acknowledgements": (
                "Converted from Siemens Skyra DICOM exports using dcm2niix."
            ),
        }

        description_file.write_text(
            json.dumps(description, indent=2) + "\n",
            encoding="utf-8",
        )

    participants_file = BIDS_DIR / "participants.tsv"

    participant_labels = sorted(
        {f"sub-{session.participant}" for session in sessions}
    )

    if not participants_file.exists():
        participants_file.write_text(
            "participant_id\n"
            + "\n".join(participant_labels)
            + "\n",
            encoding="utf-8",
        )


def copy_file(source: Path, destination: Path) -> None:
    """Copy one file without overwriting an existing BIDS file."""
    if destination.exists():
        raise FileExistsError(
            "Refusing to overwrite existing BIDS file:\n"
            f"{destination}"
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_series_files(
    source_series: ConvertedSeries,
    destination_dir: Path,
    destination_stem: str,
) -> list[Path]:
    """Copy NIfTI and all available sidecars for one series."""
    copied_paths: list[Path] = []
    source_dir = source_series.json_path.parent

    for extension in SIDECAR_EXTENSIONS:
        source = source_dir / f"{source_series.stem}{extension}"

        # Prefer compressed NIfTI where both formats exist.
        if extension == ".nii" and (
            source_dir / f"{source_series.stem}.nii.gz"
        ).exists():
            continue

        if not source.exists():
            continue

        destination = destination_dir / f"{destination_stem}{extension}"
        copy_file(source, destination)
        copied_paths.append(destination)

    return copied_paths


def patch_json(
    json_path: Path,
    datatype: str,
    suffix: str,
) -> None:
    """Add BIDS-required/useful metadata after copying."""
    metadata = json.loads(json_path.read_text(encoding="utf-8"))

    if datatype == "func" and suffix.endswith("_bold"):
        metadata["TaskName"] = "rest"

    json_path.write_text(
        json.dumps(metadata, indent=2) + "\n",
        encoding="utf-8",
    )


def assign_fieldmap_suffixes(
    candidates: list[BidsCandidate],
) -> list[BidsCandidate]:
    """
    Assign magnitude1 and magnitude2 according to EchoTime.

    The shortest echo time becomes magnitude1.
    """
    magnitude_candidates = [
        candidate
        for candidate in candidates
        if candidate.datatype == "fmap"
        and candidate.suffix == "magnitude"
    ]

    magnitude_candidates.sort(
        key=lambda candidate: float(
            candidate.source.metadata.get("EchoTime", float("inf"))
        )
    )

    for index, candidate in enumerate(magnitude_candidates, start=1):
        if index > 2:
            print(
                "WARNING: More than two GRE magnitude images found. "
                f"Ignoring extra magnitude image: {candidate.source.stem}"
            )
            continue

        candidate.suffix = f"magnitude{index}"
        candidate.run_group = candidate.suffix

    return [
        candidate
        for candidate in candidates
        if not (
            candidate.datatype == "fmap"
            and candidate.suffix == "magnitude"
        )
    ]


def make_bids_stem(
    participant_label: str,
    session_label: str,
    suffix: str,
    run_index: int | None = None,
) -> str:
    """
    Build a BIDS-compliant filename stem.

    Examples:
    sub-PAZ004_ses-01_T1w
    sub-PAZ039_ses-01_task-rest_dir-PA_run-01_bold
    sub-PAZ004_ses-01_acq-dti_run-01_dwi
    """
    entities = [participant_label, session_label]

    parts = suffix.split("_")
    bids_suffix = parts[-1]

    entities.extend(parts[:-1])

    if run_index is not None:
        entities.append(f"run-{run_index:02d}")

    entities.append(bids_suffix)

    return "_".join(entities)


def create_bids_for_session(session: Session) -> dict[str, str]:
    """Classify one converted session and copy recognised data into BIDS."""
    tmp_dir = session_tmp_dir(session)
    bids_dir = session_bids_dir(session)

    result = {
        "participant_id": f"sub-{session.participant}",
        "session_id": session.session,
        "timestamp": session.timestamp,
        "converted_series": "0",
        "bids_series": "0",
        "status": "OK",
        "note": "",
    }

    if not tmp_dir.is_dir():
        result["status"] = "SKIPPED"
        result["note"] = "Temporary conversion folder missing"
        return result

    converted = load_converted_series(tmp_dir)
    result["converted_series"] = str(len(converted))

    candidates = [
        candidate
        for series in converted
        if (candidate := classify_series(series)) is not None
    ]

    candidates = assign_fieldmap_suffixes(candidates)

    if not candidates:
        result["status"] = "SKIPPED"
        result["note"] = "No recognised BIDS-compatible acquisitions"
        return result

    by_group: dict[tuple[str, str], list[BidsCandidate]] = defaultdict(list)

    for candidate in candidates:
        key = (candidate.datatype, candidate.run_group)
        by_group[key].append(candidate)

    participant_label = f"sub-{session.participant}"
    copied_count = 0

    for (_, _), group_candidates in sorted(by_group.items()):
        group_candidates.sort(key=lambda candidate: candidate.source.stem)

        datatype = group_candidates[0].datatype
        needs_run = len(group_candidates) > 1

        for run_index, candidate in enumerate(group_candidates, start=1):
            destination_stem = make_bids_stem(
                participant_label=participant_label,
                session_label=session.session,
                suffix=candidate.suffix,
                run_index=run_index if needs_run else None,
            )

            destination_dir = bids_dir / datatype

            copy_series_files(
                source_series=candidate.source,
                destination_dir=destination_dir,
                destination_stem=destination_stem,
            )

            json_file = destination_dir / f"{destination_stem}.json"

            if json_file.exists():
                patch_json(
                    json_path=json_file,
                    datatype=datatype,
                    suffix=candidate.suffix,
                )

            copied_count += 1

    result["bids_series"] = str(copied_count)
    return result


# =============================================================================
# Reports
# =============================================================================

def write_manifest(sessions: list[Session]) -> None:
    """Write a reviewable session manifest."""
    CODE_DIR.mkdir(parents=True, exist_ok=True)

    manifest_file = CODE_DIR / "detected_sessions.tsv"

    with manifest_file.open("w", newline="", encoding="utf-8") as file:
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
                    "session_id": session.session,
                    "scanner_timestamp": session.timestamp,
                    "source_session_folder": str(
                        session.source_session_dir
                    ),
                    "scanner_series_folder": str(
                        session.scanner_series_dir
                    ),
                    "number_of_series_folders": count_series_folders(
                        session.scanner_series_dir
                    ),
                }
            )


def write_conversion_summary(rows: list[dict[str, str]]) -> None:
    """Write a cohort BIDS conversion summary."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    summary_file = LOG_DIR / "cohort_bids_conversion_summary.tsv"

    columns = [
        "participant_id",
        "session_id",
        "timestamp",
        "converted_series",
        "bids_series",
        "status",
        "note",
    ]

    with summary_file.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            delimiter="\t",
            fieldnames=columns,
        )
        writer.writeheader()
        writer.writerows(rows)

    print("\nConversion summary written to:")
    print(summary_file)


# =============================================================================
# Main
# =============================================================================

def main() -> None:
    """Run cohort DICOM conversion and BIDS construction."""
    if shutil.which("dcm2niix") is None:
        sys.exit(
            "ERROR: dcm2niix was not found in PATH.\n"
            "Install it with:\n"
            "brew install dcm2niix"
        )

    sessions = discover_sessions()
    write_manifest(sessions)
    create_root_bids_files(sessions)

    print(f"Detected sessions: {len(sessions)}")

    # Step 1: DICOM -> temporary NIfTI / JSON
    for session in sessions:
        convert_session(session)

    # Step 2: temporary NIfTI / JSON -> BIDS
    summary_rows: list[dict[str, str]] = []

    for session in sessions:
        try:
            summary_rows.append(create_bids_for_session(session))

        except FileExistsError as error:
            summary_rows.append(
                {
                    "participant_id": f"sub-{session.participant}",
                    "session_id": session.session,
                    "timestamp": session.timestamp,
                    "converted_series": "",
                    "bids_series": "",
                    "status": "STOPPED",
                    "note": str(error),
                }
            )

            print(f"\nERROR:\n{error}")
            print(
                "\nThe script will not overwrite existing BIDS data. "
                "Stop here and inspect the output."
            )
            break

        except Exception as error:
            summary_rows.append(
                {
                    "participant_id": f"sub-{session.participant}",
                    "session_id": session.session,
                    "timestamp": session.timestamp,
                    "converted_series": "",
                    "bids_series": "",
                    "status": "ERROR",
                    "note": str(error),
                }
            )

            print(
                f"\nWARNING: BIDS creation failed for "
                f"sub-{session.participant} {session.session}\n"
                f"{error}"
            )

    write_conversion_summary(summary_rows)

    print("\nFinished.")
    print(f"BIDS dataset: {BIDS_DIR}")
    print(f"Temporary conversion outputs: {TMP_ROOT}")


if __name__ == "__main__":
    main()