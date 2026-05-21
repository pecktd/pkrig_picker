# pkrig_picker

Standalone Maya rig picker — a self-contained Python package with no
dependency on any host rigging system.

The app opens **read-only by default** for animators (clicking a button
selects its controllers in Maya); **Mode → Edit Mode** (Ctrl+E) unlocks
authoring (right-click to add primitives, drag to move, bounding-box
handles to stretch, property panel to edit attrs). Push / Pull
round-trips the buttons as flat polygon meshes in the Maya scene so
layouts can be edited with Maya's modeling tools.

A picker file is a JSON document describing buttons; each button has a 2D
position, polygon outline, color, label, and the Maya node(s) it selects
when clicked.

## Files

- `schema.py` — JSON button-spec dataclasses (`Button`, `PickerDoc`,
  `load`, `save`) and primitive shape factories (`rectangle`, `hexagon`,
  `octagon`, `regular_polygon`). Maya-free; safe to import standalone.
- `maya_link.py` — thin Maya-side helpers (list namespaces, get
  namespace from selection, select nodes). `maya.cmds` is imported
  inside each function so the module is importable outside Maya.
- `scene_io.py` — push the picker doc to the Maya scene as flat polygon
  meshes (one mesh per button under a `picker_canvas` group, Z=0) and
  pull it back. Each button gets its own lambert + shading engine
  (`picker_<id>_mat`), so users can tweak colors with the Attribute
  Editor / Hypershade. Label rides along on a dedicated `pickerLabel`
  string attribute and the rest (targets, script, text_scale,
  color-as-fallback) on a `pickerData` JSON string attribute.
- `ui/canvas.py` — `QGraphicsScene` + view with middle-mouse pan, wheel
  zoom, and a right-click "Add button" menu (edit mode only).
  View-mode selection drives a Maya `cmds.select` on the buttons'
  targets; clicking the background clears Maya's selection.
- `ui/button_item.py` — `ButtonItem(QGraphicsItem)`: renders a button's
  polygon, selectable always, hover-highlighted, movable in edit mode
  with a dashed bounding-box gizmo for non-uniform stretching.
- `ui/property_panel.py` — right-pane form editing id / position (X, Y)
  / label / color (with a swatch that opens Qt's color picker) / text
  size / targets / script.
- `ui/app.py` — main window: File menu, Mode menu, namespace toolbar,
  splitter with canvas + property panel.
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
      "targets": ["L_arm_FK_ctrl"]
    }
  ]
}
```

## Modes

- **View mode (default):** clicking a button selects its controllers in
  Maya (using the current namespace from the toolbar), then runs the
  button's embedded Python script (if any) in Maya's `__main__`
  namespace. Clicking the background clears Maya's selection too.
  **Shift+click** adds a button to the picker selection (and its
  targets to Maya's selection) without dropping the others; clicking
  the already-selected button re-runs its script.
- **Edit mode:** buttons are draggable; selecting a button shows a
  dashed bounding box with 8 handles — side handles stretch one axis,
  corner handles stretch both. Modifiers while dragging: **Shift**
  locks aspect ratio (corner handles only); **Ctrl** anchors at the
  bbox's center instead of the opposite edge, so the rect grows
  symmetrically; **Ctrl+Shift** on a corner = uniform scale from
  center. Right-click opens the "Add button" menu; the property panel
  slides in on the right.

Toggle with **Mode → Edit Mode** or **Ctrl+E**.

## Namespace toolbar

`targets` are stored as bare controller names (no namespace) so the same
picker JSON can drive any referenced rig. The toolbar applies a prefix
before selecting in Maya — pick `:` for "no namespace", **Refresh**
re-scans namespaces in the scene, **From selection** sets the combo to
the namespace of the first currently-selected Maya node.

## External dependencies

`maya.cmds` (deferred-imported in `maya_link.py` and `scene_io.py`) and
PySide2/6 (`ui/qt.py` shim). No imports from any rigging package — the
folder is fully self-contained.

## License

MIT — see [`LICENSE`](LICENSE).
