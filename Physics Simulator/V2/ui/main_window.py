"""
main_window.py - V2 shell: an immersive canvas with floating UI.

Layout (deliberately unlike a conventional editor with fixed docks):
  * the 3D viewport fills the whole window - the place *is* the workspace
  * top-left   brand chip + current place button
  * top-centre transport pill (play/step/reset/speed)
  * top-right  camera view pill
  * left edge  slim rail; opens ONE floating card at a time
               (Add / Place / Physics / Scene / Stats / Help)
  * right edge inspector card, only present while something is selected
  * bottom     tool dock (tools + quick-add + actions), telemetry chips
               bottom-left, contextual hint bottom-right
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect,
    QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
    QScrollArea, QSlider, QVBoxLayout, QWidget,
)
from physics.body import RigidBody
from physics.catalog import CATALOG, CATALOG_BY_ID, CATEGORIES, CatalogObject, objects_in_category, rotated_min_y
from physics.environments import DEFAULT_ENVIRONMENT, ENVIRONMENTS, Environment, get_environment
from physics.materials import CUSTOM_MATERIAL, DEFAULT_MATERIAL, MATERIALS, material_names
from physics.math3d import IDENTITY_Q, Vec3, q_from_euler_yxz, q_norm, q_to_euler_yxz, v_len, v_sub
from physics.shapes import Shape, default_shape_for_kind
from physics.world import (
    SPRING_COIL_RADIUS, SPRING_DEFAULT_LENGTH, SPRING_END_RADIUS, PhysicsWorld, Spring, WorldSettings,
)
from render.gl_widget import SandboxGLWidget
from scene_io import world_from_dict, world_to_dict
from ui.catalog_card import CatalogCard
from ui.icons import icon_pixmap, make_icon
from ui.preview import PreviewWidget
from ui.style import STYLESHEET
from ui.widgets import CollapsibleSection, LabeledSlider, Vector3Control, make_label

PALETTE = [
    (0.30, 0.55, 0.95), (0.95, 0.65, 0.20), (0.25, 0.75, 0.55), (0.90, 0.40, 0.35),
    (0.65, 0.45, 0.95), (0.95, 0.80, 0.30), (0.30, 0.80, 0.90), (0.55, 0.75, 0.35),
]


def format_mass(mass: float) -> str:
    if mass >= 1000:
        return f"{mass / 1000.0:.2f} t ({mass:.0f} kg)"
    if mass >= 100:
        return f"{mass:.0f} kg"
    return f"{mass:.2f} kg"


def euler_deg_to_quat(pitch: float, yaw: float, roll: float):
    return q_from_euler_yxz(math.radians(pitch), math.radians(yaw), math.radians(roll))


def body_euler_deg(body: RigidBody) -> tuple[float, float, float]:
    pitch, yaw, roll = q_to_euler_yxz(body.orientation)
    return (math.degrees(pitch), math.degrees(yaw), math.degrees(roll))


def _rgb_css(c) -> str:
    return f"rgb({int(c[0] * 255)}, {int(c[1] * 255)}, {int(c[2] * 255)})"


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class ViewportCanvas(QWidget):
    """GL widget with floating overlays positioned on resize."""

    def __init__(self, gl: SandboxGLWidget) -> None:
        super().__init__()
        self.gl = gl
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(gl)
        self.brand: QWidget | None = None
        self.transport: QWidget | None = None
        self.view_pill: QWidget | None = None
        self.rail: QWidget | None = None
        self.dock: QWidget | None = None
        self.telemetry: QWidget | None = None
        self.spring_telemetry: QWidget | None = None
        self.hint: QWidget | None = None
        self.inspector: QWidget | None = None
        self.panels: dict[str, QWidget] = {}

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_overlays()

    def _place(self, widget, x: int, y: int) -> None:
        if widget is not None:
            widget.move(max(0, x), max(0, y))

    def _layout_overlays(self) -> None:
        w, h = self.width(), self.height()
        if w < 10 or h < 10:
            return
        # Floating pills are not in a layout, so Qt leaves them at the
        # default 100x30 - size each to its content first.
        for wid in (self.brand, self.transport, self.view_pill, self.rail, self.dock, self.telemetry, self.hint):
            if wid is not None:
                wid.resize(wid.sizeHint())
        self._place(self.brand, 16, 14)
        if self.transport is not None:
            self._place(self.transport, (w - self.transport.width()) // 2, 14)
        if self.view_pill is not None:
            self._place(self.view_pill, w - self.view_pill.width() - 16, 14)
        if self.rail is not None:
            self._place(self.rail, 12, (h - self.rail.height()) // 2)
        for panel_key, panel in self.panels.items():
            # catalog panel is taller (grid + preview), others stop above telemetry
            panel.setFixedHeight(max(280, h - 190) if panel_key == "add" else max(280, h - 262))
            self._place(panel, 80, 86)
        if self.inspector is not None:
            inspector_y = max(86, self.view_pill.y() + self.view_pill.height() + 8) \
                if self.view_pill is not None else 86
            self.inspector.setFixedHeight(max(280, h - 110 - inspector_y))
            self._place(self.inspector, w - self.inspector.width() - 16, inspector_y)
        dock_x = (w - self.dock.width()) // 2 if self.dock is not None else w // 2
        dock_y = h - (self.dock.height() if self.dock else 0) - 16
        self._place(self.dock, dock_x, dock_y)
        if self.telemetry is not None:
            if dock_x > 380:
                self._place(self.telemetry, 16, h - self.telemetry.height() - 16)
            else:
                self._place(self.telemetry, 16, dock_y - self.telemetry.height() - 10)
        if self.hint is not None:
            if w - (dock_x + (self.dock.width() if self.dock else 0)) > 360:
                self._place(self.hint, w - self.hint.width() - 16, h - self.hint.height() - 16)
            else:
                self._place(self.hint, w - self.hint.width() - 16, dock_y - self.hint.height() - 10)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Physics Sandbox — V2")
        self.resize(1480, 920)
        self.setStyleSheet(STYLESHEET)
        self.statusBar().hide()

        self.environment: Environment = DEFAULT_ENVIRONMENT
        self._env_modified = False
        self._playing = True
        self.selected_id: int | None = None
        self.placing_kind: str | None = None
        self.placing_spring = False
        self.placing_object_id: str | None = None
        self._catalog_selected_id: str = "crate"
        self._catalog_filter: str = "All"
        self._catalog_cards: dict[str, CatalogCard] = {}
        self._last_shape_kind = "sphere"
        self.tool = "select"
        self.selected_spring_id: int | None = None
        self._pending_spring_endpoint: tuple[int, str] | None = None
        self.spawn_material = DEFAULT_MATERIAL
        self._undo_stack: list[dict] = []
        self._syncing = False
        self._stress_ids: list[int] = []
        self._last_stats: dict = {}

        self.world = PhysicsWorld()
        self.environment.apply_to(self.world.settings)
        self._populate_demo(self.world)

        self.gl = SandboxGLWidget(self.world, self)
        self.gl.set_environment(self.environment)
        self.gl.on_selected = self._on_viewport_selected
        self.gl.on_spring_selected = self._on_viewport_spring_selected
        self.gl.on_spring_endpoint_clicked = self._on_viewport_spring_endpoint_clicked
        self.gl.on_place = self._place_at
        self.gl.on_place_spring = self._place_spring_at
        self.gl.on_drag_started = self._push_undo
        self.gl.on_object_changed = lambda _body: self._refresh_inspector()
        self.gl.on_hover_ground = self._on_hover_ground
        self.gl.on_stats = self._on_gl_stats

        self.canvas = ViewportCanvas(self.gl)
        self.setCentralWidget(self.canvas)

        self._panel_frames: dict[str, QWidget] = {}
        self._rail_buttons: dict[str, QPushButton] = {}
        self._open_panel_name: str | None = None
        self._env_buttons: dict[str, QPushButton] = {}
        self._shape_card_group = QButtonGroup(self)
        self._shape_card_group.setExclusive(False)
        self._shape_cards: dict[str, QPushButton] = {}
        self._dock_quick_add: dict[str, QPushButton] = {}
        self._dock_tools: dict[str, QPushButton] = {}

        self._build_brand()
        self._build_transport()
        self._build_view_pill()
        self._build_rail()
        self._build_dock()
        self._build_telemetry_and_hint()
        self._build_inspector()
        self._build_add_panel()
        self._build_environment_panel()
        self._build_physics_panel()
        self._build_scene_panel()
        self._build_stats_panel()
        self._build_help_panel()
        self.canvas.panels = self._panel_frames
        self.canvas.inspector = self.inspector_frame
        self._build_spring_telemetry_overlay()

        self._sync_environment_ui()
        self._sync_physics_controls()
        self._refresh_spring_list()
        self._refresh_inspector()
        self._update_dock_actions()
        self._set_playing_ui()
        self._set_hint("Drag to orbit · Scroll to zoom · Press Play controls up top")
        self._setup_shortcuts()
        QApplication.instance().installEventFilter(self)

        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self._refresh_stats_panel)
        self._stats_timer.start(500)

        self._spring_overlay_timer = QTimer(self)
        self._spring_overlay_timer.timeout.connect(self._refresh_spring_overlay)
        self._spring_overlay_timer.start(100)

        QTimer.singleShot(0, self.canvas._layout_overlays)

    # ------------------------------------------------------------ world setup
    def _make_body(
            self, kind: str, pos: Vec3, color, material: str = "Plastic",
            euler_deg: tuple[float, float, float] = (0.0, 0.0, 0.0),
            static: bool = False, shape: Shape | None = None,
            density: float | None = None, friction: float | None = None,
            restitution: float | None = None, material_label: str | None = None,
            texture_kind: str | None = None,
    ) -> RigidBody:
        preset = MATERIALS.get(material, MATERIALS[DEFAULT_MATERIAL])
        body = RigidBody(
            shape=shape or default_shape_for_kind(kind),
            position=(float(pos[0]), float(pos[1]), float(pos[2])),
            orientation=euler_deg_to_quat(*euler_deg),
            color=tuple(color),
            material=material_label or preset.name,
            texture_kind=texture_kind,
            density=preset.density if density is None else float(density),
            friction=preset.friction if friction is None else float(friction),
            restitution=preset.restitution if restitution is None else float(restitution),
            is_static=static,
        )
        return body

    def _add_direct(self, world: PhysicsWorld, body: RigidBody) -> RigidBody:
        return world.add_body(body)

    def _populate_demo(self, world: PhysicsWorld) -> None:
        # box stack (wood) - left (aligned yaws: rotated boxes topple here)
        yaws = [0.0, 0.0, 0.0]
        for i in range(3):
            world.add_body(self._make_body(
                "box", (-5.0, 0.5 + i * 1.0, -0.5), PALETTE[i % len(PALETTE)],
                material="Wood", euler_deg=(0.0, yaws[i], 0.0)))
        # box pyramid (stable) - right
        for i, dx in enumerate((-1.05, 0.0, 1.05)):
            world.add_body(self._make_body(
                "box", (5.0 + dx, 0.5, -0.5), PALETTE[(i + 3) % len(PALETTE)], material="Wood"))
        world.add_body(self._make_body(
            "box", (5.0, 1.5, -0.5), PALETTE[5], material="Wood"))
        # ramp (static steel) at the back + ball above its high end;
        # roll about Z tilts the X axis (high end at -X)
        world.add_body(self._make_body(
            "box", (-1.5, 0.85, -4.2), (0.55, 0.58, 0.62), material="Steel",
            euler_deg=(0.0, 0.0, -16.0), static=True, shape=Shape.box(2.4, 0.16, 1.1)))
        world.add_body(self._make_body("sphere", (-3.7, 3.0, -4.2), PALETTE[1], material="Rubber"))
        # capsules: one standing (front-left), one lying (front-right)
        world.add_body(self._make_body("capsule", (-3.0, 0.8, 2.6), PALETTE[2], material="Rubber"))
        world.add_body(self._make_body(
            "capsule", (3.2, 0.35, 2.8), PALETTE[4], material="Wood", euler_deg=(90.0, 0.0, 0.0)))
        # a dropped sphere + small ball near the centre for motion
        world.add_body(self._make_body("sphere", (0.0, 5.5, 0.0), PALETTE[0], material="Plastic"))
        world.add_body(self._make_body(
            "sphere", (-1.0, 2.5, 1.8), PALETTE[3], material="Rubber", shape=Shape.sphere(0.35)))

    def _set_world(self, world: PhysicsWorld) -> None:
        self.world = world
        self.gl.set_world(world)
        self.gl.playing = self._playing
        self.selected_id = None
        self.selected_spring_id = None
        self._pending_spring_endpoint = None
        self._stress_ids = []
        self._sync_physics_controls()
        self._refresh_spring_list()
        self._refresh_inspector()
        self._update_dock_actions()

    def _reset_demo(self, push_undo: bool = True) -> None:
        if push_undo:
            self._push_undo()
        settings = WorldSettings()
        settings.time_scale = self.world.settings.time_scale
        self.environment.apply_to(settings)
        world = PhysicsWorld(settings)
        self._populate_demo(world)
        self._set_world(world)
        self.gl.camera.focus((0.0, 1.0, 0.0), 16.0)
        self.gl.camera.set_view("iso")
        self._set_hint("Demo scene reset — simulation running")

    # ------------------------------------------------------------------- undo
    def _push_undo(self) -> None:
        self._undo_stack.append(world_to_dict(self.world))
        if len(self._undo_stack) > 30:
            self._undo_stack.pop(0)

    def _undo(self) -> None:
        if not self._undo_stack:
            self._set_hint("Nothing to undo")
            return
        data = self._undo_stack.pop()
        world = world_from_dict(data)
        matched = self._match_environment(world.settings)
        self._set_world(world)
        if matched is not None:
            self.environment = matched
            self._env_modified = False
            self.gl.set_environment(matched)
            self._sync_environment_ui()
        self._set_hint("Undone")

    # --------------------------------------------------------------- selection
    def selected_body(self) -> RigidBody | None:
        if self.selected_id is None:
            return None
        return self.world.get_body(self.selected_id)

    def _on_viewport_selected(self, body_id: int | None, world_point: Vec3 | None = None) -> bool:
        if body_id is not None and self._pending_spring_endpoint is not None and world_point is not None:
            spring_id, endpoint = self._pending_spring_endpoint
            spring = next((item for item in self.world.springs if item.id == spring_id), None)
            body = self.world.get_body(body_id)
            if spring is not None and body is not None:
                self._push_undo()
                self.world.connect_spring_endpoint(spring, endpoint, body, world_point)
                self._select_spring(spring.id)
                self._refresh_spring_list()
                self._set_hint(f"Connected spring #{spring.id} to {body.describe()}")
                return True
        self._select_plain(body_id)
        return False

    def _on_viewport_spring_selected(self, spring_id: int) -> None:
        self._select_spring(spring_id)

    def _on_viewport_spring_endpoint_clicked(self, spring_id: int, endpoint: str) -> None:
        spring = next((item for item in self.world.springs if item.id == spring_id), None)
        if spring is None:
            return
        if getattr(spring, f"{endpoint}_id") is not None:
            self._push_undo()
            self.world.disconnect_spring(spring)
            self._pending_spring_endpoint = None
            self._select_spring(spring_id)
            self._refresh_spring_list()
            self._set_hint(f"Disconnected both ends of spring #{spring_id}")
            return
        self.selected_id = None
        self.selected_spring_id = spring_id
        self._pending_spring_endpoint = (spring_id, endpoint)
        self.gl.set_selected_id(None)
        self.gl.set_selected_spring_endpoint(spring_id, endpoint)
        self._refresh_inspector()
        self._update_dock_actions()
        self._set_hint(f"Spring #{spring_id}: click a body to connect endpoint {endpoint.upper()} · Esc to cancel")

    def _select_spring(self, spring_id: int | None) -> None:
        spring = next((item for item in self.world.springs if item.id == spring_id), None)
        self.selected_id = None
        self.selected_spring_id = spring.id if spring is not None else None
        self._pending_spring_endpoint = None
        self.gl.set_selected_id(None)
        self.gl.set_selected_spring_endpoint(self.selected_spring_id)
        self._refresh_inspector()
        self._update_dock_actions()
        if spring is not None:
            self._set_hint(f"Spring #{spring.id} selected · click an endpoint to connect or disconnect")

    def _select_plain(self, body_id: int | None) -> None:
        self.selected_id = body_id
        self.selected_spring_id = None
        self._pending_spring_endpoint = None
        self.gl.set_selected_id(body_id)
        self.gl.set_selected_spring_endpoint(None)
        self._refresh_inspector()
        self._update_dock_actions()
        if body_id is not None and self.placing_kind is None and not self.placing_spring:
            self._set_hint("Drag to move · Right-drag pans · Scroll zooms")

    # ------------------------------------------------------- overlay helpers
    def _overlay(self, widget: QWidget, shadow: bool = True) -> QWidget:
        widget.setParent(self.canvas)
        widget.resize(widget.sizeHint())
        if shadow and isinstance(widget, QFrame):
            effect = QGraphicsDropShadowEffect(widget)
            effect.setBlurRadius(24)
            effect.setOffset(0, 6)
            effect.setColor(QColor(0, 0, 0, 150))
            widget.setGraphicsEffect(effect)
        widget.raise_()
        return widget

    def _frame(self, object_name: str) -> QFrame:
        frame = QFrame(self.canvas)
        frame.setObjectName(object_name)
        return frame

    @staticmethod
    def _divider(horizontal: bool = False) -> QFrame:
        div = QFrame()
        div.setObjectName("dividerH" if horizontal else "dividerV")
        div.setFixedSize(34, 1) if horizontal else div.setFixedSize(1, 34)
        return div

    def _set_hint(self, text: str) -> None:
        if hasattr(self, "hint_label"):
            self.hint_label.setText(text)
            if hasattr(self, "canvas"):
                self.canvas._layout_overlays()

    def _build_brand(self) -> None:
        frame = self._frame("brandChip")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(12)
        brand_icon = QLabel()
        brand_icon.setPixmap(icon_pixmap("box", 32))
        layout.addWidget(brand_icon)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t = make_label("PHYSICS SANDBOX", "brandTitle")
        s = make_label("V2 · scratch rebuild", "brandSub")
        titles.addWidget(t)
        titles.addWidget(s)
        layout.addLayout(titles)
        layout.addWidget(self._divider())
        self.env_chip_btn = QPushButton(self.environment.name)
        self.env_chip_btn.setObjectName("viewButton")
        self.env_chip_btn.setMinimumHeight(38)
        self.env_chip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.env_chip_btn.setToolTip("Change place (environment)")
        self.env_chip_btn.clicked.connect(lambda: self._toggle_panel("environment"))
        layout.addWidget(self.env_chip_btn)
        self.canvas.brand = self._overlay(frame)

    def _build_transport(self) -> None:
        frame = self._frame("pillBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        self.play_btn = QPushButton("Pause")
        self.play_btn.setObjectName("playButton")
        self.play_btn.setIcon(make_icon("pause"))
        self.play_btn.setIconSize(QSize(20, 20))
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.clicked.connect(self._toggle_play)
        layout.addWidget(self.play_btn)
        step_btn = QPushButton("Step")
        step_btn.setIcon(make_icon("step"))
        step_btn.setIconSize(QSize(20, 20))
        step_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        step_btn.clicked.connect(self._step_once)
        layout.addWidget(step_btn)
        reset_btn = QPushButton("Reset")
        reset_btn.setIcon(make_icon("reset"))
        reset_btn.setIconSize(QSize(20, 20))
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(lambda: self._reset_demo(push_undo=True))
        layout.addWidget(reset_btn)
        layout.addWidget(self._divider())
        layout.addWidget(make_label("Speed", "muted"))
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setFixedWidth(130)
        self.speed_slider.setRange(10, 250)
        self.speed_slider.setValue(100)
        self.speed_slider.valueChanged.connect(self._on_speed_slider)
        layout.addWidget(self.speed_slider)
        self.speed_label = make_label("1.00×", "chipText")
        self.speed_label.setFixedWidth(52)
        layout.addWidget(self.speed_label)
        self.canvas.transport = self._overlay(frame)

    def _build_view_pill(self) -> None:
        frame = self._frame("pillBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        for label, view in (("Iso", "iso"), ("Top", "top"), ("Front", "front")):
            btn = QPushButton(label)
            btn.setIcon(make_icon(view))
            btn.setIconSize(QSize(18, 18))
            btn.setObjectName("viewButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, v=view: self.gl.camera.set_view(v))
            layout.addWidget(btn)
        self.focus_btn = QPushButton("Focus")
        self.focus_btn.setIcon(make_icon("focus"))
        self.focus_btn.setIconSize(QSize(18, 18))
        self.focus_btn.setObjectName("viewButton")
        self.focus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.focus_btn.clicked.connect(self._focus_camera)
        focus_column = QVBoxLayout()
        focus_column.setContentsMargins(0, 0, 0, 0)
        focus_column.setSpacing(2)
        focus_column.addWidget(self.focus_btn)
        self.exit_focus_btn = QPushButton("Exit Focus")
        self.exit_focus_btn.setIcon(make_icon("close"))
        self.exit_focus_btn.setIconSize(QSize(16, 16))
        self.exit_focus_btn.setObjectName("viewButton")
        self.exit_focus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.exit_focus_btn.clicked.connect(self._exit_camera_focus)
        focus_column.addWidget(self.exit_focus_btn)
        layout.addLayout(focus_column)
        self.canvas.view_pill = self._overlay(frame)

    def _build_rail(self) -> None:
        frame = self._frame("rail")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(4)
        for name, label in (
                ("add", "Add"), ("environment", "Place"), ("physics", "Physics"),
                ("scene", "Scene"), ("stats", "Stats"), ("help", "Help"),
        ):
            btn = QPushButton(label)
            btn.setIcon(make_icon("place" if name == "environment" else name))
            btn.setIconSize(QSize(20, 20))
            btn.setObjectName("railButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, n=name: self._on_rail_clicked(n))
            layout.addWidget(btn)
            self._rail_buttons[name] = btn
        self.canvas.rail = self._overlay(frame)

    def _on_rail_clicked(self, name: str) -> None:
        self._toggle_panel(name)

    def _toggle_panel(self, name: str) -> None:
        if self._open_panel_name == name:
            self._open_panel(None)
        else:
            self._open_panel(name)

    def _open_panel(self, name: str | None) -> None:
        self._open_panel_name = name
        for key, frame in self._panel_frames.items():
            frame.setVisible(key == name)
            if key == name:
                frame.raise_()
        for key, btn in self._rail_buttons.items():
            btn.setChecked(key == name)
        self.canvas._layout_overlays()

    def _build_dock(self) -> None:
        frame = self._frame("dockBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self._tool_group = QButtonGroup(self)
        for tool, label in (
                ("select", "Select\n(V)"), ("move", "Move\n(W)"),
                ("rotate", "Rotate\n(E)"), ("scale", "Scale\n(R)"),
        ):
            btn = QPushButton(label)
            btn.setIcon(make_icon(tool))
            btn.setIconSize(QSize(24, 24))
            btn.setObjectName("dockButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, t=tool: self._set_tool(t))
            layout.addWidget(btn)
            self._tool_group.addButton(btn)
            self._dock_tools[tool] = btn
        self._dock_tools["select"].setChecked(True)
        layout.addWidget(self._divider())
        for kind, label in (("sphere", "Sphere\nplace"), ("box", "Box\nplace"), ("capsule", "Capsule\nplace")):
            btn = QPushButton(label)
            btn.setIcon(make_icon(kind))
            btn.setIconSize(QSize(24, 24))
            btn.setObjectName("dockButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=kind: self._on_quick_add_clicked(k))
            layout.addWidget(btn)
            self._dock_quick_add[kind] = btn
        layout.addWidget(self._divider())
        self.dock_kick_btn = QPushButton("Kick\nimpulse")
        self.dock_dup_btn = QPushButton("Duplicate\nCtrl+D")
        self.dock_delete_btn = QPushButton("Delete\nDel")
        for btn, fn, icon_name in (
                (self.dock_kick_btn, self._kick_selected, "kick"),
                (self.dock_dup_btn, self._duplicate_selected, "duplicate"),
                (self.dock_delete_btn, self._delete_selected, "trash"),
        ):
            btn.setIcon(make_icon(icon_name))
            btn.setIconSize(QSize(24, 24))
            btn.setObjectName("dockButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(fn)
            layout.addWidget(btn)
        self.canvas.dock = self._overlay(frame)

    def _build_telemetry_and_hint(self) -> None:
        frame = self._frame("telemetryChip")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(14)
        self.telemetry_fps = make_label("— FPS", "chipText")
        self.telemetry_phys = make_label("— ms physics", "chipText")
        self.telemetry_bodies = make_label("— bodies", "chipText")
        for lbl in (self.telemetry_fps, self.telemetry_phys, self.telemetry_bodies):
            layout.addWidget(lbl)
        self.canvas.telemetry = self._overlay(frame)

        hint_frame = self._frame("hintChip")
        hlayout = QHBoxLayout(hint_frame)
        hlayout.setContentsMargins(12, 8, 12, 8)
        hlayout.setSpacing(10)
        self.hint_label = make_label("", "hintText")
        hlayout.addWidget(self.hint_label)
        self.cancel_btn = QPushButton("Stop placing")
        self.cancel_btn.setObjectName("cancelButton")
        self.cancel_btn.setIcon(make_icon("close"))
        self.cancel_btn.setIconSize(QSize(16, 16))
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setToolTip("Cancel placing / linking (Esc or ` also work)")
        self.cancel_btn.clicked.connect(self._on_escape)
        self.cancel_btn.hide()
        hlayout.addWidget(self.cancel_btn)
        self.canvas.hint = self._overlay(hint_frame)

    # ------------------------------------------------------------ play / tool
    def _set_playing_ui(self) -> None:
        self.play_btn.setText("Pause" if self._playing else "Play")
        self.play_btn.setIcon(make_icon("pause" if self._playing else "play"))
        self.gl.playing = self._playing

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self._set_playing_ui()

    def _step_once(self) -> None:
        self._playing = False
        self._set_playing_ui()
        self.gl.step_once()

    def _on_speed_slider(self, value: int) -> None:
        ts = value / 100.0
        self.world.settings.time_scale = ts
        self.speed_label.setText(f"{ts:.2f}×")

    def _set_tool(self, tool: str) -> None:
        self.tool = tool
        self.gl.tool = tool
        for name, btn in self._dock_tools.items():
            btn.setChecked(name == tool)
        hints = {
            "select": "Select: click a body · drag empty space to orbit",
            "move": "Move: drag the selected body (Shift = vertical)",
            "rotate": "Rotate: drag the selected body to turn it",
            "scale": "Scale: drag the selected body to resize it",
        }
        if self.placing_kind is None and not self.placing_spring and self._pending_spring_endpoint is None:
            self._set_hint(hints.get(tool, ""))

    def _on_quick_add_clicked(self, kind: str) -> None:
        if self.placing_kind == kind:
            self._set_placing(None)
        else:
            self._set_placing(kind)

    def _set_placing(
            self, kind: str | None, shape_override: Shape | None = None,
            object_id: str | None = None, rotation_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        if kind is not None and self.placing_spring:
            self._set_spring_placing(False)
        self.placing_kind = kind
        self.placing_object_id = object_id if kind is not None else None
        self.gl.placing_kind = kind
        self.gl.placing_shape = shape_override.copy() if shape_override is not None else None
        self.gl.placing_quat = euler_deg_to_quat(*rotation_euler) if kind is not None else IDENTITY_Q
        if shape_override is not None:
            self.gl.placing_ground_offset = -rotated_min_y(shape_override, rotation_euler)
        elif kind is not None:
            self.gl.placing_ground_offset = -default_shape_for_kind(kind).lowest_local_y()
        else:
            self.gl.placing_ground_offset = 0.0
        self.gl._update_placement_preview()
        if kind is not None:
            self._last_shape_kind = kind
        for k, btn in self._dock_quick_add.items():
            btn.setChecked(object_id is None and k == kind)
        for k, btn in self._shape_cards.items():
            btn.setChecked(object_id is None and k == kind)
        self._update_catalog_place_btn()
        self._update_cancel_btn()
        self.gl._update_cursor()
        self.canvas._layout_overlays()

    def _update_dock_actions(self) -> None:
        body = self.selected_body()
        spring_selected = any(spring.id == self.selected_spring_id for spring in self.world.springs)
        kick = getattr(self, "dock_kick_btn", None)
        duplicate = getattr(self, "dock_dup_btn", None)
        delete = getattr(self, "dock_delete_btn", None)
        if kick is not None:
            kick.setEnabled(body is not None and not body.is_static)
        if duplicate is not None:
            duplicate.setEnabled(body is not None)
        if delete is not None:
            delete.setEnabled(body is not None or spring_selected)

    def _focus_camera(self) -> None:
        spring = next((item for item in self.world.springs if item.id == self.selected_spring_id), None)
        if spring is not None:
            a, _a_velocity = self.world.spring_endpoint_state(spring, "a")
            b, _b_velocity = self.world.spring_endpoint_state(spring, "b")
            self.gl.focus_spring(spring.id, max(6.0, min(40.0, v_len(v_sub(b, a)) * 2.5)))
            return
        body = self.selected_body()
        if body is not None:
            dist = max(6.0, min(22.0, body.shape.bounding_radius() * 6.0))
            self.gl.focus_body(body.id, dist)
        else:
            self.gl.clear_body_focus()
            self.gl.camera.focus((0.0, 1.0, 0.0), 16.0)

    def _exit_camera_focus(self) -> None:
        self.gl.clear_body_focus()

    def _set_spring_placing(self, on: bool) -> None:
        was_placing = self.placing_spring
        if on:
            self._set_placing(None)
            self._pending_spring_endpoint = None
        self.placing_spring = bool(on)
        self.gl.placing_spring = self.placing_spring
        if hasattr(self, "place_spring_btn"):
            self.place_spring_btn.blockSignals(True)
            self.place_spring_btn.setChecked(self.placing_spring)
            self.place_spring_btn.blockSignals(False)
        self.gl._update_placement_preview()
        self.gl._update_cursor()
        if self.placing_spring:
            self._set_hint("Place spring: click the ground · then click an endpoint and a body to connect")
        elif was_placing:
            self._set_hint("Spring placement stopped")
        self._update_cancel_btn()
        self.canvas._layout_overlays()

    def _build_spring_telemetry_overlay(self) -> None:
        frame = self._frame("springTelemetryOverlay")
        frame.setFixedWidth(350)
        frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(13, 10, 13, 11)
        layout.setSpacing(5)

        header = QHBoxLayout()
        self.spring_telemetry_title = make_label("Spring", "bodyTitle")
        header.addWidget(self.spring_telemetry_title)
        header.addStretch(1)
        self.spring_telemetry_state = make_label("UNCONNECTED", "muted")
        header.addWidget(self.spring_telemetry_state)
        layout.addLayout(header)

        self.spring_telemetry_endpoints = make_label("Free end ↔ Free end", "muted")
        self.spring_telemetry_endpoints.setWordWrap(True)
        layout.addWidget(self.spring_telemetry_endpoints)

        values = QGridLayout()
        values.setContentsMargins(0, 0, 0, 0)
        values.setHorizontalSpacing(8)
        values.setVerticalSpacing(3)
        values.addWidget(make_label("Extension", "statRowLabel"), 0, 0)
        self.spring_telemetry_extension = make_label("+0.000 m", "statRowValue")
        self.spring_telemetry_extension.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        values.addWidget(self.spring_telemetry_extension, 0, 1)
        values.addWidget(make_label("Tension / compression", "statRowLabel"), 1, 0)
        self.spring_telemetry_tension = make_label("+0.0 N", "statRowValue")
        self.spring_telemetry_tension.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        values.addWidget(self.spring_telemetry_tension, 1, 1)
        layout.addLayout(values)

        layout.addWidget(make_label("Force on B · damping included", "statRowLabel"))
        self.spring_telemetry_force = make_label("(+0.0, +0.0, +0.0) N", "statRowValue")
        self.spring_telemetry_force.setWordWrap(True)
        layout.addWidget(self.spring_telemetry_force)
        self.spring_telemetry_frame = self._overlay(frame)
        self.canvas.spring_telemetry = self.spring_telemetry_frame

    def _refresh_spring_overlay(self) -> None:
        frame = getattr(self, "spring_telemetry_frame", None)
        if frame is None:
            return
        spring = self.gl._telemetry_spring() if self.gl._telemetry_body() is None else None
        if spring is None:
            frame.hide()
            return
        a_position, a_velocity = self.world.spring_endpoint_state(spring, "a")
        b_position, b_velocity = self.world.spring_endpoint_state(spring, "b")
        extension, tension, force_on_b = spring.measure_points(
            a_position, a_velocity, b_position, b_velocity)
        a_body = self.world.get_body(spring.a_id) if spring.a_id is not None else None
        b_body = self.world.get_body(spring.b_id) if spring.b_id is not None else None
        connected = int(a_body is not None) + int(b_body is not None)
        self.spring_telemetry_title.setText(f"Spring #{spring.id}")
        self.spring_telemetry_state.setText(f"CONNECTED {connected}/2" if connected else "UNCONNECTED")
        self.spring_telemetry_endpoints.setText(
            f"{a_body.describe() if a_body else 'Free end'}  ↔  "
            f"{b_body.describe() if b_body else 'Free end'}")
        self.spring_telemetry_extension.setText(f"{extension:+.3f} m")
        self.spring_telemetry_tension.setText(f"{tension:+.1f} N")
        self.spring_telemetry_force.setText(
            f"({force_on_b[0]:+.1f}, {force_on_b[1]:+.1f}, {force_on_b[2]:+.1f}) N")

        center = self.gl._project_point(tuple((a_position[i] + b_position[i]) * 0.5 for i in range(3)))
        projected_a, projected_b = self.gl._project_point(a_position), self.gl._project_point(b_position)
        if center is None or projected_a is None or projected_b is None:
            frame.hide()
            return
        frame.adjustSize()
        panel_width, panel_height = frame.width(), frame.height()
        spring_left = min(projected_a[0], projected_b[0])
        spring_right = max(projected_a[0], projected_b[0])
        spring_top = min(projected_a[1], projected_b[1])
        spring_bottom = max(projected_a[1], projected_b[1])
        for body in (a_body, b_body):
            if body is None:
                continue
            projected_body = self.gl._projected_body(body)
            if projected_body is None:
                continue
            body_x, body_y, _depth, body_radius = projected_body
            spring_left = min(spring_left, body_x - body_radius)
            spring_right = max(spring_right, body_x + body_radius)
            spring_top = min(spring_top, body_y - body_radius)
            spring_bottom = max(spring_bottom, body_y + body_radius)
        right_x = spring_right + 24.0
        left_x = spring_left - 24.0 - panel_width
        below_y = spring_bottom + 20.0
        above_y = spring_top - 20.0 - panel_height
        if right_x + panel_width <= self.canvas.width() - 8.0:
            panel_x = right_x
            panel_y = center[1] - panel_height * 0.5
        elif left_x >= 8.0:
            panel_x = left_x
            panel_y = center[1] - panel_height * 0.5
        elif below_y + panel_height <= self.canvas.height() - 8.0:
            panel_x = center[0] - panel_width * 0.5
            panel_y = below_y
        elif above_y >= 8.0:
            panel_x = center[0] - panel_width * 0.5
            panel_y = above_y
        else:
            room = (self.canvas.width() - spring_right, spring_left,
                    self.canvas.height() - spring_bottom, spring_top)
            side = max(range(4), key=room.__getitem__)
            if side == 0:
                panel_x = right_x
                panel_y = center[1] - panel_height * 0.5
            elif side == 1:
                panel_x = left_x
                panel_y = center[1] - panel_height * 0.5
            elif side == 2:
                panel_x = center[0] - panel_width * 0.5
                panel_y = below_y
            else:
                panel_x = center[0] - panel_width * 0.5
                panel_y = above_y
        panel_x = max(8, min(int(panel_x), self.canvas.width() - panel_width - 8))
        panel_y = max(8, min(int(panel_y), self.canvas.height() - panel_height - 8))
        frame.move(panel_x, panel_y)
        if not frame.isVisible():
            frame.show()
            frame.raise_()

    # -------------------------------------------------------------- inspector
    def _build_inspector(self) -> None:
        frame = self._frame("inspectorCard")
        frame.setFixedWidth(330)
        outer = QVBoxLayout(frame)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.insp_color_btn = QPushButton()
        self.insp_color_btn.setFixedSize(36, 36)
        self.insp_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.insp_color_btn.setToolTip("Body colour")
        self.insp_color_btn.clicked.connect(self._on_color_clicked)
        header.addWidget(self.insp_color_btn)
        self.insp_title = make_label("Body", "bodyTitle")
        header.addWidget(self.insp_title, 1)
        self.insp_static = QCheckBox("Static")
        self.insp_static.toggled.connect(self._on_static_toggled)
        header.addWidget(self.insp_static)
        close_btn = QPushButton()
        close_btn.setIcon(make_icon("close"))
        close_btn.setIconSize(QSize(16, 16))
        close_btn.setObjectName("iconButton")
        close_btn.clicked.connect(lambda: self._select_plain(None))
        header.addWidget(close_btn)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        body_layout = QVBoxLayout(content)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(14)

        mat_row = QHBoxLayout()
        mat_row.addWidget(make_label("Material preset", "muted"))
        mat_row.addStretch(1)
        self.insp_material_combo = QComboBox()
        self.insp_material_combo.addItems(material_names())
        self.insp_material_combo.setMinimumWidth(150)
        self.insp_material_combo.currentTextChanged.connect(self._on_material_preset)
        mat_row.addWidget(self.insp_material_combo)
        body_layout.addLayout(mat_row)

        transform = CollapsibleSection("Transform")
        self.pos_control = Vector3Control(
            ("X", "Y", "Z"), ((-25, 25), (-2, 25), (-25, 25)), (0, 1, 0), step=0.05, decimals=2, unit="m")
        self.pos_control.values_changed.connect(lambda _v: self._on_pos_changed())
        transform.add(self.pos_control)
        self.rot_control = Vector3Control(
            ("Pitch X", "Yaw Y", "Roll Z"), ((-180, 180), (-180, 180), (-180, 180)),
            (0, 0, 0), step=1.0, decimals=0, unit="°")
        self.rot_control.values_changed.connect(lambda _v: self._on_rot_changed())
        transform.add(self.rot_control)
        body_layout.addWidget(transform)

        shape_section = CollapsibleSection("Shape & size")
        shape_box = QWidget()
        self._shape_controls_layout = QVBoxLayout(shape_box)
        self._shape_controls_layout.setContentsMargins(0, 0, 0, 0)
        self._shape_controls_layout.setSpacing(10)
        shape_section.add(shape_box)
        self.mass_label = make_label("", "muted")
        shape_section.add(self.mass_label)
        body_layout.addWidget(shape_section)

        material_section = CollapsibleSection("Material (real values)")
        self.density_slider = LabeledSlider("Density", 10, 12000, 950, step=10, decimals=0, unit="kg/m³", spin_step=50)
        self.density_slider.value_changed.connect(lambda v: self._on_material_slider("density", v))
        material_section.add(self.density_slider)
        self.friction_slider = LabeledSlider("Friction µ", 0, 1.2, 0.45, step=0.01, decimals=2)
        self.friction_slider.value_changed.connect(lambda v: self._on_material_slider("friction", v))
        material_section.add(self.friction_slider)
        self.restitution_slider = LabeledSlider("Bounciness", 0, 0.95, 0.35, step=0.01, decimals=2)
        self.restitution_slider.value_changed.connect(lambda v: self._on_material_slider("restitution", v))
        material_section.add(self.restitution_slider)
        body_layout.addWidget(material_section)

        motion = CollapsibleSection("Motion", open_by_default=False)
        self.vel_control = Vector3Control(
            ("X", "Y", "Z"), ((-25, 25), (-25, 25), (-25, 25)), (0, 0, 0), step=0.1, decimals=1, unit="m/s")
        self.vel_control.values_changed.connect(lambda _v: self._on_vel_changed())
        motion.add(self.vel_control)
        self.ang_control = Vector3Control(
            ("X", "Y", "Z"), ((-360, 360), (-360, 360), (-360, 360)), (0, 0, 0), step=1.0, decimals=0, unit="°/s")
        self.ang_control.values_changed.connect(lambda _v: self._on_ang_changed())
        motion.add(self.ang_control)
        motion_row = QHBoxLayout()
        zero_btn = QPushButton("Zero velocity")
        zero_btn.setIcon(make_icon("zero"))
        zero_btn.setIconSize(QSize(20, 20))
        zero_btn.clicked.connect(self._zero_velocity)
        kick_btn = QPushButton("Kick")
        kick_btn.setIcon(make_icon("kick"))
        kick_btn.setIconSize(QSize(20, 20))
        kick_btn.clicked.connect(self._kick_selected)
        motion_row.addWidget(zero_btn)
        motion_row.addWidget(kick_btn)
        motion.add_layout(motion_row)
        body_layout.addWidget(motion)

        body_layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        frame.hide()
        self.inspector_frame = self._overlay(frame)

    # ----------------------------------------------------------------- panels
    def _make_panel(self, key: str, title: str, width: int = 340):
        frame = self._frame("floatingCard")
        frame.setFixedWidth(width)
        outer = QVBoxLayout(frame)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(make_label(title, "panelTitle"), 1)
        close_btn = QPushButton()
        close_btn.setIcon(make_icon("close"))
        close_btn.setIconSize(QSize(16, 16))
        close_btn.setObjectName("iconButton")
        close_btn.clicked.connect(lambda: self._open_panel(None))
        header.addWidget(close_btn)
        outer.addLayout(header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        frame.hide()
        self._panel_frames[key] = self._overlay(frame)
        return layout

    def _build_add_panel(self) -> None:
        layout = self._make_panel("add", "Object Catalog", width=470)
        layout.addWidget(make_label(
            "Pick an object, preview it, then place it in the world. "
            "It stays armed for placing several — press Esc when done.", "muted"))
        # category filter
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self._catalog_filter_group = QButtonGroup(self)
        self._catalog_filter_btns: dict[str, QPushButton] = {}
        for cat in ["All", *CATEGORIES]:
            btn = QPushButton(cat)
            btn.setObjectName("viewButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, c=cat: self._apply_catalog_filter(c))
            filter_row.addWidget(btn, 1)
            self._catalog_filter_group.addButton(btn)
            self._catalog_filter_btns[cat] = btn
        self._catalog_filter_btns["All"].setChecked(True)
        layout.addLayout(filter_row)
        # object grid (cards are re-laid-out on filter change)
        grid_host = QWidget()
        self._catalog_grid = QGridLayout(grid_host)
        self._catalog_grid.setContentsMargins(0, 0, 0, 0)
        self._catalog_grid.setSpacing(10)
        for entry in CATALOG:
            card = CatalogCard(entry)
            card.clicked.connect(self._select_catalog_object)
            self._catalog_cards[entry.id] = card
        grid_scroll = QScrollArea()
        grid_scroll.setWidgetResizable(True)
        grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        grid_scroll.setFixedHeight(238)
        grid_scroll.setWidget(grid_host)
        layout.addWidget(grid_scroll)
        self._refresh_catalog_grid()
        # 3D preview + stats
        self._catalog_name_label = make_label("", "panelTitle")
        layout.addWidget(self._catalog_name_label)
        self.catalog_preview = PreviewWidget()
        self.catalog_preview.setFixedHeight(165)
        layout.addWidget(self.catalog_preview)
        self._catalog_desc_label = make_label("", "muted")
        layout.addWidget(self._catalog_desc_label)
        stats_grid = QGridLayout()
        stats_grid.setHorizontalSpacing(12)
        stats_grid.setVerticalSpacing(6)
        self._catalog_stat_labels: dict[str, QLabel] = {}
        for i, key in enumerate(
                ["type", "dimensions", "material", "density", "mass", "friction", "bounciness", "volume"]
        ):
            row, col = divmod(i, 2)
            stats_grid.addWidget(make_label(key.replace("_", " ").title(), "statRowLabel"), row, col * 2)
            value = make_label("—", "statRowValue")
            stats_grid.addWidget(value, row, col * 2 + 1)
            self._catalog_stat_labels[key] = value
        layout.addLayout(stats_grid)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.catalog_place_btn = QPushButton("Place in world")
        self.catalog_place_btn.setObjectName("playButton")
        self.catalog_place_btn.setCheckable(True)
        self.catalog_place_btn.setIcon(make_icon("focus"))
        self.catalog_place_btn.setIconSize(QSize(20, 20))
        self.catalog_place_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.catalog_place_btn.clicked.connect(self._on_catalog_place_clicked)
        btn_row.addWidget(self.catalog_place_btn, 1)
        spawn_btn = QPushButton("Spawn at centre")
        spawn_btn.setIcon(make_icon("add"))
        spawn_btn.setIconSize(QSize(20, 20))
        spawn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        spawn_btn.clicked.connect(self._spawn_catalog_at_center)
        btn_row.addWidget(spawn_btn, 1)
        layout.addLayout(btn_row)
        self._select_catalog_object(self._catalog_selected_id)
        layout.addWidget(make_label("Structures", "panelTitle"))
        for label, key, icon_name in (
                ("Box stack · 5 wooden boxes", "stack", "box"),
                ("Sphere pyramid · 6 balls", "pyramid", "pyramid"),
                ("Ramp & ball · drop test", "ramp", "ramp"),
                ("Capsule pair · stand + lie", "capsules", "capsule"),
        ):
            btn = QPushButton(label)
            btn.setIcon(make_icon(icon_name))
            btn.setIconSize(QSize(22, 22))
            btn.setMinimumHeight(42)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._spawn_structure(k))
            layout.addWidget(btn)
        layout.addStretch(1)

    # --------------------------------------------------------------- catalog
    def _refresh_catalog_grid(self) -> None:
        for card in self._catalog_cards.values():
            self._catalog_grid.removeWidget(card)
        visible = objects_in_category(self._catalog_filter)
        visible_ids = {e.id for e in visible}
        for i, entry in enumerate(visible):
            card = self._catalog_cards[entry.id]
            card.show()
            self._catalog_grid.addWidget(card, i // 3, i % 3)
        for entry in CATALOG:
            if entry.id not in visible_ids:
                self._catalog_cards[entry.id].hide()

    def _apply_catalog_filter(self, category: str) -> None:
        self._catalog_filter = category
        self._refresh_catalog_grid()
        visible = objects_in_category(category)
        if visible and self._catalog_selected_id not in {e.id for e in visible}:
            self._select_catalog_object(visible[0].id)

    def _select_catalog_object(self, entry_id: str) -> None:
        entry = CATALOG_BY_ID.get(entry_id)
        if entry is None:
            return
        self._catalog_selected_id = entry_id
        for oid, card in self._catalog_cards.items():
            card.set_selected(oid == entry_id)
        if hasattr(self, "catalog_preview"):
            self.catalog_preview.set_object(entry.shape, entry.color, entry.rotation_euler_deg,
                                            texture_kind=entry.texture)
            self._catalog_name_label.setText(entry.name)
            self._catalog_desc_label.setText(entry.description)
            values = {
                "type": entry.shape.kind.title(),
                "dimensions": entry.dimensions_str(),
                "material": entry.material,
                "density": f"{entry.density:g} kg/m³",
                "mass": format_mass(entry.mass()),
                "friction": f"{entry.friction:.2f}",
                "bounciness": f"{entry.restitution:.2f}",
                "volume": f"{entry.volume():.3f} m³",
            }
            for key, lbl in self._catalog_stat_labels.items():
                if key in values:
                    lbl.setText(values[key])
        self._update_catalog_place_btn()

    def _update_catalog_place_btn(self) -> None:
        if not hasattr(self, "catalog_place_btn"):
            return
        placing_this = self.placing_object_id == self._catalog_selected_id and self.placing_kind is not None
        self.catalog_place_btn.blockSignals(True)
        self.catalog_place_btn.setChecked(placing_this)
        self.catalog_place_btn.blockSignals(False)
        self.catalog_place_btn.setText(
            f"Placing {CATALOG_BY_ID[self._catalog_selected_id].name}…" if placing_this else "Place in world")

    def _on_catalog_place_clicked(self) -> None:
        entry = CATALOG_BY_ID[self._catalog_selected_id]
        if self.placing_object_id == entry.id and self.placing_kind is not None:
            self._set_placing(None)
        else:
            self._set_placing(
                entry.shape.kind, shape_override=entry.shape.copy(),
                object_id=entry.id, rotation_euler=entry.rotation_euler_deg)

    def _spawn_catalog_at_center(self) -> None:
        entry = CATALOG_BY_ID[self._catalog_selected_id]
        self._push_undo()
        offsets = [(0, 0), (2.4, 0), (-2.4, 0), (0, 2.4), (0, -2.4), (2.4, 2.4), (-2.4, -2.4), (2.4, -2.4)]
        dx, dz = offsets[len(self.world.bodies) % len(offsets)]
        y = 2.5 + entry.shape.bounding_radius()
        body = self._make_body(
            entry.shape.kind, (dx, y, dz), entry.color, material=entry.material,
            euler_deg=entry.rotation_euler_deg, shape=entry.shape.copy(),
            density=entry.density, friction=entry.friction,
            restitution=entry.restitution, material_label=entry.material,
            texture_kind=entry.texture)
        self.world.add_body(body)
        self._select_plain(body.id)

    def _build_environment_panel(self) -> None:
        layout = self._make_panel("environment", "Place")
        layout.addWidget(make_label(
            "A place bundles its real gravity, medium (air / vacuum / water), "
            "surface and scenery. Switching resets the physics factors to "
            "that place's real values — tweak them afterwards in Physics.", "muted"))
        self._env_btn_group = QButtonGroup(self)
        for env in ENVIRONMENTS:
            btn = QPushButton()
            btn.setObjectName("envButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(98)
            inner = QVBoxLayout(btn)
            inner.setContentsMargins(2, 2, 2, 2)
            inner.setSpacing(3)
            header_row = QWidget()
            hrow = QHBoxLayout(header_row)
            hrow.setContentsMargins(0, 0, 0, 0)
            hrow.setSpacing(8)
            env_icon = QLabel()
            env_icon.setPixmap(icon_pixmap(env.id, 30))
            hrow.addWidget(env_icon)
            hrow.addWidget(make_label(env.name, "panelTitle"), 1)
            inner.addWidget(header_row)
            inner.addWidget(make_label(env.tagline, "muted"))
            for line in env.fact_lines():
                inner.addWidget(make_label(line, "muted"))
            strip = QFrame()
            strip.setFixedHeight(7)
            strip.setStyleSheet(
                "border-radius: 3px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
                f"stop:0 {_rgb_css(env.sky_zenith)}, stop:0.55 {_rgb_css(env.sky_horizon)}, "
                f"stop:1 {_rgb_css(env.ground_color)});")
            inner.addWidget(strip)
            btn.clicked.connect(lambda _c=False, e=env: self._apply_environment(e, push_undo=True))
            layout.addWidget(btn)
            self._env_buttons[env.id] = btn
            self._env_btn_group.addButton(btn)
        layout.addStretch(1)

    def _build_physics_panel(self) -> None:
        layout = self._make_panel("physics", "World factors")
        self._env_fact_label = make_label("", "muted")
        layout.addWidget(self._env_fact_label)

        self.gravity_slider = LabeledSlider("Gravity", 0, 25, 9.81, step=0.01, decimals=2, unit="m/s²")
        self.gravity_slider.value_changed.connect(self._on_gravity_factor)
        layout.addWidget(self.gravity_slider)

        self.medium_slider = LabeledSlider(
            "Medium density", 0, 1100, 1.225, step=0.025, decimals=3, unit="kg/m³", spin_step=0.025,
            logarithmic=True)
        self.medium_slider.value_changed.connect(self._on_medium_factor)
        layout.addWidget(self.medium_slider)
        layout.addWidget(make_label(
            "Drives buoyancy and quadratic drag: air 1.225 · vacuum 0 · seawater 1025 kg/m³.", "muted"))

        wind_section = CollapsibleSection("Wind / current")
        self.wind_x_slider = LabeledSlider("Wind X", -10, 10, 0, step=0.1, decimals=1, unit="m/s")
        self.wind_x_slider.value_changed.connect(lambda _v: self._on_wind_factor())
        wind_section.add(self.wind_x_slider)
        self.wind_z_slider = LabeledSlider("Wind Z", -10, 10, 0, step=0.1, decimals=1, unit="m/s")
        self.wind_z_slider.value_changed.connect(lambda _v: self._on_wind_factor())
        wind_section.add(self.wind_z_slider)
        layout.addWidget(wind_section)

        self.ground_friction_slider = LabeledSlider("Ground friction µ", 0, 1.2, 0.55, step=0.01, decimals=2)
        self.ground_friction_slider.value_changed.connect(lambda v: self._set_ground_factor("friction", v))
        layout.addWidget(self.ground_friction_slider)
        self.ground_rest_slider = LabeledSlider("Ground bounciness", 0, 0.95, 0.18, step=0.01, decimals=2)
        self.ground_rest_slider.value_changed.connect(lambda v: self._set_ground_factor("restitution", v))
        layout.addWidget(self.ground_rest_slider)
        self.angular_drag_slider = LabeledSlider("Rotational drag", 0, 3, 0.12, step=0.01, decimals=2, unit="1/s")
        self.angular_drag_slider.value_changed.connect(self._on_angular_factor)
        layout.addWidget(self.angular_drag_slider)

        self.sleep_check = QCheckBox("Let resting bodies sleep (saves CPU)")
        self.sleep_check.setChecked(True)
        self.sleep_check.toggled.connect(lambda on: setattr(self.world.settings, "sleep_enabled", bool(on)))
        layout.addWidget(self.sleep_check)

        advanced = CollapsibleSection("Advanced", open_by_default=False)
        self.iterations_slider = LabeledSlider("Solver iterations", 4, 24, 12, step=1, decimals=0, spin_step=1)
        self.iterations_slider.value_changed.connect(
            lambda v: setattr(self.world.settings, "solver_iterations", int(v)))
        advanced.add(self.iterations_slider)
        layout.addWidget(advanced)

        reset_btn = QPushButton("Reset to this place's real values")
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(lambda: self._apply_environment(self.environment, push_undo=True))
        layout.addWidget(reset_btn)
        layout.addStretch(1)

    def _build_scene_panel(self) -> None:
        layout = self._make_panel("scene", "Scene")
        grid = QGridLayout()
        grid.setSpacing(8)
        save_btn = QPushButton("Save")
        save_btn.setIcon(make_icon("save"))
        save_btn.setIconSize(QSize(20, 20))
        save_btn.clicked.connect(self._save_scene)
        load_btn = QPushButton("Load")
        load_btn.setIcon(make_icon("load"))
        load_btn.setIconSize(QSize(20, 20))
        load_btn.clicked.connect(self._load_scene)
        undo_btn = QPushButton("Undo")
        undo_btn.setIcon(make_icon("undo"))
        undo_btn.setIconSize(QSize(20, 20))
        undo_btn.setToolTip("Ctrl+Z")
        undo_btn.clicked.connect(self._undo)
        reset_btn = QPushButton("Reset demo")
        reset_btn.setIcon(make_icon("reset"))
        reset_btn.setIconSize(QSize(20, 20))
        reset_btn.clicked.connect(lambda: self._reset_demo(push_undo=True))
        clear_btn = QPushButton("Clear all")
        clear_btn.setIcon(make_icon("trash"))
        clear_btn.setIconSize(QSize(20, 20))
        clear_btn.setObjectName("dangerButton")
        clear_btn.clicked.connect(self._clear_all)
        for i, btn in enumerate((save_btn, load_btn, undo_btn, reset_btn, clear_btn)):
            grid.addWidget(btn, i // 2, i % 2)
        layout.addLayout(grid)

        layout.addWidget(make_label("Springs", "panelTitle"))
        layout.addWidget(make_label(
            "Place the spring on the ground, click an end, then click a body to connect it. "
            "Click either connected end to disconnect both.", "muted"))
        self.place_spring_btn = QPushButton("Place spring on surface")
        self.place_spring_btn.setIcon(make_icon("link"))
        self.place_spring_btn.setIconSize(QSize(20, 20))
        self.place_spring_btn.setCheckable(True)
        self.place_spring_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.place_spring_btn.toggled.connect(self._set_spring_placing)
        layout.addWidget(self.place_spring_btn)
        clear_springs_btn = QPushButton("Clear springs")
        clear_springs_btn.setIcon(make_icon("trash"))
        clear_springs_btn.setIconSize(QSize(20, 20))
        clear_springs_btn.clicked.connect(self._clear_springs)
        layout.addWidget(clear_springs_btn)
        container = QWidget()
        self._spring_list_layout = QVBoxLayout(container)
        self._spring_list_layout.setContentsMargins(0, 0, 0, 0)
        self._spring_list_layout.setSpacing(10)
        layout.addWidget(container)
        layout.addStretch(1)

    def _build_stats_panel(self) -> None:
        layout = self._make_panel("stats", "Performance")
        layout.addWidget(make_label(
            "Live costs. Sleeping bodies and the spatial hash keep the "
            "simulation cheap — watch physics time as you add bodies.", "muted"))
        grid = QGridLayout()
        grid.setSpacing(14)
        self._stat_labels: dict[str, QLabel] = {}
        keys = ["fps", "phys_ms", "bodies", "awake", "asleep", "contacts", "sim_time", "place"]
        for i, key in enumerate(keys):
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(2)
            cl.addWidget(make_label(key.replace("_", " ").title(), "statLabel"))
            value = make_label("—", "statValue")
            cl.addWidget(value)
            grid.addWidget(cell, i // 2, i % 2)
            self._stat_labels[key] = value
        layout.addLayout(grid)
        stress_btn = QPushButton("Stress test: spawn 40 balls")
        stress_btn.setIcon(make_icon("sphere"))
        stress_btn.setIconSize(QSize(22, 22))
        stress_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stress_btn.clicked.connect(self._spawn_stress)
        layout.addWidget(stress_btn)
        remove_stress_btn = QPushButton("Remove stress balls")
        remove_stress_btn.setIcon(make_icon("trash"))
        remove_stress_btn.setIconSize(QSize(20, 20))
        remove_stress_btn.clicked.connect(self._remove_stress)
        layout.addWidget(remove_stress_btn)
        layout.addStretch(1)

    def _build_help_panel(self) -> None:
        layout = self._make_panel("help", "Controls")
        text = (
            "<b>Camera</b><br>"
            "Drag empty space — orbit<br>"
            "Right-drag — pan · Scroll — zoom<br>"
            "1 / 2 / 3 — iso / top / front · F — focus<br><br>"
            "<b>Editing</b><br>"
            "Click a body — select · drag it — move<br>"
            "Place a spring, select an end, then click a body to connect<br>"
            "Click either connected end to disconnect both<br>"
            "W move · E rotate · R scale · Shift-drag — vertical<br>"
            "Del — delete · Ctrl+D — duplicate · Ctrl+Z — undo<br><br>"
            "<b>Simulation</b><br>"
            "Space — play / pause · . — step once<br>"
            "Ctrl+S / Ctrl+O — save / load scene<br>"
            "Esc — cancel placing / endpoint selection, then close panels"
        )
        lbl = make_label(text, "muted")
        lbl.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(lbl)
        layout.addStretch(1)

    # ------------------------------------------------------- inspector logic
    def _refresh_inspector(self) -> None:
        body = self.selected_body()
        self.inspector_frame.setVisible(body is not None)
        if body is None:
            self.canvas._layout_overlays()
            return
        self.inspector_frame.raise_()
        self._syncing = True
        try:
            self.insp_title.setText(f"{body.describe()}")
            r, g, b = (int(c * 255) for c in body.color)
            self.insp_color_btn.setStyleSheet(
                f"background-color: rgb({r}, {g}, {b}); border-radius: 10px; border: 1px solid #41597d;")
            self.insp_static.blockSignals(True)
            self.insp_static.setChecked(body.is_static)
            self.insp_static.blockSignals(False)
            self.insp_material_combo.blockSignals(True)
            self.insp_material_combo.setCurrentText(
                body.material if body.material in material_names() else CUSTOM_MATERIAL)
            self.insp_material_combo.blockSignals(False)
            self.pos_control.set_values(body.position)
            self.rot_control.set_values(body_euler_deg(body))
            self.vel_control.set_values(body.velocity)
            self.ang_control.set_values(tuple(math.degrees(v) for v in body.angular_velocity))
            self._sync_shape_controls(body)
            self.density_slider.set_value(body.density)
            self.friction_slider.set_value(body.friction)
            self.restitution_slider.set_value(body.restitution)
            self._update_mass_label(body)
        finally:
            self._syncing = False
        self.vel_control.setEnabled(not body.is_static)
        self.ang_control.setEnabled(not body.is_static)
        self.canvas._layout_overlays()

    def _update_mass_label(self, body: RigidBody | None = None) -> None:
        body = body or self.selected_body()
        if body is None:
            return
        self.mass_label.setText(
            f"Mass {format_mass(body.mass)} · Volume {body.shape.volume():.3f} m³"
            + (" · Static (infinite mass)" if body.is_static else ""))

    def _sync_shape_controls(self, body: RigidBody) -> None:
        kind = body.shape.kind
        if getattr(self, "_shape_kind_cached", None) != kind:
            _clear_layout(self._shape_controls_layout)
            self._shape_sliders: list[tuple[str, LabeledSlider]] = []
            self._shape_vector: Vector3Control | None = None
            if kind == "sphere":
                s = LabeledSlider("Radius", 0.12, 2.0, body.shape.radius, step=0.01, decimals=2, unit="m")
                s.value_changed.connect(lambda _v: self._on_shape_slider_changed())
                self._shape_controls_layout.addWidget(s)
                self._shape_sliders.append(("radius", s))
            elif kind == "box":
                self._shape_vector = Vector3Control(
                    ("X half", "Y half", "Z half"), ((0.08, 3.0), (0.08, 3.0), (0.08, 3.0)),
                    body.shape.half_extents, step=0.01, decimals=2, unit="m")
                self._shape_vector.values_changed.connect(lambda _v: self._on_box_shape_changed())
                self._shape_controls_layout.addWidget(self._shape_vector)
            else:  # capsule
                for attr, label, lo, hi in (
                        ("radius", "Radius", 0.10, 1.5),
                        ("half_height", "Half-length", 0.0, 2.5),
                ):
                    s = LabeledSlider(label, lo, hi, getattr(body.shape, attr), step=0.01, decimals=2, unit="m")
                    s.value_changed.connect(lambda _v: self._on_shape_slider_changed())
                    self._shape_controls_layout.addWidget(s)
                    self._shape_sliders.append((attr, s))
            self._shape_kind_cached = kind
        # refresh values (same kind)
        if self._shape_vector is not None:
            self._shape_vector.set_values(body.shape.half_extents)
        for attr, slider in getattr(self, "_shape_sliders", []):
            slider.set_value(getattr(body.shape, attr))

    def _on_shape_slider_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        for attr, slider in getattr(self, "_shape_sliders", []):
            setattr(body.shape, attr, slider.value())
        body.set_shape(body.shape)
        self._update_mass_label(body)

    def _on_box_shape_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None or self._shape_vector is None:
            return
        body.shape.half_extents = self._shape_vector.values()
        body.set_shape(body.shape)
        self._update_mass_label(body)

    def _on_pos_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        body.position = tuple(float(v) for v in self.pos_control.values())  # type: ignore[assignment]
        body.wake()

    def _on_rot_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        body.set_orientation(euler_deg_to_quat(*self.rot_control.values()))
        body.wake()

    def _on_vel_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None or body.is_static:
            return
        body.velocity = tuple(float(v) for v in self.vel_control.values())  # type: ignore[assignment]
        body.wake()

    def _on_ang_changed(self) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None or body.is_static:
            return
        body.angular_velocity = tuple(math.radians(v) for v in self.ang_control.values())  # type: ignore[assignment]
        body.wake()

    def _on_static_toggled(self, on: bool) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        self._push_undo()
        body.set_static(bool(on))
        self._refresh_inspector()
        self._update_dock_actions()

    def _on_material_preset(self, text: str) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        if text == CUSTOM_MATERIAL:
            body.material = CUSTOM_MATERIAL
            return
        preset = MATERIALS.get(text)
        if preset is None:
            return
        body.material = preset.name
        body.friction = preset.friction
        body.restitution = preset.restitution
        body.set_density(preset.density)
        self._refresh_inspector()

    def _on_material_slider(self, field: str, value: float) -> None:
        if self._syncing:
            return
        body = self.selected_body()
        if body is None:
            return
        if body.material != CUSTOM_MATERIAL:
            body.material = CUSTOM_MATERIAL
            self.insp_material_combo.blockSignals(True)
            self.insp_material_combo.setCurrentText(CUSTOM_MATERIAL)
            self.insp_material_combo.blockSignals(False)
        if field == "density":
            body.set_density(value)
        elif field == "friction":
            body.friction = float(value)
            body.wake()
        else:
            body.restitution = float(value)
            body.wake()
        self._update_mass_label(body)

    def _on_color_clicked(self) -> None:
        body = self.selected_body()
        if body is None:
            return
        r, g, b = (int(c * 255) for c in body.color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, "Body colour")
        if chosen.isValid():
            body.color = (chosen.red() / 255.0, chosen.green() / 255.0, chosen.blue() / 255.0)
            self._refresh_inspector()

    def _zero_velocity(self) -> None:
        body = self.selected_body()
        if body is None:
            return
        body.velocity = (0.0, 0.0, 0.0)
        body.angular_velocity = (0.0, 0.0, 0.0)
        body.wake()
        self._refresh_inspector()

    # ------------------------------------------------------------ environment
    def _match_environment(self, settings: WorldSettings) -> Environment | None:
        g = abs(settings.gravity[1])
        for env in ENVIRONMENTS:
            if (
                    abs(g - env.gravity) < 0.02
                    and abs(settings.medium_density - env.medium_density) < 0.02
                    and abs(settings.ground_friction - env.ground_friction) < 0.02
                    and abs(settings.ground_restitution - env.ground_restitution) < 0.02
            ):
                return env
        return None

    def _apply_environment(self, env: Environment, push_undo: bool = False) -> None:
        if push_undo:
            self._push_undo()
        self.environment = env
        self._env_modified = False
        env.apply_to(self.world.settings)
        self.gl.set_environment(env)
        self._sync_environment_ui()
        self._sync_physics_controls()
        self._set_hint(f"{env.name}: gravity {env.gravity:.2f} m/s² · {env.medium_name.lower()}")

    def _sync_environment_ui(self) -> None:
        if hasattr(self, "env_chip_btn"):
            suffix = " • custom" if self._env_modified else ""
            self.env_chip_btn.setText(f"{self.environment.name}{suffix}")
        for env_id, btn in getattr(self, "_env_buttons", {}).items():
            btn.setChecked(env_id == self.environment.id)
        if hasattr(self, "_env_fact_label"):
            custom = " (factors customised)" if self._env_modified else ""
            lines = self.environment.fact_lines()
            self._env_fact_label.setText(
                f"{self.environment.name}{custom}\n" + "\n".join(lines))
        if hasattr(self, "canvas"):
            self.canvas._layout_overlays()

    def _mark_env_custom(self) -> None:
        if not self._env_modified:
            self._env_modified = True
            self._sync_environment_ui()

    def _sync_physics_controls(self) -> None:
        if not hasattr(self, "gravity_slider"):
            return
        s = self.world.settings
        self.gravity_slider.set_value(abs(s.gravity[1]))
        self.medium_slider.set_value(s.medium_density)
        self.wind_x_slider.set_value(s.wind_velocity[0])
        self.wind_z_slider.set_value(s.wind_velocity[2])
        self.ground_friction_slider.set_value(s.ground_friction)
        self.ground_rest_slider.set_value(s.ground_restitution)
        self.angular_drag_slider.set_value(s.angular_drag)
        self.iterations_slider.set_value(s.solver_iterations)
        self.sleep_check.blockSignals(True)
        self.sleep_check.setChecked(s.sleep_enabled)
        self.sleep_check.blockSignals(False)

    def _on_gravity_factor(self, value: float) -> None:
        self.world.settings.gravity = (0.0, -float(value), 0.0)
        self._mark_env_custom()

    def _on_medium_factor(self, value: float) -> None:
        self.world.settings.medium_density = float(value)
        self.world.wake_all()
        self._mark_env_custom()

    def _on_wind_factor(self) -> None:
        self.world.settings.wind_velocity = (
            self.wind_x_slider.value(), 0.0, self.wind_z_slider.value())
        self._mark_env_custom()

    def _set_ground_factor(self, field: str, value: float) -> None:
        if field == "friction":
            self.world.settings.ground_friction = float(value)
        else:
            self.world.settings.ground_restitution = float(value)
        self.world.wake_all()
        self._mark_env_custom()

    def _on_angular_factor(self, value: float) -> None:
        self.world.settings.angular_drag = float(value)
        self._mark_env_custom()

    # ------------------------------------------------------------------ actions
    def _next_color(self):
        return PALETTE[len(self.world.bodies) % len(PALETTE)]

    def _spawn_at_center(self, kind: str) -> None:
        self._push_undo()
        offsets = [(0, 0), (2.4, 0), (-2.4, 0), (0, 2.4), (0, -2.4), (2.4, 2.4), (-2.4, -2.4), (2.4, -2.4)]
        dx, dz = offsets[len(self.world.bodies) % len(offsets)]
        shape = default_shape_for_kind(kind)
        y = 2.5 + shape.bounding_radius()
        body = self._make_body(kind, (dx, y, dz), self._next_color(), material=self.spawn_material, shape=shape)
        self.world.add_body(body)
        self._select_plain(body.id)

    def _place_at(self, point: Vec3) -> None:
        if self.placing_kind is None:
            return
        self._push_undo()
        if self.placing_object_id is not None:
            entry = CATALOG_BY_ID[self.placing_object_id]
            shape = entry.shape.copy()
            y = point[1] - rotated_min_y(shape, entry.rotation_euler_deg) + 0.02
            body = self._make_body(
                entry.shape.kind, (point[0], y, point[2]), entry.color,
                material=entry.material, euler_deg=entry.rotation_euler_deg, shape=shape,
                density=entry.density, friction=entry.friction,
                restitution=entry.restitution, material_label=entry.material,
                texture_kind=entry.texture)
            self.world.add_body(body)
            self._select_plain(body.id)
            self._set_hint(f"Placing {entry.name} — click ground again, or Esc to stop")
            return
        shape = default_shape_for_kind(self.placing_kind)
        y = point[1] - shape.lowest_local_y() + 0.02
        body = self._make_body(
            self.placing_kind, (point[0], y, point[2]), self._next_color(),
            material=self.spawn_material, shape=shape)
        self.world.add_body(body)
        self._select_plain(body.id)
        self._set_hint(f"Placing {self.placing_kind} — click ground again, or Esc to stop")

    def _spawn_structure(self, key: str) -> None:
        self._push_undo()

        def add(kind, pos, color, material="Plastic", euler=(0.0, 0.0, 0.0), static=False, shape=None):
            return self.world.add_body(self._make_body(kind, pos, color, material, euler, static, shape))

        if key == "stack":
            for i in range(5):
                add("box", (-6.0, 0.5 + i, -2.0), PALETTE[i % len(PALETTE)], "Wood",
                    euler=(0.0, (i * 7) % 11 - 5, 0.0))
        elif key == "pyramid":
            spots = [(-1.1, 0.5), (0.0, 0.5), (1.1, 0.5), (-0.55, 1.39), (0.55, 1.39), (0.0, 2.27)]
            for i, (dx, y) in enumerate(spots):
                add("sphere", (6.0 + dx, y, -2.0), PALETTE[(i + 1) % len(PALETTE)],
                    "Rubber" if i == 5 else "Plastic")
        elif key == "ramp":
            add("box", (0.0, 0.85, 5.0), (0.55, 0.58, 0.62), "Steel",
                euler=(0.0, 0.0, -16.0), static=True, shape=Shape.box(2.4, 0.16, 1.1))
            add("sphere", (-2.2, 3.0, 5.0), PALETTE[1], "Rubber")
        elif key == "capsules":
            add("capsule", (-0.9, 0.8, -5.0), PALETTE[2], "Rubber")
            add("capsule", (1.5, 0.35, -5.0), PALETTE[4], "Wood", euler=(90.0, 0.0, 0.0))
        self._select_plain(None)
        self._set_hint("Structure added")

    def _spawn_stress(self) -> None:
        self._push_undo()
        for i in range(40):
            col, row = i % 8, i // 8
            body = self._make_body(
                "sphere", (-4.2 + col * 1.2, 4.0 + row * 1.15, -2.5 + row * 0.8),
                PALETTE[i % len(PALETTE)], material="Plastic")
            self.world.add_body(body)
            self._stress_ids.append(body.id)
        self._set_hint("40 stress balls spawned — watch the physics ms in Stats")

    def _remove_stress(self) -> None:
        targets = [b for b in (self.world.get_body(i) for i in self._stress_ids) if b is not None]
        if not targets:
            self._set_hint("No stress balls to remove")
            return
        self._push_undo()
        for body in targets:
            self.world.remove_body(body)
        self._stress_ids = []
        self._select_plain(None)

    def _kick_selected(self) -> None:
        body = self.selected_body()
        if body is None or body.is_static:
            return
        impulse = (
            random.uniform(-0.6, 0.6) * body.mass * 4.5,
            random.uniform(0.8, 1.3) * body.mass * 4.5,
            random.uniform(-0.6, 0.6) * body.mass * 4.5,
        )
        body.apply_impulse_at(impulse, body.position)
        self._refresh_inspector()

    def _duplicate_selected(self) -> None:
        body = self.selected_body()
        if body is None:
            return
        self._push_undo()
        copy = RigidBody.from_dict(body.to_dict())
        copy.position = (body.position[0] + 1.3, body.position[1] + 0.3, body.position[2] + 0.8)
        self.world.add_body(copy)
        self._select_plain(copy.id)

    def _delete_selected(self) -> None:
        body = self.selected_body()
        if body is not None:
            self._push_undo()
            self.world.remove_body(body)
            self._select_plain(None)
            self._refresh_spring_list()
            self._set_hint("Deleted")
            return
        spring = next((item for item in self.world.springs if item.id == self.selected_spring_id), None)
        if spring is not None:
            self._remove_spring(spring)
            self._set_hint("Spring removed")

    def _clear_all(self) -> None:
        if not self.world.bodies and not self.world.springs:
            return
        self._push_undo()
        self.world.clear()
        self._select_plain(None)
        self._refresh_spring_list()
        self._set_hint("Scene cleared")

    def _clear_springs(self) -> None:
        if not self.world.springs:
            return
        self._push_undo()
        self.world.springs.clear()
        self.selected_spring_id = None
        self._pending_spring_endpoint = None
        self.gl.set_selected_spring_endpoint(None)
        self._refresh_spring_list()
        self._update_dock_actions()

    # ------------------------------------------------------------------ springs
    def _place_spring_at(self, point: Vec3) -> None:
        self._push_undo()
        center_y = point[1] + SPRING_COIL_RADIUS + SPRING_END_RADIUS * 0.35
        half_length = SPRING_DEFAULT_LENGTH * 0.5
        spring = Spring(
            None, None, SPRING_DEFAULT_LENGTH, stiffness=1000.0, damping=20.0,
            a_position=(point[0] - half_length, center_y, point[2]),
            b_position=(point[0] + half_length, center_y, point[2]),
        )
        self.world.add_spring(spring)
        self._set_spring_placing(False)
        self._select_spring(spring.id)
        self._refresh_spring_list()
        self._set_hint(f"Spring #{spring.id} placed · click either end, then a body to connect it")

    def _refresh_spring_list(self) -> None:
        if not hasattr(self, "_spring_list_layout"):
            return
        spring_ids = {spring.id for spring in self.world.springs}
        if self.selected_spring_id is not None and self.selected_spring_id not in spring_ids:
            self.selected_spring_id = None
            self._pending_spring_endpoint = None
            self.gl.set_selected_spring_endpoint(None)
            self._update_dock_actions()
        _clear_layout(self._spring_list_layout)
        if not self.world.springs:
            self._spring_list_layout.addWidget(make_label("No springs yet.", "muted"))
            return
        for spring in list(self.world.springs):
            for endpoint in ("a", "b"):
                body_id = getattr(spring, f"{endpoint}_id")
                if body_id is not None and self.world.get_body(body_id) is None:
                    setattr(spring, f"{endpoint}_id", None)
                    setattr(spring, f"{endpoint}_local", (0.0, 0.0, 0.0))
            a = self.world.get_body(spring.a_id) if spring.a_id is not None else None
            b = self.world.get_body(spring.b_id) if spring.b_id is not None else None
            cell = QFrame()
            cell.setObjectName("springSettingsCard")
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(10, 8, 10, 10)
            cl.setSpacing(6)
            title = make_label(
                f"Spring #{spring.id} · {a.describe() if a else 'Free end'} ↔ "
                f"{b.describe() if b else 'Free end'}", "chipText")
            title.setWordWrap(True)
            cl.addWidget(title)

            stiff = LabeledSlider("Stiffness", 100, 500000, spring.stiffness, step=100, decimals=0, unit="N/m",
                                  spin_step=1000)
            stiff.value_changed.connect(lambda v, s=spring: setattr(s, "stiffness", float(v)))
            cl.addWidget(stiff)
            rest = LabeledSlider("Rest length", 0.2, 12, spring.rest_length, step=0.05, decimals=2, unit="m")
            rest.value_changed.connect(lambda v, s=spring: setattr(s, "rest_length", float(v)))
            cl.addWidget(rest)
            del_btn = QPushButton("Remove spring")
            del_btn.clicked.connect(lambda _c=False, s=spring: self._remove_spring(s))
            cl.addWidget(del_btn)
            self._spring_list_layout.addWidget(cell)

    def _remove_spring(self, spring: Spring) -> None:
        self._push_undo()
        self.world.remove_spring(spring)
        if self.selected_spring_id == spring.id:
            self._select_spring(None)
        self._refresh_spring_list()

    # -------------------------------------------------------------------- stats
    def _on_gl_stats(self, stats: dict) -> None:
        self._last_stats = stats
        self.telemetry_fps.setText(f"{stats.get('fps', 0.0):.0f} FPS")
        self.telemetry_phys.setText(f"{stats.get('phys_ms', 0.0):.2f} ms physics")
        self.telemetry_bodies.setText(
            f"{stats.get('bodies', 0)} bodies · {stats.get('awake', 0)} awake · {stats.get('asleep', 0)} asleep")
        self.canvas._layout_overlays()
        self._refresh_stats_panel()

    def _refresh_stats_panel(self) -> None:
        if not hasattr(self, "_stat_labels"):
            return
        s = self._last_stats or self.world.stats()
        values = {
            "fps": f"{s.get('fps', 0.0):.0f}",
            "phys_ms": f"{s.get('phys_ms', 0.0):.2f} ms",
            "bodies": str(s.get("bodies", len(self.world.bodies))),
            "awake": str(s.get("awake", 0)),
            "asleep": str(s.get("asleep", 0)),
            "contacts": str(s.get("contacts", 0)),
            "sim_time": f"{s.get('sim_time', self.world.sim_time):.1f} s",
            "place": self.environment.name + (" • custom" if self._env_modified else ""),
        }
        for key, lbl in self._stat_labels.items():
            if key in values:
                lbl.setText(values[key])

    def _on_hover_ground(self, point: Vec3 | None) -> None:
        if self.placing_kind is not None:
            if point is not None:
                self._set_hint(
                    f"Placing {self.placing_kind} at ({point[0]:.1f}, {point[2]:.1f}) — click to place · Esc to stop")
            else:
                self._set_hint(f"Placing {self.placing_kind} — point at the ground · Esc to stop")
        elif self.placing_spring:
            if point is not None:
                self._set_hint(f"Placing spring at ({point[0]:.1f}, {point[2]:.1f}) — click to place · Esc to stop")
            else:
                self._set_hint("Placing spring — point at the ground · Esc to stop")

    # --------------------------------------------------------------- save/load
    def _save_scene(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save scene", str(Path.cwd() / "scene.json"), "JSON (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(world_to_dict(self.world), indent=2), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return
        self._set_hint(f"Saved scene to {Path(path).name}")

    def _load_scene(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load scene", str(Path.cwd()), "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            world = world_from_dict(data)
        except Exception as exc:
            QMessageBox.critical(self, "Load failed", str(exc))
            return
        self._push_undo()
        matched = self._match_environment(world.settings)
        self._set_world(world)
        if matched is not None:
            self.environment = matched
            self._env_modified = False
            matched.apply_to(self.world.settings)
            self.gl.set_environment(matched)
            self._sync_environment_ui()
            self._sync_physics_controls()
        else:
            self._env_modified = True
            self._sync_environment_ui()
        self._set_hint(f"Loaded {Path(path).name}")

    # ---------------------------------------------------------------- shortcuts
    def _setup_shortcuts(self) -> None:
        def add(keys, fn):
            for key in keys:
                sc = QShortcut(QKeySequence(key), self)
                sc.activated.connect(fn)

        add(["Space"], self._toggle_play)
        add(["."], self._step_once)
        add(["Delete", "Backspace"], self._delete_selected)
        add(["Ctrl+D"], self._duplicate_selected)
        add(["Ctrl+Z"], self._undo)
        add(["Ctrl+S"], self._save_scene)
        add(["Ctrl+O"], self._load_scene)
        add(["F"], self._focus_camera)
        add(["1"], lambda: self.gl.camera.set_view("iso"))
        add(["2"], lambda: self.gl.camera.set_view("top"))
        add(["3"], lambda: self.gl.camera.set_view("front"))
        add(["V"], lambda: self._set_tool("select"))
        add(["W"], lambda: self._set_tool("move"))
        add(["E"], lambda: self._set_tool("rotate"))
        add(["R"], lambda: self._set_tool("scale"))
        add(["Escape", "`"], self._on_escape)

    def _update_cancel_btn(self) -> None:
        if not hasattr(self, "cancel_btn"):
            return
        show = (self.placing_kind is not None or self.placing_spring
                or self._pending_spring_endpoint is not None)
        self.cancel_btn.setVisible(show)
        if show:
            self.cancel_btn.setText(
                "Stop placing" if self.placing_kind is not None or self.placing_spring else "Cancel endpoint")
        self.canvas._layout_overlays()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt naming)
        # App-level Escape/` capture: shortcuts alone can be swallowed when
        # a spinbox/combo has focus (spinboxes eat Escape to revert edits),
        # which made Esc feel dead while placing. Only intercept while a
        # cancellable mode is active; otherwise pass the key through.
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_QuoteLeft):
            if isinstance(obj, QComboBox) and obj.view().isVisible():
                return super().eventFilter(obj, event)
            if (self.placing_kind is not None or self.placing_spring
                    or self._pending_spring_endpoint is not None or self._open_panel_name is not None):
                self._on_escape()
                return True
        return super().eventFilter(obj, event)

    def _on_escape(self) -> None:
        if self.placing_kind is not None:
            self._set_placing(None)
            self._set_hint("Placement cancelled")
        elif self.placing_spring:
            self._set_spring_placing(False)
            self._set_hint("Spring placement cancelled")
        elif self._pending_spring_endpoint is not None:
            self._pending_spring_endpoint = None
            self.gl.set_selected_spring_endpoint(self.selected_spring_id)
            self._update_cancel_btn()
            self._set_hint("Endpoint selection cancelled")
        elif self._open_panel_name is not None:
            self._open_panel(None)
        elif self.selected_id is not None or self.selected_spring_id is not None:
            self._select_plain(None)
