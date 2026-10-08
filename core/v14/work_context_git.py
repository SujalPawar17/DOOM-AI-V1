"""V14.9 Git evidence for Work Context — thin wrapper around the EXISTING, already-security-reviewed
core.v12.integrations.connectors.LocalGitConnector (read-only git inspection: status/current_branch/
log; subprocess with shell=False and a fixed argv, 4s timeout). No new git execution path is added
here; this module only decides WHEN to ask it and shapes the answer for WorkContext.

LocalGitConnector's actions are all risk="LOW" and non-mutating, so IntegrationGateway.invoke() never
requires approval for them (needs_approval = action.mutates or risk >= MEDIUM) -- reusing it here adds
no new security surface and needs no approval wiring of its own.
"""

from __future__ import annotations

from typing import Any, Dict

_OWNER = "work_context"  # a fixed, local-only identity label; never a request-supplied owner_id
_SESSION = "work_context_internal"  # session_required just needs request/identity to agree; neither is a real session


def collect_git_evidence(repo_path: str) -> Dict[str, str]:
    """Best-effort {"repository": <folder name>, "branch": <name>} for an already-resolved, existing
    directory. Never raises; returns {} if it is not a git repository or the probe fails/times out."""
    try:
        import os
        from core.v12.integrations.connectors import LocalGitConnector
        from core.v12.integrations import ConnectorRegistry, ConnectorRequest, ConnectorStatus, IntegrationGateway
    except Exception:
        return {}
    if not repo_path or not os_path_isdir_safe(repo_path):
        return {}
    registry = ConnectorRegistry()
    registry.register(LocalGitConnector({_OWNER: repo_path}))
    gateway = IntegrationGateway(registry)
    try:
        identity = _identity()
        request = ConnectorRequest.make(_OWNER, _SESSION, "git", "current_branch")
        result = gateway.invoke(request, identity)
        if result.status is not ConnectorStatus.SUCCESS:
            return {}
        branch = str((result.output or {}).get("branch") or "").strip()
        if not branch:
            return {}
        return {"repository": os.path.basename(os.path.abspath(repo_path)), "branch": branch}
    except Exception:
        return {}
    finally:
        try:
            gateway.shutdown()
        except Exception:
            pass


def os_path_isdir_safe(path: str) -> bool:
    import os
    try:
        return os.path.isdir(path)
    except Exception:
        return False


def _identity() -> Any:
    from core.v12.integrations import IntegrationIdentity
    return IntegrationIdentity(_OWNER, _SESSION)
