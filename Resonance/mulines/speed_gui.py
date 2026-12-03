from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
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
        self.config = config
        filt = config.get("filter", {})
        channels = config.get("channels", {})
        artifact = config.get("artifact_cancellation", {})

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

        artifact_box = QGroupBox("Подавление сердечного артефакта")
        artifact_layout = QVBoxLayout(artifact_box)
        self.cardiac_cancel = QCheckBox(
            "Вычитать сердечный артефакт адаптивно по каналу запястья (NLMS)"
        )
        self.cardiac_cancel.setChecked(bool(artifact.get("cardiac_enabled", False)))
        artifact_layout.addWidget(self.cardiac_cancel)
        artifact_note = QLabel(
            "Для каждой активной руки нужен отдельный опорный канал с запястья. "
            "Проверьте результат на графике «После вычитания сердечного артефакта»; "
            "если опорный канал не содержит сердечную составляющую, вычитание не поможет."
        )
        artifact_note.setWordWrap(True)
        artifact_layout.addWidget(artifact_note)
        outer.addWidget(artifact_box)

        buttons = QHBoxLayout()
        apply_button = QPushButton("Применить в realtime")
        apply_button.clicked.connect(self.apply_settings)
        recalibrate_button = QPushButton("Перекалибровать детектор")
        recalibrate_button.clicked.connect(self.recalibrate_detector)
        buttons.addWidget(apply_button)
        buttons.addWidget(recalibrate_button)
        outer.addLayout(buttons)

        monitor_box = QGroupBox("Диагностический выход Resonance")
        monitor_layout = QVBoxLayout(monitor_box)
        self.output_mode = QComboBox()
        self.output_mode.addItem("Выход интерпретатора (pulses)", "pulses")
        self.output_mode.addItem("После вычитания сердечного артефакта", "cardiac_cancelled")
        self.output_mode.addItem("После Butterworth + Notch", "filtered")
        self.output_mode.addItem("Энергия: TKEO (или квадрат сигнала, если TKEO выключен)", "tkeo")
        self.output_mode.addItem("Огибающая (RMS + сглаживание)", "envelope")
        selected_mode = config.get("diagnostics", {}).get("default_output", "pulses")
        selected_index = self.output_mode.findData(selected_mode)
        self.output_mode.setCurrentIndex(max(0, selected_index))
        monitor_layout.addWidget(self.output_mode)
        self.readout = QLabel(
            "Выход Resonance: emg_debug_signal (2 канала: левая / правая рука). "
            "Выбери этот поток в Resonance и открой его график."
        )
        self.readout.setWordWrap(True)
        monitor_layout.addWidget(self.readout)
        outer.addWidget(monitor_box)

        self.status_label = QLabel("Ожидание запуска SPEED")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)
        note = QLabel(
            "Детектор сначала калибрует покой. Во время калибровки не напрягайте мышцы. "
            "Сердечный артефакт вычитается только при включённом переключателе и "
            "заданных опорных каналах запястья; после включения проверьте график "
            "до и после вычитания."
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

    def _write_persistent_config(self, payload: dict) -> None:
        self.config.setdefault("filter", {}).update(payload["filter"])
        self.config.setdefault("channels", {}).update(payload["channels"])
        self.config.setdefault("artifact_cancellation", {}).update(payload["artifact_cancellation"])
        self.config.setdefault("diagnostics", {})["default_output"] = payload["display_mode"]
        temporary = self.config_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self.config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.config_path)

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
                "artifact_cancellation": {
                    "cardiac_enabled": self.cardiac_cancel.isChecked(),
                },
                "recalibrate": self.recalibration,
                "display_mode": self.output_mode.currentData(),
            }
            low, high = payload["filter"]["low_hz"], payload["filter"]["high_hz"]
            fs = float(self.config.get("source", {}).get("sampling_rate_hz", 0))
            if not (0 < low < high < fs / 2):
                raise ValueError("Нужно 0 < low_hz < high_hz < частоты Найквиста")
            if payload["filter"]["notch_hz"] < 0 or payload["filter"]["notch_hz"] >= fs / 2:
                raise ValueError("notch_hz должен быть 0 или ниже частоты Найквиста")
            if payload["filter"]["order"] < 1 or any(
                payload["filter"][key] <= 0 for key in ("rms_window_ms", "attack_ms", "release_ms", "notch_q")
            ):
                raise ValueError("Порядок и временные параметры фильтра должны быть положительными")
            wrist = [
                payload["channels"]["left_wrist_channel"],
                payload["channels"]["right_wrist_channel"],
            ]
            fingers = [
                int(self.config.get("channels", {}).get("left_channel", 0)),
                int(self.config.get("channels", {}).get("right_channel", 0)),
            ]
            active = [value for value in wrist + fingers if value]
            if any(value < 0 for value in wrist) or len(active) != len(set(active)):
                raise ValueError("Номера каналов должны быть неотрицательными и не совпадать")
            if payload["artifact_cancellation"]["cardiac_enabled"]:
                missing = [side for side, finger, reference in (
                    ("левой", fingers[0], wrist[0]), ("правой", fingers[1], wrist[1])
                ) if finger and not reference]
                if missing:
                    raise ValueError(
                        "Для вычитания сердечного артефакта укажите канал запястья "
                        "для активной " + " и ".join(missing) + " руки."
                    )
            self._write_persistent_config(payload)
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
            if time.time() - self.status_path.stat().st_mtime > 2.0:
                self.status_label.setText(
                    "SPEED не передаёт данные. Проверь, запущен ли сервис и подключён ли входной поток."
                )
                return
            with self.status_path.open("r", encoding="utf-8") as file:
                status = json.load(file)
            mode = status.get("display_mode", "ожидание")
            self.status_label.setText(
                f"SPEED работает. Диагностический поток: emg_debug_signal. "
                f"Применённый этап: {mode}. TKEO: "
                f"{'ON' if status.get('tkeo_enabled') else 'OFF'}. "
                f"Вычитание сердечного артефакта: "
                f"{'ON' if status.get('cardiac_cancellation_enabled') else 'OFF'}."
            )
        except (OSError, ValueError):
            self.status_label.setText(
                "Ожидание данных SPEED. После запуска сервиса должен появиться "
                "поток emg_debug_signal."
            )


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
