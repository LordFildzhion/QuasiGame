from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton,
    QVBoxLayout, QWidget,
)


class SpeedControlWindow(QWidget):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.config_path = project_root / "params" / "speed_configurator.json"
        self.control_path = project_root / "params" / "speed_runtime_control.json"
        self.status_path = project_root / "params" / "speed_runtime_status.json"
        self.recalibration = 0
        self.fields: dict[str, QLineEdit] = {}

        with self.config_path.open("r", encoding="utf-8-sig") as file:
            config = json.load(file)
        filt = config.get("filter", {})
        channels = config.get("channels", {})

        self.setWindowTitle("SPEED — EMG realtime control")
        self.resize(560, 650)
        outer = QVBoxLayout(self)

        intro = QLabel(
            "Настройка потоковой обработки EMG. Изменения фильтра применяются "
            "к работающему SPEED без перезапуска."
        )
        intro.setWordWrap(True)
        outer.addWidget(intro)

        filter_box = QGroupBox("Фильтр и огибающая")
        filter_form = QFormLayout(filter_box)
        defaults = {
            "low_hz": ("Нижняя частота, Гц", 20),
            "high_hz": ("Верхняя частота, Гц", 200),
            "notch_hz": ("Notch, Гц (0 = выкл.)", 50),
            "notch_q": ("Notch Q", 30),
            "order": ("Порядок Butterworth", 4),
            "rms_window_ms": ("Окно энергии, мс", 20),
            "attack_ms": ("Attack, мс", 8),
            "release_ms": ("Release, мс", 25),
        }
        for key, (label, default) in defaults.items():
            edit = QLineEdit(str(filt.get(key, default)))
            edit.setMaximumWidth(140)
            self.fields[key] = edit
            filter_form.addRow(label, edit)
        self.tkeo = QCheckBox("Включить TKEO после полосового / notch-фильтра")
        self.tkeo.setChecked(bool(filt.get("tkeo_enabled", False)))
        filter_form.addRow(self.tkeo)
        outer.addWidget(filter_box)

        channel_box = QGroupBox("Каналы датчиков на запястье")
        channel_form = QFormLayout(channel_box)
        for key, label in (
            ("left_wrist_channel", "Левая рука"),
            ("right_wrist_channel", "Правая рука"),
        ):
            edit = QLineEdit(str(channels.get(key, 0)))
            edit.setMaximumWidth(140)
            self.fields[key] = edit
            channel_form.addRow(label + " (номер канала, 0 = не задан)", edit)
        outer.addWidget(channel_box)

        buttons = QHBoxLayout()
        apply_button = QPushButton("Применить в realtime")
        apply_button.clicked.connect(self.apply_settings)
        recalibrate_button = QPushButton("Перекалибровать детектор")
        recalibrate_button.clicked.connect(self.recalibrate_detector)
        buttons.addWidget(apply_button)
        buttons.addWidget(recalibrate_button)
        outer.addLayout(buttons)

        monitor_box = QGroupBox("Монитор сигнала")
        monitor_layout = QVBoxLayout(monitor_box)
        mode_layout = QHBoxLayout()
        self.raw_mode = QRadioButton("Входной сигнал")
        self.filtered_mode = QRadioButton("Отфильтрованная огибающая / TKEO")
        self.filtered_mode.setChecked(True)
        mode_layout.addWidget(self.raw_mode)
        mode_layout.addWidget(self.filtered_mode)
        monitor_layout.addLayout(mode_layout)
        self.readout = QLabel("Ожидание данных SPEED…")
        self.readout.setTextInteractionFlags(self.readout.textInteractionFlags())
        monitor_layout.addWidget(self.readout)
        outer.addWidget(monitor_box)

        self.status_label = QLabel("Ожидание запуска SPEED")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)
        note = QLabel(
            "TKEO выделяет локальную энергию, но сам по себе не гарантирует "
            "подавление сердечного артефакта. Сравните записи с TKEO ON/OFF. "
            "Каналы запястья пока выводятся в мониторинг, но не вычитаются из "
            "пальцевого сигнала."
        )
        note.setWordWrap(True)
        outer.addWidget(note)

        self.apply_settings(show_message=False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.start(250)

    def _number(self, key: str, cast=float):
        try:
            return cast(self.fields[key].text().strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Некорректное значение поля «{key}»") from exc

    def _write_control(self, payload: dict) -> None:
        temporary = self.control_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.control_path)

    def apply_settings(self, show_message: bool = True) -> None:
        try:
            payload = {
                "filter": {
                    "low_hz": self._number("low_hz"),
                    "high_hz": self._number("high_hz"),
                    "notch_hz": self._number("notch_hz"),
                    "notch_q": self._number("notch_q"),
                    "order": self._number("order", int),
                    "rms_window_ms": self._number("rms_window_ms"),
                    "attack_ms": self._number("attack_ms"),
                    "release_ms": self._number("release_ms"),
                    "tkeo_enabled": self.tkeo.isChecked(),
                },
                "channels": {
                    "left_wrist_channel": self._number("left_wrist_channel", int),
                    "right_wrist_channel": self._number("right_wrist_channel", int),
                },
                "recalibrate": self.recalibration,
                "display_mode": "raw" if self.raw_mode.isChecked() else "filtered",
            }
            self._write_control(payload)
            self.status_label.setText(
                "Настройки отправлены обработчику. После изменения фильтра "
                "нажмите «Перекалибровать детектор», если нужен новый тихий baseline."
            )
            if show_message:
                QMessageBox.information(self, "SPEED", "Команда отправлена обработчику.")
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Ошибка настроек", str(exc))

    def recalibrate_detector(self) -> None:
        self.recalibration += 1
        self.apply_settings(show_message=False)
        self.status_label.setText("Запрошен сброс тихой калибровки детектора.")

    def refresh_status(self) -> None:
        try:
            with self.status_path.open("r", encoding="utf-8") as file:
                status = json.load(file)
            if self.raw_mode.isChecked():
                left, right = status["left_raw"], status["right_raw"]
                label = "Вход finger (V)"
            else:
                left, right = status["left_filtered"], status["right_filtered"]
                label = "Отфильтрованная огибающая (V)"
            self.readout.setText(
                f"{label}\n"
                f"Левая рука:  {left:+.6e}\n"
                f"Правая рука: {right:+.6e}\n"
                f"TKEO: {'ON' if status['tkeo_enabled'] else 'OFF'}\n"
                f"Wrist каналы L/R: {status['left_wrist_channel']} / "
                f"{status['right_wrist_channel']}\n"
                f"Wrist raw L/R: {status.get('left_wrist_raw', 0.0):+.3e} / "
                f"{status.get('right_wrist_raw', 0.0):+.3e} V"
            )
        except (OSError, ValueError, KeyError):
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    app = QApplication(sys.argv)
    window = SpeedControlWindow(args.root.resolve())
    window.show()
    raise SystemExit(app.exec_())


if __name__ == "__main__":
    main()
