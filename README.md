# pkrig_picker

Standalone Maya rig picker — a self-contained Python package with no
dependency on any host rigging system.

The app opens **read-only by default** for animators (clicking a button
selects its controllers in Maya, then runs the button's optional embedded
Python script); **Mode → Edit Mode** (Ctrl+E) unlocks authoring
(right-click to add primitives, drag to move, bounding-box handles to
stretch, property panel to edit attrs). Push / Pull round-trips the
buttons as flat polygon meshes in the Maya scene so layouts can be edited
with Maya's modeling tools.

A picker file is a JSON document describing buttons; each button has a 2D
position, polygon outline, color, label, the Maya node(s) it selects when
clicked, an optional Python script, and an optional visibility link (a
node that hides the button when it's hidden — e.g. an IK/FK group).

## Files

- `schema.py` — JSON button-spec dataclasses (`Button`, `PickerDoc`,
  `load`, `save`) and primitive shape factories (`rectangle`,
  `regular_polygon`, `hexagon`, `octagon`, `triangle`, `hexadecagon`,
  `plus`). Maya-free; safe to import standalone.
- `maya_link.py` — thin Maya-side helpers: list namespaces, get
  namespace from selection, select nodes, test effective node
  visibility (`node_is_visible`, DAG-aware, honours ancestors and display
  layers), read the bare names of the current selection
  (`selection_bare_names`), and read a selected control's display
  override color as hex (`selection_override_color`). `maya.cmds` is
  imported inside each function so the module is importable outside Maya.
- `scene_io.py` — push the picker doc to the Maya scene as flat polygon
  meshes (one mesh per button under a `picker_canvas` group, Z=0) and
  pull it back. Each button gets its own lambert + shading engine
  (`picker_<id>_mat`), so users can tweak colors with the Attribute
  Editor / Hypershade. Label rides along on a dedicated `pickerLabel`
  string attribute and the rest (targets, script, text_scale,
  color-as-fallback) on a `pickerData` JSON string attribute. Pull
  reconstructs each mesh's ordered boundary loop from its border edges,
  so reshaping a face in Maya (moving boundary points, splitting a
  boundary edge, inserting interior edge loops) still pulls back as the
  right outline; a mesh whose border isn't one clean loop falls back to
  reading vertices in index order.
- `ui/canvas.py` — `QGraphicsScene` + view with middle-mouse pan, wheel
  zoom, and a right-click menu (edit mode only) to add a button, replace
  a selected button's outline with a catalog shape, or open the CV shape
  editor. View-mode selection drives a Maya `cmds.select` on the
  buttons' targets; clicking the background clears Maya's selection.
- `ui/button_item.py` — `ButtonItem(QGraphicsItem)`: renders a button's
  polygon, selectable always, hover-highlighted, movable in edit mode
  with a dashed bounding-box gizmo for non-uniform stretching.
- `ui/property_panel.py` — right-pane form editing id / label / color (a
  swatch opens Qt's color picker; a button also pulls the color from a
  selected control's Maya override color) / text size / targets (with
  **Grab from Maya selection**) / visibility link (with a **Get** button
  that reads it from the selection) / script (a full code editor).
  Editing the vis link with several buttons selected applies to all of
  them. Position is set by dragging on the canvas, not from the panel.
- `ui/code_editor.py` — `CodeEdit`: a `QPlainTextEdit` for the per-button
  script with Python syntax highlighting, Tab / Shift+Tab block
  indent/dedent, Ctrl+wheel font zoom, and VS Code-style autocomplete.
- `ui/completion.py` — Qt-free autocomplete backend for `CodeEdit`.
  Offers keywords, builtins, `cmds` / `mc` (→ `maya.cmds`), the host
  package, and every name imported or assigned at module level in the
  script, plus live `dir()`-based member completion for `base.member`
  (only import statements are executed; script bodies are just parsed).
- `ui/shape_edit_dialog.py` — `ShapeEditDialog`: a modal CV editor for
  one button's outline. Drag vertices individually, or rubber-band /
  shift-click to multi-select and scale the selection as a group via a
  dashed bounding-box gizmo (mirrors the main canvas's stretch handles).
  Optional grid snap. Never touches the button directly — the caller
  applies the result through `PickerScene.apply_edited_shape` so it
  joins the normal undo stack.
- `ui/app.py` — main window: File menu, Mode menu, namespace toolbar.
  Each open picker file lives in its own tab (`QTabWidget`) with its own
  scene, canvas view, property panel and file path, so several pickers
  can be open at once; namespace, edit/view mode and snap are per-tab.
- `ui/qt.py` — PySide2/6 shim.
- `ui/launch.py` — `run()` for standalone, `maya_run()` parented to Maya.

## Usage

Make sure the folder *containing* `pkrig_picker` is on `sys.path`, then:

```python
from pkrig_picker.ui import launch
win = launch.maya_run()    # opens parented to Maya's main window
```

Standalone (no Maya), for UI tinkering:

```python
from pkrig_picker.ui import launch
launch.run()
```

## Picker JSON format

```json
{
  "format_version": 1,
  "buttons": [
    {
      "id": "L_arm_FK_ctrl",
      "position": [120.0, 80.0],
      "rotation": 0.0,
      "shape": [[-10, -10], [10, -10], [10, 10], [-10, 10]],
      "color": "#88ccff",
      "label": "L FK",
      "targets": ["L_arm_FK_ctrl"],
      "text_scale": 1.0,
      "script": "",
      "vis_node": ""
    }
  ]
}
```

Fields beyond the geometry:

- `targets` — bare controller names (no namespace) selected on click.
- `text_scale` — multiplier on the auto-computed label font size (which
  scales with the polygon's height); `1.0` keeps the auto default.
- `script` — optional Python source run in Maya's `__main__` after the
  targets are selected (view-mode click only). Empty for none.
- `vis_node` — optional bare node name; in view mode the button is hidden
  whenever that node is hidden in Maya. Empty means "always shown".

## Modes

- **View mode (default):** clicking a button selects its controllers in
  Maya (using the current namespace from the toolbar), then runs the
  button's embedded Python script (if any) in Maya's `__main__`
  namespace. Clicking the background clears Maya's selection too.
  **Shift+click** adds a button to the picker selection (and its
  targets to Maya's selection) without dropping the others; clicking
  the already-selected button re-runs its script.
- **Edit mode:** buttons are draggable. Selecting one button shows 3
  handles — corner scales uniformly, the right-edge handle scales
  horizontally, the bottom-edge handle scales vertically — all scaling
  the polygon symmetrically about its own center. Selecting 2+ buttons
  shows the same 3 handles on a dashed box around the group, scaling
  every selected button's position and shape about the group's center.
  Drag points snap to the grid when snap is on. Right-click opens the
  "Add button" menu (or, over a button, **Replace shape** / **Edit
  Shape…** — see below); the property panel slides in on the right.

Toggle with **Mode → Edit Mode** or **Ctrl+E**.

## Multiple open files

The window is a tab bar (`File → New` / `Open` each add a tab); tabs are
closable and reorderable, and re-opening a file already open just
focuses its tab instead of duplicating it. Each tab keeps its own
namespace, edit/view mode and undo stack — the menu and toolbar always
reflect whichever tab is active.

## Editing a button's shape

Right-click a button in edit mode for two ways to change its outline:

- **Replace shape** swaps it for a catalog primitive (rectangle, hexagon,
  octagon, etc.), scaled uniformly to fit the button's current bounding
  box so it keeps its position and size. Works on the whole selection at
  once when the clicked button is part of it.
- **Edit Shape…** (also **Edit → Edit Selected Shape...**; single button
  only) opens a CV editor — drag individual vertices, or rubber-band /
  shift-click several and drag the group's scale handles to resize just
  that selection. Apply commits the new outline as one undo step;
  Cancel discards it.

## Namespace toolbar

`targets` are stored as bare controller names (no namespace) so the same
picker JSON can drive any referenced rig. The toolbar applies a prefix
before selecting in Maya — pick `:` for "no namespace", **Refresh**
re-scans namespaces in the scene, **From selection** sets the combo to
the namespace of the first currently-selected Maya node.

## Per-button scripts

A button can carry a Python script that runs in Maya's `__main__`
namespace right after its targets are selected (view-mode click only).
The property panel edits it in `CodeEdit`, a small code editor with:

- Python syntax highlighting.
- Tab / Shift+Tab to indent and dedent the selected lines (Tab inserts
  four spaces with no selection); Ctrl+wheel to zoom the font.
- VS Code-style autocomplete (Ctrl+Space forces the popup). Candidates
  include keywords, builtins, `cmds` / `mc` (aliases for `maya.cmds`),
  the host package, and whatever the script itself imports or assigns;
  typing `base.` offers live `dir()`-based member completion. Only import
  lines are executed to resolve members — script bodies are never run,
  just parsed.

## Visibility linking

Set a button's **Vis link** (`vis_node`) to a bare node name and, in
view/animator mode, the button hides whenever that node is hidden in Maya
— handy for hiding a limb's FK buttons while it's in IK, and vice versa.
The canvas polls the scene so buttons hide/show live as the node is
toggled. Edit mode always shows every button so linked ones stay
editable. **Get** reads the link from the first selected node, and with
several buttons selected it applies to all of them.

## External dependencies

`maya.cmds` (deferred-imported in `maya_link.py` and `scene_io.py`) and
PySide2/6 (`ui/qt.py` shim). No imports from any rigging package — the
folder is fully self-contained.

## License

MIT — see [`LICENSE`](LICENSE).
