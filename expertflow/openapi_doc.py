"""Hand-checked inventory of API routes in ``expertflow.server.Handler``.

The list follows ``handle_request`` branch by branch. It is not produced by a
web framework. ``/api/health`` does not test ``method``, so every verb the
handler implements reaches that branch before the login check.
"""

from __future__ import annotations

NOTE = "由当前路由手写对照，不是框架生成的 OpenAPI"

# (method, path, login). login is False only for branches that respond
# before require(user is not None).
_ROUTES: tuple[tuple[str, str, bool], ...] = (
    ("GET", "/api/health", False),
    ("POST", "/api/health", False),
    ("PATCH", "/api/health", False),
    ("HEAD", "/api/health", False),
    ("GET", "/api/bootstrap", False),
    ("POST", "/api/auth/reset", False),
    ("GET", "/api/recruitment/public", False),
    ("POST", "/api/auth/login", False),
    ("POST", "/api/auth/demo", False),
    ("POST", "/api/auth/register", False),
    ("GET", "/api/me", True),
    ("POST", "/api/auth/logout", True),
    ("POST", "/api/auth/password", True),
    ("GET", "/api/dashboard", True),
    ("GET", "/api/projects", True),
    ("POST", "/api/projects", True),
    ("GET", "/api/projects/{id}", True),
    ("POST", "/api/projects/{id}/config", True),
    ("POST", "/api/projects/{id}/status", True),
    ("POST", "/api/projects/{id}/tasks", True),
    ("POST", "/api/projects/{id}/assign", True),
    ("POST", "/api/projects/{id}/aggregate", True),
    ("GET", "/api/projects/{id}/export", True),
    ("GET", "/api/tasks/available", True),
    ("GET", "/api/tasks/{id}", True),
    ("POST", "/api/tasks/{id}/claim", True),
    ("POST", "/api/tasks/{id}/adjudicate", True),
    ("GET", "/api/assignments", True),
    ("POST", "/api/assignments/{id}/draft", True),
    ("POST", "/api/assignments/{id}/submit", True),
    ("POST", "/api/assignments/{id}/release", True),
    ("POST", "/api/assignments/{id}/reclaim", True),
    ("GET", "/api/reviews", True),
    ("POST", "/api/submissions/{id}/review", True),
    ("POST", "/api/submissions/{id}/appeal", True),
    ("POST", "/api/appeals/{id}/resolve", True),
    ("GET", "/api/experts", True),
    ("POST", "/api/users", True),
    ("POST", "/api/users/{id}/status", True),
    ("POST", "/api/applications/{id}/review", True),
    ("GET", "/api/qualification", True),
    ("POST", "/api/qualification", True),
    ("GET", "/api/ledger", True),
    ("POST", "/api/payouts", True),
    ("POST", "/api/payouts/{id}/confirm", True),
    ("POST", "/api/payouts/{id}/cancel", True),
    ("GET", "/api/payouts/export", True),
    ("GET", "/api/analytics", True),
    ("GET", "/api/audit", True),
    ("GET", "/api/audit/verify", True),
    ("GET", "/api/feedback", True),
    ("POST", "/api/feedback", True),
    ("PATCH", "/api/feedback/{id}", True),
    ("GET", "/api/experiments", True),
    ("POST", "/api/experiments", True),
    ("POST", "/api/attachments", True),
    ("GET", "/api/attachments/{id}", True),
    ("GET", "/api/integrations", True),
    ("POST", "/api/integrations/sync", True),
    ("GET", "/api/notifications", True),
    ("POST", "/api/notifications/{id}/read", True),
    ("GET", "/api/jobs", True),
    ("POST", "/api/jobs", True),
    ("POST", "/api/jobs/pump", True),
    ("GET", "/api/jobs/{id}", True),
    ("POST", "/api/jobs/{id}/cancel", True),
    ("POST", "/api/jobs/{id}/retry", True),
    ("POST", "/api/projects/{id}/import-preview", True),
    ("GET", "/api/projects/{id}/tasks-page", True),
    ("GET", "/api/projects/{id}/datasets", True),
    ("POST", "/api/projects/{id}/datasets", True),
    ("POST", "/api/datasets/{id}/revoke", True),
    ("GET", "/api/datasets/{id}/download", True),
    ("POST", "/api/tasks/{id}/quarantine", True),
    ("POST", "/api/tasks/{id}/restore", True),
    ("POST", "/api/tasks/{id}/cancel", True),
    ("GET", "/api/assignments/{id}/drafts", True),
    ("GET", "/api/ledger/adjustments", True),
    ("POST", "/api/ledger/adjustments", True),
    ("POST", "/api/ledger/adjustments/{id}", True),
    ("GET", "/api/recruitment", True),
    ("POST", "/api/recruitment", True),
    ("POST", "/api/recruitment/{id}", True),
    ("GET", "/api/reference-library", True),
    ("POST", "/api/assist", True),
    ("POST", "/api/ops/backup", True),
)


def document() -> dict:
    """Return path, method, and whether the route requires a logged-in session."""
    return {
        "note": NOTE,
        "paths": [
            {"path": path, "method": method, "login": login}
            for method, path, login in _ROUTES
        ],
    }
