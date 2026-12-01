"""Resolve the executable of a command before spawning it.

On Windows, ``npm``, ``npx`` and ``mvn`` are batch files (``npm.cmd``...).
``subprocess`` only launches an ``.exe`` from a bare name, so it raises
``FileNotFoundError`` even though the tool is installed. ``shutil.which``
applies ``PATHEXT`` and finds them. No ``shell=True`` is involved.
On Linux/macOS the resolved path is equivalent to the bare name.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence


class ProgramNotFound(FileNotFoundError):
    """The program is not on PATH. ``filename`` always names it."""

    def __init__(self, program: str):
        super().__init__(2, f"Command not found: {program}", program)
        self.program = program


def resolve_command(command: Sequence[str]) -> list[str]:
    """Return ``command`` with its first element resolved for spawning.

    * A program given with a path (``./gradlew``, ``/usr/bin/git``) is left
      alone: it is relative to the child's ``cwd``, not to ours.
    * A bare name is looked up with ``shutil.which`` (``PATHEXT`` aware).
      On Windows the resolved path (``...\\npm.cmd``) is what gets spawned. On
      POSIX the bare name already works, so it is kept unchanged.
    * If the program cannot be found, ``ProgramNotFound`` (a
      ``FileNotFoundError``) is raised and names it.
    """
    parts = [str(p) for p in command]
    if not parts:
        raise ProgramNotFound("<empty command>")
    program = parts[0]
    if os.sep in program or (os.altsep and os.altsep in program):
        return parts
    resolved = shutil.which(program)
    if resolved is None:
        raise ProgramNotFound(program)
    if os.name == "nt":
        parts[0] = resolved
    return parts
