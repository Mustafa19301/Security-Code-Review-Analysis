import sys
import os
import json
import csv
import importlib.util
import importlib
from pathlib import Path

import pandas as pd
import streamlit as st

from components.ui import (
    inject_theme,
    sidebar_brand,
    page_header,
    section_heading,
    animated_metric_card,
)

inject_theme()
sidebar_brand()

COLLECTOR_DIR = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "data_collection"
    / "gerrit"
    / "program_collector"
)

MAIN_FILE = COLLECTOR_DIR / "main.py"

if str(COLLECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(COLLECTOR_DIR))

def render_progress(progress_placeholder, percentage, message, status="running"):

    colors = {
        "running": "#3b82f6",
        "success": "#22c55e",
        "failed": "#ef4444",
    }

    color = colors.get(status, "#3b82f6")
    percentage = max(0, min(100, int(percentage)))

    progress_placeholder.markdown(
        f"""
        <div style="width: 100%; margin: 0; padding: 0;">
            <div style="
                width: 100%;
                height: 8px;
                background: #263445;
                border-radius: 999px;
                overflow: hidden;
                margin: 0;
            ">
                <div style="
                    width: {percentage}%;
                    height: 8px;
                    background: {color};
                    border-radius: 999px;
                    transition: width 0.25s ease;
                "></div>
            </div>
            <p style="
                margin: 8px 0 0 0;
                padding: 0;
                color: #94a3b8;
                font-size: 13px;
            ">{message}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

def load_collector_module():

    if not MAIN_FILE.exists():
        raise FileNotFoundError(
            f"Collector entry point not found: {MAIN_FILE}"
        )

    module_name = "gerrit_program_collector_main"

    sys.modules.pop(module_name, None)
    importlib.invalidate_caches()

    spec = importlib.util.spec_from_file_location(
        module_name,
        MAIN_FILE,
    )

    if spec is None or spec.loader is None:
        raise ImportError(
            "Could not load the Gerrit collector module."
        )

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module

    try:
        spec.loader.exec_module(module)

    except Exception:
        sys.modules.pop(module_name, None)
        raise

    required_functions = (
        "validate_connections",
        "run_collection",
    )

    missing_functions = [
        name
        for name in required_functions
        if not callable(getattr(module, name, None))
    ]

    if missing_functions:
        raise ImportError(
            "The collector module is missing: "
            + ", ".join(missing_functions)
            + f". Loaded file: {MAIN_FILE}"
        )

    return module

def safe_display(value, fallback="Not available"):

    if value is None:
        return fallback

    if isinstance(value, float) and pd.isna(value):
        return fallback

    value = str(value).strip()

    return value if value else fallback


def get_result_value(result, key, default=0):

    value = result.get(key, default)

    return default if value is None else value


def get_csv_path(result):

    direct_path = result.get("csv_path")

    if direct_path:
        return Path(direct_path)

    output_paths = result.get("output_paths", {})

    if isinstance(output_paths, dict):

        for key in (
            "csv",
            "csv_path",
            "csv_file",
            "dataset",
        ):

            if output_paths.get(key):
                return Path(output_paths[key])

    return None


def parse_json_cell(value):

    if value is None:
        return []

    if isinstance(value, float) and pd.isna(value):
        return []

    if isinstance(value, (list, dict)):
        return value

    if not isinstance(value, str) or not value.strip():
        return []

    try:
        return json.loads(value)

    except (json.JSONDecodeError, TypeError):
        return value


def get_file_count(value):

    parsed = parse_json_cell(value)

    if isinstance(parsed, (list, dict)):
        return len(parsed)

    return 0


def display_comment_data(value):

    parsed = parse_json_cell(value)

    if not parsed:
        st.caption(
            "No comments were recorded for this revision."
        )
        return

    if isinstance(parsed, dict):
        parsed = [parsed]

    if not isinstance(parsed, list):
        st.write(parsed)
        return

    for index, comment in enumerate(parsed, start=1):

        if not isinstance(comment, dict):
            st.write(comment)
            continue

        author = comment.get("author", {})

        if isinstance(author, dict):
            author_name = (
                author.get("name")
                or author.get("username")
                or "Unknown reviewer"
            )
        else:
            author_name = author or "Unknown reviewer"

        message = (
            comment.get("message")
            or comment.get("comment")
            or comment.get("text")
            or "No comment text available."
        )

        file_path = (
            comment.get("file_path")
            or comment.get("path")
        )

        line = comment.get("line")

        heading = f"Comment {index} · {author_name}"

        if file_path:
            heading += f" · {file_path}"

        if line:
            heading += f" · Line {line}"

        with st.container(border=True):
            st.markdown(f"**{heading}**")
            st.write(message)


def get_row_value(row, column, fallback=""):

    if column not in row.index:
        return fallback

    value = row[column]

    if isinstance(value, float) and pd.isna(value):
        return fallback

    return value


def get_dataset_row_count(csv_path):
    """
    Count the number of data rows in a CSV file.

    Supports large fields such as code diffs that can exceed
    Python's default CSV field-size limit.
    """

    if not os.path.exists(csv_path):
        return 0

    csv.field_size_limit(10 * 1024 * 1024)

    with open(
        csv_path,
        "r",
        newline="",
        encoding="utf-8"
    ) as csv_file:

        row_count = sum(
            1 for _ in csv.reader(csv_file)
        ) - 1

    return max(row_count, 0)

page_header(
    "RESEARCH WORKFLOW",
    "Gerrit Dataset Collector",
    "Collect public Gerrit code reviews, retrieve revision history "
    "and review comments, and generate a structured CSV dataset "
    "for software engineering research.",
)

section_heading(
    "Collection configuration",
    "Connect to a public Gerrit project and configure the dataset collection.",
)

with st.form("gerrit_collection_form"):

    st.markdown("**Gerrit connection**")

    server_url = st.text_input(
        "Gerrit server URL",
        value="https://review.couchbase.org",
        help="The public Gerrit server hosting the project.",
    )

    project_name = st.text_input(
        "Gerrit project name",
        value="couchbase-java-client",
        help="Enter the exact Gerrit project identifier.",
    )

    clone_url = st.text_input(
        "Public Git clone URL",
        value="https://github.com/couchbase/couchbase-java-client.git",
        help=(
            "The Git repository used to retrieve commit revisions "
            "and extract code diffs."
        ),
    )

    with st.expander("Collection options"):

        review_limit = st.number_input(
            "Maximum number of reviews",
            min_value=0,
            value=0,
            step=1,
            help="Enter 0 to collect all discovered reviews.",
        )

        st.caption(
            "Use a small number such as 5 or 10 for testing. "
            "Use 0 for the complete project."
        )

    submitted = st.form_submit_button(
        "Start collection",
        type="primary",
        use_container_width=True,
    )

if submitted:

    st.session_state.pop(
        "gerrit_collection_result",
        None,
    )

    st.session_state.pop(
        "gerrit_selected_revision",
        None,
    )

    if not server_url.strip():

        st.error("Please provide a Gerrit server URL.")

    elif not project_name.strip():

        st.error("Please provide a Gerrit project name.")

    elif not clone_url.strip():

        st.error("Please provide a public Git clone URL.")

    else:

        st.markdown("---")
        st.markdown("**Connection and collection progress**")

        # One placeholder: updates replace the same element.
        progress_placeholder = st.empty()

        render_progress(
            progress_placeholder,
            0,
            "Checking Gerrit and Git connections...",
            "running",
        )

        try:

            collector = load_collector_module()

            def update_progress(stage, message, stats=None):

                stats = stats or {}

                percentage = 0
                status = "running"

                if stage == "validating_gerrit":
                    percentage = 10

                elif stage == "validating_git":
                    percentage = 30

                elif stage == "validation_success":
                    percentage = 40

                elif stage == "validation_failed":
                    percentage = 100
                    status = "failed"

                elif stage == "connecting":
                    percentage = 45

                elif stage == "discovering":
                    percentage = 50

                elif stage == "preparing":
                    percentage = 55

                elif stage == "preparing_git":
                    percentage = 60

                elif stage == "collecting":

                    processed = stats.get(
                        "processed_reviews",
                        0,
                    )

                    selected = stats.get(
                        "selected_reviews",
                        0,
                    )

                    if selected > 0:

                        percentage = min(
                            99,
                            60 + int(
                                (processed / selected) * 39
                            ),
                        )

                    else:
                        percentage = 60

                elif stage == "completed":

                    percentage = 100
                    status = "success"

                elif stage == "completed_with_errors":

                    percentage = 100
                    status = "success"

                elif stage in ("failed", "interrupted"):

                    percentage = 100
                    status = "failed"

                render_progress(
                    progress_placeholder,
                    percentage,
                    message,
                    status,
                )

            validation = collector.validate_connections(
                server_url=server_url.strip(),
                project_name=project_name.strip(),
                clone_url=clone_url.strip(),
                progress_callback=update_progress,
            )

            if not isinstance(validation, dict):

                raise RuntimeError(
                    "The collector returned an invalid "
                    "connection-validation response."
                )

            if not validation.get("valid"):

                error_message = validation.get(
                    "message",
                    "Please check your Gerrit and Git connection details.",
                )

                render_progress(
                    progress_placeholder,
                    100,
                    "Connection validation failed. Collection was not started.",
                    "failed",
                )

                st.error(error_message)

            else:

                render_progress(
                    progress_placeholder,
                    40,
                    "Connections verified. Collecting dataset...",
                    "running",
                )

                result = collector.run_collection(
                    server_url=server_url.strip(),
                    project_name=project_name.strip(),
                    clone_url=clone_url.strip(),
                    review_limit=(
                        int(review_limit)
                        if int(review_limit) > 0
                        else None
                    ),
                    progress_callback=update_progress,
                )

                if not isinstance(result, dict):

                    raise RuntimeError(
                        "The collector returned an invalid collection result."
                    )

                st.session_state.gerrit_collection_result = result

                final_status = result.get(
                    "collection_status",
                    "failed",
                )

                if final_status in (
                    "completed",
                    "completed_with_errors",
                ):

                    render_progress(
                        progress_placeholder,
                        100,
                        "Dataset collection finished.",
                        "success",
                    )

                else:

                    render_progress(
                        progress_placeholder,
                        100,
                        "Dataset collection did not complete successfully.",
                        "failed",
                    )

        except Exception as error:

            render_progress(
                progress_placeholder,
                100,
                "Connection or collection failed.",
                "failed",
            )

            st.error(str(error))

result = st.session_state.get(
    "gerrit_collection_result"
)

if result:

    st.divider()

    section_heading(
        "Collection results",
        "Summary of the reviews, revisions, and comments retrieved.",
    )

    status = result.get(
        "collection_status",
        "unknown",
    )

    discovered = get_result_value(
        result,
        "discovered_reviews",
    )

    processed = get_result_value(
        result,
        "processed_reviews",
    )

    successful_revisions = get_result_value(
        result,
        "successful_revisions",
    )

    failed_revisions = get_result_value(
        result,
        "failed_revisions",
    )

    inline_comments = get_result_value(
        result,
        "total_inline_comments",
    )

    patchset_comments = get_result_value(
        result,
        "total_patchset_comments",
    )

    successful_comment_calls = get_result_value(
        result,
        "successful_comment_requests",
    )

    failed_comment_calls = get_result_value(
        result,
        "failed_comment_requests",
    )

    project = safe_display(
        result.get("project_name"),
        "Unknown project",
    )

    run_id = safe_display(
        result.get("run_id"),
        "Unknown run",
    )

    st.markdown(
        f"**Project:** `{project}`  |  "
        f"**Run ID:** `{run_id}`"
    )

    csv_path = get_csv_path(result)

    csv_exists = (
        csv_path is not None
        and csv_path.exists()
    )

    dataset_rows = (
        get_dataset_row_count(csv_path)
        if csv_exists
        else 0
    )

    if status == "completed":

        st.success(
            "Collection completed successfully. "
            "The dataset is ready for inspection and download."
        )

    elif status == "completed_with_errors":

        if csv_exists and dataset_rows > 0:

            st.warning(
                "Dataset generated successfully, but some collection "
                "operations reported errors. The available records "
                "have been saved."
            )

        else:

            st.warning(
                "Collection finished with errors. "
                "Review the available results before using the dataset."
            )

    elif status == "interrupted":

        if csv_exists and dataset_rows > 0:

            st.warning(
                "Collection was interrupted, but previously saved "
                "dataset records are available."
            )

        else:

            st.warning(
                "Collection was interrupted before a usable dataset "
                "could be generated."
            )

    elif status == "failed":

        if csv_exists and dataset_rows > 0:

            st.warning(
                "The collector reported an error, but a dataset "
                "was successfully saved. The available records "
                "can still be inspected and downloaded."
            )

        else:

            st.error(
                "The collection failed before a usable dataset "
                "could be generated."
            )

    else:

        st.info(
            f"Collection status: {status}"
        )

    if result.get("error"):

        with st.expander("Collection warning details"):

            st.write(result["error"])

    metric_columns = st.columns(4)

    main_metrics = [
        (
            "Reviews discovered",
            discovered,
            "Available in the Gerrit project",
        ),
        (
            "Reviews processed",
            processed,
            "Reviews examined",
        ),
        (
            "Successful revisions",
            successful_revisions,
            "Revisions extracted",
        ),
        (
            "Failed revisions",
            failed_revisions,
            "Revisions not extracted",
        ),
    ]

    for column, (label, value, note) in zip(
        metric_columns,
        main_metrics,
    ):

        with column:

            animated_metric_card(
                label,
                value,
                note=note,
                duration=1000,
            )

    comment_columns = st.columns(4)

    comment_metrics = [
        (
            "Inline comments",
            inline_comments,
            "Comments attached to code",
        ),
        (
            "Patch-set comments",
            patchset_comments,
            "General patch-set feedback",
        ),
        (
            "Successful comment calls",
            successful_comment_calls,
            "Comment requests completed",
        ),
        (
            "Failed comment calls",
            failed_comment_calls,
            "Comment requests that failed",
        ),
    ]

    for column, (label, value, note) in zip(
        comment_columns,
        comment_metrics,
    ):

        with column:

            animated_metric_card(
                label,
                value,
                note=note,
                duration=1000,
            )

    st.divider()

    section_heading(
        "Generated dataset",
        "Download the consolidated CSV containing one record per revision.",
    )

    if csv_exists:

        file_size_mb = (
            csv_path.stat().st_size / (1024 * 1024)
        )

        download_columns = st.columns([3, 1])

        with download_columns[0]:

            st.markdown(
                f"**{csv_path.name}**"
            )

            st.caption(
                f"{dataset_rows:,} dataset records · "
                f"{file_size_mb:.2f} MB"
            )

        with download_columns[1]:

            with open(csv_path, "rb") as csv_file:

                st.download_button(
                    "Download CSV",
                    data=csv_file,
                    file_name=csv_path.name,
                    mime="text/csv",
                    type="primary",
                    use_container_width=True,
                )

    else:

        st.warning(
            "The CSV file could not be located for this collection."
        )

    if csv_exists:

        st.divider()

        section_heading(
            "Dataset preview",
            "Inspect a sample of the collected revision records.",
        )

        try:

            dataset = pd.read_csv(csv_path)

            if dataset.empty:

                st.info(
                    "The generated dataset does not contain any records."
                )

            else:

                preview_columns = [
                    column
                    for column in [
                        "review_id",
                        "subject",
                        "status",
                        "revision_id",
                        "branch",
                        "files_changed",
                        "insertions",
                        "deletions",
                    ]
                    if column in dataset.columns
                ]

                st.caption(
                    f"Showing the first {min(10, len(dataset)):,} "
                    f"of {len(dataset):,} records."
                )

                st.dataframe(
                    dataset[preview_columns].head(10),
                    use_container_width=True,
                    hide_index=True,
                )

                st.markdown("**Inspect an individual revision**")

                selection_labels = []

                for _, row in dataset.iterrows():

                    review_id = safe_display(
                        get_row_value(row, "review_id"),
                        "Unknown",
                    )

                    subject = safe_display(
                        get_row_value(row, "subject"),
                        "No subject",
                    )

                    revision_id = safe_display(
                        get_row_value(row, "revision_id"),
                        "Unknown revision",
                    )

                    selection_labels.append(
                        f"Review {review_id} · {subject} · "
                        f"{revision_id[:12]}"
                    )

                selected_index = st.selectbox(
                    "Select a revision",
                    options=list(range(len(dataset))),
                    format_func=lambda index: selection_labels[index],
                    key="gerrit_selected_revision",
                )

                selected_row = dataset.iloc[selected_index]

                st.markdown("##### Revision information")

                revision_columns = st.columns(3)

                with revision_columns[0]:

                    st.caption("Review ID")

                    st.write(
                        safe_display(
                            get_row_value(
                                selected_row,
                                "review_id",
                            )
                        )
                    )

                with revision_columns[1]:

                    st.caption("Status")

                    st.write(
                        safe_display(
                            get_row_value(
                                selected_row,
                                "status",
                            )
                        )
                    )

                with revision_columns[2]:

                    st.caption("Branch")

                    st.write(
                        safe_display(
                            get_row_value(
                                selected_row,
                                "branch",
                            )
                        )
                    )

                st.markdown("##### Code changes")

                files_count = get_file_count(
                    get_row_value(
                        selected_row,
                        "files_changed",
                    )
                )

                change_columns = st.columns(3)

                with change_columns[0]:

                    st.metric(
                        "Files changed",
                        f"{files_count:,}",
                    )

                with change_columns[1]:

                    st.metric(
                        "Insertions",
                        safe_display(
                            get_row_value(
                                selected_row,
                                "insertions",
                            ),
                            "0",
                        ),
                    )

                with change_columns[2]:

                    st.metric(
                        "Deletions",
                        safe_display(
                            get_row_value(
                                selected_row,
                                "deletions",
                            ),
                            "0",
                        ),
                    )

                diff_text = get_row_value(
                    selected_row,
                    "code_diff",
                    "",
                )

                with st.expander("Inspect code diff"):

                    if diff_text:

                        st.code(
                            str(diff_text),
                            language="diff",
                            line_numbers=True,
                        )

                    else:

                        st.caption(
                            "No code diff is available for this revision."
                        )

                with st.expander("Inspect inline review comments"):

                    display_comment_data(
                        get_row_value(
                            selected_row,
                            "inline_review_comments",
                        )
                    )

                with st.expander("Inspect patch-set comments"):

                    display_comment_data(
                        get_row_value(
                            selected_row,
                            "patchset_level_comments",
                        )
                    )

        except Exception as error:

            st.error(
                f"Unable to load the dataset preview: {error}"
            )

st.caption(
    "CodeReview Sentinel · Gerrit Dataset Collection"
)