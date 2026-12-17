"""
preview.py - live 3D preview of the selected catalog object.

A small turntable viewport (auto-rotating, drag to orbit, wheel to zoom)
that renders the exact shape/colour/orientation that will be placed,
using the same lit shader + mesh generation as the main viewport.
"""
from __future__ import annotations

import logging
import math
import time

from OpenGL.GL import *
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from physics.catalog import rotated_min_y
from physics.math3d import (
    IDENTITY_Q, clamp, mat4_look_at, mat4_model, mat4_perspective, mat4_translation,
    q_from_euler_yxz, v_add, v_norm, v_scale, v_sub,
)
from physics.shapes import Shape
from render.meshes import Mesh, build_disc, build_shape_mesh
from render.shaders import GROUND_FRAG, GROUND_VERT, LIT_FRAG, LIT_VERT, TEXTURED_FRAG, TEXTURED_VERT, ShaderProgram
from render.textures import bind_texture, tint_for

logger = logging.getLogger(__name__)


def _single(gen_fn) -> int:
    result = gen_fn(1)
    try:
        return int(result[0])
    except Exception:
        return int(result)


class PreviewWidget(QOpenGLWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(170)
        self._shape: Shape = Shape.box()
        self._color = (0.72, 0.52, 0.30)
        self._euler = (0.0, 0.0, 0.0)
        self._azimuth = 38.0
        self._elevation = 24.0
        self._zoom_factor = 1.0
        self._dragging = False
        self._last_pos = None
        self._ready = False
        self._pending_build = True
        self._lit: ShaderProgram | None = None
        self._tex_prog: ShaderProgram | None = None
        self._texture_kind: str | None = None
        self._ground_prog: ShaderProgram | None = None
        self._obj_vao: tuple[int, int, list[int]] | None = None
        self._disc_vao: tuple[int, int, list[int]] | None = None
        self._last_tick = time.perf_counter()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    # -------------------------------------------------------------- object
    def set_object(self, shape: Shape, color, euler_deg=(0.0, 0.0, 0.0), texture_kind: str | None = None) -> None:
        self._shape = shape.copy()
        self._color = tuple(color)
        self._euler = euler_deg
        self._texture_kind = texture_kind
        self._pending_build = True
        if self._ready and self.context() is not None:
            self.makeCurrent()
            try:
                self._build_object_vao()
                self._pending_build = False
            finally:
                self.doneCurrent()
        self.update()

    def _center_y(self) -> float:
        return -rotated_min_y(self._shape, self._euler)

    def _distance(self) -> float:
        br = self._shape.bounding_radius()
        return clamp(br * 4.5, 1.6, 14.0) * self._zoom_factor

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:  # noqa: N802
        self._lit = ShaderProgram(LIT_VERT, LIT_FRAG, "preview-lit")
        self._tex_prog = ShaderProgram(TEXTURED_VERT, TEXTURED_FRAG, "preview-textured")
        self._ground_prog = ShaderProgram(GROUND_VERT, GROUND_FRAG, "preview-ground")
        self._disc_vao = self._make_vao(build_disc())
        self._ready = True
        if self._pending_build:
            self._build_object_vao()
            self._pending_build = False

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
        vao, _n, buffers = entry
        if buffers:
            glDeleteBuffers(len(buffers), buffers)
        glDeleteVertexArrays(1, [vao])

    def _build_object_vao(self) -> None:
        if self._obj_vao is not None:
            self._delete_vao(self._obj_vao)
        self._obj_vao = self._make_vao(build_shape_mesh(self._shape))

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(now - self._last_tick, 0.1)
        self._last_tick = now
        if not self._dragging and self.isVisible():
            self._azimuth = (self._azimuth + dt * 28.0) % 360.0
            self.update()

    def paintGL(self) -> None:  # noqa: N802
        if not self._ready or self._lit is None or self._obj_vao is None:
            return
        w = max(self.width(), 1)
        h = max(self.height(), 1)
        aspect = w / h
        center_y = self._center_y()
        az = math.radians(self._azimuth)
        el = math.radians(self._elevation)
        dist = self._distance()
        eye = (
            dist * math.cos(el) * math.sin(az),
            center_y * 0.55 + dist * math.sin(el),
            dist * math.cos(el) * math.cos(az),
        )
        target = (0.0, center_y * 0.55, 0.0)
        view = mat4_look_at(eye, target, (0.0, 1.0, 0.0))
        proj = mat4_perspective(42.0, aspect, 0.05, 100.0)
        clear = (0.075, 0.09, 0.13)
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glClearColor(clear[0], clear[1], clear[2], 1.0)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        # ground disc
        self._ground_prog.use()
        self._ground_prog.set_mat4("uModel", mat4_model((0.0, 0.0, 0.0), IDENTITY_Q, (4.0, 1.0, 4.0)))
        self._ground_prog.set_mat4("uView", view)
        self._ground_prog.set_mat4("uProj", proj)
        self._ground_prog.set_vec3("uBaseColor", (0.17, 0.20, 0.26))
        self._ground_prog.set_vec3("uFogColor", clear)
        self._ground_prog.set_vec3("uCamPos", eye)
        self._ground_prog.set_float("uFogDensity", 0.02)
        self._ground_prog.set_float("uFadeRadius", 4.0)
        self._ground_prog.set_float("uGridScale", 0.5)
        glBindVertexArray(self._disc_vao[0])
        glDrawElements(GL_TRIANGLES, self._disc_vao[1], GL_UNSIGNED_INT, None)
        glBindVertexArray(0)

        # blob shadow
        br = self._shape.bounding_radius()
        glDepthMask(False)
        self._setup_lit(view, proj, (0.0, 0.0, 0.0), eye, opacity=0.38)
        self._lit.set_mat4("uModel", mat4_model((0.0, 0.015, 0.0), IDENTITY_Q, (br * 1.15, 1.0, br * 1.15)))
        glBindVertexArray(self._disc_vao[0])
        glDrawElements(GL_TRIANGLES, self._disc_vao[1], GL_UNSIGNED_INT, None)
        glBindVertexArray(0)
        glDepthMask(True)

        # object (with its catalog spawn orientation)
        pitch, yaw, roll = (math.radians(v) for v in self._euler)
        quat = q_from_euler_yxz(pitch, yaw, roll)
        model = mat4_model((0.0, center_y, 0.0), quat)
        if self._texture_kind:
            prog = self._tex_prog
            prog.use()
            prog.set_mat4("uModel", model)
            prog.set_mat4("uView", view)
            prog.set_mat4("uProj", proj)
            tint = tint_for(self._texture_kind, self._color)
            prog.set_vec4("uColor", (tint[0], tint[1], tint[2], 1.0))
            prog.set_float("uOpacity", 1.0)
            prog.set_float("uEmissive", 0.0)
            prog.set_vec3("uLightDir", (0.45, 0.75, 0.35))
            prog.set_vec3("uLightColor", (1.0, 0.98, 0.92))
            prog.set_vec3("uCamPos", eye)
            prog.set_vec3("uFogColor", (0.075, 0.09, 0.13))
            prog.set_float("uFogDensity", 0.015)
            prog.set_float("uAmbientScale", 1.0)
            bind_texture(self._texture_kind)
            glUniform1i(prog.loc("uTexture"), 0)
        else:
            self._setup_lit(view, proj, self._color, eye)
            self._lit.set_mat4("uModel", model)
        glBindVertexArray(self._obj_vao[0])
        glDrawElements(GL_TRIANGLES, self._obj_vao[1], GL_UNSIGNED_INT, None)
        glBindVertexArray(0)
        glDisable(GL_BLEND)

    def _setup_lit(self, view, proj, color, eye, opacity: float = 1.0) -> None:
        self._lit.use()
        self._lit.set_mat4("uView", view)
        self._lit.set_mat4("uProj", proj)
        self._lit.set_vec4("uColor", (color[0], color[1], color[2], opacity))
        self._lit.set_float("uOpacity", opacity)
        self._lit.set_float("uEmissive", 0.0)
        self._lit.set_vec3("uLightDir", (0.45, 0.75, 0.35))
        self._lit.set_vec3("uLightColor", (1.0, 0.98, 0.92))
        self._lit.set_vec3("uCamPos", eye)
        self._lit.set_vec3("uFogColor", (0.075, 0.09, 0.13))
        self._lit.set_float("uFogDensity", 0.015)
        self._lit.set_float("uAmbientScale", 1.0)

    # -------------------------------------------------------------- input
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last_pos = event.pos()
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging and self._last_pos is not None:
            dx = event.pos().x() - self._last_pos.x()
            dy = event.pos().y() - self._last_pos.y()
            self._azimuth = (self._azimuth + dx * 0.35) % 360.0
            self._elevation = clamp(self._elevation - dy * 0.25, 8.0, 80.0)
            self.update()
        self._last_pos = event.pos()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._dragging = False
        self._last_pos = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        steps = event.angleDelta().y() / 120.0
        if steps:
            self._zoom_factor = clamp(self._zoom_factor * math.exp(-steps * 0.12), 0.4, 3.0)
            self.update()
        event.accept()
