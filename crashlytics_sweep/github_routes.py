"""Build GitHub REST routes for repository lookup and durable issue links."""

API_ROOT = "https://api.github.com"


def github_repository_lookup_url(name: str) -> str:
    return f"{API_ROOT}/repos/{name}"


def github_repository_url(repository_id: int) -> str:
    return f"{API_ROOT}/repositories/{repository_id}"


def github_issues_url(repository_id: int) -> str:
    return f"{github_repository_url(repository_id)}/issues"


def github_issue_url(repository_id: int, number: int) -> str:
    return f"{github_issues_url(repository_id)}/{number}"
