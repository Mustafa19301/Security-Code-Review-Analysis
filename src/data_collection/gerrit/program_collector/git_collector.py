import re
import subprocess

from pathlib import Path
from urllib.parse import urlparse


class GitCollectorError(Exception):
    """Raised when a Git operation fails."""
    pass


class GitCollector:

    FETCH_TIMEOUT = 300
    COMMAND_TIMEOUT = 120

    def __init__(self, clone_url, project_name):

        self.clone_url = self._validate_url(clone_url)

        safe_project_name = re.sub(
            r"[^A-Za-z0-9._-]+",
            "_",
            project_name.strip()
        )

        self.workspace = (
            Path(__file__).resolve().parent
            / "workspace"
            / f"{safe_project_name}_objects"
        )

        self.workspace.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        self._check_git_installed()
        self._prepare_repository()

    @staticmethod
    def _validate_url(url):

        if not url or not url.strip():
            raise ValueError("Git URL cannot be empty.")

        url = url.strip()
        parsed_url = urlparse(url)

        if parsed_url.scheme not in ("https", "http", "ssh", "git"):
            raise ValueError(
                "Git URL must use HTTPS, HTTP, SSH, or Git protocol."
            )

        if not parsed_url.netloc:
            raise ValueError("The supplied Git URL is invalid.")

        return url

    @staticmethod
    def _check_git_installed():

        try:
            result = subprocess.run(
                ["git", "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False
            )

        except FileNotFoundError:
            raise GitCollectorError(
                "Git is not installed or is not available in PATH."
            )

        except subprocess.TimeoutExpired:
            raise GitCollectorError(
                "Timed out while checking the Git installation."
            )

        if result.returncode != 0:
            raise GitCollectorError(
                "Could not verify the Git installation."
            )

        print(f"Git installation: {result.stdout.strip()}")

    def _run_git(
        self,
        arguments,
        timeout=None,
        operation="Git command"
    ):

        command = [
            "git",
            "-C",
            str(self.workspace)
        ] + arguments

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout or self.COMMAND_TIMEOUT,
                check=False
            )

        except subprocess.TimeoutExpired:
            raise GitCollectorError(
                f"{operation} timed out."
            )

        except FileNotFoundError:
            raise GitCollectorError(
                "Git executable could not be found."
            )

        if result.returncode != 0:
            error_message = result.stderr.strip()

            raise GitCollectorError(
                f"{operation} failed: "
                f"{error_message[:1000]}"
            )

        return result.stdout

    def _prepare_repository(self):

        print("\nPREPARING GIT OBJECT STORAGE")
        print("-" * 60)

        print(f"Public Git URL: {self.clone_url}")
        print(f"Workspace: {self.workspace}")

        if self.workspace.exists():

            if not (self.workspace / "HEAD").exists():
                raise GitCollectorError(
                    "The Git object workspace already exists "
                    "but does not appear to be a valid Git repository. "
                    "Please inspect that directory before continuing."
                )

            is_bare = self._run_git(
                ["rev-parse", "--is-bare-repository"],
                operation="Checking Git object repository"
            ).strip()

            if is_bare != "true":
                raise GitCollectorError(
                    "The Git object workspace is not a bare repository. "
                    "Please inspect that directory before continuing."
                )

            existing_url = self._run_git(
                ["remote", "get-url", "origin"],
                operation="Checking existing Git remote"
            ).strip()

            if existing_url != self.clone_url:
                raise GitCollectorError(
                    "The existing Git object workspace uses a "
                    "different public Git URL. Please use a different "
                    "project name or inspect the workspace directory."
                )

            print(
                "\nExisting bare Git repository found. "
                "Reusing its stored Git objects."
            )

        else:

            print(
                "\nInitializing an empty bare Git repository..."
            )

            try:
                result = subprocess.run(
                    [
                        "git",
                        "init",
                        "--bare",
                        str(self.workspace)
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False
                )

            except subprocess.TimeoutExpired:
                raise GitCollectorError(
                    "Initializing the Git object repository timed out."
                )

            except FileNotFoundError:
                raise GitCollectorError(
                    "Git executable could not be found."
                )

            if result.returncode != 0:
                raise GitCollectorError(
                    "Could not initialize the Git object repository: "
                    f"{result.stderr.strip()[:1000]}"
                )

            self._run_git(
                [
                    "remote",
                    "add",
                    "origin",
                    self.clone_url
                ],
                operation="Configuring public Git remote"
            )

            print("Bare Git repository initialized successfully.")

        print("\nGit object storage is ready.")
        print(
            "No full repository clone or working-tree checkout "
            "is required."
        )

    def _commit_exists(self, commit_id):

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.workspace),
                    "cat-file",
                    "-e",
                    f"{commit_id}^{{commit}}"
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False
            )

        except subprocess.TimeoutExpired:
            return False

        return result.returncode == 0

    def _fetch_from_public_repository(self, commit_id):

        print(
            f"\nAttempting to fetch commit from the public "
            f"Git repository: {commit_id}"
        )

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.workspace),
                    "fetch",
                    "--no-tags",
                    "origin",
                    commit_id
                ],
                capture_output=True,
                text=True,
                timeout=self.FETCH_TIMEOUT,
                check=False
            )

        except subprocess.TimeoutExpired:
            return False, "Public Git repository fetch timed out."

        except FileNotFoundError:
            return False, "Git executable could not be found."

        if result.returncode != 0:
            return False, result.stderr.strip()[:1000]

        if not self._commit_exists(commit_id):
            return False, "Commit was not found after public Git fetch."

        print(
            "Commit retrieved successfully from the public "
            "Git repository."
        )

        return True, None

    def _fetch_from_gerrit(
        self,
        commit_id,
        fetch_url,
        fetch_ref
    ):

        if not fetch_url or not fetch_ref:
            return False, "Gerrit fetch URL or ref was not provided."

        try:
            fetch_url = self._validate_url(fetch_url)
        except ValueError as error:
            return False, str(error)

        # Only accept Gerrit's patch-set reference format.
        if not re.fullmatch(
            r"refs/changes/\d{2}/\d+/\d+",
            fetch_ref
        ):
            return False, "Invalid Gerrit patch-set fetch ref."

        print("\nPublic Git repository does not have this commit.")
        print("Attempting retrieval directly from Gerrit...")
        print(f"Gerrit URL: {fetch_url}")
        print(f"Gerrit ref: {fetch_ref}")

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.workspace),
                    "fetch",
                    "--no-tags",
                    fetch_url,
                    fetch_ref
                ],
                capture_output=True,
                text=True,
                timeout=self.FETCH_TIMEOUT,
                check=False
            )

        except subprocess.TimeoutExpired:
            return False, "Gerrit fetch timed out."

        except FileNotFoundError:
            return False, "Git executable could not be found."

        if result.returncode != 0:
            return False, result.stderr.strip()[:1000]

        if not self._commit_exists(commit_id):
            return False, (
                "Gerrit fetch completed, but the expected "
                "commit was not found locally."
            )

        print("Commit retrieved successfully from Gerrit.")
        return True, None

    def _ensure_revision_available(
        self,
        commit_id,
        fetch_url=None,
        fetch_ref=None
    ):

        if not commit_id or not re.fullmatch(
            r"[0-9a-fA-F]{40,64}",
            str(commit_id)
        ):
            raise GitCollectorError(
                f"Invalid Git commit ID: {commit_id}"
            )

        # Check whether the commit already exists locally.
        if self._commit_exists(commit_id):
            print("Commit is already available locally.")
            return

        # First attempt: supplied public Git repository.
        public_success, public_error = (
            self._fetch_from_public_repository(commit_id)
        )

        if public_success:
            return

        print(
            f"Public Git retrieval unsuccessful: {public_error}"
        )

        # Second attempt: original Gerrit patch-set reference.
        gerrit_success, gerrit_error = self._fetch_from_gerrit(
            commit_id,
            fetch_url,
            fetch_ref
        )

        if gerrit_success:
            return

        raise GitCollectorError(
            "Could not retrieve commit from either source.\n"
            f"Public Git error: {public_error}\n"
            f"Gerrit error: {gerrit_error}"
        )

    def extract_revision(
        self,
        commit_id,
        fetch_url=None,
        fetch_ref=None
    ):

        self._ensure_revision_available(
            commit_id,
            fetch_url,
            fetch_ref
        )

        print(
            f"\nExtracting diff for {commit_id}..."
        )

        # Extract the commit's source-code diff.
        diff_text = self._run_git(
            [
                "show",
                "--format=",
                "--no-ext-diff",
                "--no-renames",
                "--unified=3",
                commit_id
            ],
            operation="Extracting code diff"
        )

        # Retrieve the files changed by this commit.
        files_output = self._run_git(
            [
                "show",
                "--format=",
                "--name-only",
                "--no-renames",
                commit_id
            ],
            operation="Retrieving changed files"
        )

        files_changed = [
            line.strip()
            for line in files_output.splitlines()
            if line.strip()
        ]

        # Calculate line-level insertion and deletion counts.
        numstat_output = self._run_git(
            [
                "show",
                "--format=",
                "--numstat",
                "--no-renames",
                commit_id
            ],
            operation="Calculating change statistics"
        )

        insertions = 0
        deletions = 0

        for line in numstat_output.splitlines():

            parts = line.split("\t", 2)

            if len(parts) < 3:
                continue

            added, removed, _file_name = parts

            # Git reports '-' for binary file changes.
            if added.isdigit():
                insertions += int(added)

            if removed.isdigit():
                deletions += int(removed)

        return {
            "commit_id": commit_id,
            "code_diff": diff_text,
            "files_changed": files_changed,
            "insertions": insertions,
            "deletions": deletions
        }