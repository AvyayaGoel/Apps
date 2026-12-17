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
    from PyQt6.QtTest import QTest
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
            focus_pos = w.focus_btn.mapTo(w.canvas.view_pill, QPoint(0, 0))
            exit_focus_pos = w.exit_focus_btn.mapTo(w.canvas.view_pill, QPoint(0, 0))
            focus_below = exit_focus_pos.y() >= focus_pos.y() + w.focus_btn.height()
            print(f"[{'PASS' if focus_below else 'FAIL'}] Exit Focus is directly below Focus")
            if not focus_below:
                failures.append("exit focus placement")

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
            inspector_clear = w.inspector_frame.y() >= (
                    w.canvas.view_pill.y() + w.canvas.view_pill.height())
            print(f"[{'PASS' if inspector_clear else 'FAIL'}] inspector starts below the view controls")
            if not inspector_clear:
                failures.append("inspector view-control overlap")
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, pos, Qt.MouseButton.NoButton))

            place_pos = (4.0, 0.0, 2.5)
            w._set_spring_placing(True)
            spring_placing = w.placing_spring and w.gl.placing_spring and w.place_spring_btn.isChecked()
            if not spring_placing:
                failures.append("spring placement mode")
            w._place_spring_at(place_pos)
            spring = w.world.springs[-1]
            free_ends = spring.a_id is None and spring.b_id is None
            print(f"[{'PASS' if spring_placing and free_ends else 'FAIL'}] place spring first with two free endpoints")
            if not free_ends:
                failures.append("free spring placement")

            w._open_panel("scene")
            app.processEvents()
            spring_card = w._spring_list_layout.itemAt(w.world.springs.index(spring)).widget()
            settings_only = spring_card.objectName() == "springSettingsCard" and not hasattr(
                w, "_spring_telemetry_labels")
            print(f"[{'PASS' if settings_only else 'FAIL'}] spring list contains settings, not hover telemetry")
            if not settings_only:
                failures.append("spring settings card")

            spring_mid = tuple((spring.a_position[i] + spring.b_position[i]) * 0.5 for i in range(3))
            spring_pos = project_point(spring_mid)
            picked_spring = w.gl._pick_spring_at(spring_pos) is spring
            w._select_plain(None)
            w.gl._pointer_pos = spring_pos
            w.gl._update_hover_body()
            hover_telemetry = w.gl._telemetry_spring() is spring
            print(
                f"[{'PASS' if picked_spring and hover_telemetry else 'FAIL'}] spring coil is selectable and hoverable")
            if not (picked_spring and hover_telemetry):
                failures.append("spring hover and selection")
            QTest.qWait(150)
            overlay_visible = (w.spring_telemetry_frame.isVisible()
                               and w.spring_telemetry_title.text() == f"Spring #{spring.id}"
                               and "Free end" in w.spring_telemetry_endpoints.text())
            print(f"[{'PASS' if overlay_visible else 'FAIL'}] hover telemetry is a visible overlay card")
            if not overlay_visible:
                failures.append("spring hover telemetry overlay")

            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, spring_pos))
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, spring_pos, Qt.MouseButton.NoButton))
            selected_spring = w.selected_spring_id == spring.id
            print(f"[{'PASS' if selected_spring else 'FAIL'}] click selects spring")
            if not selected_spring:
                failures.append("spring selection")

            endpoint_pos = project_point(spring.a_position)
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, endpoint_pos))
            endpoint_pending = w._pending_spring_endpoint == (spring.id, "a")
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, endpoint_pos, Qt.MouseButton.NoButton))
            body_pos = project(sphere)
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, body_pos))
            attached = spring.a_id == sphere.id and w._pending_spring_endpoint is None
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, body_pos, Qt.MouseButton.NoButton))
            print(f"[{'PASS' if endpoint_pending and attached else 'FAIL'}] click an endpoint, then a body to attach")
            if not (endpoint_pending and attached):
                failures.append("spring endpoint attachment")

            w._focus_camera()
            sphere_start = sphere.position
            sphere.position = (sphere_start[0] + 0.8, sphere_start[1] + 0.25, sphere_start[2])
            w.gl._tick()
            expected_mid = w.gl._spring_center(spring)
            spring_focus_follows = (w.gl.focused_spring_id == spring.id
                                    and w.gl.camera.goal_target == expected_mid)
            sphere.position = sphere_start
            w.gl._tick()
            print(f"[{'PASS' if spring_focus_follows else 'FAIL'}] focus follows a connected spring")
            if not spring_focus_follows:
                failures.append("spring focus")

            attached_pos, _velocity = w.world.spring_endpoint_state(spring, "a")
            disconnect_pos = project_point(attached_pos)
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonPress, disconnect_pos))
            disconnected = spring.a_id is None and spring.b_id is None
            QApplication.sendEvent(w.gl, ev(QEvent.Type.MouseButtonRelease, disconnect_pos, Qt.MouseButton.NoButton))
            print(f"[{'PASS' if disconnected else 'FAIL'}] clicking either attached end disconnects both")
            if not disconnected:
                failures.append("spring disconnect")

            w.world.remove_spring(spring)
            w._refresh_spring_list()
            w._open_panel(None)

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
            w.gl._tick()
            target_before_exit = w.gl.camera.goal_target
            w.exit_focus_btn.click()
            sphere.position = (focus_start[0] + 1.0, focus_start[1], focus_start[2])
            w.gl._tick()
            exited_focus = w.gl.focused_body_id is None and w.gl.camera.goal_target == target_before_exit
            print(f"[{'PASS' if exited_focus else 'FAIL'}] Exit Focus stops following the body")
            if not exited_focus:
                failures.append("exit focus behavior")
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
