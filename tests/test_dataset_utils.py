from __future__ import annotations

import zipfile

import pytest

from dataset_utils import ensure_datasets


def test_extracts_only_expected_dataset(tmp_path):
    archive_path = tmp_path / "datasets.zip"
    datasets_dir = tmp_path / "datasets"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("datasets/a.csv", "id\n1\n")
        archive.writestr("datasets/ignored.csv", "secret\nvalue\n")

    result = ensure_datasets(
        archive_path,
        datasets_dir,
        expected_files=("a.csv",),
    )

    assert result == [datasets_dir / "a.csv"]
    assert (datasets_dir / "a.csv").read_text() == "id\n1\n"
    assert not (datasets_dir / "ignored.csv").exists()


def test_reports_missing_member(tmp_path):
    archive_path = tmp_path / "datasets.zip"
    with zipfile.ZipFile(archive_path, "w"):
        pass

    with pytest.raises(FileNotFoundError, match="datasets/missing.csv"):
        ensure_datasets(
            archive_path,
            tmp_path / "datasets",
            expected_files=("missing.csv",),
        )
