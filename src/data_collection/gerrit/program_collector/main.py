import re
import subprocess
from pathlib import Path
from datetime import datetime, timezone

from gerrit_api import GerritAPI, GerritAPIError
from git_collector import GitCollector, GitCollectorError
from dataset_writer import DatasetWriter


SAVE_AFTER_EACH_REVIEW = True


def get_account_name(account):

    if not isinstance(account, dict):
        return "Unknown"

    return account.get(
        "name",
        account.get("username", "Unknown")
    )


def get_commit_id(revision_id, revision):

    commit = revision.get("commit", {})

    if isinstance(commit, dict):
        return commit.get("commit", revision_id)

    return revision_id


def get_output_directory(project_name, run_id=None):
    """
    Create a unique output directory for each collection run.
    Previous collection results are not overwritten.
    """

    safe_project_name = re.sub(
        r"[^a-zA-Z0-9._-]+",
        "_",
        project_name
    )

    base_directory = Path(__file__).resolve().parent

    if run_id is None:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    return (
        base_directory
        / "output"
        / safe_project_name
        / run_id
    )


def notify_progress(progress_callback, stage, message, stats=None):
    """
    Notify the calling interface about collection progress.

    Callback format:
        progress_callback(stage, message, stats)
    """

    if progress_callback is None:
        return

    try:
        progress_callback(
            stage,
            message,
            stats or {}
        )
    except Exception as error:
        # A display/progress callback must never stop collection.
        print(f"[PROGRESS CALLBACK WARNING] {error}")


def validate_connections(
    server_url,
    project_name,
    clone_url,
    progress_callback=None
):
    """
    Validate the Gerrit server, project, and public Git repository
    before starting a dataset collection.

    Returns:
        {
            "valid": True or False,
            "stage": validation stage,
            "message": result message
        }
    """

    server_url = (server_url or "").strip()
    project_name = (project_name or "").strip()
    clone_url = (clone_url or "").strip()

    api = None

    try:
        if not server_url:
            raise ValueError("A Gerrit server URL is required.")

        if not project_name:
            raise ValueError("A Gerrit project name is required.")

        if not clone_url:
            raise ValueError("A public Git clone URL is required.")

        notify_progress(
            progress_callback,
            "validating_gerrit",
            "Checking the Gerrit server and project connection...",
            {}
        )

        api = GerritAPI(server_url)

        project = api.get_project(project_name)

        if not isinstance(project, dict):
            raise GerritAPIError(
                "The Gerrit server did not return valid project information."
            )

        notify_progress(
            progress_callback,
            "validating_git",
            "Gerrit connection successful. Checking the public Git repository...",
            {}
        )

        git_result = subprocess.run(
            [
                "git",
                "ls-remote",
                clone_url
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False
        )

        if git_result.returncode != 0:

            error_message = (
                git_result.stderr.strip()
                or git_result.stdout.strip()
                or "Git could not access the supplied repository."
            )

            raise GitCollectorError(
                "Unable to access the public Git repository. "
                "Please check the clone URL and make sure it points "
                "to an accessible Git repository. "
                f"Git reported: {error_message}"
            )

        message = (
            f"Connection checks passed. Gerrit project "
            f"'{project.get('name', project_name)}' and the "
            "public Git repository are accessible."
        )

        notify_progress(
            progress_callback,
            "validation_success",
            message,
            {}
        )

        return {
            "valid": True,
            "stage": "completed",
            "message": message
        }

    except (
        ValueError,
        GerritAPIError,
        GitCollectorError,
        subprocess.TimeoutExpired,
        FileNotFoundError,
        OSError
    ) as error:

        if isinstance(error, subprocess.TimeoutExpired):
            message = (
                "The Git repository check timed out after 30 seconds. "
                "Please check the clone URL and try again."
            )

        elif isinstance(error, FileNotFoundError):
            message = (
                "Git could not be found on this computer. "
                "Please install Git and try again."
            )

        else:
            message = str(error)

        notify_progress(
            progress_callback,
            "validation_failed",
            message,
            {}
        )

        return {
            "valid": False,
            "stage": "failed",
            "message": message
        }

    finally:
        if api:
            api.close()


def display_review_summary(details):

    print(f"\nReview ID:       {details.get('_number', 'Unknown')}")
    print(f"Subject:         {details.get('subject', 'No subject')}")
    print(f"Status:          {details.get('status', 'Unknown')}")
    print(f"Branch:          {details.get('branch', 'Unknown')}")
    print(f"Created:         {details.get('created', 'Unknown')}")
    print(f"Updated:         {details.get('updated', 'Unknown')}")
    print(f"Owner:           {get_account_name(details.get('owner'))}")

    revisions = details.get("revisions", {})
    messages = details.get("messages", [])

    print(f"\nPatch sets found: {len(revisions)}")
    print(f"Review messages:  {len(messages)}")


def display_gerrit_fetch_information(revision):

    fetch_information = revision.get("fetch", {})

    print("\nGERRIT FETCH INFORMATION")
    print("-" * 60)

    if not fetch_information:
        print("No Gerrit fetch information was returned.")
        return

    for method, information in fetch_information.items():

        print(f"\nFetch method: {method}")

        if not isinstance(information, dict):
            print(f"Information: {information}")
            continue

        print(f"URL: {information.get('url', 'Not provided')}")
        print(f"Ref: {information.get('ref', 'Not provided')}")

        print(
            f"Commands: "
            f"{information.get('commands', 'Not provided')}"
        )


def get_revision_comments(
    comments_by_path,
    revision_id,
    revision
):
    """
    Select comments belonging to one specific patch-set revision.

    Commit ID is used as the primary matching field.
    Patch-set number is used as a fallback when a comment
    does not contain a commit ID.

    Returns:
    - File-level inline comments
    - Patch-set-level comments
    """

    commit_id = get_commit_id(
        revision_id,
        revision
    )

    patch_set = revision.get("_number")

    inline_comments = []
    patchset_comments = []

    for file_path, comments in comments_by_path.items():

        if not isinstance(comments, list):
            continue

        for comment in comments:

            if not isinstance(comment, dict):
                continue

            comment_commit_id = comment.get("commit_id")
            comment_patch_set = comment.get("patch_set")

            if comment_commit_id:

                if str(comment_commit_id) != str(commit_id):
                    continue

            elif comment_patch_set is not None:

                if str(comment_patch_set) != str(patch_set):
                    continue

            else:
                continue

            prepared_comment = dict(comment)

            prepared_comment["file_path"] = (
                None
                if file_path == "/PATCHSET_LEVEL"
                else file_path
            )

            if file_path == "/PATCHSET_LEVEL":

                prepared_comment["comment_type"] = "patchset_level"
                patchset_comments.append(prepared_comment)

            else:

                prepared_comment["comment_type"] = "inline"
                inline_comments.append(prepared_comment)

    return inline_comments, patchset_comments


def build_dataset_row(
    details,
    revision_id,
    revision,
    result,
    inline_comments,
    patchset_comments
):
    """
    Convert one successfully extracted patch-set revision
    into a CSV dataset row.
    """

    commit_id = get_commit_id(
        revision_id,
        revision
    )

    owner = get_account_name(
        details.get("owner")
    )

    messages = details.get(
        "messages",
        []
    )

    files_changed = result.get(
        "files_changed",
        []
    )

    return {
        "review_id": details.get("_number", ""),
        "subject": details.get("subject", ""),
        "status": details.get("status", ""),
        "created": details.get("created", ""),
        "updated": details.get("updated", ""),
        "owner": owner,

        "revision_id": revision_id,
        "commit_id": commit_id,
        "branch": details.get("branch", ""),

        "code_diff": result.get("code_diff", ""),

        "review_messages": messages,

        "inline_review_comments": inline_comments,
        "patchset_level_comments": patchset_comments,

        "files_changed": files_changed,

        "insertions": result.get("insertions", 0),
        "deletions": result.get("deletions", 0)
    }


def display_collection_summary(
    project_name,
    discovered_reviews,
    processed_reviews,
    successful_details,
    failed_details,
    total_revisions,
    successful_revisions,
    failed_revisions,
    total_files_changed,
    total_insertions,
    total_deletions,
    total_inline_comments,
    total_patchset_comments,
    successful_comment_requests,
    failed_comment_requests,
    output_paths
):

    print("\n" + "=" * 65)
    print("COLLECTION RESULTS")
    print("=" * 65)

    print(f"\nProject:                  {project_name}")
    print(f"Reviews discovered:       {discovered_reviews}")
    print(f"Reviews processed:        {processed_reviews}")

    print(f"\nSuccessful details:       {successful_details}")
    print(f"Failed details:           {failed_details}")

    print(f"\nRevisions inspected:      {total_revisions}")
    print(f"Successful extractions:   {successful_revisions}")
    print(f"Failed extractions:       {failed_revisions}")

    print(f"\nInline comments:          {total_inline_comments}")
    print(f"Patch-set comments:       {total_patchset_comments}")

    print(f"Successful comment calls: {successful_comment_requests}")
    print(f"Failed comment calls:     {failed_comment_requests}")

    print(f"\nTotal file changes:       {total_files_changed}")
    print(f"Total insertions:         {total_insertions}")
    print(f"Total deletions:          {total_deletions}")

    print("\nOUTPUT FILES")
    print("-" * 65)

    for file_type, file_path in output_paths.items():
        print(f"{file_type}: {file_path}")

    print("\n" + "=" * 65)

def run_collection(
    server_url,
    project_name,
    clone_url,
    output_directory=None,
    review_limit=None,
    progress_callback=None
):
    """
    Run a Gerrit collection without interactive input() prompts.

    Parameters:
        server_url:
            Gerrit server URL.

        project_name:
            Exact Gerrit project identifier.

        clone_url:
            Public Git clone URL.

        output_directory:
            Optional custom output directory.
            A unique timestamped directory is used by default.

        review_limit:
            Maximum number of reviews to process.
            None or 0 means collect all discovered reviews.

        progress_callback:
            Optional callback with this format:
                callback(stage, message, stats)

    Returns:
        A dictionary containing the collection status,
        output paths, and collection statistics.
    """

    server_url = (server_url or "").strip()
    project_name = (project_name or "").strip()
    clone_url = (clone_url or "").strip()

    if not server_url:
        raise ValueError("A Gerrit server URL is required.")

    if not project_name:
        raise ValueError("A Gerrit project name is required.")

    if not clone_url:
        raise ValueError("A public Git clone URL is required.")

    if review_limit is not None:
        review_limit = int(review_limit)

        if review_limit < 0:
            raise ValueError(
                "The review limit cannot be negative."
            )

        if review_limit == 0:
            review_limit = None

    collection_started = datetime.now(
        timezone.utc
    ).isoformat()

    run_id = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    if output_directory is None:
        output_directory = get_output_directory(
            project_name,
            run_id
        )
    else:
        output_directory = Path(output_directory)

    api = None
    git_collector = None
    dataset_writer = None

    # Review counters
    processed_reviews = 0
    successful_details = 0
    failed_details = 0

    # Revision counters
    total_revisions = 0
    successful_revisions = 0
    failed_revisions = 0

    # Comment counters
    total_inline_comments = 0
    total_patchset_comments = 0

    successful_comment_requests = 0
    failed_comment_requests = 0

    # Git statistics
    total_insertions = 0
    total_deletions = 0
    total_files_changed = 0

    project = {}
    discovered_reviews = 0
    selected_reviews = 0

    output_paths = {}

    metadata = {
        "collector": "General Gerrit Public Repository Collector",
        "collection_started": collection_started,
        "gerrit_server_url": server_url,
        "project_name": project_name,
        "git_clone_url": clone_url,
        "collection_status": "running",
        "review_limit": review_limit,
        "comment_collection_enabled": True,
        "run_id": run_id
    }

    def get_stats():

        return {
            "discovered_reviews": discovered_reviews,
            "selected_reviews": selected_reviews,
            "processed_reviews": processed_reviews,
            "successful_details": successful_details,
            "failed_details": failed_details,
            "total_revisions": total_revisions,
            "successful_revisions": successful_revisions,
            "failed_revisions": failed_revisions,
            "total_inline_comments": total_inline_comments,
            "total_patchset_comments": total_patchset_comments,
            "successful_comment_requests": successful_comment_requests,
            "failed_comment_requests": failed_comment_requests,
            "total_files_changed": total_files_changed,
            "total_insertions": total_insertions,
            "total_deletions": total_deletions
        }

    def save_current_progress():

        if dataset_writer is None:
            return

        dataset_writer.save(
            metadata,
            discovered_reviews=discovered_reviews,
            processed_reviews=processed_reviews,
            successful_revisions=successful_revisions,
            failed_revisions=failed_revisions
        )

    def build_summary(status, error=None):

        csv_path = output_paths.get("csv")

        if csv_path is None and dataset_writer is not None:
            csv_path = dataset_writer.csv_path

        summary = {
            "collection_status": status,
            "error": str(error) if error else None,
            "project_name": project_name,
            "gerrit_server_url": server_url,
            "git_clone_url": clone_url,
            "run_id": run_id,
            "output_directory": str(output_directory),
            "csv_path": str(csv_path) if csv_path else None,
            "output_paths": {
                key: str(value)
                for key, value in output_paths.items()
            },
            "review_limit": review_limit,
            "collection_started": collection_started,
            "collection_completed": metadata.get(
                "collection_completed"
            )
        }

        summary.update(get_stats())

        return summary

    try:

        notify_progress(
            progress_callback,
            "connecting",
            "Connecting to the Gerrit server and checking the project.",
            get_stats()
        )

        print("\n" + "-" * 65)
        print("STAGE 1: CONNECTING TO GERRIT")
        print("-" * 65)

        api = GerritAPI(server_url)

        print(f"Server URL: {api.base_url}")
        print("Checking project availability...\n")

        project = api.get_project(project_name)

        print("=" * 65)
        print("CONNECTION SUCCESSFUL")
        print("=" * 65)

        print(f"\nGerrit Server:  {api.base_url}")
        print(f"Project Name:   {project.get('name', project_name)}")
        print(f"Project State:  {project.get('state', 'Unknown')}")
        print(f"Project Parent: {project.get('parent', 'Unknown')}")

        metadata["project_state"] = project.get(
            "state",
            "Unknown"
        )

        metadata["project_parent"] = project.get(
            "parent",
            "Unknown"
        )

        notify_progress(
            progress_callback,
            "discovering",
            "Discovering publicly accessible reviews. This may take a moment.",
            get_stats()
        )

        print("\n" + "-" * 65)
        print("STAGE 2: DISCOVERING REVIEWS")
        print("-" * 65)

        changes = api.list_project_changes(
            project_name,
            limit=review_limit
        )

        discovered_reviews = len(changes)

        print(
            f"\nTotal publicly accessible reviews discovered: "
            f"{discovered_reviews}"
        )

        if review_limit is None:
            selected_changes = changes
        else:
            selected_changes = changes[:review_limit]

        selected_reviews = len(selected_changes)

        metadata["discovered_reviews"] = discovered_reviews
        metadata["selected_reviews"] = selected_reviews

        print(
            f"Reviews selected for processing: "
            f"{selected_reviews}"
        )

        notify_progress(
            progress_callback,
            "preparing",
            "Preparing a new output folder for this collection.",
            get_stats()
        )

        print("\n" + "-" * 65)
        print("STAGE 3: PREPARING DATASET OUTPUT")
        print("-" * 65)

        dataset_writer = DatasetWriter(
            output_directory
        )

        print(f"\nOutput directory: {output_directory}")
        print("\nThe following internal files will be generated:")
        print("  - gerrit_dataset.csv")
        print("  - metadata.json")
        print("  - errors.log")

        notify_progress(
            progress_callback,
            "preparing_git",
            "Preparing the public Git repository.",
            get_stats()
        )

        print("\n" + "-" * 65)
        print("STAGE 4: PREPARING GIT REPOSITORY")
        print("-" * 65)

        git_collector = GitCollector(
            clone_url,
            project_name
        )

        print("\nGit repository prepared successfully.")

        print("\n" + "=" * 65)
        print("STAGE 5: COLLECTING REVIEWS AND GENERATING DATASET")
        print("=" * 65)

        print(f"\nProcessing {selected_reviews} reviews.")

        notify_progress(
            progress_callback,
            "collecting",
            f"Starting collection of {selected_reviews} reviews.",
            get_stats()
        )

        for index, change in enumerate(
            selected_changes,
            start=1
        ):

            review_id = change.get("_number")

            print("\n" + "=" * 65)
            print(
                f"REVIEW {index}/{selected_reviews} "
                f"— ID {review_id}"
            )
            print("=" * 65)

            processed_reviews += 1

            notify_progress(
                progress_callback,
                "collecting",
                f"Processing review {index} of {selected_reviews} (ID: {review_id}).",
                get_stats()
            )

            try:

                # Retrieve detailed review information.
                details = api.get_change_details(
                    review_id
                )

                successful_details += 1

                display_review_summary(details)

            except GerritAPIError as error:

                failed_details += 1

                error_message = (
                    f"Review {review_id}: "
                    f"Detail retrieval failed: {error}"
                )

                dataset_writer.add_error(
                    error_message
                )

                print(
                    f"\n[DETAIL RETRIEVAL ERROR] "
                    f"{error_message}"
                )

                if SAVE_AFTER_EACH_REVIEW:
                    save_current_progress()

                continue

            comments_by_path = {}

            try:

                print("\nRETRIEVING CODE REVIEW COMMENTS")
                print("-" * 60)

                comments_by_path = api.get_change_comments(
                    review_id
                )

                successful_comment_requests += 1

                retrieved_comment_count = sum(
                    len(comment_list)
                    for comment_list in comments_by_path.values()
                    if isinstance(comment_list, list)
                )

                print(
                    f"Comments retrieved: {retrieved_comment_count}"
                )

            except GerritAPIError as error:

                failed_comment_requests += 1

                error_message = (
                    f"Review {review_id}: "
                    f"Comment retrieval failed: {error}"
                )

                dataset_writer.add_error(
                    error_message
                )

                print(
                    f"\n[COMMENT RETRIEVAL WARNING] "
                    f"{error_message}"
                )

                print(
                    "Continuing with review messages and Git revisions."
                )

            revisions = details.get(
                "revisions",
                {}
            )

            if not revisions:

                print(
                    "\nNo patch-set revisions were returned "
                    "for this review."
                )

            else:

                sorted_revisions = sorted(
                    revisions.items(),
                    key=lambda item: item[1].get("_number", 0)
                )

                for revision_id, revision in sorted_revisions:

                    total_revisions += 1

                    commit_id = get_commit_id(
                        revision_id,
                        revision
                    )

                    patch_set = revision.get(
                        "_number",
                        "Unknown"
                    )

                    print("\n" + "-" * 65)
                    print(
                        f"PATCH SET {patch_set} "
                        f"FOR REVIEW {review_id}"
                    )
                    print("-" * 65)

                    print(f"Revision ID: {revision_id}")
                    print(f"Commit ID:   {commit_id}")

                    # Match comments to this exact revision.
                    inline_comments, patchset_comments = (
                        get_revision_comments(
                            comments_by_path,
                            revision_id,
                            revision
                        )
                    )

                    print(
                        f"Inline comments:       {len(inline_comments)}"
                    )

                    print(
                        f"Patch-set comments:    {len(patchset_comments)}"
                    )

                    # Retrieve Gerrit's advertised anonymous
                    # HTTP fetch URL and exact patch-set reference.
                    fetch_information = revision.get(
                        "fetch",
                        {}
                    )

                    fetch_details = fetch_information.get(
                        "anonymous http",
                        {}
                    )

                    fetch_url = fetch_details.get("url")
                    fetch_ref = fetch_details.get("ref")

                    display_gerrit_fetch_information(
                        revision
                    )

                    try:

                        result = git_collector.extract_revision(
                            commit_id,
                            fetch_url=fetch_url,
                            fetch_ref=fetch_ref
                        )

                        # Build the dataset row with comments.
                        dataset_row = build_dataset_row(
                            details,
                            revision_id,
                            revision,
                            result,
                            inline_comments,
                            patchset_comments
                        )

                        dataset_writer.add_row(
                            dataset_row
                        )

                        successful_revisions += 1

                        total_inline_comments += len(
                            inline_comments
                        )

                        total_patchset_comments += len(
                            patchset_comments
                        )

                        insertions = result["insertions"]
                        deletions = result["deletions"]
                        files_changed = result["files_changed"]
                        diff_text = result["code_diff"]

                        total_insertions += insertions
                        total_deletions += deletions
                        total_files_changed += len(files_changed)

                        print("\nDIFF EXTRACTION SUCCESSFUL")
                        print(f"Files changed: {len(files_changed)}")
                        print(f"Insertions:    {insertions}")
                        print(f"Deletions:     {deletions}")
                        print(f"Diff size:     {len(diff_text)} characters")

                        print("\nCHANGED FILES")

                        if files_changed:

                            for file_name in files_changed[:20]:
                                print(f"  - {file_name}")

                            if len(files_changed) > 20:

                                print(
                                    f"  ... and "
                                    f"{len(files_changed) - 20} more files"
                                )

                        else:

                            print("  No changed files detected.")

                    except GitCollectorError as error:

                        failed_revisions += 1

                        error_message = (
                            f"Review {review_id}, "
                            f"patch set {patch_set}, "
                            f"commit {commit_id}: "
                            f"Git extraction failed: {error}"
                        )

                        dataset_writer.add_error(
                            error_message
                        )

                        print(
                            f"\n[GIT EXTRACTION ERROR] "
                            f"{error_message}"
                        )

            if SAVE_AFTER_EACH_REVIEW:

                save_result = dataset_writer.save(
                    metadata,
                    discovered_reviews=discovered_reviews,
                    processed_reviews=processed_reviews,
                    successful_revisions=successful_revisions,
                    failed_revisions=failed_revisions
                )

                print(
                    f"\n[DATASET SAVED] "
                    f"{save_result['rows_saved']} revision rows saved."
                )

            notify_progress(
                progress_callback,
                "collecting",
                f"Finished review {index} of {selected_reviews}.",
                get_stats()
            )

        if failed_details == 0 and failed_revisions == 0:

            if failed_comment_requests == 0:
                collection_status = "completed"
            else:
                collection_status = "completed_with_errors"

        else:

            collection_status = "completed_with_errors"

        metadata["collection_status"] = collection_status

        metadata["collection_completed"] = datetime.now(
            timezone.utc
        ).isoformat()

        metadata["total_file_changes"] = total_files_changed
        metadata["total_insertions"] = total_insertions
        metadata["total_deletions"] = total_deletions

        metadata["comment_collection"] = {
            "enabled": True,
            "successful_review_requests": successful_comment_requests,
            "failed_review_requests": failed_comment_requests,
            "inline_comments": total_inline_comments,
            "patchset_level_comments": total_patchset_comments
        }

        # Write the final dataset, metadata, and error log.
        output_paths = dataset_writer.save(
            metadata,
            discovered_reviews=discovered_reviews,
            processed_reviews=processed_reviews,
            successful_revisions=successful_revisions,
            failed_revisions=failed_revisions
        )

        display_collection_summary(
            project_name,
            discovered_reviews,
            processed_reviews,
            successful_details,
            failed_details,
            total_revisions,
            successful_revisions,
            failed_revisions,
            total_files_changed,
            total_insertions,
            total_deletions,
            total_inline_comments,
            total_patchset_comments,
            successful_comment_requests,
            failed_comment_requests,
            output_paths
        )

        if review_limit is not None:
            print("\nThis was a limited dataset test.")
            print("The entire project has NOT been collected.")
        else:
            print("\nFull project collection has finished.")

        notify_progress(
            progress_callback,
            collection_status,
            "Collection finished.",
            get_stats()
        )

        return build_summary(collection_status)

    except KeyboardInterrupt as error:

        print("\n\nCollection interrupted by user.")

        metadata["collection_status"] = "interrupted"
        metadata["collection_interrupted"] = datetime.now(
            timezone.utc
        ).isoformat()

        if dataset_writer:

            dataset_writer.add_error(
                "Collection interrupted by user."
            )

            try:
                output_paths = dataset_writer.save(
                    metadata,
                    discovered_reviews=discovered_reviews,
                    processed_reviews=processed_reviews,
                    successful_revisions=successful_revisions,
                    failed_revisions=failed_revisions
                )
            except Exception as save_error:
                print(f"[SAVE ERROR] {save_error}")

        notify_progress(
            progress_callback,
            "interrupted",
            "Collection was interrupted. Previously saved progress is preserved.",
            get_stats()
        )

        return build_summary(
            "interrupted",
            error or "Collection interrupted by user."
        )

    except (ValueError, GerritAPIError, GitCollectorError) as error:

        print(f"\n[COLLECTION ERROR]\n{error}")

        metadata["collection_status"] = "failed"
        metadata["collection_error"] = str(error)
        metadata["collection_completed"] = datetime.now(
            timezone.utc
        ).isoformat()

        if dataset_writer:

            dataset_writer.add_error(
                f"Collection error: {error}"
            )

            try:
                output_paths = dataset_writer.save(
                    metadata,
                    discovered_reviews=discovered_reviews,
                    processed_reviews=processed_reviews,
                    successful_revisions=successful_revisions,
                    failed_revisions=failed_revisions
                )
            except Exception as save_error:
                print(f"[SAVE ERROR] {save_error}")

        notify_progress(
            progress_callback,
            "failed",
            f"Collection failed: {error}",
            get_stats()
        )

        return build_summary(
            "failed",
            error
        )

    except Exception as error:

        print(f"\n[UNEXPECTED COLLECTION ERROR]\n{error}")

        metadata["collection_status"] = "failed"
        metadata["collection_error"] = str(error)
        metadata["collection_completed"] = datetime.now(
            timezone.utc
        ).isoformat()

        if dataset_writer:

            dataset_writer.add_error(
                f"Unexpected collection error: {error}"
            )

            try:
                output_paths = dataset_writer.save(
                    metadata,
                    discovered_reviews=discovered_reviews,
                    processed_reviews=processed_reviews,
                    successful_revisions=successful_revisions,
                    failed_revisions=failed_revisions
                )
            except Exception as save_error:
                print(f"[SAVE ERROR] {save_error}")

        notify_progress(
            progress_callback,
            "failed",
            f"Unexpected collection error: {error}",
            get_stats()
        )

        return build_summary(
            "failed",
            error
        )

    finally:

        if api:
            api.close()

        print("\n" + "=" * 65)
        print("COLLECTION RUN FINISHED")
        print("=" * 65)

def main():

    print("=" * 65)
    print("GERRIT PUBLIC REPOSITORY COLLECTOR")
    print("=" * 65)

    print(
        "\nThis program discovers Gerrit reviews, retrieves "
        "patch-set revisions, extracts Git diffs, collects "
        "review comments, and generates a consolidated dataset."
    )

    print("\nPlease provide the repository information.")

    server_url = input(
        "\nGerrit server URL: "
    ).strip()

    project_name = input(
        "Gerrit project name: "
    ).strip()

    clone_url = input(
        "Public Git clone URL: "
    ).strip()

    limit_input = input(
        "\nMaximum reviews (press Enter for all reviews): "
    ).strip()

    review_limit = None

    if limit_input:
        try:
            review_limit = int(limit_input)
        except ValueError:
            print("Please enter a valid whole number.")
            return

    result = run_collection(
        server_url=server_url,
        project_name=project_name,
        clone_url=clone_url,
        review_limit=review_limit
    )

    print("\nFinal collection status:", result["collection_status"])

    if result.get("csv_path"):
        print("CSV dataset:", result["csv_path"])

    if result.get("error"):
        print("Error:", result["error"])


if __name__ == "__main__":
    main()