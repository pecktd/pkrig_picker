"""Autocomplete backend for the picker's per-button Python script editor.

Pure Python (no Qt) so it can be unit-tested outside Maya. Two tiers:

- **Tier 1 — names in scope:** Python keywords, builtins, a few names
  commonly available to picker scripts (``cmds``/``mc`` -> ``maya.cmds`` and
  the host package, e.g. ``megarig_maya``), plus every name imported or
  assigned at module level in the current editor text.
- **Tier 2 — member completion:** when the token under the cursor is
  ``base.prefix`` and ``base`` resolves to a live module/object, offer
  ``dir(obj)``. Because the picker runs inside a live Maya session this beats
  static analysis for ``maya.cmds`` (a C-generated module with no stubs).

Only import statements are executed (importing trusted studio modules is
cheap and idempotent); script *bodies* are never run, just parsed with ``ast``.

Adapted from ``node_graph.ui.completion``, trimmed of the graph-node scope —
a picker button's script has no upstream nodes, just its own text.
"""

import ast
import builtins
import importlib
import keyword
import re
from typing import Dict, List, Optional, Tuple


# Derived from the top-level package this module is imported under (e.g.
# "megarig_maya" here, "pkrig4" if the picker folder is dropped into pkrig4).
_HOST_PACKAGE = (__package__ or "").split(".", 1)[0] or "picker"

# Convenience names offered even before the user imports them: picker scripts
# run in Maya's __main__ where `cmds` is the usual maya.cmds alias.
_CONVENIENCE = {
    "cmds": ("import", "maya.cmds"),
    "mc": ("import", "maya.cmds"),
}

# base.prefix under the cursor: group(1) = dotted base (optional),
# group(2) = the partial member/name being typed (optional). Each dotted
# segment of the base may carry integer subscripts (`ctrls[0]`).
_IDENT_SUB = r"[A-Za-z_]\w*(?:\[-?\d+\])*"
_CONTEXT_RE = re.compile(
    r"(?:(" + _IDENT_SUB + r"(?:\." + _IDENT_SUB + r")*)\.)?([A-Za-z_]\w*)?$"
)

# One base segment: a name plus any trailing integer subscripts.
_SEGMENT_RE = re.compile(r"^([A-Za-z_]\w*)((?:\[-?\d+\])*)$")


def _try_import(dotted: str):
    """Import `dotted` and return the module, or None on any failure.

    Cheap: already-imported modules come straight from sys.modules. Outside
    Maya, `maya.*` imports simply fail and member completion is skipped."""
    if not dotted:
        return None
    try:
        return importlib.import_module(dotted)
    except Exception:
        return None


def _public_dir(obj) -> List[str]:
    try:
        return [n for n in dir(obj) if not n.startswith("__")]
    except Exception:
        return []


def _walk_and_dir(obj, parts: List[str]) -> List[str]:
    """`getattr`-walk `parts` from `obj` (honouring integer subscripts like
    `ctrls[0]`), then list the result's public members. Returns [] if any step
    is missing (so completion just goes quiet rather than guessing)."""
    for part in parts:
        m = _SEGMENT_RE.match(part)
        if m is None:
            return []
        obj = getattr(obj, m.group(1), None)
        if obj is None:
            return []
        for index in re.findall(r"-?\d+", m.group(2)):
            try:
                obj = obj[int(index)]
            except (IndexError, KeyError, TypeError):
                return []
            if obj is None:
                return []
    return _public_dir(obj)


class Scope:
    """A resolved completion namespace built from one or more source strings.

    `names` is the flat Tier-1 candidate set. `resolvers` maps a bound name to
    a spec describing how to obtain its live object for Tier-2 member lookup:
    ``("import", dotted)`` or ``("from", module, attr)``.
    """

    def __init__(self):
        self.names = set()
        self.resolvers: Dict[str, tuple] = {}
        self._cache: Dict[str, object] = {}

    # --- construction -----------------------------------------------------

    def add_baseline(self, host_package: str = _HOST_PACKAGE) -> None:
        self.names.update(keyword.kwlist)
        self.names.update(n for n in dir(builtins) if not n.startswith("_"))
        for name, spec in _CONVENIENCE.items():
            self.names.add(name)
            self.resolvers.setdefault(name, spec)
        if host_package:
            self.names.add(host_package)
            self.resolvers.setdefault(host_package, ("import", host_package))

    def ingest(self, source: str) -> None:
        """Fold the module-level imports/assignments of `source` into scope.

        Tolerates a syntactically incomplete document (the user is mid-edit)
        by falling back to parsing individual import lines."""
        if not source:
            return
        try:
            self._ingest_body(ast.parse(source).body)
            return
        except SyntaxError:
            pass
        for line in source.splitlines():
            s = line.strip()
            if not (s.startswith("import ") or s.startswith("from ")):
                continue
            try:
                self._ingest_body(ast.parse(s).body)
            except SyntaxError:
                continue

    def _ingest_body(self, body) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                self._ingest_import(node)
            elif isinstance(node, ast.ImportFrom):
                self._ingest_import_from(node)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    self._add_target(target)
            elif isinstance(node, ast.AnnAssign):
                self._add_target(node.target)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.names.add(node.name)

    def _ingest_import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.asname:
                self.names.add(alias.asname)
                self.resolvers[alias.asname] = ("import", alias.name)
            else:
                top = alias.name.split(".")[0]
                self.names.add(top)
                self.resolvers[top] = ("import", top)

    def _ingest_import_from(self, node: ast.ImportFrom) -> None:
        if node.level or not node.module:  # relative import — can't resolve
            return
        for alias in node.names:
            if alias.name == "*":
                self._ingest_star(node.module)
                continue
            bound = alias.asname or alias.name
            self.names.add(bound)
            self.resolvers[bound] = ("from", node.module, alias.name)

    def _ingest_star(self, module: str) -> None:
        obj = _try_import(module)
        if obj is None:
            return
        exported = getattr(obj, "__all__", None)
        if exported is not None:
            self.names.update(str(n) for n in exported)
        else:
            self.names.update(n for n in dir(obj) if not n.startswith("_"))

    def _add_target(self, target) -> None:
        if isinstance(target, ast.Name):
            self.names.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                self._add_target(elt)

    # --- lookup -----------------------------------------------------------

    def members(self, base: str) -> List[str]:
        """Members for a dotted `base`: `dir()` of whatever `base` resolves to
        as a live object (dunders removed)."""
        obj = self._resolve(base)
        return _public_dir(obj) if obj is not None else []

    def _resolve(self, base: str):
        if base in self._cache:
            return self._cache[base]
        obj = self._resolve_uncached(base)
        self._cache[base] = obj
        return obj

    def _resolve_uncached(self, base: str):
        parts = base.split(".")
        head = parts[0]
        spec = self.resolvers.get(head)
        obj = self._resolve_spec(spec) if spec is not None else _try_import(head)
        if obj is None:
            # Last-ditch: the whole dotted path may be an importable module
            # (e.g. `maya.cmds` used without an alias).
            return _try_import(base)
        for part in parts[1:]:
            if obj is None:
                return None
            nxt = getattr(obj, part, None)
            if nxt is None:
                mod_name = getattr(obj, "__name__", None)
                if mod_name:
                    nxt = _try_import(mod_name + "." + part)
            obj = nxt
        return obj

    @staticmethod
    def _resolve_spec(spec):
        if spec is None:
            return None
        kind = spec[0]
        if kind == "import":
            return _try_import(spec[1])
        # ("from", module, attr): a submodule takes priority over an attribute.
        _, module, attr = spec
        sub = _try_import(module + "." + attr)
        if sub is not None:
            return sub
        mod = _try_import(module)
        return getattr(mod, attr, None) if mod is not None else None


def parse_context(left_text: str) -> Tuple[Optional[str], str]:
    """Split the text left of the cursor into (dotted_base, partial_prefix).

    ``"cmds.crea"`` -> ``("cmds", "crea")``; ``"foo"`` -> ``(None, "foo")``;
    ``"megarig_maya.core."`` -> ``("megarig_maya.core", "")``."""
    m = _CONTEXT_RE.search(left_text)
    if not m:
        return None, ""
    return m.group(1), m.group(2) or ""


def build_scope(current_text: str, host_package: str = _HOST_PACKAGE) -> Scope:
    """Assemble the completion scope for a picker button's script: baseline
    names (keywords, builtins, `cmds`/`mc`, the host package) plus whatever the
    current editor text imports or assigns at module level."""
    scope = Scope()
    scope.add_baseline(host_package)
    if current_text:
        scope.ingest(current_text)
    return scope
