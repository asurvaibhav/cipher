"""Custom QPainter vector character renderer and low-CPU state animator for CIPHER.

Silhouette faithfully models the reference design:
- Rounded white futuristic shell with soft 3D shading
- Small teal/cyan crest pill at the crown
- Dark cylindrical ear modules with glowing cyan rings
- Large oval dark-navy screen face
- Two glowing cyan-blue LED-textured eyes (or state-specific expressions)
"""

from __future__ import annotations

import math
import random
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from core.state import CompanionState


def paint_cipher_robot(
    painter: QPainter,
    bounds: QRectF,
    state: CompanionState = CompanionState.IDLE,
    blink_progress: float = 0.0,
    phase: float = 0.0,
    float_offset: float = 0.0,
    automation_paused: bool = False,
) -> None:
    """Draw the CIPHER robot centered within `bounds` using QPainter."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    side = min(bounds.width(), bounds.height())
    cx = bounds.center().x()
    cy = bounds.center().y() + float_offset * (side * 0.025)

    # Soft ground shadow beneath the floating shell
    shadow_rect = QRectF(
        cx - side * 0.31,
        bounds.center().y() + side * 0.34,
        side * 0.62,
        side * 0.11,
    )
    shadow_grad = QRadialGradient(shadow_rect.center(), shadow_rect.width() * 0.5)
    shadow_grad.setColorAt(0.0, QColor(4, 10, 22, 110))
    shadow_grad.setColorAt(1.0, QColor(4, 10, 22, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(shadow_grad))
    painter.drawEllipse(shadow_rect)

    # Core head proportions
    head_w = side * 0.76
    head_h = side * 0.68
    head_rect = QRectF(cx - head_w / 2, cy - head_h / 2 - side * 0.01, head_w, head_h)

    # State accent color
    if state == CompanionState.ERROR:
        glow_color = QColor("#FF5D73")
        eye_core = QColor("#FF8596")
    elif state == CompanionState.SLEEPING:
        glow_color = QColor("#1B869E")
        eye_core = QColor("#2FA9C2")
    else:
        glow_color = QColor("#00D8FF")
        eye_core = QColor("#53F0FF")

    pulse = 0.5 + 0.5 * math.sin(phase)

    # 1. Listening aura behind head
    if state == CompanionState.LISTENING:
        aura_alpha = int(45 + 45 * pulse)
        aura_pen = QPen(QColor(60, 235, 255, aura_alpha), max(2.0, side * 0.02))
        painter.setPen(aura_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(
            head_rect.adjusted(-side * 0.04, -side * 0.04, side * 0.04, side * 0.04),
            head_w * 0.48,
            head_h * 0.48,
        )

    # 2. Left & right cylindrical ear modules
    ear_w = side * 0.105
    ear_h = side * 0.21
    ear_y = head_rect.center().y() + side * 0.015 - ear_h / 2
    for side_sign in (-1, 1):
        ear_x = (
            head_rect.left() - ear_w * 0.58
            if side_sign < 0
            else head_rect.right() - ear_w * 0.42
        )
        ear_rect = QRectF(ear_x, ear_y, ear_w, ear_h)
        ear_grad = QLinearGradient(ear_rect.topLeft(), ear_rect.bottomLeft())
        ear_grad.setColorAt(0.0, QColor("#293241"))
        ear_grad.setColorAt(0.5, QColor("#121822"))
        ear_grad.setColorAt(1.0, QColor("#0B0F17"))
        painter.setPen(QPen(QColor("#070A10"), max(1.0, side * 0.008)))
        painter.setBrush(QBrush(ear_grad))
        painter.drawRoundedRect(ear_rect, ear_w * 0.42, ear_w * 0.42)

        # Glowing cyan ring stripe on each ear module
        ring_alpha = 220
        if state in (CompanionState.LISTENING, CompanionState.SPEAKING):
            ring_alpha = int(145 + 110 * pulse)
        elif state == CompanionState.SLEEPING:
            ring_alpha = 90
        ring_color = QColor(glow_color)
        ring_color.setAlpha(ring_alpha)

        stripe_x = ear_rect.center().x() + (side_sign * ear_w * 0.08)
        stripe_w = max(2.0, ear_w * 0.16)
        stripe_rect = QRectF(
            stripe_x - stripe_w / 2,
            ear_rect.top() + ear_h * 0.12,
            stripe_w,
            ear_h * 0.76,
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(ring_color)
        painter.drawRoundedRect(stripe_rect, stripe_w / 2, stripe_w / 2)

    # 3. White rounded robot shell
    shell_grad = QRadialGradient(
        QPointF(head_rect.center().x() - head_w * 0.12, head_rect.top() + head_h * 0.22),
        head_w * 0.75,
    )
    shell_grad.setColorAt(0.0, QColor("#FFFFFF"))
    shell_grad.setColorAt(0.62, QColor("#EDF1F7"))
    shell_grad.setColorAt(1.0, QColor("#CDD6E4"))

    painter.setPen(QPen(QColor("#B9C4D6"), max(1.0, side * 0.01)))
    painter.setBrush(QBrush(shell_grad))
    painter.drawRoundedRect(head_rect, head_w * 0.46, head_h * 0.48)

    # 4. Top teal/cyan crest pill
    crest_w = head_w * 0.12
    crest_h = head_h * 0.065
    crest_rect = QRectF(
        cx - crest_w / 2,
        head_rect.top() + side * 0.008,
        crest_w,
        crest_h,
    )
    crest_color = QColor("#35CCD6") if state != CompanionState.ERROR else QColor("#FF5D73")
    if state == CompanionState.SLEEPING:
        crest_color.setAlpha(130)
    painter.setPen(Qt.NoPen)
    painter.setBrush(crest_color)
    painter.drawRoundedRect(crest_rect, crest_h * 0.45, crest_h * 0.45)

    # 5. Dark outer visor bezel + oval dark-navy display face
    bezel_rect = head_rect.adjusted(
        head_w * 0.065,
        head_h * 0.095,
        -head_w * 0.065,
        -head_h * 0.065,
    )
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#0A0F18"))
    painter.drawRoundedRect(bezel_rect, bezel_rect.width() * 0.45, bezel_rect.height() * 0.48)

    screen_rect = bezel_rect.adjusted(
        bezel_rect.width() * 0.032,
        bezel_rect.height() * 0.036,
        -bezel_rect.width() * 0.032,
        -bezel_rect.height() * 0.036,
    )
    screen_grad = QRadialGradient(
        QPointF(screen_rect.center().x(), screen_rect.center().y() - screen_rect.height() * 0.05),
        screen_rect.width() * 0.62,
    )
    if state == CompanionState.SLEEPING:
        screen_grad.setColorAt(0.0, QColor("#0B1C36"))
        screen_grad.setColorAt(1.0, QColor("#050B16"))
    else:
        screen_grad.setColorAt(0.0, QColor("#12305C"))
        screen_grad.setColorAt(0.65, QColor("#081933"))
        screen_grad.setColorAt(1.0, QColor("#050D1C"))

    painter.setBrush(QBrush(screen_grad))
    painter.drawRoundedRect(screen_rect, screen_rect.width() * 0.44, screen_rect.height() * 0.47)

    # Subtle glass highlight arc at top of screen
    highlight_rect = QRectF(
        screen_rect.left() + screen_rect.width() * 0.16,
        screen_rect.top() + screen_rect.height() * 0.05,
        screen_rect.width() * 0.68,
        screen_rect.height() * 0.16,
    )
    hl_grad = QLinearGradient(highlight_rect.topLeft(), highlight_rect.bottomLeft())
    hl_grad.setColorAt(0.0, QColor(255, 255, 255, 34))
    hl_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(QBrush(hl_grad))
    painter.drawEllipse(highlight_rect)

    # 6. Eyes & Facial Expression inside screen
    _draw_face_expression(
        painter=painter,
        screen_rect=screen_rect,
        state=state,
        blink_progress=blink_progress,
        phase=phase,
        glow_color=glow_color,
        eye_core=eye_core,
    )

    # 7. Automation-paused small indicator badge (bottom-right of shell)
    if automation_paused:
        badge_r = side * 0.095
        badge_rect = QRectF(
            head_rect.right() - badge_r * 1.4,
            head_rect.bottom() - badge_r * 1.4,
            badge_r * 1.4,
            badge_r * 1.4,
        )
        painter.setPen(QPen(QColor("#071428"), max(1.2, side * 0.012)))
        painter.setBrush(QColor("#F5B942"))
        painter.drawEllipse(badge_rect)
        bar_w = badge_rect.width() * 0.16
        bar_h = badge_rect.height() * 0.46
        bar_y = badge_rect.center().y() - bar_h / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#071428"))
        painter.drawRoundedRect(
            QRectF(badge_rect.center().x() - bar_w * 1.35, bar_y, bar_w, bar_h),
            1.0,
            1.0,
        )
        painter.drawRoundedRect(
            QRectF(badge_rect.center().x() + bar_w * 0.35, bar_y, bar_w, bar_h),
            1.0,
            1.0,
        )

    painter.restore()


def _draw_face_expression(
    painter: QPainter,
    screen_rect: QRectF,
    state: CompanionState,
    blink_progress: float,
    phase: float,
    glow_color: QColor,
    eye_core: QColor,
) -> None:
    sw = screen_rect.width()
    sh = screen_rect.height()
    scx = screen_rect.center().x()
    scy = screen_rect.center().y() + sh * 0.03

    eye_w = sw * 0.24
    eye_h = sh * 0.25
    eye_dx = sw * 0.205
    shift_x = 0.0

    if state == CompanionState.THINKING:
        shift_x = math.sin(phase * 1.4) * sw * 0.055
    elif state == CompanionState.LISTENING:
        eye_h = sh * 0.29

    left_center = QPointF(scx - eye_dx + shift_x, scy)
    right_center = QPointF(scx + eye_dx + shift_x, scy)

    if state == CompanionState.HAPPY:
        for center in (left_center, right_center):
            _draw_happy_crescent_eye(painter, center, eye_w, eye_h, glow_color, eye_core)
        return

    if state == CompanionState.SLEEPING:
        for center in (left_center, right_center):
            _draw_sleeping_eye(painter, center, eye_w, glow_color)
        return

    # Standard glowing eyes (with blink scaling)
    open_factor = max(0.08, 1.0 - blink_progress)
    actual_h = eye_h * open_factor

    for idx, center in enumerate((left_center, right_center)):
        # Soft outer bloom
        bloom_rect = QRectF(
            center.x() - eye_w * 0.65,
            center.y() - actual_h * 0.68,
            eye_w * 1.3,
            actual_h * 1.36,
        )
        bloom = QRadialGradient(center, eye_w * 0.68)
        c_bloom = QColor(glow_color)
        c_bloom.setAlpha(85 if state != CompanionState.SPEAKING else 120)
        bloom.setColorAt(0.0, c_bloom)
        bloom.setColorAt(1.0, QColor(glow_color.red(), glow_color.green(), glow_color.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(bloom))
        painter.drawEllipse(bloom_rect)

        eye_rect = QRectF(
            center.x() - eye_w / 2,
            center.y() - actual_h / 2,
            eye_w,
            actual_h,
        )

        eye_path = QPainterPath()
        if state == CompanionState.ERROR:
            # Slightly angled alert eyes
            tilt = sh * 0.06 * (1 if idx == 0 else -1)
            eye_path.moveTo(eye_rect.left(), eye_rect.top() + max(0.0, tilt))
            eye_path.lineTo(eye_rect.right(), eye_rect.top() + max(0.0, -tilt))
            eye_path.quadTo(
                eye_rect.right(),
                eye_rect.bottom(),
                eye_rect.center().x(),
                eye_rect.bottom(),
            )
            eye_path.quadTo(
                eye_rect.left(),
                eye_rect.bottom(),
                eye_rect.left(),
                eye_rect.top() + max(0.0, tilt),
            )
            eye_path.closeSubpath()
        else:
            eye_path.addRoundedRect(eye_rect, eye_w * 0.44, actual_h * 0.44)

        eye_grad = QRadialGradient(center, eye_w * 0.6)
        eye_grad.setColorAt(0.0, eye_core)
        eye_grad.setColorAt(1.0, glow_color)
        painter.setBrush(QBrush(eye_grad))
        painter.drawPath(eye_path)

        # Subtle LED pixel-grid texture overlay matching the reference image
        if actual_h > 6:
            painter.save()
            painter.setClipPath(eye_path)
            grid_pen = QPen(QColor(6, 20, 42, 72), max(0.8, sw * 0.006))
            painter.setPen(grid_pen)
            step = max(3.0, sw * 0.022)
            gx = eye_rect.left()
            while gx <= eye_rect.right():
                painter.drawLine(QPointF(gx, eye_rect.top()), QPointF(gx, eye_rect.bottom()))
                gx += step
            gy = eye_rect.top()
            while gy <= eye_rect.bottom():
                painter.drawLine(QPointF(eye_rect.left(), gy), QPointF(eye_rect.right(), gy))
                gy += step
            painter.restore()

    # Secondary mouth/indicator cues for THINKING, SPEAKING, LISTENING
    mouth_y = scy + sh * 0.255
    if state == CompanionState.THINKING:
        dot_r = max(2.0, sw * 0.018)
        for i in range(3):
            active = 0.5 + 0.5 * math.sin(phase * 2.2 - i * 0.9)
            c = QColor(glow_color)
            c.setAlpha(int(90 + 165 * active))
            painter.setBrush(c)
            painter.setPen(Qt.NoPen)
            dx = (i - 1) * sw * 0.075
            painter.drawEllipse(QPointF(scx + dx, mouth_y), dot_r, dot_r)
    elif state == CompanionState.SPEAKING:
        bar_w = max(2.0, sw * 0.022)
        gap = sw * 0.042
        for i in range(5):
            amp = 0.35 + 0.65 * abs(math.sin(phase * 3.0 + i * 0.85))
            bh = sh * 0.085 * amp
            bx = scx + (i - 2) * gap - bar_w / 2
            painter.setBrush(eye_core)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(bx, mouth_y - bh / 2, bar_w, bh), bar_w / 2, bar_w / 2)
    elif state == CompanionState.LISTENING:
        ring_pen = QPen(QColor(glow_color.red(), glow_color.green(), glow_color.blue(), 170), max(1.5, sw * 0.014))
        ring_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(ring_pen)
        painter.setBrush(Qt.NoBrush)
        arc_w = sw * 0.22
        arc_rect = QRectF(scx - arc_w / 2, mouth_y - sh * 0.04, arc_w, sh * 0.08)
        painter.drawArc(arc_rect, 200 * 16, 140 * 16)


def _draw_happy_crescent_eye(
    painter: QPainter,
    center: QPointF,
    eye_w: float,
    eye_h: float,
    glow_color: QColor,
    eye_core: QColor,
) -> None:
    """Draw the signature arched happy cyan crescent eyes from the reference image."""
    path = QPainterPath()
    left = center.x() - eye_w * 0.56
    right = center.x() + eye_w * 0.56
    top_y = center.y() - eye_h * 0.52
    bot_y = center.y() + eye_h * 0.36

    path.moveTo(left, bot_y)
    path.quadTo(center.x(), top_y - eye_h * 0.4, right, bot_y)
    path.quadTo(center.x() + eye_w * 0.24, bot_y - eye_h * 0.25, center.x(), bot_y - eye_h * 0.08)
    path.quadTo(center.x() - eye_w * 0.24, bot_y - eye_h * 0.25, left, bot_y)
    path.closeSubpath()

    bloom = QRadialGradient(center, eye_w * 0.7)
    c_b = QColor(glow_color)
    c_b.setAlpha(95)
    bloom.setColorAt(0.0, c_b)
    bloom.setColorAt(1.0, QColor(0, 216, 255, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(bloom))
    painter.drawEllipse(center, eye_w * 0.72, eye_h * 0.72)

    grad = QRadialGradient(center, eye_w * 0.65)
    grad.setColorAt(0.0, eye_core)
    grad.setColorAt(1.0, glow_color)
    painter.setBrush(QBrush(grad))
    painter.drawPath(path)

    painter.save()
    painter.setClipPath(path)
    painter.setPen(QPen(QColor(6, 20, 42, 70), max(0.8, eye_w * 0.04)))
    step = max(3.0, eye_w * 0.11)
    gx = left
    while gx <= right:
        painter.drawLine(QPointF(gx, top_y - eye_h * 0.2), QPointF(gx, bot_y + 4))
        gx += step
    gy = top_y - eye_h * 0.2
    while gy <= bot_y + 4:
        painter.drawLine(QPointF(left, gy), QPointF(right, gy))
        gy += step
    painter.restore()


def _draw_sleeping_eye(
    painter: QPainter,
    center: QPointF,
    eye_w: float,
    glow_color: QColor,
) -> None:
    pen = QPen(glow_color, max(2.0, eye_w * 0.14))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    rect = QRectF(center.x() - eye_w * 0.46, center.y() - eye_w * 0.16, eye_w * 0.92, eye_w * 0.38)
    painter.drawArc(rect, 200 * 16, 140 * 16)


def render_cipher_icon(size: int = 64, state: CompanionState = CompanionState.IDLE) -> QIcon:
    """Render CIPHER's robot silhouette into a crisp QIcon for window/tray usage."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    paint_cipher_robot(
        painter=painter,
        bounds=QRectF(2, 2, size - 4, size - 4),
        state=state,
    )
    painter.end()
    return QIcon(pixmap)


class CipherCharacterWidget(QWidget):
    """Animated QPainter character widget with near-zero idle CPU usage."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._state = CompanionState.IDLE
        self._animations_enabled = True
        self._idle_float_enabled = True
        self._low_cpu_mode = False
        self._automation_paused = False

        self._blink_progress = 0.0
        self._blink_closing = True
        self._phase = 0.0
        self._float_offset = 0.0

        # Active animation timer (runs only during active states, blink, or float motion)
        self._frame_timer = QTimer(self)
        self._frame_timer.timeout.connect(self._on_frame_tick)

        # Blink scheduler (single-shot style periodic trigger so idle CPU stays near zero)
        self._blink_schedule_timer = QTimer(self)
        self._blink_schedule_timer.setSingleShot(True)
        self._blink_schedule_timer.timeout.connect(self._start_blink)

        self._is_blinking = False
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._refresh_timers()

    @property
    def state(self) -> CompanionState:
        return self._state

    def set_state(self, state: CompanionState) -> None:
        if self._state != state:
            self._state = state
            self._is_blinking = False
            self._blink_progress = 0.0
            self._refresh_timers()
            self.update()

    def set_automation_paused(self, paused: bool) -> None:
        if self._automation_paused != paused:
            self._automation_paused = paused
            self.update()

    def configure_animation(
        self,
        animations_enabled: bool,
        idle_float_enabled: bool,
        low_cpu_mode: bool,
    ) -> None:
        self._animations_enabled = animations_enabled
        self._idle_float_enabled = idle_float_enabled
        self._low_cpu_mode = low_cpu_mode
        if not animations_enabled:
            self._float_offset = 0.0
            self._blink_progress = 0.0
            self._is_blinking = False
        self._refresh_timers()
        self.update()

    def _needs_continuous_frame_timer(self) -> bool:
        if not self.isVisible() or not self._animations_enabled:
            return False
        if self._is_blinking:
            return True
        if self._state in (
            CompanionState.LISTENING,
            CompanionState.THINKING,
            CompanionState.SPEAKING,
        ):
            return True
        if self._state == CompanionState.IDLE and self._idle_float_enabled and not self._low_cpu_mode:
            return True
        return False

    def _refresh_timers(self) -> None:
        if self._needs_continuous_frame_timer():
            interval_ms = 55 if self._low_cpu_mode else 33
            if self._frame_timer.interval() != interval_ms:
                self._frame_timer.setInterval(interval_ms)
            if not self._frame_timer.isActive():
                self._frame_timer.start()
        else:
            if self._frame_timer.isActive():
                self._frame_timer.stop()

        if (
            self.isVisible()
            and self._animations_enabled
            and self._state == CompanionState.IDLE
            and not self._is_blinking
        ):
            if not self._blink_schedule_timer.isActive():
                self._blink_schedule_timer.start(random.randint(3400, 5600))
        else:
            if self._blink_schedule_timer.isActive():
                self._blink_schedule_timer.stop()

    def _start_blink(self) -> None:
        if not self.isVisible() or not self._animations_enabled or self._state != CompanionState.IDLE:
            return
        self._is_blinking = True
        self._blink_closing = True
        self._blink_progress = 0.0
        self._refresh_timers()

    def _on_frame_tick(self) -> None:
        dt_step = 0.14 if not self._low_cpu_mode else 0.22
        self._phase = (self._phase + dt_step) % (math.tau * 100)

        if self._state == CompanionState.IDLE and self._idle_float_enabled and not self._low_cpu_mode:
            self._float_offset = math.sin(self._phase * 0.45)
        elif self._state in (CompanionState.THINKING, CompanionState.SPEAKING, CompanionState.HAPPY):
            self._float_offset = math.sin(self._phase * 0.7) * 0.55
        else:
            self._float_offset = 0.0

        if self._is_blinking:
            step = 0.28 if not self._low_cpu_mode else 0.36
            if self._blink_closing:
                self._blink_progress = min(1.0, self._blink_progress + step)
                if self._blink_progress >= 1.0:
                    self._blink_closing = False
            else:
                self._blink_progress = max(0.0, self._blink_progress - step)
                if self._blink_progress <= 0.0:
                    self._is_blinking = False
                    self._refresh_timers()

        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh_timers()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._frame_timer.stop()
        self._blink_schedule_timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_cipher_robot(
            painter=painter,
            bounds=QRectF(self.rect()).adjusted(6, 6, -6, -6),
            state=self._state,
            blink_progress=self._blink_progress,
            phase=self._phase,
            float_offset=self._float_offset,
            automation_paused=self._automation_paused,
        )
        painter.end()
