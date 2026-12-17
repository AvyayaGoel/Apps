"""
mouse_pick_test.py - regression test for viewport mouse interaction.

Run:  python tests\\mouse_pick_test.py

Creates the real window, synthesizes mouse press/drag events through Qt's
event delivery, and checks that (a) clicking a body selects it and opens
the inspector, and (b) dragging empty space orbits the camera. This guards
the picking path (gl_widget._pick_at) which the headless physics tests
don't exercise - a missing import there once broke both behaviours.
Needs a display (run it on the desktop, not headless CI).
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
    from PyQt6.QtGui import QMouseEvent, QSurfaceFormat
    from PyQt6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setSamples(4)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    from ui.main_window import MainWindow
    from render.gl_widget import HOVER_MARGIN_PX

    w = MainWindow()
    w.resize(1280, 800)
    w.show()
    w.gl.playing = False
    w.gl.camera.snap()
    failures: list[str] = []

    def project_point(point) -> QPoint:
        eye = w.gl.camera.eye()
        fwd, right, up = w.gl.camera.basis()
        d = tuple(point[i] - eye[i] for i in range(3))
        z = sum(d[i] * fwd[i] for i in range(3))
        t = math.tan(math.radians(w.gl.camera.fov_deg) * 0.5)
        aspect = w.gl.width() / w.gl.height()
        ndc_x = sum(d[i] * right[i] for i in range(3)) / (z * t * aspect)
        ndc_y = sum(d[i] * up[i] for i in range(3)) / (z * t)
        return QPoint(int((ndc_x + 1) / 2 * w.gl.width()), int((1 - ndc_y) / 2 * w.gl.height()))

    def project(body) -> QPoint:
        return project_point(body.position)

    def ev(kind, pos, buttons=Qt.MouseButton.LeftButton):
        return QMouseEvent(kind, QPointF(pos), QPointF(pos),
                           Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)

    def go() -> None:
        try:
            app.processEvents()
            sphere = next(b for b in w.world.bodies if b.shape.kind == "sphere")
            pos = project(sphere)
            picked = w.gl._pick_at(pos)
            ok_pick = picked is not None
            print(
                f"[{'PASS' if ok_pick else 'FAIL'}] pick_at finds sphere (got {picked.describe() if picked else None})")
            if not ok_pick:
                failures.append("pick_at")

            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, pos))
            ok_sel = w.selected_id == sphere.id and w.inspector_frame.isVisible()
            print(f"[{'PASS' if ok_sel else 'FAIL'}] click selects body + opens inspector (selected={w.selected_id})")
            if not ok_sel:
                failures.append("select")
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, pos, Qt.MouseButton.NoButton))

            projected = w.gl._projected_body(sphere)
            if projected is None:
                failures.append("hover projection")
            else:
                x, y, _depth, radius = projected
                near_pos = QPoint(int(x + radius + HOVER_MARGIN_PX * 0.75), int(y))
                saved_bodies = w.world.bodies
                w.world.bodies = [sphere]
                direct_hit = w.gl._pick_at(near_pos)
                nearby = w.gl._hover_body_at(near_pos)
                w.world.bodies = saved_bodies
                ok_near = direct_hit is None and nearby is sphere
                print(f"[{'PASS' if ok_near else 'FAIL'}] near-pointer hover finds body outside its silhouette")
                if not ok_near:
                    failures.append("near hover")

            w._select_plain(sphere.id)
            w.gl._pointer_pos = QPoint(-100, -100)
            w.gl._update_hover_body()
            ok_pinned = w.gl._telemetry_body() is sphere
            w._select_plain(None)
            ok_unpinned = w.gl._telemetry_body() is None
            print(
                f"[{'PASS' if ok_pinned and ok_unpinned else 'FAIL'}] selected telemetry stays pinned until deselection")
            if not (ok_pinned and ok_unpinned):
                failures.append("selection telemetry")

            focus_start = sphere.position
            w._select_plain(sphere.id)
            w.gl.camera.snap()
            w._focus_camera()
            azimuth_before_orbit = w.gl.camera.goal_azimuth_deg
            sphere.position = (focus_start[0] + 1.25, focus_start[1] + 0.5, focus_start[2] - 0.75)
            w.gl.camera.orbit(30.0, -15.0)
            expected_azimuth = azimuth_before_orbit - 30.0 * 0.28
            w.gl._tick()
            follows_body = all(abs(w.gl.camera.goal_target[i] - sphere.position[i]) < 1e-6 for i in range(3))
            keeps_orbit = abs(w.gl.camera.goal_azimuth_deg - expected_azimuth) < 1e-6
            print(
                f"[{'PASS' if follows_body and keeps_orbit else 'FAIL'}] focused camera tracks body without resetting orbit")
            if not (follows_body and keeps_orbit):
                failures.append("focus follow")
            sphere.position = focus_start

            w.gl.camera.focus((0.0, 1.0, 0.0), 16.0)
            w.gl.camera.snap()
            ghost_start = QPoint(w.gl.width() // 2, w.gl.height() // 2)
            ghost_move = QPoint(ghost_start.x() + 40, ghost_start.y() + 10)
            w.gl._pointer_pos = ghost_start
            w.gl._hover_point = None
            w._set_placing("sphere")
            seeded_ghost = w.gl._hover_point == w.gl._ray_ground(ghost_start) and w.gl._hover_point is not None
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseMove, ghost_move, Qt.MouseButton.NoButton))
            follows_pointer = w.gl._hover_point == w.gl._ray_ground(ghost_move) and w.gl._hover_point is not None
            print(
                f"[{'PASS' if seeded_ghost and follows_pointer else 'FAIL'}] placement ghost initializes and follows pointer")
            if not (seeded_ghost and follows_pointer):
                failures.append("placement ghost")
            w._set_placing(None)

            # Axis gizmo: press on the +X arrow shaft (starting at the body
            # surface) of the selected stack-bottom box, drag right, and
            # check the body moved along +X only.
            box = w.world.get_body(1)
            if box is None:
                failures.append("axis(no box)")
                print("[FAIL] axis drag: stack box #1 not found")
            else:
                w._select_plain(box.id)
                app.processEvents()
                start_x = box.position[0]
                tip = project_point((box.position[0] + 1.35, box.position[1], box.position[2]))
                QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, tip))
                axis_mode = w.gl._drag_mode == "axis"
                p = tip
                for i in range(1, 6):
                    p = QPoint(tip.x() + i * 24, tip.y())
                    QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseMove, p))
                    app.processEvents()
                QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, p, Qt.MouseButton.NoButton))
                moved_x = box.position[0] - start_x
                ok_axis = axis_mode and moved_x > 0.25
                print(
                    f"[{'PASS' if ok_axis else 'FAIL'}] axis arrow drag moves along +X (mode={w.gl._drag_mode if not axis_mode else 'axis'}, dx={moved_x:.2f})")
                if not ok_axis:
                    failures.append("axis")

            empty = None
            for fx, fy in ((0.85, 0.28), (0.15, 0.30), (0.5, 0.82)):
                cand = QPoint(int(w.gl.width() * fx), int(w.gl.height() * fy))
                if w.gl._pick_at(cand) is None:
                    empty = cand
                    break
            if empty is None:
                failures.append("no empty pixel found")
                print("[FAIL] could not find an empty pixel to orbit from")
                app.quit()
                return
            az0 = w.gl.camera.goal_azimuth_deg
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, empty))
            p = empty
            for i in range(1, 6):
                p = QPoint(empty.x() + i * 30, empty.y() + i * 12)
                QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseMove, p))
                app.processEvents()
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, p, Qt.MouseButton.NoButton))
            # Dragging right should orbit the camera right (azimuth decreases)
            ok_orbit = (az0 - w.gl.camera.goal_azimuth_deg) > 10
            print(
                f"[{'PASS' if ok_orbit else 'FAIL'}] empty-drag orbits camera right (azimuth {az0} -> {w.gl.camera.goal_azimuth_deg})")
            if not ok_orbit:
                failures.append("orbit")

            # Cancel paths: Escape (even with a spinbox focused), the
            # Backquote shortcut, and the UI Cancel button.
            from PyQt6.QtTest import QTest

            w._select_plain(sphere.id)
            app.processEvents()
            w._set_placing("sphere")
            w.density_slider.spin.setFocus()
            app.processEvents()
            QTest.keyClick(w.density_slider.spin, Qt.Key.Key_Escape)
            app.processEvents()
            ok_esc = w.placing_kind is None
            print(f"[{'PASS' if ok_esc else 'FAIL'}] Escape cancels placing (spinbox focused)")
            if not ok_esc:
                failures.append("escape")

            w._set_placing("box")
            app.processEvents()
            btn_visible = w.cancel_btn.isVisible()
            QTest.keyClick(w.gl, Qt.Key.Key_QuoteLeft)
            app.processEvents()
            ok_backquote = w.placing_kind is None
            print(
                f"[{'PASS' if ok_backquote else 'FAIL'}] Backquote cancels placing (cancel btn visible={btn_visible})")
            if not (ok_backquote and btn_visible):
                failures.append("backquote")

            w._set_placing("capsule")
            app.processEvents()
            w.cancel_btn.click()
            app.processEvents()
            ok_btn = w.placing_kind is None
            print(f"[{'PASS' if ok_btn else 'FAIL'}] UI Cancel button stops placing")
            if not ok_btn:
                failures.append("cancel-button")
        except Exception:
            import traceback
            traceback.print_exc()
            failures.append("exception")
        app.quit()

    QTimer.singleShot(1200, go)
    code = app.exec()
    if failures:
        print(f"FAILED: {failures}")
        return 1
    print("ALL PASS")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
