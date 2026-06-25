#!/usr/bin/env python3
"""
Create a readable inventory of temporary dcm2niix outputs.

This does not change data. It reads JSON sidecars and reports the metadata
needed to create a correct BIDS mapping.
"""

from __future__ import annotations

import json
from pathlib import Path


PROJECT_ROOT = Path.home() / "OnDevice" / "Preprocessing" / "Romania3T_BIDS_Project"
TMP_DIR = PROJECT_ROOT / "tmp_dcm2niix" / "PAZ004"
REPORT_FILE = PROJECT_ROOT / "logs" / "PAZ004_conversion_inventory.tsv"

FIELDS = [
    "SeriesDescription",
    "ProtocolName",
    "MagneticFieldStrength",
    "Manufacturer",
    "ManufacturersModelName",
    "Modality",
    "ImageType",
    "RepetitionTime",
    "EchoTime",
    "EchoTime1",
    "EchoTime2",
    "InversionTime",
    "FlipAngle",
    "PhaseEncodingDirection",
    "TotalReadoutTime",
    "SliceTiming",
]


def stringify(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "|".join(map(str, value))
    return str(value)


def main() -> None:
    if not TMP_DIR.is_dir():
        raise SystemExit(f"Temporary output folder not found:\n{TMP_DIR}")

    json_files = sorted(TMP_DIR.glob("*.json"))

    if not json_files:
        raise SystemExit(f"No JSON sidecars found in:\n{TMP_DIR}")

    rows: list[dict[str, str]] = []

    for json_file in json_files:
        try:
            metadata = json.loads(json_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"Skipping invalid JSON: {json_file.name} ({exc})")
            continue

        stem = json_file.name.removesuffix(".json")
        nii_gz = TMP_DIR / f"{stem}.nii.gz"
        nii = TMP_DIR / f"{stem}.nii"
        bval = TMP_DIR / f"{stem}.bval"
        bvec = TMP_DIR / f"{stem}.bvec"

        row = {
            "basename": stem,
            "has_nifti": str(nii_gz.exists() or nii.exists()),
            "has_bval": str(bval.exists()),
            "has_bvec": str(bvec.exists()),
        }

        for field in FIELDS:
            row[field] = stringify(metadata.get(field))

        rows.append(row)

    columns = ["basename", "has_nifti", "has_bval", "has_bvec", *FIELDS]

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)

    with REPORT_FILE.open("w", encoding="utf-8") as file:
        file.write("\t".join(columns) + "\n")

        for row in rows:
            file.write(
                "\t".join(
                    row.get(column, "").replace("\t", " ").replace("\n", " ")
                    for column in columns
                )
                + "\n"
            )

    print(f"Created inventory report:\n{REPORT_FILE}\n")

    for row in rows:
        print("=" * 80)
        print(f"FILE: {row['basename']}")
        print(f"NIfTI: {row['has_nifti']} | bval: {row['has_bval']} | bvec: {row['has_bvec']}")

        for field in FIELDS:
            if row[field]:
                print(f"{field}: {row[field]}")


if __name__ == "__main__":
    main()