import importlib
import pkgutil
import sys

import pytest

from piano_app.domain.score.document.services.mutation.engine.factory import (
    build_handler_registry,
)
from piano_app.domain.score.document.services.mutation.instructions import actions
from piano_app.domain.score.document.services.mutation.instructions.actions.base import (
    CreateMutationAction,
    DeleteMutationAction,
    MutationAction,
    UpdateMutationAction,
)

_ROLE_BASES: set[type[MutationAction]] = {
    MutationAction,
    CreateMutationAction,
    DeleteMutationAction,
    UpdateMutationAction,
}


def _concrete_actions() -> set[type[MutationAction]]:
    """Every action class of the actions package; each of its modules is imported first, so
    none is missed for want of an import."""
    for module in pkgutil.walk_packages(actions.__path__, prefix=f"{actions.__name__}."):
        importlib.import_module(module.name)

    found: set[type[MutationAction]] = set()
    pending: list[type[MutationAction]] = [MutationAction]
    while pending:
        action_type: type[MutationAction] = pending.pop()
        for subclass in action_type.__subclasses__():
            pending.append(subclass)
            if not subclass.__module__.startswith(actions.__name__):
                continue

            # a slotted dataclass replaces its class, and the replaced one may linger among
            # the subclasses: only the class its module names counts
            if getattr(sys.modules[subclass.__module__], subclass.__name__, None) is subclass:
                found.add(subclass)

    return found - _ROLE_BASES


@pytest.mark.unit
def test_every_action_has_a_handler() -> None:
    assert set(build_handler_registry()._handlers) == _concrete_actions()
