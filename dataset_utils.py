from __future__ import annotations

import zipfile
from pathlib import Path

EXPECTED_DATASETS = (
    "customer_service_interactions.csv",
    "customer_table.csv",
    "liability_table.csv",
    "payment_history.csv",
    "product_table.csv",
    "product_usage.csv",
    "transaction_history.csv",
)


def ensure_datasets(
    archive_path: Path,
    datasets_dir: Path,
    expected_files: tuple[str, ...] = EXPECTED_DATASETS,
) -> list[Path]:
    """Extract only the expected CSV files when the dataset directory is incomplete."""
    datasets_dir.mkdir(parents=True, exist_ok=True)
    expected_paths = [datasets_dir / name for name in expected_files]
    missing = [path for path in expected_paths if not path.is_file()]
    if not missing:
        return expected_paths

    if not archive_path.is_file():
        missing_names = ", ".join(path.name for path in missing)
        raise FileNotFoundError(
            f"Missing datasets ({missing_names}) and archive not found: {archive_path}"
        )

    with zipfile.ZipFile(archive_path) as archive:
        members = set(archive.namelist())
        for output_path in missing:
            member_name = f"datasets/{output_path.name}"
            if member_name not in members:
                raise FileNotFoundError(
                    f"Dataset '{member_name}' not found in {archive_path}"
                )
            with archive.open(member_name) as source, output_path.open("wb") as target:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)

    return expected_paths
