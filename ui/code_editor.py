"""CodeEdit — a Python code editor for the picker's per-button script field.

Syntax highlighting + VS Code-style autocomplete over `maya.cmds` and the
host package (e.g. `megarig_maya`), ported from node_graph's editor so the two
tools feel the same. Self-contained within the picker package so the folder
still ports cleanly to another host project.
"""

import builtins
import keyword
import re

from . import completion
from .qt import QtCore, QtGui, QtWidgets, Qt


class _PyHighlighter(QtGui.QSyntaxHighlighter):
    """Lightweight Python syntax highlighter for the script editor.

    Rule-based (not a full tokenizer), so a couple of edge cases are
    imperfect (e.g. a quote inside a comment) — good enough to make scripts
    readable. Triple-quoted strings are tracked across lines via block state.
    """

    _TRIPLES = (("'''", 1), ('"""', 2))

    def __init__(self, document):
        super().__init__(document)

        def _fmt(color, italic=False):
            f = QtGui.QTextCharFormat()
            f.setForeground(QtGui.QColor(color))
            if italic:
                f.setFontItalic(True)
            return f

        self._fmt_string = _fmt("#ce9178")
        self._fmt_comment = _fmt("#6a9955", italic=True)

        kws = keyword.kwlist
        builtin_names = [n for n in dir(builtins) if not n.startswith("_") and n not in kws]

        # (regex, format, capture-group-to-colour)
        self._rules = [
            (re.compile(r"\b(?:" + "|".join(kws) + r")\b"), _fmt("#569cd6"), 0),
            (re.compile(r"\b(?:" + "|".join(builtin_names) + r")\b"), _fmt("#4ec9b0"), 0),
            (re.compile(r"\b[0-9]+(?:\.[0-9]+)?\b"), _fmt("#b5cea8"), 0),
            (re.compile(r"@\w+"), _fmt("#dcdcaa"), 0),
            (re.compile(r"\b(?:def|class)\s+(\w+)"), _fmt("#dcdcaa"), 1),
            (re.compile(r"\bself\b"), _fmt("#9cdcfe", italic=True), 0),
        ]
        self._comment_re = re.compile(r"#[^\n]*")
        self._string_res = (
            re.compile(r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"'),
            re.compile(r"'[^'\\\n]*(?:\\.[^'\\\n]*)*'"),
        )

    def highlightBlock(self, text):
        for rx, fmt, grp in self._rules:
            for m in rx.finditer(text):
                start, end = m.span(grp)
                if start >= 0:
                    self.setFormat(start, end - start, fmt)

        # Comments first, then strings, so a '#' inside a string wins.
        for m in self._comment_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._fmt_comment)
        for rx in self._string_res:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), self._fmt_string)

        self._highlight_multiline(text)

    def _highlight_multiline(self, text):
        self.setCurrentBlockState(0)
        n = len(text)
        i = 0

        prev = self.previousBlockState()
        if prev in (1, 2):
            delim = "'''" if prev == 1 else '"""'
            end = text.find(delim)
            if end == -1:
                self.setFormat(0, n, self._fmt_string)
                self.setCurrentBlockState(prev)
                return
            self.setFormat(0, end + 3, self._fmt_string)
            i = end + 3

        while i < n:
            nxt = None
            for delim, state in self._TRIPLES:
                pos = text.find(delim, i)
                if pos != -1 and (nxt is None or pos < nxt[0]):
                    nxt = (pos, delim, state)
            if nxt is None:
                break
            pos, delim, state = nxt
            end = text.find(delim, pos + 3)
            if end == -1:
                self.setFormat(pos, n - pos, self._fmt_string)
                self.setCurrentBlockState(state)
                return
            self.setFormat(pos, end + 3 - pos, self._fmt_string)
            i = end + 3


class CodeEdit(QtWidgets.QPlainTextEdit):
    """Multi-line code editor with Python highlighting.

    - Emits `editing_finished` on focus-out (commit-on-blur, like QLineEdit).
    - Tab inserts four spaces; with a selection, Tab/Shift+Tab indent and
      dedent the selected lines.
    - Ctrl+wheel zooms the font in/out.
    - VS Code-style autocomplete: Ctrl+Space (or typing) pops a completer over
      in-scope names and `base.member` lookups. The candidate scope is supplied
      lazily by a provider callback (see `set_scope_provider`).
    """

    editing_finished = QtCore.Signal()

    _INDENT = "    "

    # Below this many typed characters, name completion won't auto-pop (it
    # still opens on demand via Ctrl+Space). Member completion always pops.
    _MIN_AUTO_PREFIX = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        font = QtGui.QFont("Consolas")
        font.setStyleHint(QtGui.QFont.Monospace)
        font.setFixedPitch(True)
        font.setPointSize(10)
        self.setFont(font)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.setTabChangesFocus(False)

        space_w = QtGui.QFontMetricsF(font).horizontalAdvance(" ")
        try:
            self.setTabStopDistance(4 * space_w)
        except AttributeError:  # older PySide2
            self.setTabStopWidth(int(4 * space_w))

        self._highlighter = _PyHighlighter(self.document())

        self._scope_provider = None
        self._completer = QtWidgets.QCompleter(self)
        self._completer.setWidget(self)
        self._completer.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
        self._completer.setCaseSensitivity(Qt.CaseSensitive)
        self._completer.activated[str].connect(self._insert_completion)

    def set_scope_provider(self, provider) -> None:
        """Register a zero-arg callable returning a `completion.Scope`.

        Called each time the popup is (re)computed so the candidate set stays
        current with this button's own imports/assignments."""
        self._scope_provider = provider

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editing_finished.emit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y()
            if delta > 0:
                self.zoomIn(1)
            elif delta < 0:
                self.zoomOut(1)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        mod = event.modifiers()
        popup = self._completer.popup()

        # While the popup is open it owns acceptance / navigation keys.
        if popup.isVisible():
            if key == Qt.Key_Tab:
                self._insert_completion(self._completer.currentCompletion())
                popup.hide()
                event.accept()
                return
            if key == Qt.Key_Escape:
                popup.hide()
                event.accept()
                return
            if key in (
                Qt.Key_Enter,
                Qt.Key_Return,
                Qt.Key_Up,
                Qt.Key_Down,
                Qt.Key_PageUp,
                Qt.Key_PageDown,
            ):
                # Enter is accepted via the completer's `activated` signal;
                # arrows move the popup selection. Let the completer handle them.
                event.ignore()
                return

        # Ctrl+Space: force the popup regardless of prefix length.
        if (mod & Qt.ControlModifier) and key == Qt.Key_Space:
            self._show_completions(explicit=True)
            event.accept()
            return

        if key == Qt.Key_Backtab or (key == Qt.Key_Tab and mod & Qt.ShiftModifier):
            self._shift_indent(-1)
            event.accept()
            return
        if key == Qt.Key_Tab and not (mod & (Qt.ControlModifier | Qt.AltModifier)):
            cursor = self.textCursor()
            if cursor.hasSelection():
                self._shift_indent(1)
            else:
                cursor.insertText(self._INDENT)
            event.accept()
            return

        super().keyPressEvent(event)

        if key in (Qt.Key_Backspace, Qt.Key_Delete):
            if popup.isVisible():
                self._show_completions(explicit=False)
            return
        if event.text():
            self._maybe_autocomplete(event.text())

    # --- Autocomplete -----------------------------------------------------

    def _left_of_cursor(self) -> str:
        cursor = self.textCursor()
        return cursor.block().text()[: cursor.positionInBlock()]

    def _maybe_autocomplete(self, text: str) -> None:
        """Auto-pop the completer after a `.` or once a name prefix is long
        enough; dismiss it when a non-identifier character is typed."""
        if text == ".":
            self._show_completions(explicit=False)
            return
        if text.isalnum() or text == "_":
            self._show_completions(explicit=False)
            return
        if self._completer.popup().isVisible():
            self._completer.popup().hide()

    def _show_completions(self, explicit: bool) -> None:
        completer = self._completer
        popup = completer.popup()
        if self._scope_provider is None:
            return
        try:
            scope = self._scope_provider()
        except Exception:
            return
        if scope is None:
            return

        base, prefix = completion.parse_context(self._left_of_cursor())
        if base is not None:
            candidates = scope.members(base)
        else:
            if not explicit and len(prefix) < self._MIN_AUTO_PREFIX:
                popup.hide()
                return
            candidates = sorted(scope.names)
        if not prefix.startswith("_"):
            candidates = [c for c in candidates if not c.startswith("_")]
        if not candidates:
            popup.hide()
            return

        completer.setModel(QtCore.QStringListModel(candidates, completer))
        completer.setCompletionPrefix(prefix)
        if completer.completionCount() == 0:
            popup.hide()
            return
        popup.setCurrentIndex(completer.completionModel().index(0, 0))

        rect = self.cursorRect()
        rect.setWidth(
            popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 24
        )
        completer.complete(rect)

    def _insert_completion(self, text: str) -> None:
        if not text:
            return
        cursor = self.textCursor()
        prefix = self._completer.completionPrefix()
        cursor.movePosition(
            QtGui.QTextCursor.Left, QtGui.QTextCursor.KeepAnchor, len(prefix)
        )
        cursor.removeSelectedText()
        cursor.insertText(text)
        self.setTextCursor(cursor)

    def _shift_indent(self, direction):
        """Indent (`direction > 0`) or dedent every block touched by the
        current selection by one four-space level."""
        cursor = self.textCursor()
        doc = self.document()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        first = doc.findBlock(start).blockNumber()
        last = doc.findBlock(end).blockNumber()
        # A selection ending exactly at a block start shouldn't pull that
        # block in.
        if end > start and doc.findBlock(end).position() == end and last > first:
            last -= 1

        cursor.beginEditBlock()
        for bn in range(first, last + 1):
            block = doc.findBlockByNumber(bn)
            edit = QtGui.QTextCursor(block)
            if direction > 0:
                edit.insertText(self._INDENT)
            else:
                text = block.text()
                remove = min(len(self._INDENT), len(text) - len(text.lstrip(" ")))
                for _ in range(remove):
                    edit.deleteChar()
        cursor.endEditBlock()
