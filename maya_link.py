"""Maya-side operations the picker UI calls into.

Imports of `maya.cmds` are deferred to each function so this module is
importable outside Maya (its functions will raise at call time instead of
import time). UI code wraps calls in try/except for the standalone case.
"""

# Namespaces Maya always creates; never shown in the picker dropdown.
_BUILTIN_NAMESPACES = ("UI", "shared")


def list_namespaces():
    """Top-level and nested user namespaces in the current scene. Names are
    returned as Maya reports them (no leading colon)."""
    from maya import cmds

    names = cmds.namespaceInfo(":", listOnlyNamespaces=True, recurse=True) or []
    return [n for n in names if n not in _BUILTIN_NAMESPACES]


def selection_namespace() -> str:
    """Namespace of the first selected node, or "" if the selection is empty
    or in the root namespace. Handles nested namespaces (returns the full
    prefix, e.g. 'rig:char1')."""
    from maya import cmds

    sel = cmds.ls(selection=True) or []
    if not sel:
        return ""
    return sel[0].rpartition(":")[0]


def select_nodes(names):
    """Select `names` in Maya, skipping any that don't exist. Returns the
    list of names that were missing so the caller can surface a warning."""
    from maya import cmds

    if not names:
        cmds.select(clear=True)
        return []
    existing = [n for n in names if cmds.objExists(n)]
    missing = [n for n in names if not cmds.objExists(n)]
    if existing:
        cmds.select(existing, replace=True)
    else:
        cmds.select(clear=True)
    return missing


def selection_bare_names():
    """Return the bare names (no namespace) of every currently-selected
    node, in selection order. Used by the picker's property panel to
    populate a button's target list from the user's Maya selection."""
    from maya import cmds

    sel = cmds.ls(selection=True) or []
    return [n.rpartition(":")[2] for n in sel]
