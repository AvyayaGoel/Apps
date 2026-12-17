"""
gl_widget.py - the V2 viewport.

Rendering: shared VAOs per shape (one draw call per body), a shader sky dome
with sun, procedural grid ground, per-place scenery meshes, blob shadows,
helical spring coils and a placement ghost. No immediate mode anywhere.

Interaction (the widget owns the pointer, the window owns the scene):
  left-drag empty space   orbit          right-drag   pan      wheel zoom
  left-click a body       select         drag body    move (in select/move tools)
  rotate tool             drag to rotate scale tool    drag to scale
  placing armed           click ground to place (stays armed until Esc)
Callbacks (set by MainWindow): on_selected, on_place, on_drag_started,
on_object_changed, on_hover_ground, on_stats.
"""
from __future__ import annotations

import logging
import math
import time

from OpenGL.GL import *
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen, QWheelEvent
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from physics.body import RigidBody
from physics.collisions import segment_closest
from physics.environments import DEFAULT_ENVIRONMENT, Environment
from physics.math3d import (
    IDENTITY_Q, Vec3, clamp, m_apply_transpose, mat4_from_basis, mat4_model,
    mat4_translation, q_from_axis_angle, q_mul, q_norm,
    v_add, v_cross, v_dot, v_len, v_norm, v_scale, v_sub,
)
from physics.shapes import Shape, default_shape_for_kind
from physics.world import (
    FIXED_DT, SPRING_COIL_RADIUS, SPRING_END_RADIUS, SPRING_DEFAULT_LENGTH, PhysicsWorld, Spring,
)
from render.camera import OrbitCamera
from render.meshes import (
    Mesh, build_disc, build_helical_spring, build_ring, build_shape_mesh, build_sphere, build_unit_cylinder,
)
from render.scenery import generate_scenery, generate_stars
from render.shaders import GROUND_FRAG, GROUND_VERT, LIT_FRAG, LIT_VERT, SIMPLE_FRAG, SIMPLE_VERT, SKY_FRAG, SKY_VERT, \
    TEXTURED_FRAG, TEXTURED_VERT, ShaderProgram
from render.textures import bind_texture, tint_for

logger = logging.getLogger(__name__)

HOVER_MARGIN_PX = 22.0
FORCE_COLORS = {
    "Gravity": (255, 112, 120),
    "Buoyancy": (70, 205, 230),
    "Medium drag": (255, 184, 82),
    "Spring": (177, 130, 255),
    "Contact response": (120, 235, 155),
}


def _mat4_mul(a, b):
    """Column-major 4x4 multiply: returns a*b (b applied first)."""
    out = [0.0] * 16
    for c in range(4):
        for r in range(4):
            out[c * 4 + r] = sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4))
    return tuple(out)


def _single(gen_fn) -> int:
    result = gen_fn(1)
    try:
        return int(result[0])
    except Exception:
        return int(result)


class SandboxGLWidget(QOpenGLWidget):
    def __init__(self, world: PhysicsWorld, parent=None) -> None:
        super().__init__(parent)
        self.world = world
        self.camera = OrbitCamera()
        self.environment: Environment = DEFAULT_ENVIRONMENT
        self.playing = True
        self.tool = "select"
        self.placing_kind: str | None = None
        self.placing_spring = False
        self.placing_shape: Shape | None = None
        self.placing_quat = IDENTITY_Q
        self.placing_ground_offset = 0.0
        self.pick_only = False
        self.selected_id: int | None = None
        self.selected_spring_id: int | None = None
        self.selected_spring_endpoint: tuple[int, str] | None = None
        self.focused_body_id: int | None = None
        self.focused_spring_id: int | None = None
        self._hover_body_id: int | None = None
        self._hover_spring_id: int | None = None
        self._pointer_pos: QPoint | None = None

        # callbacks assigned by MainWindow
        self.on_selected = None
        self.on_spring_selected = None
        self.on_spring_endpoint_clicked = None
        self.on_place = None
        self.on_place_spring = None
        self.on_drag_started = None
        self.on_object_changed = None
        self.on_hover_ground = None
        self.on_stats = None

        self._gl_ready = False
        self._lit: ShaderProgram | None = None
        self._tex_prog: ShaderProgram | None = None
        self._ground_prog: ShaderProgram | None = None
        self._sky_prog: ShaderProgram | None = None
        self._simple_prog: ShaderProgram | None = None
        self._shape_cache: dict[tuple, tuple[int, int, list[int]]] = {}
        self._decor: list[tuple[int, int, list[int], tuple]] = []
        self._cyl_vao: tuple[int, int, list[int]] | None = None
        self._spring_vao: tuple[int, int, list[int]] | None = None
        self._disc_vao: tuple[int, int, list[int]] | None = None
        self._ring_vao: tuple[int, int, list[int]] | None = None
        self._sky_vao: tuple[int, int, list[int]] | None = None
        self._stars_vao: int = 0
        self._stars_count = 0
        self._stars_buffer: int = 0

        self._drag_mode: str | None = None
        self._drag_body: RigidBody | None = None
        self._last_pos = QPoint()
        self._press_pos = QPoint()
        self._press_empty = False
        self._drag_fired = False
        self._move_offset: Vec3 = (0.0, 0.0, 0.0)
        self._move_plane_y = 0.0
        self._scale_start: Shape | None = None
        self._scale_accum = 0.0
        self._axis_dir: Vec3 = (1.0, 0.0, 0.0)
        self._axis_start_pos: Vec3 = (0.0, 0.0, 0.0)
        self._axis_start_scalar = 0.0
        self._hover_point: Vec3 | None = None

        self._last_tick = time.perf_counter()
        self._frame_count = 0
        self._stat_start = time.perf_counter()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(0)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)

    # ------------------------------------------------------------- lifecycle
    def set_world(self, world: PhysicsWorld) -> None:
        self.world = world
        self.selected_id = None
        self.selected_spring_id = None
        self.selected_spring_endpoint = None
        self.focused_body_id = None
        self.focused_spring_id = None
        self._hover_body_id = None
        self._hover_spring_id = None
        self._drag_body = None
        self._drag_mode = None
        self.update()

    def set_selected_id(self, body_id: int | None) -> None:
        self.selected_id = body_id
        self._update_hover_body()
        self.update()

    def set_selected_spring_id(self, spring_id: int | None) -> None:
        self.selected_spring_id = spring_id
        if spring_id is None:
            self.selected_spring_endpoint = None
        self._update_hover_body()
        self.update()

    def set_selected_spring_endpoint(self, spring_id: int | None, endpoint: str | None = None) -> None:
        self.selected_spring_id = spring_id
        self.selected_spring_endpoint = (spring_id, endpoint) if spring_id is not None and endpoint else None
        self.update()

    def focus_body(self, body_id: int, distance: float | None = None) -> None:
        body = self.world.get_body(body_id)
        if body is None:
            return
        self.focused_body_id = body_id
        self.focused_spring_id = None
        self.camera.focus(body.position, distance)
        self.update()

    def focus_spring(self, spring_id: int, distance: float | None = None) -> None:
        spring = next((item for item in self.world.springs if item.id == spring_id), None)
        center = self._spring_center(spring) if spring is not None else None
        if center is None:
            return
        self.focused_body_id = None
        self.focused_spring_id = spring_id
        self.camera.focus(center, distance)
        self.update()

    def clear_body_focus(self) -> None:
        self.focused_body_id = None
        self.focused_spring_id = None

    def _sync_focused_body(self) -> None:
        if self.focused_body_id is not None:
            body = self.world.get_body(self.focused_body_id)
            if body is None:
                self.focused_body_id = None
                return
            self.camera.focus(body.position)
        elif self.focused_spring_id is not None:
            spring = next((item for item in self.world.springs if item.id == self.focused_spring_id), None)
            center = self._spring_center(spring) if spring is not None else None
            if center is None:
                self.focused_spring_id = None
                return
            self.camera.focus(center)

    def _spring_center(self, spring: Spring | None) -> Vec3 | None:
        if spring is None:
            return None
        a_position, _a_velocity = self.world.spring_endpoint_state(spring, "a")
        b_position, _b_velocity = self.world.spring_endpoint_state(spring, "b")
        return v_scale(v_add(a_position, b_position), 0.5)

    def set_environment(self, env: Environment) -> None:
        self.environment = env
        if self._gl_ready:
            # GL objects may only be created/deleted with this widget's
            # context current - outside paintGL we must make it current
            # ourselves, or deletions/creations are lost/corrupt.
            self.makeCurrent()
            try:
                self._rebuild_decor()
            finally:
                self.doneCurrent()
        self.update()

    def step_once(self) -> None:
        self.world.step_frame(FIXED_DT)
        self.update()

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(now - self._last_tick, 0.05)
        self._last_tick = now
        if self.playing:
            self.world.step_frame(dt)
        self._sync_focused_body()
        self.camera.update(dt)
        self._update_hover_body()
        self.update()

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:  # noqa: N802 (Qt naming)
        self._lit = ShaderProgram(LIT_VERT, LIT_FRAG, "lit")
        self._tex_prog = ShaderProgram(TEXTURED_VERT, TEXTURED_FRAG, "textured")
        self._ground_prog = ShaderProgram(GROUND_VERT, GROUND_FRAG, "ground")
        self._sky_prog = ShaderProgram(SKY_VERT, SKY_FRAG, "sky")
        self._simple_prog = ShaderProgram(SIMPLE_VERT, SIMPLE_FRAG, "simple")
        self._cyl_vao = self._make_vao(build_unit_cylinder())
        self._spring_vao = self._make_vao(build_helical_spring())
        self._disc_vao = self._make_vao(build_disc())
        self._ring_vao = self._make_vao(build_ring())
        self._sky_vao = self._make_vao(build_sphere(180.0))
        # stars (points)
        star_pts = generate_stars()
        self._stars_count = len(star_pts) // 3
        self._stars_vao = _single(glGenVertexArrays)
        glBindVertexArray(self._stars_vao)
        self._stars_buffer = _single(glGenBuffers)
        glBindBuffer(GL_ARRAY_BUFFER, self._stars_buffer)
        import array as _arr
        glBufferData(GL_ARRAY_BUFFER, _arr.array("f", star_pts).tobytes(), GL_STATIC_DRAW)
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 0, None)
        glBindVertexArray(0)
        self._gl_ready = True
        self._rebuild_decor()
        logger.info("OpenGL initialised (place: %s)", self.environment.name)

    def _make_vao(self, mesh: Mesh) -> tuple[int, int, list[int]]:
        import array as _arr

        vao = _single(glGenVertexArrays)
        glBindVertexArray(vao)
        buffers = []
        for loc, data in ((0, mesh.positions), (1, mesh.normals)):
            buf = _single(glGenBuffers)
            buffers.append(buf)
            glBindBuffer(GL_ARRAY_BUFFER, buf)
            glBufferData(GL_ARRAY_BUFFER, _arr.array("f", data).tobytes(), GL_STATIC_DRAW)
            glEnableVertexAttribArray(loc)
            glVertexAttribPointer(loc, 3, GL_FLOAT, GL_FALSE, 0, None)
        if mesh.uvs:
            buf = _single(glGenBuffers)
            buffers.append(buf)
            glBindBuffer(GL_ARRAY_BUFFER, buf)
            glBufferData(GL_ARRAY_BUFFER, _arr.array("f", mesh.uvs).tobytes(), GL_STATIC_DRAW)
            glEnableVertexAttribArray(2)
            glVertexAttribPointer(2, 2, GL_FLOAT, GL_FALSE, 0, None)
        ebo = _single(glGenBuffers)
        buffers.append(ebo)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, ebo)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, _arr.array("I", mesh.indices).tobytes(), GL_STATIC_DRAW)
        glBindVertexArray(0)
        return vao, mesh.index_count(), buffers

    def _delete_vao(self, entry: tuple[int, int, list[int]]) -> None:
        vao, _count, buffers = entry
        if buffers:
            glDeleteBuffers(len(buffers), buffers)
        glDeleteVertexArrays(1, [vao])

    def _shape_vao(self, shape: Shape, texture_kind: str | None = None) -> tuple[int, int, list[int]]:
        key = (shape.key(), texture_kind)
        if key not in self._shape_cache:
            if len(self._shape_cache) > 64:  # bound cache churn while dragging scale
                old_key = next(iter(self._shape_cache))
                self._delete_vao(self._shape_cache.pop(old_key))
            self._shape_cache[key] = self._make_vao(build_shape_mesh(shape))
        return self._shape_cache[key]

    def _rebuild_decor(self) -> None:
        for vao, _n, buffers, _c in self._decor:
            self._delete_vao((vao, _n, buffers))
        self._decor = []
        scenery = generate_scenery(self.environment)
        for color, mesh in scenery.items():
            vao, count, buffers = self._make_vao(mesh)
            self._decor.append((vao, count, buffers, color))

    # --------------------------------------------------------------- drawing
    def _setup_lit_frame(self, view, proj, eye) -> None:
        env = self.environment
        self._lit.use()
        self._lit.set_mat4("uView", view)
        self._lit.set_mat4("uProj", proj)
        self._lit.set_vec3("uLightDir", env.sun_direction)
        self._lit.set_vec3("uLightColor", env.sun_color)
        self._lit.set_vec3("uCamPos", eye)
        self._lit.set_vec3("uFogColor", env.fog_color)
        self._lit.set_float("uFogDensity", env.fog_density)
        self._lit.set_float("uAmbientScale", 0.55 if env.id == "lab" else 1.0)

    def _setup_textured_frame(self, view, proj, eye) -> None:
        env = self.environment
        prog = self._tex_prog
        prog.use()
        prog.set_mat4("uView", view)
        prog.set_mat4("uProj", proj)
        prog.set_float("uOpacity", 1.0)
        prog.set_vec3("uLightDir", env.sun_direction)
        prog.set_vec3("uLightColor", env.sun_color)
        prog.set_vec3("uCamPos", eye)
        prog.set_vec3("uFogColor", env.fog_color)
        prog.set_float("uFogDensity", env.fog_density)
        prog.set_float("uAmbientScale", 0.55 if env.id == "lab" else 1.0)
        glUniform1i(prog.loc("uTexture"), 0)

    def _setup_lit(self, view, proj, color, opacity: float = 1.0, emissive: float = 0.0) -> None:
        env = self.environment
        self._lit.use()
        self._lit.set_mat4("uView", view)
        self._lit.set_mat4("uProj", proj)
        self._lit.set_vec4("uColor", (color[0], color[1], color[2], opacity))
        self._lit.set_float("uOpacity", opacity)
        self._lit.set_float("uEmissive", emissive)
        self._lit.set_vec3("uLightDir", env.sun_direction)
        self._lit.set_vec3("uLightColor", env.sun_color)
        self._lit.set_vec3("uCamPos", self.camera.eye())
        self._lit.set_vec3("uFogColor", env.fog_color)
        self._lit.set_float("uFogDensity", env.fog_density)
        self._lit.set_float("uAmbientScale", 0.55 if env.id == "lab" else 1.0)

    def _draw_vao(self, entry, model, color, view, proj, emissive: float = 0.0, opacity: float = 1.0) -> None:
        vao, count, _buffers = entry
        self._lit.use()
        self._lit.set_vec4("uColor", (color[0], color[1], color[2], opacity))
        self._lit.set_float("uOpacity", opacity)
        self._lit.set_float("uEmissive", emissive)
        self._lit.set_mat4("uModel", model)
        glBindVertexArray(vao)
        glDrawElements(GL_TRIANGLES, count, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)

    def _draw_textured(self, entry, model, tint, kind: str, view, proj, emissive: float = 0.0) -> None:
        prog = self._tex_prog
        vao, count, _buffers = entry
        prog.use()
        prog.set_mat4("uModel", model)
        prog.set_vec4("uColor", (tint[0], tint[1], tint[2], 1.0))
        prog.set_float("uEmissive", emissive)
        bind_texture(kind)
        glBindVertexArray(vao)
        glDrawElements(GL_TRIANGLES, count, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)

    def _draw_segment(self, p1: Vec3, p2: Vec3, radius: float, color, view, proj, emissive: float = 0.15) -> None:
        delta = v_sub(p2, p1)
        length = v_len(delta)
        if length < 1e-9:
            return
        y_unit = v_scale(delta, 1.0 / length)
        helper = (0.0, 1.0, 0.0) if abs(y_unit[1]) < 0.9 else (1.0, 0.0, 0.0)
        x_unit = v_norm(v_cross(helper, y_unit))
        z_unit = v_cross(x_unit, y_unit)
        mid = v_scale(v_add(p1, p2), 0.5)
        model = mat4_from_basis(
            mid,
            v_scale(x_unit, radius),
            delta,
            v_scale(z_unit, radius),
        )
        self._draw_vao(self._cyl_vao, model, color, view, proj, emissive=emissive)

    def _draw_spring(self, p1: Vec3, p2: Vec3, coil_radius: float, view, proj,
                     color=(0.72, 0.76, 0.82), emissive: float = 0.01,
                     opacity: float = 1.0) -> None:
        delta = v_sub(p2, p1)
        length = v_len(delta)
        if length < 1e-9:
            return
        axis = v_scale(delta, 1.0 / length)
        helper = (0.0, 1.0, 0.0) if abs(axis[1]) < 0.9 else (1.0, 0.0, 0.0)
        x_axis = v_norm(v_cross(helper, axis))
        z_axis = v_cross(x_axis, axis)
        model = mat4_from_basis(
            v_scale(v_add(p1, p2), 0.5),
            v_scale(x_axis, coil_radius),
            delta,
            v_scale(z_axis, coil_radius),
        )
        self._draw_vao(self._spring_vao, model, color, view, proj,
                       emissive=emissive, opacity=opacity)

    def paintGL(self) -> None:  # noqa: N802 (Qt naming)
        if not self._gl_ready or self._lit is None:
            return
        env = self.environment
        w = max(self.width(), 1)
        h = max(self.height(), 1)
        aspect = w / h
        view = self.camera.view_matrix()
        proj = self.camera.projection_matrix(aspect)
        eye = self.camera.eye()

        glEnable(GL_DEPTH_TEST)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glClearColor(env.fog_color[0], env.fog_color[1], env.fog_color[2], 1.0)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        # sky dome
        glDepthMask(False)
        glDisable(GL_DEPTH_TEST)
        glEnable(GL_CULL_FACE)
        glCullFace(GL_FRONT)
        self._sky_prog.use()
        self._sky_prog.set_mat4("uModel", mat4_translation(self.camera.target))
        self._sky_prog.set_mat4("uView", view)
        self._sky_prog.set_mat4("uProj", proj)
        self._sky_prog.set_vec3("uZenith", env.sky_zenith)
        self._sky_prog.set_vec3("uHorizon", env.sky_horizon)
        self._sky_prog.set_vec3("uGroundHaze", env.fog_color)
        self._sky_prog.set_vec3("uSunDir", env.sun_direction)
        self._sky_prog.set_vec3("uSunColor", env.sun_color)
        self._sky_prog.set_vec3("uCamPos", eye)
        if self._sky_vao:
            glBindVertexArray(self._sky_vao[0])
            glDrawElements(GL_TRIANGLES, self._sky_vao[1], GL_UNSIGNED_INT, None)
            glBindVertexArray(0)
        glDisable(GL_CULL_FACE)
        if env.stars and self._stars_vao:
            self._simple_prog.use()
            self._simple_prog.set_mat4("uMVP", _mat4_mul(proj, view))
            self._simple_prog.set_vec4("uColor", (0.9, 0.93, 1.0, 0.9))
            self._simple_prog.set_float("uPointSize", 2.2)
            glBindVertexArray(self._stars_vao)
            glDrawArrays(GL_POINTS, 0, self._stars_count)
            glBindVertexArray(0)
        glEnable(GL_DEPTH_TEST)
        glDepthMask(True)

        # ground disc
        self._ground_prog.use()
        self._ground_prog.set_mat4("uModel", mat4_model((0.0, 0.0, 0.0), IDENTITY_Q, (75.0, 1.0, 75.0)))
        self._ground_prog.set_mat4("uView", view)
        self._ground_prog.set_mat4("uProj", proj)
        self._ground_prog.set_vec3("uBaseColor", env.ground_color)
        self._ground_prog.set_vec3("uFogColor", env.fog_color)
        self._ground_prog.set_vec3("uCamPos", eye)
        self._ground_prog.set_float("uFogDensity", env.fog_density)
        self._ground_prog.set_float("uFadeRadius", 72.0)
        self._ground_prog.set_float("uGridScale", env.grid_scale)
        if self._disc_vao:
            glBindVertexArray(self._disc_vao[0])
            glDrawElements(GL_TRIANGLES, self._disc_vao[1], GL_UNSIGNED_INT, None)
            glBindVertexArray(0)

        self._setup_lit_frame(view, proj, eye)

        # scenery
        identity = None
        for vao, count, _buffers, color in self._decor:
            entry = (vao, count, _buffers)
            self._draw_vao(entry, mat4_translation((0.0, 0.0, 0.0)), color, view, proj)

        # blob shadows
        glDepthMask(False)
        for body in self.world.bodies:
            br = body.shape.bounding_radius()
            clearance = max(0.0, body.position[1] - br)
            opacity = clamp(0.32 * math.exp(-clearance * 0.35), 0.04, 0.32)
            model = mat4_model((body.position[0], 0.015, body.position[2]), IDENTITY_Q, (br * 1.05, 1.0, br * 1.05))
            self._draw_vao(self._disc_vao, model, (0.0, 0.0, 0.0), view, proj, opacity=opacity)
        glDepthMask(True)

        # bodies
        textured_frame_ready = False
        for body in self.world.bodies:
            entry = self._shape_vao(body.shape, body.texture_kind)
            model = mat4_model(body.position, body.orientation)
            emissive = 0.30 if body.id == self.selected_id else 0.0
            if body.texture_kind:
                if not textured_frame_ready:
                    self._setup_textured_frame(view, proj, eye)
                    textured_frame_ready = True
                self._draw_textured(entry, model, tint_for(body.texture_kind, body.color),
                                    body.texture_kind, view, proj, emissive=emissive)
            else:
                self._draw_vao(entry, model, body.color, view, proj, emissive=emissive)

        # springs
        by_id = {b.id: b for b in self.world.bodies}
        for spring in self.world.springs:
            if not spring.enabled:
                continue
            a_position, _a_velocity = self.world.spring_endpoint_state(spring, "a")
            b_position, _b_velocity = self.world.spring_endpoint_state(spring, "b")
            connected_radii = [by_id[body_id].shape.bounding_radius() for body_id in (spring.a_id, spring.b_id)
                               if body_id is not None and body_id in by_id]
            coil_radius = min(connected_radii) * 0.5 if connected_radii else SPRING_COIL_RADIUS
            selected = spring.id == self.selected_spring_id
            hovered = spring.id == self._hover_spring_id
            color = (0.36, 0.72, 1.0) if selected else ((0.86, 0.91, 1.0) if hovered else (0.72, 0.76, 0.82))
            self._draw_spring(a_position, b_position, coil_radius, view, proj, color=color,
                              emissive=0.18 if selected else (0.08 if hovered else 0.01))
            endpoint_mesh = self._shape_vao(Shape.sphere(SPRING_END_RADIUS))
            for endpoint, point, body_id in (("a", a_position, spring.a_id), ("b", b_position, spring.b_id)):
                is_selected_endpoint = self.selected_spring_endpoint == (spring.id, endpoint)
                end_color = (1.0, 0.80, 0.32) if is_selected_endpoint else (
                    (0.42, 0.83, 1.0) if body_id is not None else (0.94, 0.62, 0.28))
                self._draw_vao(endpoint_mesh, mat4_model(point, IDENTITY_Q), end_color, view, proj,
                               emissive=0.22 if is_selected_endpoint else 0.05)

        # selection ring + axes
        selected = by_id.get(self.selected_id) if self.selected_id is not None else None
        if selected is not None:
            br = selected.shape.bounding_radius()
            glDepthMask(False)
            model = mat4_model((selected.position[0], 0.03, selected.position[2]), IDENTITY_Q,
                               (br * 1.35, 1.0, br * 1.35))
            self._draw_vao(self._ring_vao, model, (0.35, 0.75, 1.0), view, proj, opacity=0.95)
            glDepthMask(True)
            axes = selected.box_axes()
            cols = [(1.0, 0.35, 0.30), (0.35, 0.95, 0.45), (0.35, 0.60, 1.0)]
            for ax_index, (ax, col) in enumerate(zip(axes, cols)):
                # arrows originate on the body's surface, not its centre
                surface = v_add(selected.position, v_scale(ax, self._surface_offset(selected.shape, ax_index)))
                end = v_add(selected.position, v_scale(ax, br * 1.55))
                self._draw_segment(surface, end, 0.022, col, view, proj, emissive=0.25)

        # placement ghost
        if self.placing_spring and self._hover_point is not None:
            center_y = self._hover_point[1] + SPRING_COIL_RADIUS + SPRING_END_RADIUS * 0.35
            half_length = SPRING_DEFAULT_LENGTH * 0.5
            endpoint_a = (self._hover_point[0] - half_length, center_y, self._hover_point[2])
            endpoint_b = (self._hover_point[0] + half_length, center_y, self._hover_point[2])
            self._draw_spring(endpoint_a, endpoint_b, SPRING_COIL_RADIUS, view, proj,
                              color=(0.35, 0.82, 1.0), emissive=0.24, opacity=0.55)
        elif self.placing_kind is not None and self._hover_point is not None:
            shape = self.placing_shape or default_shape_for_kind(self.placing_kind)
            gy = self._hover_point[1] + self.placing_ground_offset + 0.02
            model = mat4_model((self._hover_point[0], gy, self._hover_point[2]), self.placing_quat)
            entry = self._shape_vao(shape)
            glDepthMask(False)
            self._draw_vao(entry, model, (0.35, 0.90, 1.0), view, proj, emissive=0.35, opacity=0.45)
            glDepthMask(True)

        glDisable(GL_BLEND)

        telemetry_body = self._telemetry_body()
        if telemetry_body is not None:
            painter = QPainter(self)
            if painter.isActive():
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
                self._paint_telemetry(painter, telemetry_body)
                painter.end()

        # stats callback (throttled, wall-clock FPS)
        self._frame_count += 1
        now = time.perf_counter()
        elapsed = now - self._stat_start
        if elapsed >= 0.5 and self.on_stats is not None:
            fps = self._frame_count / elapsed if elapsed > 0 else 0.0
            stats = self.world.stats()
            stats["fps"] = fps
            self.on_stats(stats)
            self._frame_count = 0
            self._stat_start = now

    def _project_point(self, point: Vec3) -> tuple[float, float, float] | None:
        width = max(self.width(), 1)
        height = max(self.height(), 1)
        forward, right, up = self.camera.basis()
        relative = v_sub(point, self.camera.eye())
        depth = v_dot(relative, forward)
        if depth <= 0.1:
            return None
        focal = height / (2.0 * math.tan(math.radians(self.camera.fov_deg) * 0.5))
        x = width * 0.5 + v_dot(relative, right) * focal / depth
        y = height * 0.5 - v_dot(relative, up) * focal / depth
        return x, y, depth

    def _projected_body(self, body: RigidBody) -> tuple[float, float, float, float] | None:
        projected = self._project_point(body.position)
        if projected is None:
            return None
        x, y, depth = projected
        height = max(self.height(), 1)
        focal = height / (2.0 * math.tan(math.radians(self.camera.fov_deg) * 0.5))
        radius = body.shape.bounding_radius() * focal / depth
        return x, y, depth, radius

    def _spring_coil_radius(self, spring: Spring) -> float:
        radii = [body.shape.bounding_radius() for body_id in (spring.a_id, spring.b_id)
                 if body_id is not None and (body := self.world.get_body(body_id)) is not None]
        return min(radii) * 0.5 if radii else SPRING_COIL_RADIUS

    def _pick_spring_endpoint(self, pos: QPoint) -> tuple[Spring, str] | None:
        best: tuple[float, float, Spring, str] | None = None
        for spring in self.world.springs:
            if not spring.enabled:
                continue
            for endpoint in ("a", "b"):
                point, _velocity = self.world.spring_endpoint_state(spring, endpoint)
                projected = self._project_point(point)
                if projected is None:
                    continue
                x, y, depth = projected
                distance = math.hypot(pos.x() - x, pos.y() - y)
                if distance > 14.0:
                    continue
                candidate = (distance, depth, spring, endpoint)
                if best is None or candidate[:2] < best[:2]:
                    best = candidate
        return (best[2], best[3]) if best is not None else None

    def _pick_spring_at(self, pos: QPoint) -> Spring | None:
        best: tuple[float, float, Spring] | None = None
        for spring in self.world.springs:
            if not spring.enabled:
                continue
            a, _a_velocity = self.world.spring_endpoint_state(spring, "a")
            b, _b_velocity = self.world.spring_endpoint_state(spring, "b")
            pa, pb = self._project_point(a), self._project_point(b)
            if pa is None or pb is None:
                continue
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            length2 = dx * dx + dy * dy
            t = clamp(((pos.x() - pa[0]) * dx + (pos.y() - pa[1]) * dy) / length2, 0.0, 1.0) \
                if length2 > 1e-9 else 0.0
            distance = math.hypot(pos.x() - (pa[0] + t * dx), pos.y() - (pa[1] + t * dy))
            depth = pa[2] + t * (pb[2] - pa[2])
            coil_px = self._spring_coil_radius(spring) * max(self.height(), 1) / (
                    2.0 * math.tan(math.radians(self.camera.fov_deg) * 0.5) * depth)
            if distance > clamp(coil_px + 9.0, 11.0, 30.0):
                continue
            candidate = (distance, depth, spring)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        return best[2] if best is not None else None

    def _hover_body_at(self, pos: QPoint) -> RigidBody | None:
        hit = self._pick_at(pos)
        if hit is not None:
            return hit

        best: tuple[float, float, RigidBody] | None = None
        for body in self.world.bodies:
            projected = self._projected_body(body)
            if projected is None:
                continue
            x, y, depth, radius = projected
            distance = math.hypot(pos.x() - x, pos.y() - y)
            if distance > radius + HOVER_MARGIN_PX:
                continue
            candidate = (distance, depth, body)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        return best[2] if best is not None else None

    def _update_hover_body(self) -> None:
        if (self._pointer_pos is None or self._drag_mode is not None
                or self.placing_kind is not None or self.placing_spring):
            body_id = None
            spring_id = None
        else:
            direct_body = self._pick_at(self._pointer_pos)
            endpoint_hit = self._pick_spring_endpoint(self._pointer_pos)
            spring = endpoint_hit[0] if endpoint_hit is not None else self._pick_spring_at(self._pointer_pos)
            if endpoint_hit is not None or (direct_body is None and spring is not None):
                body_id = None
                spring_id = spring.id
            else:
                body = direct_body or self._hover_body_at(self._pointer_pos)
                body_id = body.id if body is not None else None
                spring_id = None
        if body_id != self._hover_body_id:
            self._hover_body_id = body_id
        if spring_id != self._hover_spring_id:
            self._hover_spring_id = spring_id

    def _telemetry_body(self) -> RigidBody | None:
        if self.selected_spring_id is not None:
            return None
        if self.selected_id is not None:
            return self.world.get_body(self.selected_id)
        if self._hover_body_id is not None:
            return self.world.get_body(self._hover_body_id)
        return None

    def _telemetry_spring(self) -> Spring | None:
        spring_id = self.selected_spring_id if self.selected_spring_id is not None else self._hover_spring_id
        return next((spring for spring in self.world.springs if spring.id == spring_id), None)

    @staticmethod
    def _force_color(name: str) -> QColor:
        return QColor(*FORCE_COLORS.get(name, (220, 230, 245)))

    def _paint_force_arrows(self, painter: QPainter, body: RigidBody,
                            center: QPointF, screen_radius: float) -> None:
        forward, right, up = self.camera.basis()
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index, (name, force) in enumerate(body.telemetry_forces):
            magnitude = v_len(force)
            if magnitude <= 1e-6:
                continue
            direction = v_scale(force, 1.0 / magnitude)
            screen_direction = (v_dot(direction, right), -v_dot(direction, up))
            screen_length = math.hypot(*screen_direction)
            if screen_length <= 1e-5:
                screen_direction = (0.0, -1.0 if v_dot(direction, forward) >= 0.0 else 1.0)
            else:
                screen_direction = (screen_direction[0] / screen_length, screen_direction[1] / screen_length)
            side = (-screen_direction[1], screen_direction[0])
            radius = clamp(screen_radius + 13.0 + index * 10.0, 27.0, 124.0)
            color = self._force_color(name)
            painter.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

            path = QPainterPath()
            start_angle = -math.radians(145.0)
            segments = 22
            for segment in range(segments + 1):
                angle = start_angle * (1.0 - segment / segments)
                px = center.x() + radius * (side[0] * math.cos(angle) + screen_direction[0] * math.sin(angle))
                py = center.y() + radius * (side[1] * math.cos(angle) + screen_direction[1] * math.sin(angle))
                if segment == 0:
                    path.moveTo(QPointF(px, py))
                else:
                    path.lineTo(QPointF(px, py))
            painter.drawPath(path)

            tip = QPointF(center.x() + radius * side[0], center.y() + radius * side[1])
            head = 9.0
            for sign in (-1.0, 1.0):
                wing = QPointF(
                    tip.x() - screen_direction[0] * head + side[0] * head * 0.55 * sign,
                    tip.y() - screen_direction[1] * head + side[1] * head * 0.55 * sign,
                )
                painter.drawLine(tip, wing)
        painter.restore()

    @staticmethod
    def _format_vector(value: Vec3) -> str:
        return f"{value[0]:+.2f}, {value[1]:+.2f}, {value[2]:+.2f}"

    @staticmethod
    def _format_force(magnitude: float) -> str:
        if magnitude >= 1000.0:
            return f"{magnitude / 1000.0:.2f} kN"
        return f"{magnitude:.2f} N"

    def _paint_telemetry(self, painter: QPainter, body: RigidBody) -> None:
        projected = self._projected_body(body)
        if projected is None:
            return
        center_x, center_y, _depth, screen_radius = projected
        self._paint_force_arrows(painter, body, QPointF(center_x, center_y), screen_radius)

        forces = [(name, force) for name, force in body.telemetry_forces if v_len(force) > 1e-6]
        panel_width = min(322.0, max(280.0, self.width() - 16.0))
        panel_height = 30.0 + 5 * 18.0 + 10.0 + 18.0 + max(1, len(forces)) * 18.0 + 12.0
        gap = min(max(screen_radius, 14.0), 72.0) + 14.0
        panel_x = center_x + gap
        if panel_x + panel_width > self.width() - 8.0:
            panel_x = center_x - gap - panel_width
        panel_x = clamp(panel_x, 8.0, max(8.0, self.width() - panel_width - 8.0))
        panel_y = clamp(center_y - panel_height * 0.5, 8.0, max(8.0, self.height() - panel_height - 8.0))

        painter.save()
        painter.setPen(QPen(QColor(67, 83, 107, 245), 1.0))
        painter.setBrush(QColor(16, 23, 35, 241))
        painter.drawRoundedRect(QRectF(panel_x, panel_y, panel_width, panel_height), 12.0, 12.0)

        x = panel_x + 13.0
        y = panel_y + 20.0
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        painter.setPen(QColor(239, 244, 252))
        painter.drawText(QPointF(x, y), body.describe())
        state = "STATIC" if body.is_static else ("SLEEPING" if body.is_asleep else "LIVE")
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        painter.setPen(QColor(143, 166, 196))
        painter.drawText(QRectF(panel_x + panel_width - 86.0, panel_y + 6.0, 74.0, 20.0),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state)

        rows = (
            ("Position", f"{self._format_vector(body.position)} m"),
            ("Velocity", f"{self._format_vector(body.velocity)} m/s"),
            ("Acceleration", f"{self._format_vector(body.telemetry_acceleration)} m/s²"),
            ("Angular velocity", f"{self._format_vector(body.angular_velocity)} rad/s"),
            ("Mass", f"{body.mass:.2f} kg"),
        )
        painter.setFont(QFont("Segoe UI", 8))
        row_y = panel_y + 40.0
        for label, value in rows:
            painter.setPen(QColor(143, 162, 188))
            painter.drawText(QRectF(x, row_y, 104.0, 18.0),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            painter.setPen(QColor(226, 234, 246))
            painter.drawText(QRectF(x + 104.0, row_y, panel_width - 130.0, 18.0),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, value)
            row_y += 18.0

        painter.setPen(QPen(QColor(56, 70, 91), 1.0))
        painter.drawLine(QPointF(x, row_y + 2.0), QPointF(panel_x + panel_width - 13.0, row_y + 2.0))
        row_y += 17.0
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        painter.setPen(QColor(177, 194, 216))
        painter.drawText(QPointF(x, row_y), "APPLIED FORCES")
        row_y += 6.0
        painter.setFont(QFont("Segoe UI", 8))
        if not forces:
            painter.setPen(QColor(143, 162, 188))
            painter.drawText(QPointF(x, row_y + 12.0), "No non-zero forces")
        else:
            for name, force in forces:
                color = self._force_color(name)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QRectF(x, row_y + 5.0, 7.0, 7.0))
                painter.setPen(color)
                painter.drawText(QRectF(x + 12.0, row_y, 156.0, 18.0),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
                painter.setPen(QColor(226, 234, 246))
                painter.drawText(QRectF(x + 168.0, row_y, panel_width - 194.0, 18.0),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 self._format_force(v_len(force)))
                row_y += 18.0
        painter.restore()


    def resizeGL(self, w: int, h: int) -> None:  # noqa: N802 (Qt naming)
        glViewport(0, 0, w, h)

    # --------------------------------------------------------------- picking
    def _ndc(self, pos: QPoint) -> tuple[float, float]:
        w = max(self.width(), 1)
        h = max(self.height(), 1)
        return (2.0 * pos.x() / w - 1.0, 1.0 - 2.0 * pos.y() / h)

    def _ray(self, pos: QPoint):
        aspect = max(self.width(), 1) / max(self.height(), 1)
        ndc_x, ndc_y = self._ndc(pos)
        return self.camera.ray(ndc_x, ndc_y, aspect)

    def _ray_ground(self, pos: QPoint) -> Vec3 | None:
        origin, direction = self._ray(pos)
        if direction[1] >= -1e-6:
            return None
        t = -origin[1] / direction[1]
        if t <= 0:
            return None
        return v_add(origin, v_scale(direction, t))

    def _ray_plane(self, pos: QPoint, plane_y: float) -> Vec3 | None:
        origin, direction = self._ray(pos)
        if abs(direction[1]) < 1e-6:
            return None
        t = (plane_y - origin[1]) / direction[1]
        if t <= 0:
            return None
        return v_add(origin, v_scale(direction, t))

    def _axis_scalar(self, pos: QPoint, center: Vec3, axis_dir: Vec3) -> float:
        """Parameter along an axis line (through center, direction axis_dir)
        of the point closest to the mouse ray."""
        origin, direction = self._ray(pos)
        a1 = v_sub(center, v_scale(axis_dir, 30.0))
        a2 = v_add(center, v_scale(axis_dir, 30.0))
        _c_ray, c_axis, _t_ray, _t_axis = segment_closest(
            origin, v_add(origin, v_scale(direction, 300.0)), a1, a2)
        return v_dot(v_sub(c_axis, center), axis_dir)

    @staticmethod
    def _surface_offset(shape: Shape, axis_index: int) -> float:
        """Distance from the centre to the surface along a local axis."""
        if shape.kind == "sphere":
            return shape.radius
        if shape.kind == "box":
            return shape.half_extents[axis_index]
        return (shape.radius, shape.half_height + shape.radius, shape.radius)[axis_index]

    def _pick_axis(self, pos: QPoint, body: RigidBody) -> Vec3 | None:
        """Axis direction if the click is on a visible part of one of the
        body's gizmo arrows (shaft from the surface outward), else None."""
        origin, direction = self._ray(pos)
        ray_end = v_add(origin, v_scale(direction, 300.0))
        br = body.shape.bounding_radius()
        best: tuple[float, Vec3] | None = None
        for ax_index, axis_dir in enumerate(body.box_axes()):
            start = v_add(body.position, v_scale(axis_dir, self._surface_offset(body.shape, ax_index)))
            end = v_add(body.position, v_scale(axis_dir, br * 1.55))
            c_ray, c_axis, t_ray, t_axis = segment_closest(origin, ray_end, start, end)
            dist = v_len(v_sub(c_ray, c_axis))
            if dist < 0.18 and t_axis > 0.02 and t_ray > 0:
                if best is None or dist < best[0]:
                    best = (dist, axis_dir)
        return best[1] if best is not None else None

    def _begin_axis_drag(self, body: RigidBody, pos: QPoint, axis_dir: Vec3) -> None:
        self.selected_id = body.id
        self._drag_body = body
        self._drag_mode = "axis"
        self._axis_dir = axis_dir
        self._axis_start_pos = body.position
        self._axis_start_scalar = self._axis_scalar(pos, body.position, axis_dir)
        body.wake()

    @staticmethod
    def _ray_sphere_t(origin: Vec3, direction: Vec3, center: Vec3, radius: float) -> float | None:
        oc = v_sub(origin, center)
        b = v_dot(oc, direction)
        c = v_dot(oc, oc) - radius * radius
        disc = b * b - c
        if disc < 0:
            return None
        t = -b - math.sqrt(disc)
        return t if t > 0 else None

    def _pick_hit_at(self, pos: QPoint) -> tuple[RigidBody, Vec3] | None:
        origin, direction = self._ray(pos)
        best: RigidBody | None = None
        best_t = float("inf")
        for body in self.world.bodies:
            br = body.shape.bounding_radius()
            if self._ray_sphere_t(origin, direction, body.position, br) is None:
                continue
            t_hit: float | None = None
            kind = body.shape.kind
            if kind == "sphere":
                t_hit = self._ray_sphere_t(origin, direction, body.position, body.shape.radius)
            elif kind == "box":
                o_local = body.world_to_local(origin)
                d_local = m_apply_transpose(body.rotation, direction)
                half = body.shape.half_extents
                tmin, tmax = 0.0, float("inf")
                ok = True
                for i in range(3):
                    if abs(d_local[i]) < 1e-12:
                        if not (-half[i] <= o_local[i] <= half[i]):
                            ok = False
                            break
                    else:
                        inv = 1.0 / d_local[i]
                        t1 = (-half[i] - o_local[i]) * inv
                        t2 = (half[i] - o_local[i]) * inv
                        if t1 > t2:
                            t1, t2 = t2, t1
                        tmin = max(tmin, t1)
                        tmax = min(tmax, t2)
                        if tmin > tmax:
                            ok = False
                            break
                t_hit = tmin if ok and tmax >= 0 else None
            else:  # capsule: sample spheres along the axis
                p1, p2 = body.capsule_axis_endpoints()
                for k in range(13):
                    f = k / 12.0
                    cc = (p1[0] + (p2[0] - p1[0]) * f, p1[1] + (p2[1] - p1[1]) * f, p1[2] + (p2[2] - p1[2]) * f)
                    tt = self._ray_sphere_t(origin, direction, cc, body.shape.radius)
                    if tt is not None and (t_hit is None or tt < t_hit):
                        t_hit = tt
            if t_hit is not None and t_hit < best_t:
                best_t = t_hit
                best = body
        if best is None:
            return None
        return best, v_add(origin, v_scale(direction, best_t))

    def _pick_at(self, pos: QPoint) -> RigidBody | None:
        hit = self._pick_hit_at(pos)
        return hit[0] if hit is not None else None

    # ----------------------------------------------------------------- input
    def _update_placement_preview(self, pos: QPoint | None = None) -> None:
        if self.placing_kind is None and not self.placing_spring:
            self._hover_point = None
            return
        pos = self._pointer_pos if pos is None else pos
        if pos is None:
            return
        self._hover_point = self._ray_ground(pos)
        if self.on_hover_ground is not None:
            self.on_hover_ground(self._hover_point)
        self.update()

    def _update_cursor(self) -> None:
        if self._drag_mode in ("move", "scale", "axis"):
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._drag_mode in ("orbit", "pan", "rotate"):
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        elif self.placing_kind is not None or self.placing_spring:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _fire_drag_started(self) -> None:
        if not self._drag_fired:
            self._drag_fired = True
            if self.on_drag_started is not None:
                self.on_drag_started()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus()
        pos = event.pos()
        self._pointer_pos = pos
        self._last_pos = pos
        self._press_pos = pos
        self._drag_fired = False
        self._press_empty = False
        if event.button() == Qt.MouseButton.LeftButton:
            if self.placing_spring and not self.pick_only:
                point = self._ray_ground(pos)
                if point is not None and self.on_place_spring is not None:
                    self._hover_point = point
                    self.on_place_spring((point[0], 0.0, point[2]))
                event.accept()
                return
            if self.placing_kind is not None and not self.pick_only:
                point = self._ray_ground(pos)
                if point is not None and self.on_place is not None:
                    self._hover_point = point
                    self.on_place((point[0], 0.0, point[2]))
                event.accept()
                return
            endpoint_hit = self._pick_spring_endpoint(pos) if not self.pick_only else None
            if endpoint_hit is not None:
                spring, endpoint = endpoint_hit
                self.selected_id = None
                self._drag_body = None
                self._drag_mode = None
                self.selected_spring_id = spring.id
                self.selected_spring_endpoint = (spring.id, endpoint)
                if self.on_spring_endpoint_clicked is not None:
                    self.on_spring_endpoint_clicked(spring.id, endpoint)
                self._update_cursor()
                self.update()
                event.accept()
                return
            # Clicking a gizmo arrow of the already-selected body starts an
            # axis-constrained drag (arrows extend beyond the body, so a
            # plain body pick would miss them).
            if not self.pick_only and self.tool in ("select", "move") and self.selected_id is not None:
                prev = self.world.get_body(self.selected_id)
                if prev is not None:
                    try:
                        axis_dir = self._pick_axis(pos, prev)
                    except Exception:
                        logger.exception("Axis picking failed")
                        axis_dir = None
                    if axis_dir is not None:
                        self._begin_axis_drag(prev, pos, axis_dir)
                        self._update_cursor()
                        event.accept()
                        return
            try:
                picked_hit = self._pick_hit_at(pos)
                picked, hit_point = picked_hit if picked_hit is not None else (None, None)
            except Exception:
                logger.exception("Picking failed")
                picked = None
                hit_point = None
            if self.pick_only:
                if picked is not None and self.on_selected is not None:
                    self.on_selected(picked.id, hit_point)
                event.accept()
                return
            if picked is None:
                spring = self._pick_spring_at(pos)
                if spring is not None:
                    self.selected_id = None
                    self._drag_body = None
                    self._drag_mode = None
                    self.selected_spring_id = spring.id
                    self.selected_spring_endpoint = None
                    if self.on_spring_selected is not None:
                        self.on_spring_selected(spring.id)
                    self.update()
                    event.accept()
                    return
            if picked is not None:
                consumed = self.on_selected(picked.id, hit_point) if self.on_selected is not None else False
                if consumed:
                    self.selected_id = None
                    self._drag_body = None
                    self._drag_mode = None
                    self.update()
                    event.accept()
                    return
                self.selected_id = picked.id
                self.selected_spring_id = None
                self.selected_spring_endpoint = None
                self._drag_body = picked
                if self.tool == "rotate":
                    self._drag_mode = "rotate"
                elif self.tool == "scale":
                    self._drag_mode = "scale"
                    self._scale_start = picked.shape.copy()
                    self._scale_accum = 0.0
                else:
                    axis_dir = None
                    try:
                        axis_dir = self._pick_axis(pos, picked)
                    except Exception:
                        logger.exception("Axis picking failed")
                    if axis_dir is not None:
                        self._begin_axis_drag(picked, pos, axis_dir)
                    else:
                        self._drag_mode = "move"
                        self._move_plane_y = picked.position[1]
                        hit = self._ray_plane(pos, self._move_plane_y)
                        self._move_offset = v_sub(picked.position, hit) if hit is not None else (0.0, 0.0, 0.0)
                picked.wake()
            else:
                self._press_empty = True
                self._drag_mode = "orbit"
        elif event.button() == Qt.MouseButton.MiddleButton:
            self._drag_mode = "orbit"
        elif event.button() == Qt.MouseButton.RightButton:
            self._drag_mode = "pan"
        self._update_cursor()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.pos()
        self._pointer_pos = pos
        dx = pos.x() - self._last_pos.x()
        dy = pos.y() - self._last_pos.y()
        self._last_pos = pos

        if self.placing_kind is not None or self.placing_spring:
            self._update_placement_preview(pos)

        if self._drag_mode == "orbit":
            self.camera.orbit(dx, dy)
        elif self._drag_mode == "pan":
            self.camera.pan(dx, dy)
        elif self._drag_mode in ("move", "rotate", "scale", "axis") and self._drag_body is not None:
            moved = abs(pos.x() - self._press_pos.x()) + abs(pos.y() - self._press_pos.y())
            if moved > 3:
                self._fire_drag_started()
            if not self._drag_fired:
                return
            body = self._drag_body
            if self._drag_mode == "axis":
                # Constrain to the grabbed axis line through the start centre
                scalar = self._axis_scalar(pos, self._axis_start_pos, self._axis_dir)
                delta = scalar - self._axis_start_scalar
                p = v_add(self._axis_start_pos, v_scale(self._axis_dir, delta))
                p = (clamp(p[0], -35.0, 35.0), clamp(p[1], -5.0, 35.0), clamp(p[2], -35.0, 35.0))
                body.position = p
                lo_y = body.aabb()[0][1]
                if lo_y < 0.0:
                    body.position = (body.position[0], body.position[1] - lo_y, body.position[2])
                body.velocity = (0.0, 0.0, 0.0)
                body.angular_velocity = (0.0, 0.0, 0.0)
                body.wake()
            elif self._drag_mode == "move":
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    factor = self.camera.distance / 15.0
                    _, right, _up = self.camera.basis()
                    right_h = v_norm((right[0], 0.0, right[2]))
                    p = body.position
                    p = v_add(p, v_scale(right_h, dx * 0.012 * factor))
                    new_y = clamp(p[1] - dy * 0.02 * factor, -2.0, 30.0)
                    p = (p[0], new_y, p[2])
                    body.position = p
                else:
                    hit = self._ray_plane(pos, self._move_plane_y)
                    if hit is not None:
                        p = v_add(hit, self._move_offset)
                        p = (clamp(p[0], -35.0, 35.0), p[1], clamp(p[2], -35.0, 35.0))
                        body.position = p
                # keep the whole body above ground while dragging
                lo_y = body.aabb()[0][1]
                if lo_y < 0.0:
                    body.position = (body.position[0], body.position[1] - lo_y, body.position[2])
                body.velocity = (0.0, 0.0, 0.0)
                body.angular_velocity = (0.0, 0.0, 0.0)
                body.wake()
            elif self._drag_mode == "rotate":
                q_yaw = q_from_axis_angle((0.0, 1.0, 0.0), dx * 0.01)
                body.set_orientation(q_mul(q_yaw, body.orientation))
                _, right, _ = self.camera.basis()
                q_pitch = q_from_axis_angle(right, dy * 0.01)
                body.set_orientation(q_mul(q_pitch, body.orientation))
                body.velocity = (0.0, 0.0, 0.0)
                body.angular_velocity = (0.0, 0.0, 0.0)
                body.wake()
            elif self._drag_mode == "scale" and self._scale_start is not None:
                self._scale_accum += dx - dy
                factor = clamp(math.exp(self._scale_accum * 0.004), 0.15, 6.0)
                s0 = self._scale_start
                if s0.kind == "sphere":
                    new_shape = Shape.sphere(s0.radius * factor)
                elif s0.kind == "box":
                    h = s0.half_extents
                    new_shape = Shape.box(h[0] * factor, h[1] * factor, h[2] * factor)
                else:
                    new_shape = Shape.capsule(s0.radius * factor, s0.half_height * factor)
                body.set_shape(new_shape)
            if self.on_object_changed is not None:
                self.on_object_changed(body)
            self.update()
        self._update_hover_body()
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.pos()
        self._pointer_pos = pos
        if event.button() == Qt.MouseButton.LeftButton:
            if self._press_empty and self._drag_mode == "orbit":
                moved = abs(pos.x() - self._press_pos.x()) + abs(pos.y() - self._press_pos.y())
                if moved < 4 and not self.pick_only and self.placing_kind is None and not self.placing_spring:
                    self.selected_id = None
                    self.selected_spring_id = None
                    self.selected_spring_endpoint = None
                    if self.on_selected is not None:
                        self.on_selected(None)
            self._drag_mode = None
            self._drag_body = None
            self._press_empty = False
        elif event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._drag_mode = None
        self._update_cursor()
        self._update_hover_body()
        self.update()
        event.accept()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._pointer_pos = None
        self._hover_body_id = None
        self._hover_spring_id = None
        if self.placing_kind is not None or self.placing_spring:
            self._hover_point = None
            self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        steps = event.angleDelta().y() / 120.0
        if steps != 0:
            self.camera.zoom(math.exp(-steps * 0.12))
        event.accept()
