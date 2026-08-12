"""Exceptions métier du plugin tasks."""


class TaskNotFoundError(Exception):
    def __init__(self, task_id: int) -> None:
        super().__init__(f"Tâche {task_id} introuvable")
        self.task_id = task_id


class CommentNotFoundError(Exception):
    def __init__(self, comment_id: int) -> None:
        super().__init__(f"Commentaire {comment_id} introuvable")
        self.comment_id = comment_id


class InvalidStatusTransitionError(Exception):
    def __init__(self, from_status: str, to_status: str) -> None:
        super().__init__(f"Transition {from_status!r} → {to_status!r} non autorisée")
        self.from_status = from_status
        self.to_status = to_status


class ForbiddenError(Exception):
    def __init__(self, reason: str = "Action non autorisée") -> None:
        super().__init__(reason)
