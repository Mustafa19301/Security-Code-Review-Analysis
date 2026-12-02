import csv
import json
import os
from pathlib import Path
from datetime import datetime, timezone


CSV_COLUMNS = [
    "review_id",
    "subject",
    "status",
    "created",
    "updated",
    "owner",
    "revision_id",
    "commit_id",
    "branch",
    "code_diff",
    "review_messages",
    "inline_review_comments",
    "patchset_level_comments",
    "files_changed",
    "insertions",
    "deletions",
]


def _serialize_json(value):
    """
    Convert lists and dictionaries into JSON strings for CSV cells.
    Leave ordinary strings and numeric values unchanged.
    """

    if value is None:
        return ""

    if isinstance(value, (list, dict)):
        return json.dumps(
            value,
            ensure_ascii=False
        )

    return value


def _write_csv_atomic(file_path, rows):
    """
    Write the dataset to a temporary file first, then replace
    the previous CSV. This helps protect existing output if writing fails.
    """

    temporary_path = file_path.with_suffix(".csv.tmp")

    with temporary_path.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as csv_file:

        writer = csv.DictWriter(
            csv_file,
            fieldnames=CSV_COLUMNS,
            extrasaction="ignore"
        )

        writer.writeheader()

        for row in rows:
            prepared_row = {}

            for column in CSV_COLUMNS:
                prepared_row[column] = _serialize_json(
                    row.get(column, "")
                )

            writer.writerow(prepared_row)

    os.replace(temporary_path, file_path)


def _write_json_atomic(file_path, data):
    """Write JSON metadata safely using a temporary file."""

    temporary_path = file_path.with_suffix(".json.tmp")

    with temporary_path.open("w", encoding="utf-8") as json_file:
        json.dump(
            data,
            json_file,
            indent=4,
            ensure_ascii=False
        )

    os.replace(temporary_path, file_path)


def _write_errors_atomic(file_path, errors):
    """Write the current collection errors to a log file."""

    temporary_path = file_path.with_suffix(".log.tmp")

    with temporary_path.open("w", encoding="utf-8") as log_file:

        if not errors:
            log_file.write("No collection errors recorded.\n")

        else:
            for error in errors:
                log_file.write(
                    str(error).rstrip() + "\n"
                )

    os.replace(temporary_path, file_path)


class DatasetWriter:
    """
    Manages the CSV dataset, collection metadata, and error log.

    The output directory is created automatically.
    """

    def __init__(self, output_directory):

        self.output_directory = Path(output_directory)

        self.output_directory.mkdir(
            parents=True,
            exist_ok=True
        )

        self.csv_path = (
            self.output_directory / "gerrit_dataset.csv"
        )

        self.metadata_path = (
            self.output_directory / "metadata.json"
        )

        self.errors_path = (
            self.output_directory / "errors.log"
        )

        self.rows = []
        self.errors = []

    def add_row(self, row):
        """Add one successfully extracted revision."""
        self.rows.append(row)

    def add_error(self, message):
        """Record a review-level or revision-level error."""

        timestamp = datetime.now(
            timezone.utc
        ).isoformat()

        self.errors.append(
            f"[{timestamp}] {message}"
        )

    def save(
        self,
        metadata,
        discovered_reviews=None,
        processed_reviews=None,
        successful_revisions=None,
        failed_revisions=None
    ):
        """
        Save all output files.

        This method can be called periodically during collection.
        """

        current_metadata = dict(metadata)

        current_metadata.update({
            "last_saved": datetime.now(
                timezone.utc
            ).isoformat(),

            "discovered_reviews": discovered_reviews,
            "processed_reviews": processed_reviews,

            "successful_revisions": (
                successful_revisions
                if successful_revisions is not None
                else len(self.rows)
            ),

            "failed_revisions": failed_revisions,
            "dataset_rows": len(self.rows),
            "errors_recorded": len(self.errors),

            "output_files": {
                "dataset": self.csv_path.name,
                "metadata": self.metadata_path.name,
                "errors": self.errors_path.name
            }
        })

        _write_csv_atomic(
            self.csv_path,
            self.rows
        )

        _write_json_atomic(
            self.metadata_path,
            current_metadata
        )

        _write_errors_atomic(
            self.errors_path,
            self.errors
        )

        return {
            "csv": str(self.csv_path),
            "metadata": str(self.metadata_path),
            "errors": str(self.errors_path),
            "rows_saved": len(self.rows),
            "errors_saved": len(self.errors)
        }