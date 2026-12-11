"""Links out of a project, as anyone on this system can make them."""

import os
from pathlib import Path


def link_folder(link: Path, target: Path) -> None:
    """``link`` leads to the folder ``target``: a symlink, or on Windows, where
    that needs a privilege, a junction, which needs none."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def link_file(link: Path, target: Path) -> None:
    """``link`` is a symlink to the file ``target``. Not made where Windows
    refuses the privilege: it has no other link to a file that can be told
    from the file itself, so use it beside ``link_folder``."""
    try:
        link.symlink_to(target)
    except OSError as e:
        if getattr(e, "winerror", None) != 1314:  # ERROR_PRIVILEGE_NOT_HELD
            raise
