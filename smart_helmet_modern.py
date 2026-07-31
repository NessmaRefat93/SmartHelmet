"""
Smart Helmet Monitoring System — Modernized PyQt6 GUI
=====================================================

Drop-in replacement for your existing dashboard.
Same MQTT topics, same MySQL schema, same CSV export — just a much nicer UI.

Requirements:
    pip install PyQt6 PyQt6-Charts paho-mqtt mysql-connector-python matplotlib

Run:
    python smart_helmet_modern.py
"""

import sys
import json
import csv
from collections import deque
from datetime import datetime

import mysql.connector
import paho.mqtt.client as mqtt

from PyQt6.QtCore import (
    Qt, QTimer, QDateTime, QPropertyAnimation, QEasingCurve,
    QUrl, QPoint, QRectF, pyqtSignal, QObject, QSize,
)
from PyQt6.QtGui import (
    QPainter, QColor, QLinearGradient, QBrush, QPen, QFont, QFontDatabase,
    QPainterPath, QRadialGradient, QIcon,
)
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFrame, QStatusBar, QGraphicsDropShadowEffect,
    QStackedWidget, QScrollArea, QFileDialog,
)
from PyQt6.QtMultimedia import QSoundEffect

from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas


# =====================================================================
# DESIGN TOKENS — single source of truth for colors, spacing, radii
# =====================================================================
class T:
    # Background
    BG          = "#0F172A"      # Main background
    BG_GRAD_TOP = "#111827"
    BG_GRAD_BOT = "#020617"

    # Panels
    PANEL       = "#1E293B"
    PANEL_HI    = "#334155"

    # Borders
    BORDER      = "#334155"
    BORDER_HI   = "#475569"

    # Text
    TEXT        = "#F8FAFC"
    TEXT_DIM    = "#CBD5E1"
    TEXT_MUTED  = "#94A3B8"

    # Accent colors
    PRIMARY     = "#06B6D4"
    PRIMARY_HI  = "#22D3EE"
    ACCENT      = "#8B5CF6"

    # Status colors
    SAFE        = "#22C55E"
    WARN        = "#F59E0B"
    DANGER      = "#EF4444"
    DANGER_HI   = "#F87171"

    # Radius
    R_SM = 10
    R_MD = 14
    R_LG = 20

# =====================================================================
# SHARED HELPERS
# =====================================================================
def add_shadow(widget, blur=30, dy=8, color=QColor(0, 0, 0, 140)):
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(color)
    widget.setGraphicsEffect(eff)


# =====================================================================
# WORKER SIGNAL BRIDGE — MQTT runs on its own thread; emit safely to UI
# =====================================================================
class MqttBridge(QObject):
    sensor_received   = pyqtSignal(dict)
    emergency_alert   = pyqtSignal(str)
    connection_state  = pyqtSignal(str, str)   # state, details


# =====================================================================
# STATUS PILL — connection indicator
# =====================================================================
class StatusPill(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.setMinimumWidth(140)
        self._state = "idle"
        self._label = QLabel("DISCONNECTED", self)
        self._dot   = QLabel(self)
        self._dot.setFixedSize(8, 8)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(10)
        lay.addWidget(self._dot)
        lay.addWidget(self._label)
        self.set_state("idle")

    def set_state(self, state):
        self._state = state
        text_map = {
            "idle":         ("DISCONNECTED", T.TEXT_MUTED),
            "connecting":   ("CONNECTING…",  T.WARN),
            "connected":    ("LIVE",         T.SAFE),
            "error":        ("ERROR",        T.DANGER),
        }
        text, color = text_map.get(state, ("?", T.TEXT_MUTED))
        self._label.setText(text)
        self._label.setStyleSheet(
            f"color:{color}; font-size:11px; font-weight:700; "
            f"letter-spacing:1.5px;"
        )
        self._dot.setStyleSheet(
            f"background:{color}; border-radius:4px;"
        )
        bg = QColor(color)
        bg.setAlpha(28)
        self.setStyleSheet(
            f"QFrame{{background:{bg.name(QColor.NameFormat.HexArgb)};"
            f"border:1px solid {color}55; border-radius:17px;}}"
        )


# =====================================================================
# SENSOR CARD — modern glass tile with icon, value, footer bar
# =====================================================================
class SensorCard(QFrame):
    def __init__(self, label, unit="", icon="●", accent=T.PRIMARY, parent=None):
        super().__init__(parent)
        self._accent = accent
        self.setMinimumHeight(160)
        self.setObjectName("SensorCard")
        self.setStyleSheet(self._qss(accent))
        add_shadow(self, blur=28, dy=10, color=QColor(0, 0, 0, 160))

        self._unit = unit

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(6)

        # top row
        top = QHBoxLayout()
        top.setSpacing(10)
        self._label = QLabel(label.upper())
        self._label.setStyleSheet(
            f"color:{T.TEXT_DIM}; font-size:11px; font-weight:700; "
            f"letter-spacing:2px;"
        )
        top.addWidget(self._label, 1)

        self._icon = QLabel(icon)
        self._icon.setFixedSize(38, 38)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setStyleSheet(
            f"background:{accent}22; color:{accent}; border-radius:12px; "
            f"font-size:18px; font-weight:800; border:1px solid {accent}44;"
        )
        top.addWidget(self._icon)
        lay.addLayout(top)

        # value
        self._value = QLabel("—")
        self._value.setStyleSheet(
            f"color:{T.TEXT}; font-size:42px; font-weight:800; "
            f"letter-spacing:-1px;"
        )
        lay.addWidget(self._value)

        # unit / footer
        self._footer = QLabel(unit)
        self._footer.setStyleSheet(
            f"color:{T.TEXT_MUTED}; font-size:12px; font-weight:500;"
        )
        lay.addWidget(self._footer)
        lay.addStretch(1)

    def _qss(self, accent):
        return (
            f"#SensorCard{{"
            f"background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {T.PANEL_HI}, stop:1 {T.PANEL});"
            f"border:1px solid {T.BORDER}; border-radius:{T.R_LG}px;}}"
            f"#SensorCard:hover{{border:1px solid {accent}55;}}"
        )

    def set_value(self, text, footer_text=None, accent=None):
        self._value.setText(str(text))
        if footer_text is not None:
            self._footer.setText(footer_text)
        if accent and accent != self._accent:
            self._accent = accent
            self._value.setStyleSheet(
                f"color:{accent}; font-size:42px; font-weight:800; letter-spacing:-1px;"
            )
            self._icon.setStyleSheet(
                f"background:{accent}22; color:{accent}; border-radius:12px; "
                f"font-size:18px; font-weight:800; border:1px solid {accent}44;"
            )
            self.setStyleSheet(self._qss(accent))


# =====================================================================
# GAS CARD — extends SensorCard with progress bar
# =====================================================================
class GasCard(SensorCard):
    def __init__(self, parent=None):
        super().__init__("Gas Level", "ppm", "🔥", T.SAFE, parent)
        self._pct = 0.0
        self.setMinimumHeight(180)

    def update_gas(self, value):
        try:
            v = int(value)
        except Exception:
            v = 0
        if v >= 1200:
            accent, label = T.DANGER, f"HAZARDOUS · {v} ppm"
        elif v >= 1000:
            accent, label = T.WARN, f"ELEVATED · {v} ppm"
        else:
            accent, label = T.SAFE, f"NORMAL · {v} ppm"
        self.set_value(v, label, accent=accent)
        self._pct = min(1.0, v / 2000.0)
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        # progress bar at bottom
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        margin = 20
        h = 6
        y = self.height() - margin - h
        w = self.width() - margin * 2
        # track
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(T.BORDER)))
        p.drawRoundedRect(QRectF(margin, y, w, h), h / 2, h / 2)
        # fill
        fw = w * self._pct
        if fw > 0:
            p.setBrush(QBrush(QColor(self._accent)))
            p.drawRoundedRect(QRectF(margin, y, fw, h), h / 2, h / 2)
        p.end()


# =====================================================================
# CHART WIDGET — dark themed matplotlib line chart
# =====================================================================
class ChartCard(QFrame):
    def __init__(self, title, color, max_points=60, parent=None):
        super().__init__(parent)
        self.setObjectName("ChartCard")
        self.setMinimumHeight(220)
        self.setStyleSheet(
            f"#ChartCard{{background:{T.PANEL}; "
            f"border:1px solid {T.BORDER}; border-radius:{T.R_LG}px;}}"
        )
        add_shadow(self, blur=24, dy=6, color=QColor(0, 0, 0, 120))

        self._color = color
        self._data = deque(maxlen=max_points)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        head = QLabel(title.upper())
        head.setStyleSheet(
            f"color:{T.TEXT_DIM}; font-size:11px; font-weight:700; letter-spacing:2px;"
        )
        lay.addWidget(head)

        self.figure = Figure(facecolor="none", tight_layout=True)
        self.canvas = FigureCanvas(self.figure)
        self.canvas.setStyleSheet("background:transparent;")
        self.ax = self.figure.add_subplot(111)
        self._style_axes()
        (self.line,) = self.ax.plot([], [], color=color, linewidth=2.4)
        self.fill = None
        lay.addWidget(self.canvas, 1)

    def _style_axes(self):
        self.ax.set_facecolor("none")
        for s in self.ax.spines.values():
            s.set_visible(False)
        self.ax.tick_params(colors=T.TEXT_MUTED, labelsize=8, length=0)
        self.ax.grid(True, color=T.BORDER, linestyle="-", linewidth=0.6, alpha=0.7)
        self.ax.margins(x=0)

    def push(self, value):
        try:
            v = float(value)
        except Exception:
            v = 0.0
        self._data.append(v)
        xs = list(range(len(self._data)))
        self.line.set_data(xs, list(self._data))
        if self.fill is not None:
            try:
                self.fill.remove()
            except Exception:
                pass
        if len(self._data) >= 2:
            self.fill = self.ax.fill_between(
                xs, list(self._data), min(self._data),
                color=self._color, alpha=0.18, linewidth=0,
            )
        self.ax.relim()
        self.ax.autoscale_view()
        self.canvas.draw_idle()


# =====================================================================
# HAZARD BANNER — slides in when gas exceeds threshold
# =====================================================================
class HazardBanner(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(56)
        self.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 {T.DANGER}33, stop:1 {T.WARN}22);"
            f"border:1px solid {T.DANGER}66; border-radius:{T.R_MD}px;"
        )
        self.hide()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(12)

        icon = QLabel("⚠")
        icon.setStyleSheet(f"color:{T.DANGER_HI}; font-size:22px; font-weight:800;")
        lay.addWidget(icon)

        self.msg = QLabel("Hazardous gas concentration detected")
        self.msg.setStyleSheet(
            f"color:{T.TEXT}; font-size:14px; font-weight:600;"
        )
        lay.addWidget(self.msg, 1)

        close = QPushButton("✕")
        close.setFixedSize(28, 28)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(
            f"QPushButton{{background:transparent; color:{T.TEXT_DIM}; "
            f"border:none; font-size:14px;}}"
            f"QPushButton:hover{{color:{T.TEXT};}}"
        )
        close.clicked.connect(self.hide)
        lay.addWidget(close)

    def show_alert(self, message):
        self.msg.setText(message)
        self.show()


# =====================================================================
# EMERGENCY OVERLAY — full-window animated takeover
# =====================================================================
class EmergencyOverlay(QWidget):
    """Sits on top of the central widget. Painted modal with siren animation."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.hide()

        self._phase = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

        self._auto_hide = QTimer(self)
        self._auto_hide.setSingleShot(True)
        self._auto_hide.timeout.connect(self.dismiss)

        # Sound (optional file 'emergency_beep.wav' if present)
        self.sound = QSoundEffect()
        self.sound.setSource(QUrl.fromLocalFile("emergency_beep.wav"))
        self.sound.setVolume(1.0)
        self.sound.setLoopCount(8)

        self._build_card()
        self._time_str = ""

    def _build_card(self):
        # Centered card
        self.card = QFrame(self)
        self.card.setFixedSize(520, 360)
        self.card.setStyleSheet(
            f"QFrame{{background:{T.PANEL_HI}; border:2px solid {T.DANGER}; "
            f"border-radius:{T.R_LG}px;}}"
        )
        add_shadow(self.card, blur=80, dy=20, color=QColor(239, 68, 68, 200))

        v = QVBoxLayout(self.card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # Hazard stripe header
        hdr = QFrame()
        hdr.setFixedHeight(46)
        hdr.setStyleSheet(
            "background: repeating-linear-gradient("
            "45deg, #7A0000 0 14px, #F59E0B 14px 28px);"
        )
        # QSS doesn't support repeating-linear-gradient — paint manually:
        hdr.paintEvent = self._paint_stripes(hdr)
        h = QHBoxLayout(hdr)
        h.setContentsMargins(14, 0, 10, 0)
        chip = QLabel(" ◉  CRITICAL · CODE RED ")
        chip.setStyleSheet(
            f"background:{T.BG}; color:{T.DANGER_HI}; "
            f"padding:4px 10px; border-radius:12px; "
            f"font-size:11px; font-weight:800; letter-spacing:2px;"
        )
        h.addWidget(chip)
        h.addStretch(1)
        close = QPushButton("✕")
        close.setFixedSize(28, 28)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(
            f"QPushButton{{background:{T.BG}; color:{T.TEXT}; "
            f"border:none; border-radius:14px; font-size:13px;}}"
            f"QPushButton:hover{{background:{T.DANGER}; color:white;}}"
        )
        close.clicked.connect(self.dismiss)
        h.addWidget(close)
        v.addWidget(hdr)

        # Body
        body = QVBoxLayout()
        body.setContentsMargins(28, 24, 28, 24)
        body.setSpacing(14)

        self.icon = QLabel("⚠")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon.setStyleSheet(
            f"color:{T.DANGER_HI}; font-size:72px; font-weight:800;"
        )
        body.addWidget(self.icon)

        eyebrow = QLabel("EMERGENCY BUTTON PRESSED")
        eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        eyebrow.setStyleSheet(
            f"color:{T.DANGER_HI}; font-size:11px; font-weight:800; letter-spacing:4px;"
        )
        body.addWidget(eyebrow)

        title = QLabel("Worker Needs Help")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(
            f"color:{T.TEXT}; font-size:26px; font-weight:800;"
        )
        body.addWidget(title)

        self.subtitle = QLabel("Dispatch assistance immediately.")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle.setStyleSheet(
            f"color:{T.TEXT_DIM}; font-size:13px;"
        )
        body.addWidget(self.subtitle)

        # Buttons
        row = QHBoxLayout()
        row.setSpacing(10)
        ack = QPushButton("Acknowledge")
        ack.setFixedHeight(44)
        ack.setCursor(Qt.CursorShape.PointingHandCursor)
        ack.setStyleSheet(
            f"QPushButton{{background:{T.DANGER}; color:white; "
            f"border:none; border-radius:12px; font-weight:700; font-size:14px;}}"
            f"QPushButton:hover{{background:{T.DANGER_HI};}}"
        )
        ack.clicked.connect(self.dismiss)
        call = QPushButton("Call Help")
        call.setFixedHeight(44)
        call.setCursor(Qt.CursorShape.PointingHandCursor)
        call.setStyleSheet(
            f"QPushButton{{background:transparent; color:{T.SAFE}; "
            f"border:1px solid {T.SAFE}; border-radius:12px; "
            f"font-weight:700; font-size:14px;}}"
            f"QPushButton:hover{{background:{T.SAFE}22;}}"
        )
        row.addWidget(call)
        row.addWidget(ack)
        body.addLayout(row)

        v.addLayout(body)

    def _paint_stripes(self, widget):
        # Returns a paintEvent function that draws diagonal hazard stripes
        def _paint(event):
            p = QPainter(widget)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            w, h = widget.width(), widget.height()
            stripe_w = 22
            colors = [QColor("#7A0000"), QColor("#F59E0B")]
            # diagonal stripes via rotated band
            p.save()
            p.translate(0, 0)
            p.rotate(-25)
            for i in range(-2, int((w + h) / stripe_w) + 4):
                p.setBrush(colors[i % 2])
                p.drawRect(i * stripe_w, -h, stripe_w, h * 3)
            p.restore()
            # rounded top corners mask not strictly needed
            p.end()
        return _paint

    # ------------------------------------------------------------------
    def trigger(self, time_str=""):
        self._time_str = time_str or QDateTime.currentDateTime().toString("HH:mm:ss")
        self.subtitle.setText(
            f"Triggered at {self._time_str}. Dispatch assistance immediately."
        )
        self.resize(self.parent().size())
        self._reposition()
        self.show()
        self.raise_()
        self._phase = 0
        self._timer.start(120)
        self._auto_hide.start(20000)
        try:
            self.sound.play()
        except Exception:
            pass

    def dismiss(self):
        self._timer.stop()
        self._auto_hide.stop()
        try:
            self.sound.stop()
        except Exception:
            pass
        self.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reposition()

    def _reposition(self):
        cx = (self.width() - self.card.width()) // 2
        cy = (self.height() - self.card.height()) // 2
        self.card.move(max(20, cx), max(20, cy))

    def _tick(self):
        self._phase = (self._phase + 1) % 1000
        # pulse icon
        if self._phase % 2 == 0:
            self.icon.setStyleSheet(
                f"color:{T.DANGER_HI}; font-size:72px; font-weight:800;"
            )
        else:
            self.icon.setStyleSheet(
                f"color:{T.WARN}; font-size:72px; font-weight:800;"
            )
        self.update()

    # Custom paint = red wash + radial spotlight + scanning sweep
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # red translucent wash that pulses
        alpha = 70 + int(40 * abs(((self._phase % 10) / 10.0) - 0.5) * 2)
        p.fillRect(self.rect(), QColor(20, 0, 0, alpha))

        # radial vignette focusing on card
        cx, cy = self.width() / 2, self.height() / 2
        rg = QRadialGradient(cx, cy, max(self.width(), self.height()) * 0.7)
        rg.setColorAt(0.0, QColor(239, 68, 68, 60))
        rg.setColorAt(0.6, QColor(0, 0, 0, 160))
        rg.setColorAt(1.0, QColor(0, 0, 0, 220))
        p.fillRect(self.rect(), QBrush(rg))

        # scanning sweep
        sweep_x = ((self._phase * 24) % (self.width() + 200)) - 200
        sweep = QLinearGradient(sweep_x, 0, sweep_x + 180, 0)
        sweep.setColorAt(0.0, QColor(239, 68, 68, 0))
        sweep.setColorAt(0.5, QColor(248, 113, 113, 80))
        sweep.setColorAt(1.0, QColor(239, 68, 68, 0))
        p.fillRect(self.rect(), QBrush(sweep))
        p.end()


# =====================================================================
# MAIN WINDOW
# =====================================================================
class SmartHelmetGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Smart Helmet Monitor")
        self.setMinimumSize(1200, 780)
        self.resize(1320, 840)

        # ---- MQTT config ----
        self.mqtt_broker   = "8321fa3463be487ea85c17f0000d2dae.s1.eu.hivemq.cloud"
        self.mqtt_port     = 8883
        self.mqtt_username = "Nessma"
        self.mqtt_password = "Beatbox@2005"
        self.sensor_topic  = "SmartHelmet/sensors"
        self.alert_topic   = "SmartHelmet/alerts"

        # ---- State ----
        self.gas_value     = 0
        self.motion_value  = 0
        self.temperature   = 0.0
        self.humidity      = 0.0
        self.last_update   = "Never"
        self.gas_alerted   = False

        # ---- Bridge for thread-safe signals ----
        self.bridge = MqttBridge()
        self.bridge.sensor_received.connect(self._on_sensor)
        self.bridge.emergency_alert.connect(self._on_emergency)
        self.bridge.connection_state.connect(self._on_conn)

        self._build_ui()
        self._setup_mqtt()
        self._init_mysql()
        QTimer.singleShot(1000, self._tick_ui)

    # ------------------------------------------------------------------
    # UI CONSTRUCTION
    # ------------------------------------------------------------------
    def _build_ui(self):
        # Background gradient via paint
        self.setStyleSheet(
            f"QMainWindow{{background:{T.BG};}}"
            f"QStatusBar{{background:{T.PANEL}; color:{T.TEXT_DIM}; "
            f"border-top:1px solid {T.BORDER};}}"
        )

        central = QWidget()
        central.setObjectName("Central")
        central.setStyleSheet(
            f"#Central{{background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {T.BG_GRAD_TOP}, stop:1 {T.BG_GRAD_BOT});}}"
        )

        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())

        # Scrollable content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            f"QScrollArea{{background:transparent;}}"
            f"QScrollBar:vertical{{background:transparent; width:10px;}}"
            f"QScrollBar::handle:vertical{{background:{T.BORDER_HI}; "
            f"border-radius:5px; min-height:40px;}}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical{{height:0;}}"
        )
        body = QWidget()
        body.setStyleSheet("background:transparent;")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(28, 22, 28, 22)
        body_lay.setSpacing(18)

        # Hazard banner
        self.hazard = HazardBanner()
        body_lay.addWidget(self.hazard)

        # Sensor cards row
        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        self.gas_card      = GasCard()
        self.motion_card   = SensorCard("Motion", "PIR sensor", "◉", T.SAFE)
        self.temp_card     = SensorCard("Temperature", "°C", "🌡", T.PRIMARY)
        self.humidity_card = SensorCard("Humidity", "%", "💧", T.PRIMARY)
        for w in (self.gas_card, self.motion_card, self.temp_card, self.humidity_card):
            cards_row.addWidget(w, 1)
        body_lay.addLayout(cards_row)

        # Charts grid (2x2)
        grid = QVBoxLayout()
        grid.setSpacing(16)
        row1 = QHBoxLayout(); row1.setSpacing(16)
        row2 = QHBoxLayout(); row2.setSpacing(16)
        self.gas_chart      = ChartCard("Gas Level Over Time", T.DANGER)
        self.temp_chart     = ChartCard("Temperature Over Time", T.WARN)
        self.humidity_chart = ChartCard("Humidity Over Time", T.PRIMARY)
        self.motion_chart   = ChartCard("Motion Activity Over Time", T.ACCENT)
        row1.addWidget(self.gas_chart);      row1.addWidget(self.temp_chart)
        row2.addWidget(self.humidity_chart); row2.addWidget(self.motion_chart)
        grid.addLayout(row1); grid.addLayout(row2)
        body_lay.addLayout(grid)

        # Footer button row
        footer = QHBoxLayout()
        footer.addStretch(1)
        export_btn = QPushButton("  Export CSV  ")
        export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_btn.setFixedHeight(42)
        export_btn.setStyleSheet(
            f"QPushButton{{background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 {T.PRIMARY}, stop:1 {T.ACCENT}); "
            f"color:{T.BG}; border:none; border-radius:12px; "
            f"font-weight:800; font-size:13px; padding:0 22px; letter-spacing:1px;}}"
            f"QPushButton:hover{{background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 {T.PRIMARY_HI}, stop:1 {T.ACCENT});}}"
        )
        export_btn.clicked.connect(self._export_csv)
        footer.addWidget(export_btn)
        body_lay.addLayout(footer)

        body_lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # Status bar
        self.status = QStatusBar()
        self.last_update_lbl = QLabel("Last update: Never")
        self.last_update_lbl.setStyleSheet(f"color:{T.TEXT_DIM};")
        self.status.addPermanentWidget(self.last_update_lbl)
        self.setStatusBar(self.status)

        self.setCentralWidget(central)

        # Emergency overlay (sits over central widget)
        self.emergency = EmergencyOverlay(central)
        self.emergency.resize(central.size())
        central.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.centralWidget() and event.type() == event.Type.Resize:
            self.emergency.resize(obj.size())
        return super().eventFilter(obj, event)

    def _build_header(self):
        bar = QFrame()
        bar.setFixedHeight(72)
        bar.setStyleSheet(
            f"QFrame{{background:{T.PANEL}; "
            f"border-bottom:1px solid {T.BORDER};}}"
        )
        h = QHBoxLayout(bar)
        h.setContentsMargins(28, 0, 28, 0)
        h.setSpacing(14)

        # Logo badge
        badge = QLabel("⛑")
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            f"stop:0 {T.PRIMARY}, stop:1 {T.ACCENT}); "
            f"color:{T.BG}; border-radius:14px; font-size:22px; font-weight:800;"
        )
        add_shadow(badge, blur=24, dy=4, color=QColor(34, 211, 238, 130))
        h.addWidget(badge)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Smart Helmet Monitor")
        title.setStyleSheet(
            f"color:{T.TEXT}; font-size:18px; font-weight:800; letter-spacing:0.3px;"
        )
        sub = QLabel("REAL-TIME WORKER SAFETY TELEMETRY")
        sub.setStyleSheet(
            f"color:{T.TEXT_MUTED}; font-size:10px; font-weight:700; letter-spacing:2.4px;"
        )
        title_box.addWidget(title)
        title_box.addWidget(sub)
        h.addLayout(title_box)

        h.addStretch(1)

        self.pill = StatusPill()
        h.addWidget(self.pill)
        return bar

    # ------------------------------------------------------------------
    # MQTT
    # ------------------------------------------------------------------
    def _setup_mqtt(self):
        self.bridge.connection_state.emit("connecting", "")
        self.mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.mqtt_client.username_pw_set(self.mqtt_username, self.mqtt_password)
        self.mqtt_client.tls_set()
        self.mqtt_client.tls_insecure_set(True)
        self.mqtt_client.on_connect = self._mqtt_on_connect
        self.mqtt_client.on_message = self._mqtt_on_message
        self.mqtt_client.on_disconnect = self._mqtt_on_disconnect
        try:
            self.mqtt_client.connect(self.mqtt_broker, self.mqtt_port, 60)
            self.mqtt_client.loop_start()
        except Exception as e:
            self.bridge.connection_state.emit("error", str(e))

    def _mqtt_on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            self.bridge.connection_state.emit("connected", "")
            client.subscribe(self.sensor_topic)
            client.subscribe(self.alert_topic)
        else:
            self.bridge.connection_state.emit("error", f"rc={reason_code}")

    def _mqtt_on_disconnect(self, *args, **kwargs):
        self.bridge.connection_state.emit("idle", "")

    def _mqtt_on_message(self, client, userdata, msg):
        try:
            payload = msg.payload.decode()
            try:
                data = json.loads(payload)
            except Exception:
                data = {}
            if msg.topic == self.alert_topic:
                if (isinstance(data, dict) and data.get("alert") == "EMERGENCY_BUTTON") \
                        or "EMERGENCY_BUTTON" in payload:
                    self.bridge.emergency_alert.emit(
                        data.get("time", "") if isinstance(data, dict) else ""
                    )
                return
            if msg.topic == self.sensor_topic and isinstance(data, dict):
                self.bridge.sensor_received.emit(data)
        except Exception as e:
            print("MQTT parse error:", e)

    # ------------------------------------------------------------------
    # SLOTS
    # ------------------------------------------------------------------
    def _on_conn(self, state, _details):
        self.pill.set_state(state)

    def _on_emergency(self, time_str):
        self.emergency.trigger(time_str)

    def _on_sensor(self, data):
        self.gas_value    = int(data.get("gas", self.gas_value) or 0)
        self.motion_value = int(data.get("motion", self.motion_value) or 0)
        try:
            self.temperature = float(data.get("temperature", self.temperature))
        except Exception:
            pass
        try:
            self.humidity = float(data.get("humidity", self.humidity))
        except Exception:
            pass
        self.last_update = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")

        # gas hazard banner
        if self.gas_value > 1200 and not self.gas_alerted:
            self.gas_alerted = True
            self.hazard.show_alert(
                f"Hazardous gas concentration detected · {self.gas_value} ppm"
            )
        elif self.gas_value <= 1200 and self.gas_alerted:
            self.gas_alerted = False
            self.hazard.hide()

        # charts
        self.gas_chart.push(self.gas_value)
        self.motion_chart.push(self.motion_value)
        self.temp_chart.push(self.temperature)
        self.humidity_chart.push(self.humidity)

        # store
        self._store_in_mysql()

    # ------------------------------------------------------------------
    # UI REFRESH LOOP
    # ------------------------------------------------------------------
    def _tick_ui(self):
        self.gas_card.update_gas(self.gas_value)

        # motion
        if self.motion_value:
            self.motion_card.set_value("ACTIVE", "Movement detected", accent=T.WARN)
        else:
            self.motion_card.set_value("STILL", "All quiet", accent=T.SAFE)

        # temp
        t = self.temperature
        t_acc = T.DANGER if t > 40 else T.WARN if t > 32 else T.PRIMARY
        t_lbl = "High heat exposure" if t > 40 else "Warm" if t > 32 else "Comfortable"
        self.temp_card.set_value(f"{t:.1f}°C", t_lbl, accent=t_acc)

        # humidity
        h = self.humidity
        h_lbl = "Dry" if h < 30 else "Humid" if h > 70 else "Optimal"
        self.humidity_card.set_value(f"{h:.1f}%", f"{h_lbl} conditions", accent=T.PRIMARY)

        self.last_update_lbl.setText(f"Last update: {self.last_update}")
        QTimer.singleShot(1000, self._tick_ui)

    # ------------------------------------------------------------------
    # MYSQL
    # ------------------------------------------------------------------
    def _init_mysql(self):
        try:
            self.db = mysql.connector.connect(
                host="localhost", user="helmet_user",
                password="123456789", database="smart_helmet",
            )
            cur = self.db.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS sensor_data (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    gas_value INT,
                    motion_detected BOOLEAN,
                    temperature FLOAT,
                    humidity FLOAT
                )
            """)
            self.db.commit()
        except Exception as e:
            print("MySQL init error:", e)
            self.db = None

    def _store_in_mysql(self):
        if not self.db:
            return
        try:
            if not self.db.is_connected():
                self._init_mysql()
            cur = self.db.cursor()
            cur.execute(
                "INSERT INTO sensor_data "
                "(gas_value, motion_detected, temperature, humidity) "
                "VALUES (%s,%s,%s,%s)",
                (self.gas_value, bool(self.motion_value),
                 self.temperature, self.humidity),
            )
            self.db.commit()
        except Exception as e:
            print("DB write error:", e)

    def _export_csv(self):
        if not self.db:
            self.status.showMessage("No database connection.", 4000)
            return
        try:
            cur = self.db.cursor()
            cur.execute("SELECT * FROM sensor_data ORDER BY timestamp DESC")
            rows = cur.fetchall()
            path, _ = QFileDialog.getSaveFileName(
                self, "Export CSV",
                f"smart_helmet_{datetime.now():%Y%m%d_%H%M%S}.csv",
                "CSV files (*.csv)",
            )
            if not path:
                return
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ID", "Timestamp", "Gas", "Motion", "Temperature", "Humidity"])
                for r in rows:
                    w.writerow([r[0], r[1], r[2], "Yes" if r[3] else "No", r[4], r[5]])
            self.status.showMessage(f"Exported {len(rows)} rows → {path}", 6000)
        except Exception as e:
            self.status.showMessage(f"Export failed: {e}", 6000)

    # ------------------------------------------------------------------
    def closeEvent(self, e):
        try:
            self.mqtt_client.loop_stop()
            self.mqtt_client.disconnect()
        except Exception:
            pass
        e.accept()


# =====================================================================
def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Global font
    f = QFont("Segoe UI", 10)
    app.setFont(f)

    # Global QSS (tooltips, focus, etc.)
    app.setStyleSheet(f"""
        QToolTip {{
            background:{T.PANEL_HI}; color:{T.TEXT};
            border:1px solid {T.BORDER_HI}; padding:6px 10px;
            border-radius:8px;
        }}
        QLabel {{ color:{T.TEXT}; }}
    """)

    win = SmartHelmetGUI()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
