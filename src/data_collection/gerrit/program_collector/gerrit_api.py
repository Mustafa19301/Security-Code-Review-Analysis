import json
import requests

from urllib.parse import quote


class GerritAPIError(Exception):
    """Raised when a Gerrit API request fails."""
    pass


class GerritAPI:

    REQUEST_TIMEOUT = 30
    PAGE_SIZE = 100

    def __init__(self, base_url):
        self.base_url = self._validate_url(base_url)

        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "Gerrit-Research-Dataset-Collector/1.0"
        })

    @staticmethod
    def _validate_url(url):
        if not url:
            raise ValueError("Gerrit server URL cannot be empty.")

        url = url.strip().rstrip("/")

        if not url.startswith(("http://", "https://")):
            raise ValueError(
                "URL must begin with http:// or https://."
            )

        return url

    def _request(self, endpoint, params=None):
        url = f"{self.base_url}{endpoint}"

        try:
            response = self.session.get(
                url,
                params=params,
                timeout=self.REQUEST_TIMEOUT
            )

        except requests.exceptions.Timeout:
            raise GerritAPIError(
                f"The Gerrit server took too long to respond.\n"
                f"Requested URL: {url}"
            )

        except requests.exceptions.ConnectionError:
            raise GerritAPIError(
                f"Could not connect to the Gerrit server.\n"
                f"Requested URL: {url}"
            )

        except requests.exceptions.RequestException as error:
            raise GerritAPIError(
                f"Request failed: {error}\n"
                f"Requested URL: {url}"
            )

        if response.status_code == 404:
            raise GerritAPIError(
                f"Gerrit returned HTTP 404.\n"
                f"Requested URL: {response.url}\n"
                f"Response: {response.text[:500]}"
            )

        if response.status_code == 401:
            raise GerritAPIError(
                f"Authentication is required to access this resource.\n"
                f"Requested URL: {response.url}\n"
                f"Response: {response.text[:500]}"
            )

        if response.status_code == 403:
            raise GerritAPIError(
                f"Access denied by the Gerrit server.\n"
                f"Requested URL: {response.url}\n"
                f"Response: {response.text[:500]}"
            )

        if response.status_code >= 400:
            raise GerritAPIError(
                f"Gerrit returned HTTP {response.status_code}.\n"
                f"Requested URL: {response.url}\n"
                f"Response: {response.text[:500]}"
            )

        # Gerrit REST responses begin with an anti-XSSI prefix.
        response_text = response.text

        if response_text.startswith(")]}'"):
            response_text = response_text[4:].lstrip()

        try:
            return json.loads(response_text)

        except ValueError:
            raise GerritAPIError(
                f"Gerrit returned a response that could not "
                f"be parsed as JSON.\n"
                f"Requested URL: {response.url}\n"
                f"Response: {response_text[:500]}"
            )

    def get_project(self, project_name):
        if not project_name or not project_name.strip():
            raise ValueError(
                "Project name cannot be empty."
            )

        encoded_project = quote(
            project_name.strip(),
            safe=""
        )

        project = self._request(
            f"/projects/{encoded_project}"
        )

        if not isinstance(project, dict):
            raise GerritAPIError(
                "Unexpected project information returned by Gerrit."
            )

        return project

    def list_project_changes(self, project_name, limit=None):
        """
        Retrieve publicly accessible reviews for the specified
        Gerrit project using pagination.

        Args:
            project_name:
                Exact Gerrit project identifier.

            limit:
                Maximum number of reviews to retrieve.
                None or 0 means retrieve all available reviews.

        The limit is applied during pagination, so the collector
        does not retrieve every review before selecting a smaller
        subset.
        """

        if not project_name or not project_name.strip():
            raise ValueError(
                "Project name cannot be empty."
            )

        project_name = project_name.strip()

        if limit is not None:
            limit = int(limit)

            if limit < 0:
                raise ValueError(
                    "The review limit cannot be negative."
                )

            if limit == 0:
                limit = None

        all_changes = []
        start = 0
        page_number = 1

        print("\nDISCOVERING PROJECT REVIEWS")
        print("-" * 60)

        if limit is None:
            print("Review limit: All available reviews")
        else:
            print(f"Review limit: {limit}")

        while True:
            remaining = (
                self.PAGE_SIZE
                if limit is None
                else min(self.PAGE_SIZE, limit - len(all_changes))
            )

            if remaining <= 0:
                break

            params = {
                "q": f"project:{project_name}",
                "n": remaining,
                "S": start
            }

            print(
                f"Retrieving page {page_number} "
                f"(starting at review {start + 1}, "
                f"requesting up to {remaining})..."
            )

            page = self._request(
                "/changes/",
                params=params
            )

            if not isinstance(page, list):
                raise GerritAPIError(
                    "Unexpected response while retrieving project reviews."
                )

            if not page:
                break

            # Keep the result within the requested limit even if
            # the Gerrit server returns more items than requested.
            if limit is not None:
                remaining_slots = limit - len(all_changes)
                page = page[:remaining_slots]

            all_changes.extend(page)

            print(
                f"Retrieved {len(page)} reviews "
                f"(total so far: {len(all_changes)})"
            )

            # Stop immediately once the requested number is reached.
            if limit is not None and len(all_changes) >= limit:
                print(
                    f"Requested review limit of {limit} reached. "
                    "Stopping discovery."
                )
                break

            more_changes = page[-1].get(
                "_more_changes",
                False
            )

            if not more_changes:
                break

            start += len(page)
            page_number += 1

        print("-" * 60)
        print(
            f"Total reviews retrieved: {len(all_changes)}"
        )

        return all_changes

    def get_change_details(self, change_id):
        """
        Retrieve detailed information for one review.

        Requests:
        - All available patch-set revisions
        - General review messages
        - Detailed account information
        """

        if change_id is None:
            raise ValueError(
                "Review ID cannot be empty."
            )

        encoded_change_id = quote(
            str(change_id),
            safe=""
        )

        params = {
            "o": [
                "ALL_REVISIONS",
                "MESSAGES",
                "DETAILED_ACCOUNTS"
            ]
        }

        details = self._request(
            f"/changes/{encoded_change_id}/detail",
            params=params
        )

        if not isinstance(details, dict):
            raise GerritAPIError(
                f"Unexpected details response for review {change_id}."
            )

        return details

    def get_change_comments(self, change_id):
        """
        Retrieve all publicly accessible comments for one review.

        The response includes comments across patch sets and
        separates comments by file path.

        Gerrit may return:
        - File-level inline comments
        - Patch-set-level comments under /PATCHSET_LEVEL
        """

        if change_id is None:
            raise ValueError(
                "Review ID cannot be empty."
            )

        encoded_change_id = quote(
            str(change_id),
            safe=""
        )

        comments = self._request(
            f"/changes/{encoded_change_id}/comments/"
        )

        if not isinstance(comments, dict):
            raise GerritAPIError(
                f"Unexpected comments response for review {change_id}."
            )

        return comments

    def close(self):
        self.session.close()