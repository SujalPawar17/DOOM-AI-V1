"""
DOOM V15.2 — Controlled Execution & Integrations: execution plan models.

Structured plans for controlled execution with explicit risk classification,
approval requirements, and verification strategies.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class PlanStatus(str, Enum):
    """Lifecycle status of an execution plan."""
    DRAFT = "DRAFT"                  # Being created/modified
    VALIDATED = "VALIDATED"          # Plan structure validated
    PENDING_APPROVAL = "PENDING_APPROVAL"  # Waiting for owner approval
    APPROVED = "APPROVED"            # Approved, ready for execution
    REJECTED = "REJECTED"            # Owner rejected
    EXECUTING = "EXECUTING"          # Execution in progress
    COMPLETED = "COMPLETED"          # All steps executed and verified
    PARTIAL = "PARTIAL"              # Some steps completed, others failed/blocked
    FAILED = "FAILED"                # Execution failed
    CANCELLED = "CANCELLED"          # Cancelled by owner
    EXPIRED = "EXPIRED"              # Approval expired


class RiskLevel(str, Enum):
    """Explicit risk classification for actions."""
    LOW = "LOW"           # Read-only, no side effects
    MEDIUM = "MEDIUM"     # Mutating within workspace, requires approval
    HIGH = "HIGH"         # Destructive or external, requires explicit authorization
    CRITICAL = "CRITICAL" # Publishing, irreversible, never auto-approved


class ActionCategory(str, Enum):
    """Categories of controlled actions."""
    READ_FILE = "READ_FILE"
    WRITE_FILE = "WRITE_FILE"
    CREATE_DIRECTORY = "CREATE_DIRECTORY"
    COPY_FILE = "COPY_FILE"
    LIST_DIRECTORY = "LIST_DIRECTORY"
    SEARCH_CODE = "SEARCH_CODE"
    RUN_TESTS = "RUN_TESTS"
    GIT_STATUS = "GIT_STATUS"
    GIT_DIFF = "GIT_DIFF"
    GIT_LOG = "GIT_LOG"
    ANALYZE_PROJECT = "ANALYZE_PROJECT"
    INSPECT_WORKSPACE = "INSPECT_WORKSPACE"


class VerificationStrategy(str, Enum):
    """How to verify an action completed successfully."""
    FILE_EXISTS = "FILE_EXISTS"
    FILE_CONTENT_MATCH = "FILE_CONTENT_MATCH"
    DIRECTORY_EXISTS = "DIRECTORY_EXISTS"
    TEST_PASS = "TEST_PASS"
    EXIT_CODE_ZERO = "EXIT_CODE_ZERO"
    GIT_DIFF_MATCH = "GIT_DIFF_MATCH"
    NONE = "NONE"  # Read-only actions


@dataclass(frozen=True)
class ExecutionAction:
    """A single action within an execution plan."""
    action_id: str
    category: ActionCategory
    description: str
    target: str  # File path, directory, or resource identifier
    parameters: Dict[str, Any] = field(default_factory=dict)
    risk: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    verification: VerificationStrategy = VerificationStrategy.NONE
    depends_on: List[str] = field(default_factory=list)  # action_ids
    expected_result: str = ""  # What success looks like


@dataclass(frozen=True)
class ExecutionPlan:
    """A complete execution plan with all metadata for owner review."""
    plan_id: str
    owner_id: str
    task_id: str
    project_id: Optional[str] = None
    objective: str = ""
    actions: List[ExecutionAction] = field(default_factory=list)
    status: PlanStatus = PlanStatus.DRAFT
    risk_level: RiskLevel = RiskLevel.LOW
    required_approvals: List[str] = field(default_factory=list)  # action_ids needing approval
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    approved_at: Optional[float] = None
    approved_by: Optional[str] = None
    approval_id: Optional[str] = None  # V14 approval reference
    subject_hash: Optional[str] = None  # V14 subject hash for approval integrity validation
    execution_id: Optional[str] = None
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    verification_results: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "owner_id": self.owner_id,
            "task_id": self.task_id,
            "project_id": self.project_id,
            "objective": self.objective,
            "actions": [self._action_dict(a) for a in self.actions],
            "status": self.status.value,
            "risk_level": self.risk_level.value,
            "required_approvals": self.required_approvals,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "approved_at": self.approved_at,
            "approved_by": self.approved_by,
            "approval_id": self.approval_id,
            "subject_hash": self.subject_hash,
            "execution_id": self.execution_id,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "verification_results": self.verification_results,
        }

    @staticmethod
    def _action_dict(a: ExecutionAction) -> Dict[str, Any]:
        return {
            "action_id": a.action_id,
            "category": a.category.value,
            "description": a.description,
            "target": a.target,
            "parameters": a.parameters,
            "risk": a.risk.value,
            "requires_approval": a.requires_approval,
            "verification": a.verification.value,
            "depends_on": a.depends_on,
            "expected_result": a.expected_result,
        }


@dataclass(frozen=True)
class ExecutionRecord:
    """Record of an executed action for history and audit."""
    record_id: str
    owner_id: str
    plan_id: str
    action_id: str
    category: str
    target: str
    risk: str
    approval_ref: Optional[str] = None
    started_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    status: str = "PENDING"  # PENDING, RUNNING, COMPLETED, VERIFIED, FAILED, BLOCKED
    verification: Optional[str] = None
    error: Optional[str] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "record_id": self.record_id,
            "owner_id": self.owner_id,
            "plan_id": self.plan_id,
            "action_id": self.action_id,
            "category": self.category,
            "target": self.target,
            "risk": self.risk,
            "approval_ref": self.approval_ref,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "status": self.status,
            "verification": self.verification,
            "error": self.error,
            "evidence": self.evidence,
        }


@dataclass
class PlanModification:
    """A requested modification to an active plan."""
    modification_id: str
    plan_id: str
    owner_id: str
    action: str  # "ADD", "REMOVE", "MODIFY", "REORDER"
    action_id: Optional[str] = None
    new_action: Optional[ExecutionAction] = None
    reason: str = ""
    requested_at: float = field(default_factory=time.time)
    status: str = "PENDING"  # PENDING, APPROVED, REJECTED, APPLIED


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def create_plan_id() -> str:
    return _new_id("plan")


def create_action_id() -> str:
    return _new_id("act")


def create_record_id() -> str:
    return _new_id("rec")


def create_modification_id() -> str:
    return _new_id("mod")
