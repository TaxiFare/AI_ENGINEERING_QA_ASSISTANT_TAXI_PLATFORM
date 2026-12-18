"""Read and update GitHub issues as a GitHub App installation."""

import os
from typing import Literal

import requests
from github import Auth, Github, GithubException
from pydantic import BaseModel, Field, ValidationError

ISSUE_QUERY = """
query IssueById($id: ID!) {
  node(id: $id) {
    __typename
    ... on Issue {
      id
      number
      title
      body
      url
      state
      repository { nameWithOwner }
    }
  }
}
"""

PROJECT_FIELD_QUERY = """
query ProjectForStatusField($id: ID!) {
  node(id: $id) {
    __typename
    ... on ProjectV2SingleSelectField { id name project { id } }
  }
}
"""

PROJECT_ITEMS_QUERY = """
query ProjectItems($id: ID!, $fieldName: String!, $cursor: String) {
  node(id: $id) {
    __typename
    ... on ProjectV2 {
      items(first: 50, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isArchived
          fieldValueByName(name: $fieldName) {
            ... on ProjectV2ItemFieldSingleSelectValue {
              name
              field { ... on ProjectV2SingleSelectField { id } }
            }
          }
          content {
            __typename
            ... on Issue { id number title body url state repository { nameWithOwner } }
          }
        }
      }
    }
  }
}
"""

PROJECT_ITEM_STATUS_QUERY = """
query ProjectItemStatus($itemId: ID!, $fieldId: ID!) {
  item: node(id: $itemId) {
    __typename
    ... on ProjectV2Item { id project { id } content { ... on Issue { id } } }
  }
  field: node(id: $fieldId) {
    __typename
    ... on ProjectV2SingleSelectField { id project { id } options { id name } }
  }
}
"""

UPDATE_PROJECT_STATUS = """
mutation UpdateProjectStatus($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $projectId, itemId: $itemId, fieldId: $fieldId,
    value: { singleSelectOptionId: $optionId }
  }) { projectV2Item { id } }
}
"""

WORKFLOW_LABELS = frozenset({
    "Not Started", "Reviewing", "Needs Answers", "Answers Provided",
    "AI Approved", "Review Error", "Human Approved", "Test Cases Written",
})


class GitHubIssueError(Exception):
    pass


class GitHubRepository(BaseModel):
    name_with_owner: str = Field(alias="nameWithOwner", min_length=1)


class GitHubIssue(BaseModel):
    node_id: str = Field(alias="id", min_length=1)
    number: int = Field(strict=True, ge=1)
    title: str
    body: str
    url: str
    state: Literal["OPEN", "CLOSED"]
    repository: GitHubRepository


class GitHubIssueAdapter:
    def __init__(self, client_id: str, installation_id: int, private_key: str):
        if not client_id.strip() or installation_id <= 0:
            raise ValueError("A GitHub App client ID and installation ID are required")
        private_key = private_key.replace("\\n", "\n")
        if not private_key.strip():
            raise ValueError("The GitHub App private key must not be empty")
        auth = Auth.AppAuth(client_id, private_key).get_installation_auth(installation_id)
        self._github = Github(auth=auth, timeout=15, retry=None)

    @classmethod
    def from_env(cls) -> "GitHubIssueAdapter":
        client_id = os.getenv("GITHUB_APP_CLIENT_ID", "").strip()
        installation_id = os.getenv("GITHUB_APP_INSTALLATION_ID", "").strip()
        private_key = os.getenv("GITHUB_APP_PRIVATE_KEY", "")
        if not client_id or not installation_id.isdecimal() or not private_key.strip():
            raise ValueError("GitHub App client ID, installation ID and private key are required")
        return cls(client_id, int(installation_id), private_key)

    def close(self) -> None:
        self._github.close()

    def _query(self, query: str, variables: dict) -> dict:
        try:
            _, payload = self._github.requester.graphql_query(query, variables)
        except GithubException as exc:
            raise GitHubIssueError(f"GitHub API returned HTTP {exc.status}") from exc
        except (requests.RequestException, ValueError) as exc:
            raise GitHubIssueError("GitHub GraphQL request failed") from exc
        if not isinstance(payload, dict) or payload.get("errors") or not isinstance(payload.get("data"), dict):
            raise GitHubIssueError("GitHub GraphQL returned an invalid response")
        return payload["data"]

    def get_done_project_issues(self, field_id: str) -> list[GitHubIssue]:
        if not field_id.strip():
            raise ValueError("A GitHub project status field ID is required")
        node = self._query(PROJECT_FIELD_QUERY, {"id": field_id}).get("node")
        if not isinstance(node, dict) or node.get("__typename") != "ProjectV2SingleSelectField":
            raise GitHubIssueError("GitHub project status field is unavailable")
        project = node.get("project")
        name = node.get("name")
        if node.get("id") != field_id or not isinstance(name, str) or not name or not isinstance(project, dict) or not isinstance(project.get("id"), str):
            raise GitHubIssueError("GitHub project status field response is invalid")
        project_id = project["id"]
        issues: list[GitHubIssue] = []
        cursor = None
        seen_cursors: set[str] = set()
        while True:
            result = self._query(PROJECT_ITEMS_QUERY, {"id": project_id, "fieldName": name, "cursor": cursor})
            project_node = result.get("node")
            if not isinstance(project_node, dict) or project_node.get("__typename") != "ProjectV2":
                raise GitHubIssueError("GitHub project is unavailable")
            page = project_node.get("items")
            if not isinstance(page, dict) or not isinstance(page.get("nodes"), list) or not isinstance(page.get("pageInfo"), dict):
                raise GitHubIssueError("GitHub project items response is invalid")
            for item in page["nodes"]:
                if not isinstance(item, dict) or not isinstance(item.get("isArchived"), bool):
                    raise GitHubIssueError("GitHub project item response is invalid")
                if item["isArchived"]:
                    continue
                status = item.get("fieldValueByName")
                if status is None:
                    continue
                if (
                    not isinstance(status, dict)
                    or not isinstance(status.get("name"), str)
                    or not isinstance(status.get("field"), dict)
                    or status["field"].get("id") != field_id
                ):
                    raise GitHubIssueError("GitHub project item status field is invalid")
                if status.get("name") != "Done":
                    continue
                content = item.get("content")
                if content is None:
                    raise GitHubIssueError("GitHub project item content is inaccessible")
                if not isinstance(content, dict):
                    raise GitHubIssueError("GitHub project item content is invalid")
                if content.get("__typename") != "Issue":
                    continue
                try:
                    issues.append(GitHubIssue.model_validate(content))
                except ValidationError as exc:
                    raise GitHubIssueError("GitHub project returned an invalid issue") from exc
            page_info = page["pageInfo"]
            if not isinstance(page_info.get("hasNextPage"), bool):
                raise GitHubIssueError("GitHub project pagination is invalid")
            if not page_info["hasNextPage"]:
                return issues
            cursor = page_info.get("endCursor")
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                raise GitHubIssueError("GitHub project pagination cursor is invalid")
            seen_cursors.add(cursor)

    def get_by_node_id(self, node_id: str) -> GitHubIssue:
        if not node_id.strip():
            raise ValueError("An issue node ID is required")

        try:
            _, payload = self._github.requester.graphql_query(ISSUE_QUERY, {"id": node_id})
        except GithubException as exc:
            raise GitHubIssueError(f"GitHub API returned HTTP {exc.status}") from exc
        except (requests.RequestException, ValueError) as exc:
            raise GitHubIssueError("GitHub issue lookup failed") from exc

        if not isinstance(payload, dict):
            raise GitHubIssueError("GitHub API returned an invalid response")
        if payload.get("errors"):
            raise GitHubIssueError("GitHub GraphQL returned errors")
        data = payload.get("data")
        if not isinstance(data, dict) or "node" not in data:
            raise GitHubIssueError("GitHub API returned an invalid response")
        node = data["node"]
        if node is None:
            raise GitHubIssueError("GitHub issue was not found or is inaccessible")
        if not isinstance(node, dict):
            raise GitHubIssueError("GitHub API returned an invalid issue")
        if node.get("__typename") != "Issue":
            raise GitHubIssueError("GitHub node is not an issue")
        try:
            issue = GitHubIssue.model_validate(node)
        except ValidationError as exc:
            raise GitHubIssueError("GitHub API returned an invalid issue") from exc
        if issue.node_id != node_id:
            raise GitHubIssueError("GitHub API returned a different issue")
        return issue

    def create_comment(self, issue: GitHubIssue, body: str) -> str:
        if not body.strip():
            raise ValueError("A comment body is required")
        try:
            repository = self._github.get_repo(issue.repository.name_with_owner)
            comment = repository.get_issue(issue.number).create_comment(body)
            url = comment.html_url
            if not isinstance(url, str) or not url.strip():
                raise GitHubIssueError("GitHub comment response had no URL; check whether it was posted")
            return url
        except GithubException as exc:
            raise GitHubIssueError(f"GitHub API returned HTTP {exc.status} when posting comment") from exc
        except (requests.RequestException, ValueError) as exc:
            raise GitHubIssueError(
                "GitHub comment request failed; check whether it was posted before retrying"
            ) from exc

    def set_workflow_label(self, issue: GitHubIssue, label: str) -> None:
        if label not in WORKFLOW_LABELS:
            raise ValueError("Invalid GitHub workflow label")
        try:
            repository = self._github.get_repo(issue.repository.name_with_owner)
            target = repository.get_label(label)
            github_issue = repository.get_issue(issue.number)
            existing = {item.name for item in github_issue.get_labels()}
            if label not in existing:
                github_issue.add_to_labels(target)
            for old_label in sorted((existing & WORKFLOW_LABELS) - {label}):
                github_issue.remove_from_labels(old_label)
        except GithubException as exc:
            raise GitHubIssueError(f"GitHub API returned HTTP {exc.status} when updating labels") from exc
        except (requests.RequestException, ValueError) as exc:
            raise GitHubIssueError("GitHub workflow label update failed") from exc

    def set_project_status(self, item_id: str, issue_id: str, field_id: str, status: str) -> None:
        if not all(value.strip() for value in (item_id, issue_id, field_id, status)):
            raise ValueError("Project item, issue, field and status are required")
        data = self._query(PROJECT_ITEM_STATUS_QUERY, {"itemId": item_id, "fieldId": field_id})
        item, field = data.get("item"), data.get("field")
        if (
            not isinstance(item, dict) or item.get("__typename") != "ProjectV2Item"
            or item.get("id") != item_id
            or not isinstance(item.get("project"), dict)
            or not isinstance(item.get("content"), dict)
            or item["content"].get("id") != issue_id
            or not isinstance(field, dict) or field.get("__typename") != "ProjectV2SingleSelectField"
            or field.get("id") != field_id or not isinstance(field.get("project"), dict)
            or field["project"].get("id") != item["project"].get("id")
            or not isinstance(item["project"].get("id"), str) or not item["project"]["id"]
            or not isinstance(field.get("options"), list)
        ):
            raise GitHubIssueError("GitHub project item or status field is invalid")
        options = [option for option in field["options"] if isinstance(option, dict) and option.get("name") == status]
        if len(options) != 1 or not isinstance(options[0].get("id"), str) or not options[0]["id"]:
            raise GitHubIssueError(f"GitHub project status option {status!r} is unavailable")
        result = self._query(UPDATE_PROJECT_STATUS, {
            "projectId": item["project"]["id"], "itemId": item_id,
            "fieldId": field_id, "optionId": options[0]["id"],
        })
        mutation = result.get("updateProjectV2ItemFieldValue")
        if not isinstance(mutation, dict) or not isinstance(mutation.get("projectV2Item"), dict) or mutation["projectV2Item"].get("id") != item_id:
            raise GitHubIssueError("GitHub project status update response is invalid")


def fetch_issue(node_id: str) -> GitHubIssue:
    adapter = GitHubIssueAdapter.from_env()
    try:
        return adapter.get_by_node_id(node_id)
    finally:
        adapter.close()
