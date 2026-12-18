import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import jwt
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from github import GithubException
from github.Requester import Requester

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError


@pytest.fixture
def issue():
    return {
        "__typename": "Issue",
        "id": "I_123",
        "number": 42,
        "title": "Check the fare",
        "body": "Acceptance criteria",
        "url": "https://github.com/example/repo/issues/42",
        "state": "OPEN",
        "repository": {"nameWithOwner": "example/repo"},
    }


@pytest.fixture
def adapter(monkeypatch, issue):
    client = Mock()
    client.requester.graphql_query.return_value = ({}, {"data": {"node": issue}})
    factory = Mock(return_value=client)
    monkeypatch.setattr("backend.adapters.github.issues.Github", factory)
    instance = GitHubIssueAdapter("app-client-id", 123, "test-key")
    return instance, client, factory


def test_fetches_issue_by_node_id(adapter):
    instance, client, factory = adapter
    result = instance.get_by_node_id("I_123")
    assert result.node_id == "I_123"
    assert result.number == 42
    assert result.title == "Check the fare"
    assert result.body == "Acceptance criteria"
    assert result.url == "https://github.com/example/repo/issues/42"
    assert result.state == "OPEN"
    assert result.repository.name_with_owner == "example/repo"
    assert client.requester.graphql_query.call_args.args[1] == {"id": "I_123"}
    assert factory.call_args.kwargs["auth"].installation_id == 123
    assert factory.call_args.kwargs["retry"] is None


def test_project_done_issues_are_paginated_and_filtered(adapter, issue):
    instance, client, _ = adapter
    field = {"data": {"node": {
        "__typename": "ProjectV2SingleSelectField", "id": "field", "name": "Status", "project": {"id": "project"},
    }}}
    def page(items, more, cursor):
        return {"data": {"node": {"__typename": "ProjectV2", "items": {
            "nodes": items, "pageInfo": {"hasNextPage": more, "endCursor": cursor},
        }}}}
    def item(status, content):
        return {
            "isArchived": False,
            "fieldValueByName": {"name": status, "field": {"id": "field"}},
            "content": content,
        }
    client.requester.graphql_query.side_effect = [
        ({}, field), ({}, page([item("Backlog", issue)], True, "next")),
        ({}, page([item("Done", issue), item("Done", {"__typename": "PullRequest"})], False, None)),
    ]

    done = instance.get_done_project_issues("field")

    assert [item.node_id for item in done] == ["I_123"]
    assert client.requester.graphql_query.call_args.args[1]["cursor"] == "next"


def test_project_done_issues_fail_closed_on_inaccessible_content(adapter):
    instance, client, _ = adapter
    client.requester.graphql_query.side_effect = [
        ({}, {"data": {"node": {
            "__typename": "ProjectV2SingleSelectField", "id": "field", "name": "Status", "project": {"id": "project"},
        }}}),
        ({}, {"data": {"node": {"__typename": "ProjectV2", "items": {
            "nodes": [{"isArchived": False, "fieldValueByName": {"name": "Done", "field": {"id": "field"}}, "content": None}],
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        }}}}),
    ]
    with pytest.raises(GitHubIssueError, match="inaccessible"):
        instance.get_done_project_issues("field")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"errors": [{"message": "access denied"}], "data": {"node": None}}, "GraphQL returned errors"),
        ({"data": {"node": None}}, "not found or is inaccessible"),
        ({"data": {"node": {"__typename": "PullRequest"}}}, "not an issue"),
        ({"data": {}}, "invalid response"),
        ({"data": {"node": {"__typename": "Issue"}}}, "invalid issue"),
        ([], "invalid response"),
    ],
)
def test_rejects_graphql_errors_and_invalid_results(adapter, payload, message):
    instance, client, _ = adapter
    client.requester.graphql_query.return_value = ({}, payload)
    with pytest.raises(GitHubIssueError, match=message):
        instance.get_by_node_id("I_123")


def test_rejects_different_issue(adapter, issue):
    instance, _, _ = adapter
    issue["id"] = "I_other"
    with pytest.raises(GitHubIssueError, match="different issue"):
        instance.get_by_node_id("I_123")


@pytest.mark.parametrize(
    ("failure", "message"),
    [(GithubException(403, {"message": "private data"}), "HTTP 403"),
     (requests.Timeout("timeout"), "lookup failed")],
)
def test_lookup_errors_are_reported(adapter, failure, message):
    instance, client, _ = adapter
    client.requester.graphql_query.side_effect = failure
    with pytest.raises(GitHubIssueError, match=message) as error:
        instance.get_by_node_id("I_123")
    assert "private data" not in str(error.value)


def test_create_comment_uses_selected_issue(adapter, issue):
    instance, client, _ = adapter
    comment = client.get_repo.return_value.get_issue.return_value.create_comment.return_value
    comment.html_url = "https://github.com/example/repo/issues/42#issuecomment-1"
    assert instance.create_comment(GitHubIssue.model_validate(issue), "Review result") == comment.html_url
    client.get_repo.assert_called_once_with("example/repo")
    client.get_repo.return_value.get_issue.assert_called_once_with(42)
    client.get_repo.return_value.get_issue.return_value.create_comment.assert_called_once_with("Review result")


def test_workflow_label_replaces_only_workflow_labels(adapter, issue):
    instance, client, _ = adapter
    repository = client.get_repo.return_value
    github_issue = repository.get_issue.return_value
    github_issue.get_labels.return_value = [
        SimpleNamespace(name=name) for name in ("Not Started", "bug", "Answers Provided")
    ]
    instance.set_workflow_label(GitHubIssue.model_validate(issue), "Reviewing")
    github_issue.add_to_labels.assert_called_once_with(repository.get_label.return_value)
    assert {call.args[0] for call in github_issue.remove_from_labels.call_args_list} == {
        "Not Started", "Answers Provided",
    }


def test_project_status_checks_membership_and_resolves_draft_option(adapter):
    instance, client, _ = adapter
    client.requester.graphql_query.side_effect = [
        ({}, {"data": {
            "item": {"__typename": "ProjectV2Item", "id": "item", "project": {"id": "project"},
                     "content": {"id": "issue"}},
            "field": {"__typename": "ProjectV2SingleSelectField", "id": "field", "project": {"id": "project"},
                      "options": [{"name": "Draft", "id": "draft-option"}]},
        }}),
        ({}, {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "item"}}}}),
    ]
    instance.set_project_status("item", "issue", "field", "Draft")
    assert client.requester.graphql_query.call_args.args[1] == {
        "projectId": "project", "itemId": "item", "fieldId": "field", "optionId": "draft-option",
    }


def test_project_status_rejects_mismatched_issue_without_mutation(adapter):
    instance, client, _ = adapter
    client.requester.graphql_query.return_value = ({}, {"data": {
        "item": {"__typename": "ProjectV2Item", "id": "item", "project": {"id": "project"},
                 "content": {"id": "other"}},
        "field": {"__typename": "ProjectV2SingleSelectField", "id": "field", "project": {"id": "project"},
                  "options": [{"name": "Draft", "id": "draft-option"}]},
    }})
    with pytest.raises(GitHubIssueError, match="invalid"):
        instance.set_project_status("item", "issue", "field", "Draft")
    assert client.requester.graphql_query.call_count == 1


def test_comment_timeout_does_not_retry(adapter, issue):
    instance, client, _ = adapter
    create = client.get_repo.return_value.get_issue.return_value.create_comment
    create.side_effect = requests.Timeout("timeout")
    with pytest.raises(GitHubIssueError, match="check whether it was posted"):
        instance.create_comment(GitHubIssue.model_validate(issue), "Review result")
    create.assert_called_once()


def test_comment_response_without_url_is_reported_as_uncertain(adapter, issue):
    instance, client, _ = adapter
    client.get_repo.return_value.get_issue.return_value.create_comment.return_value.html_url = None
    with pytest.raises(GitHubIssueError, match="check whether it was posted"):
        instance.create_comment(GitHubIssue.model_validate(issue), "Review result")


def test_invalid_configuration_and_inputs(adapter, monkeypatch, issue):
    instance, client, _ = adapter
    monkeypatch.delenv("GITHUB_APP_CLIENT_ID", raising=False)
    with pytest.raises(ValueError, match="client ID"):
        GitHubIssueAdapter.from_env()
    with pytest.raises(ValueError, match="private key"):
        GitHubIssueAdapter("client-id", 123, " ")
    with pytest.raises(ValueError, match="node ID"):
        instance.get_by_node_id(" ")
    with pytest.raises(ValueError, match="comment body"):
        instance.create_comment(GitHubIssue.model_validate(issue), " ")
    client.requester.graphql_query.assert_not_called()
    client.get_repo.assert_not_called()


def test_from_env_reads_app_configuration(monkeypatch):
    client = Mock()
    factory = Mock(return_value=client)
    monkeypatch.setattr("backend.adapters.github.issues.Github", factory)
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "client-id")
    monkeypatch.setenv("GITHUB_APP_INSTALLATION_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "test-key")
    instance = GitHubIssueAdapter.from_env()
    assert factory.call_args.kwargs["auth"].installation_id == 123
    instance.close()
    client.close.assert_called_once()


@pytest.mark.parametrize("escaped", [False, True])
def test_pygithub_signs_refreshes_and_posts_comments(monkeypatch, issue, escaped):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    if escaped:
        private_key = private_key.replace("\n", "\\n")
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "app-client-id")
    monkeypatch.setenv("GITHUB_APP_INSTALLATION_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", private_key)
    tokens = []
    received = []

    def request_raw(self, connection, method, url, headers, body, *args, **kwargs):
        received.append((method, url))
        if url.endswith("/app/installations/123/access_tokens"):
            claims = jwt.decode(headers["Authorization"].split(" ", 1)[1], key.public_key(), algorithms=["RS256"])
            assert claims["iss"] == "app-client-id"
            tokens.append(f"installation-token-{len(tokens) + 1}")
            expiry = datetime.now(timezone.utc) + (
                timedelta(seconds=10) if len(tokens) == 1 else timedelta(hours=1)
            )
            result = {"token": tokens[-1], "expires_at": expiry.strftime("%Y-%m-%dT%H:%M:%SZ")}
            return 201, {"content-type": "application/json"}, json.dumps(result)
        assert headers["Authorization"] == f"token {tokens[-1]}"
        if url.endswith("/graphql"):
            result = {"data": {"node": issue}}
        elif url == "/repos/example/repo":
            result = {"id": 1, "name": "repo", "full_name": "example/repo", "url": "https://api.github.com/repos/example/repo"}
        elif url == "/repos/example/repo/issues/42":
            result = {"number": 42, "url": "https://api.github.com/repos/example/repo/issues/42"}
        elif url == "/repos/example/repo/issues/42/comments":
            assert method == "POST"
            assert json.loads(body)["body"] == "Review result"
            result = {"id": 1, "html_url": "https://github.com/example/repo/issues/42#issuecomment-1"}
        else:
            pytest.fail(f"Unexpected request: {method} {url}")
        return 200, {"content-type": "application/json"}, json.dumps(result)

    monkeypatch.setattr(Requester, "_Requester__requestRaw", request_raw)
    instance = GitHubIssueAdapter.from_env()
    try:
        assert instance.get_by_node_id("I_123").number == 42
        fetched_issue = instance.get_by_node_id("I_123")
        assert fetched_issue.number == 42
        assert instance.create_comment(fetched_issue, "Review result").endswith("#issuecomment-1")
    finally:
        instance.close()
    assert len(tokens) == 2
    assert sum(url.endswith("/graphql") for _, url in received) == 2
