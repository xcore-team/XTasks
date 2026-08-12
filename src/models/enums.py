"""Enums du plugin tasks."""

from enum import Enum


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class TaskType(str, Enum):
    TASK = "task"
    BUG = "bug"
    FEATURE = "feature"
    IMPROVEMENT = "improvement"
    OPS = "ops"
    HR = "hr"
    OTHER = "other"


class ActivityAction(str, Enum):
    """Actions traçables dans task_activities."""

    CREATED = "created"
    STATUS_CHANGED = "status_changed"
    FIELD_UPDATED = "field_updated"
    ASSIGNED = "assigned"
    REASSIGNED = "reassigned"
    PROGRESS_UPDATED = "progress_updated"
    COMMENTED = "commented"
    COMMENT_EDITED = "comment_edited"
    COMMENT_DELETED = "comment_deleted"
    STEP_UPDATED = "step_updated"
    DUE_DATE_CHANGED = "due_date_changed"
    PRIORITY_CHANGED = "priority_changed"
    DELETED = "deleted"
    RESTORED = "restored"
    ARCHIVED = "archived"
    PURGED = "purged"


# Transitions de statut autorisées : {from: [to, ...]}
ALLOWED_TRANSITIONS: dict[str, list[str]] = {
    TaskStatus.PENDING: [
        TaskStatus.IN_PROGRESS,
        TaskStatus.CANCELLED,
    ],
    TaskStatus.IN_PROGRESS: [
        TaskStatus.COMPLETED,
        TaskStatus.BLOCKED,
        TaskStatus.CANCELLED,
    ],
    TaskStatus.BLOCKED: [
        TaskStatus.IN_PROGRESS,
        TaskStatus.CANCELLED,
    ],
    TaskStatus.COMPLETED: [],
    TaskStatus.CANCELLED: [],
}
