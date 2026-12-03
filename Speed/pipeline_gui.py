from __future__ import annotations

import argparse
import copy
import json
import math
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
    QLineEdit, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure

try:
    from .live_pipeline import LiveEmgPipeline, PREVIEW_STAGES
except ImportError:
    from live_pipeline import LiveEmgPipeline, PREVIEW_STAGES


STAGE_TITLES = {
    "raw": "Входные каналы",
    "common_mode": "Этап 1 — общий компонент (обход)",
    "filtered": "Этап 2 — фильтрация",
    "tkeo": "Этап 3 — TKEO",
    "rectified": "Этап 4a — выпрямление",
    "envelope": "Этап 4b — огибающая",
    "detector": "Этап 5 — детектор",
}

STAGE_DESCRIPTIONS = {
    "raw": "Сырые значения выбранных каналов после маршрутизации. Это контрольный сигнал до обработки.",
    "common_mode": "Сейчас этап намеренно обойдён. Старая реализация не подключается, пока не будет отдельно проверена и переписана.",
    "filtered": "Полосовой Butterworth-фильтр и, если задана частота, режекторный Notch. Фильтр потоковый: состояние сохраняется между блоками.",
    "tkeo": "Оператор Тигера—Кайзера усиливает быстрые изменения энергии сигнала. Выход имеет единицы В²; потоковый расчёт задержан на один отсчёт.",
    "rectified": "Отрицательные оценки TKEO либо отсекаются (positive), либо берутся по модулю (absolute).",
    "envelope": "Низкочастотный фильтр сглаживает выпрямленную энергию и формирует огибающую для детектора.",
    "detector": "Адаптивный порог по медиане и MAD, два порога с гистерезисом, подтверждение начала/окончания и период блокировки повторного срабатывания.",
}


class LslWorker(QThread):
    data_ready = pyqtSignal(object)
    status_changed = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__()
        self._config = copy.deepcopy(config)
        self._commands: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop_requested = threading.Event()
        self._inlet = None
        self._pipeline: LiveEmgPipeline | None = None
        self._actual_rate: float | None = None
        self._stream_channels = 0

    def update_config(self, config: dict[str, Any]) -> None:
        self._commands.put(("config", copy.deepcopy(config)))

    def recalibrate(self) -> None:
        self._commands.put(("recalibrate", None))

    def stop(self) -> None:
        self._stop_requested.set()
        self.wait(4000)

    def _drain_commands(self) -> None:
        while True:
            try:
                command, payload = self._commands.get_nowait()
            except queue.Empty:
                return
            if command == "config":
                old_stream = self._config.get("source", {}).get("stream")
                self._config = payload
                if old_stream != self._config.get("source", {}).get("stream"):
                    if self._inlet is not None:
                        self._inlet.close_stream()
                    self._inlet = None
                    self._pipeline = None
                    self._actual_rate = None
                    self._stream_channels = 0
                elif self._inlet is not None:
                    configured_rate = float(self._config["source"]["sampling_rate_hz"])
                    if self._actual_rate is not None and not math.isclose(
                        self._actual_rate, configured_rate, abs_tol=0.05, rel_tol=0
                    ):
                        raise ValueError(
                            f"Частота источника {self._actual_rate:g} Гц не совпадает с новой "
                            f"настройкой {configured_rate:g} Гц. Перепроверьте частоту."
                        )
                    self._pipeline = LiveEmgPipeline(self._config)
                    if self._stream_channels < self._pipeline.layout.required_channel_count:
                        raise ValueError("Новая маршрутизация использует канал, которого нет в текущем LSL-потоке.")
                    self.status_changed.emit("Настройки применены; потоковая обработка перезапущена.")
            elif command == "recalibrate" and self._pipeline is not None:
                self._pipeline.recalibrate()
                self.status_changed.emit("Калибровка покоя сброшена. Расслабьте мышцы на время baseline.")

    def run(self) -> None:
        try:
            from pylsl import StreamInlet, resolve_byprop
        except Exception as exc:
            self.error.emit(
                "Не удалось импортировать pylsl. Установите зависимости Speed/requirements.txt "
                f"и проверьте наличие liblsl. Подробности: {exc}"
            )
            return

        last_data_time = time.monotonic()
        while not self._stop_requested.is_set():
            try:
                self._drain_commands()
                if self._inlet is None:
                    stream_name = str(self._config["source"]["stream"])
                    self.status_changed.emit(f"Поиск LSL-потока «{stream_name}»…")
                    streams = resolve_byprop("name", stream_name, minimum=1, timeout=1.0)
                    if not streams:
                        self.status_changed.emit(f"Поток «{stream_name}» пока не найден. Ожидание…")
                        continue

                    info = streams[0]
                    channels = int(info.channel_count())
                    nominal_rate = float(info.nominal_srate())
                    configured_rate = float(self._config["source"]["sampling_rate_hz"])
                    rate = nominal_rate if nominal_rate > 0 else configured_rate
                    if not math.isclose(rate, configured_rate, abs_tol=0.05, rel_tol=0):
                        raise ValueError(
                            f"Частота LSL-потока {rate:g} Гц не совпадает с настройкой "
                            f"{configured_rate:g} Гц. Измените частоту в конфигурации; "
                            "автоматического ресемплинга нет."
                        )
                    self._pipeline = LiveEmgPipeline(self._config)
                    self._actual_rate = rate
                    self._stream_channels = channels
                    required = self._pipeline.layout.required_channel_count
                    if channels < required:
                        raise ValueError(
                            f"В LSL-потоке {channels} каналов, но конфигурация использует канал "
                            f"{required}. Проверьте номера входов (нумерация с 1)."
                        )
                    self._inlet = StreamInlet(info, max_buflen=10, recover=True)
                    last_data_time = time.monotonic()
                    self.status_changed.emit(
                        f"Подключено: {stream_name} · {channels} каналов · {rate:g} Гц"
                    )

                self._drain_commands()
                if self._inlet is None or self._pipeline is None:
                    continue
                chunk, timestamps = self._inlet.pull_chunk(timeout=0.0, max_samples=128)
                if not chunk:
                    if time.monotonic() - last_data_time > 5.0:
                        self.status_changed.emit("В LSL-потоке нет новых данных более 5 секунд; переподключение…")
                        self._inlet.close_stream()
                        self._inlet = None
                        self._pipeline = None
                        self._actual_rate = None
                        self._stream_channels = 0
                    else:
                        self.msleep(5)
                    continue
                last_data_time = time.monotonic()

                samples = np.asarray(chunk, dtype=np.float64)
                if samples.ndim != 2 or samples.shape[0] != len(timestamps):
                    raise ValueError("LSL вернул блок с неожиданной формой данных или временных меток")
                stamp_ns = np.rint(np.asarray(timestamps, dtype=np.float64) * 1e9).astype(np.int64)
                # Preserve order if a source timestamp is rounded to the same ns.
                for index in range(1, len(stamp_ns)):
                    if stamp_ns[index] <= stamp_ns[index - 1]:
                        stamp_ns[index] = stamp_ns[index - 1] + 1
                result = self._pipeline.process(
                    samples, stamp_ns,
                    float(self._config["source"]["sampling_rate_hz"]),
                )
                self.data_ready.emit(result)
            except Exception as exc:
                self.error.emit(str(exc))
                if self._inlet is not None:
                    try:
                        self._inlet.close_stream()
                    except Exception:
                        pass
                self._inlet = None
                self._pipeline = None
                self._actual_rate = None
                self._stream_channels = 0
                self.msleep(500)

        if self._inlet is not None:
            try:
                self._inlet.close_stream()
            except Exception:
                pass
        self.status_changed.emit("Отключено от LSL.")


class PreviewPage(QWidget):
    def __init__(self, key: str, title: str) -> None:
        super().__init__()
        self.key = key
        self.enabled = QCheckBox("Предпросмотр этого этапа")
        self.enabled.setChecked(True)
        self.enabled.setToolTip(
            "Включает или скрывает только график. Сам этап обработки продолжает работать."
        )
        self.description = QLabel(STAGE_DESCRIPTIONS[key])
        self.description.setWordWrap(True)
        self.figure = Figure(figsize=(8, 4), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.axes = self.figure.add_subplot(111)
        layout = QVBoxLayout(self)
        layout.addWidget(self.description)
        layout.addWidget(self.enabled)
        layout.addWidget(self.canvas, 1)
        self.enabled.toggled.connect(self._toggle)

    def _toggle(self, enabled: bool) -> None:
        self.canvas.setVisible(enabled)
        if not enabled:
            self.axes.clear()
            self.canvas.draw_idle()


class PipelineLabWindow(QMainWindow):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.config_path = project_root / "Speed" / "config" / "pipeline_config.json"
        self.config = self._load_config()
        self.worker: LslWorker | None = None
        self.latest_result = None
        self.preview_pages: dict[str, PreviewPage] = {}
        self.fields: dict[str, Any] = {}

        self.setWindowTitle("EMG Pipeline Lab — QuasiGame")
        self.resize(1280, 900)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)

        toolbar = QHBoxLayout()
        self.connection_button = QPushButton("Подключиться к LSL")
        self.connection_button.clicked.connect(self.toggle_connection)
        apply_button = QPushButton("Применить и сохранить")
        apply_button.clicked.connect(self.apply_settings)
        recalibrate_button = QPushButton("Перезапустить калибровку")
        recalibrate_button.clicked.connect(self.recalibrate)
        toolbar.addWidget(self.connection_button)
        toolbar.addWidget(apply_button)
        toolbar.addWidget(recalibrate_button)
        toolbar.addStretch(1)
        outer.addLayout(toolbar)

        self.status_label = QLabel("Не подключено. Выберите параметры и нажмите «Подключиться к LSL».")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        self.main_tabs = QTabWidget()
        outer.addWidget(self.main_tabs, 1)
        self.main_tabs.addTab(self._build_settings_tab(), "Источник и настройки")
        self.main_tabs.addTab(self._build_preview_tab(), "Предпросмотр этапов")

    def _load_config(self) -> dict[str, Any]:
        with self.config_path.open("r", encoding="utf-8") as file:
            config = json.load(file)
        if not isinstance(config, dict):
            raise ValueError("pipeline_config.json должен содержать JSON-объект")
        return config

    @staticmethod
    def _set_tip(widget: QWidget, tip: str) -> QWidget:
        widget.setToolTip(tip)
        return widget

    def _add_double(self, form: QFormLayout, key: str, label: str, value: float,
                    tip: str, minimum: float = 0.0, maximum: float = 100000.0,
                    decimals: int = 4, step: float = 0.1) -> None:
        control = QDoubleSpinBox()
        control.setRange(minimum, maximum)
        control.setDecimals(decimals)
        control.setSingleStep(step)
        control.setValue(float(value))
        control.setToolTip(tip)
        form_label = QLabel(label)
        form_label.setToolTip(tip)
        form.addRow(form_label, control)
        self.fields[key] = control

    def _add_int(self, form: QFormLayout, key: str, label: str, value: int,
                 tip: str, minimum: int = 1, maximum: int = 100) -> None:
        control = QSpinBox()
        control.setRange(minimum, maximum)
        control.setValue(int(value))
        control.setToolTip(tip)
        form_label = QLabel(label)
        form_label.setToolTip(tip)
        form.addRow(form_label, control)
        self.fields[key] = control

    def _add_check(self, layout: QVBoxLayout, key: str, label: str,
                   value: bool, tip: str, enabled: bool = True) -> None:
        control = QCheckBox(label)
        control.setChecked(bool(value))
        control.setEnabled(enabled)
        control.setToolTip(tip)
        layout.addWidget(control)
        self.fields[key] = control

    def _build_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        source = self.config.get("source", {})
        hands = self.config.get("hands", {})
        stages = self.config.get("stages", {})

        source_box = QGroupBox("Источник и маршрутизация каналов")
        source_form = QFormLayout(source_box)
        stream = QLineEdit(str(source.get("stream", "NVX136_Data")))
        stream.setToolTip("Имя LSL-потока, который публикует NVX136. Поиск выполняется по точному имени.")
        source_form.addRow(QLabel("Имя LSL-потока"), stream)
        self.fields["stream"] = stream

        rate = QDoubleSpinBox()
        rate.setRange(1, 10000)
        rate.setDecimals(2)
        rate.setValue(float(source.get("sampling_rate_hz", 500)))
        rate.setToolTip("Номинальная частота дискретизации источника. Автоматический ресемплинг не выполняется.")
        source_form.addRow(QLabel("Частота, Гц"), rate)
        self.fields["sampling_rate_hz"] = rate

        units = QComboBox()
        units.addItems(["V", "mV", "uV"])
        units.setCurrentText(str(source.get("input_units", "V")))
        units.setToolTip("Единицы значений, которые выдаёт LSL. Все сигналы внутри пайплайна переводятся в вольты.")
        source_form.addRow(QLabel("Единицы входа"), units)
        self.fields["input_units"] = units

        channel_box = QGroupBox("Каналы датчиков (нумерация с 1; 0 отключает руку)")
        channel_form = QFormLayout(channel_box)
        for hand_name, hand_label in (("right", "Правая рука"), ("left", "Левая рука")):
            pair = hands.get(hand_name, {})
            for muscle in ("flexor", "extensor"):
                key = f"{hand_name}_{muscle}"
                spin = QSpinBox()
                spin.setRange(0, 512)
                spin.setValue(int(pair.get(muscle, 0)))
                spin.setToolTip(
                    f"Номер входного канала LSL для {muscle} ({hand_label}). "
                    "Нумерация начинается с 1. Укажите 0 для обоих каналов руки, чтобы отключить её."
                )
                channel_form.addRow(QLabel(f"{hand_label} — {muscle}"), spin)
                self.fields[key] = spin
        layout.addWidget(source_box)
        layout.addWidget(channel_box)

        # Stage 1 is intentionally unavailable until its algorithm is independently audited.
        common_box = QGroupBox("Этап 1 — подавление общей составляющей")
        common_layout = QVBoxLayout(common_box)
        common_toggle = QCheckBox("Включить подавление общей составляющей")
        common_toggle.setChecked(False)
        common_toggle.setEnabled(False)
        common_toggle.setToolTip(
            "Недоступно: прежний NLMS-модуль зависит от старого кода. "
            "Он не подключается к новому пайплайну, чтобы не искажать реальные записи."
        )
        common_layout.addWidget(common_toggle)
        common_note = QLabel(
            "Сейчас это этап обхода (pass-through). Предпросмотр показывает исходный сигнал. "
            "Сначала отдельно перепишем и проверим алгоритм, затем добавим управление."
        )
        common_note.setWordWrap(True)
        common_layout.addWidget(common_note)
        layout.addWidget(common_box)

        filt = stages.get("filtering", {})
        filter_box = QGroupBox("Этап 2 — полосовой и режекторный фильтры")
        filter_layout = QVBoxLayout(filter_box)
        self._add_check(
            filter_layout, "filter_enabled", "Включить фильтрацию", filt.get("enabled", True),
            "Включает Butterworth band-pass и дополнительный Notch. При выключении сигнал проходит без изменений."
        )
        form = QFormLayout()
        self._add_double(form, "low_hz", "Нижняя граница, Гц", filt.get("low_hz", 20),
                         "Нижняя частота полосового фильтра. Компоненты ниже неё подавляются.", 0.1, 249, 1, 1)
        self._add_double(form, "high_hz", "Верхняя граница, Гц", filt.get("high_hz", 200),
                         "Верхняя частота полосового фильтра. Должна быть выше нижней границы и ниже Найквиста.", 1, 249, 1, 1)
        self._add_double(form, "notch_hz", "Notch, Гц (0 = выкл.)", filt.get("notch_hz", 50),
                         "Частота режекторного фильтра для сетевой помехи. 0 полностью отключает Notch.", 0, 249, 1, 1)
        self._add_double(form, "notch_q", "Notch Q", filt.get("notch_q", 30),
                         "Добротность Notch. Чем выше Q, тем уже полоса подавления.", 0.1, 200, 1, 1)
        self._add_int(form, "filter_order", "Порядок Butterworth", filt.get("order", 4),
                      "Порядок полосового фильтра. Более высокий порядок даёт более крутой спад, но может усиливать переходные эффекты.", 1, 10)
        filter_layout.addLayout(form)
        layout.addWidget(filter_box)

        tkeo = stages.get("tkeo", {})
        tkeo_box = QGroupBox("Этап 3 — TKEO")
        tkeo_layout = QVBoxLayout(tkeo_box)
        self._add_check(
            tkeo_layout, "tkeo_enabled", "Включить TKEO", tkeo.get("enabled", True),
            "Применяет оператор Тигера—Кайзера к отфильтрованному сигналу. Выход — оценка энергии в В². "
            "При отключении этап пропускает отфильтрованный сигнал без изменений."
        )
        layout.addWidget(tkeo_box)

        envelope = stages.get("envelope", {})
        envelope_box = QGroupBox("Этап 4 — выпрямление и огибающая")
        envelope_layout = QVBoxLayout(envelope_box)
        self._add_check(
            envelope_layout, "envelope_enabled", "Включить огибающую", envelope.get("enabled", True),
            "Включает выпрямление TKEO и низкочастотное сглаживание. Детектор требует включённые TKEO и огибающую."
        )
        env_form = QFormLayout()
        self._add_double(env_form, "envelope_cutoff_hz", "Срез НЧ-фильтра, Гц", envelope.get("cutoff_hz", 5),
                         "Частота среза сглаживающего low-pass Butterworth. Меньше — более плавная, но более медленная огибающая.", 0.1, 249, 2, 0.5)
        self._add_int(env_form, "envelope_order", "Порядок НЧ-фильтра", envelope.get("order", 2),
                      "Порядок сглаживающего фильтра. Более высокий порядок меняет крутизну и переходную характеристику.", 1, 10)
        rectification = QComboBox()
        rectification.addItem("positive — отрицательное в ноль", "positive")
        rectification.addItem("absolute — модуль", "absolute")
        rectification.setCurrentIndex(0 if envelope.get("rectification", "positive") == "positive" else 1)
        rectification.setToolTip(
            "Способ выпрямления TKEO: positive отсекает отрицательные оценки; absolute заменяет их модулем."
        )
        env_form.addRow(QLabel("Выпрямление"), rectification)
        self.fields["rectification"] = rectification
        envelope_layout.addLayout(env_form)
        layout.addWidget(envelope_box)

        detector = stages.get("contraction_detector", {})
        detector_box = QGroupBox("Этап 5 — адаптивный детектор сокращения")
        detector_layout = QVBoxLayout(detector_box)
        self._add_check(
            detector_layout, "detector_enabled", "Включить детектор", detector.get("enabled", True),
            "Включает адаптивный CFAR-подобный детектор с порогами onset/offset. "
            "Работает только при включённых TKEO и огибающей."
        )
        det_form = QFormLayout()
        self._add_double(det_form, "baseline_seconds", "Калибровка покоя, с", detector.get("baseline_seconds", 1),
                         "Длительность начального окна покоя для медианы и MAD. Во время калибровки мышцы нужно держать расслабленными.", 0.1, 30, 2, 0.1)
        self._add_double(det_form, "onset_sigma", "Порог начала, σ", detector.get("onset_sigma", 4),
                         "Множитель робастного разброса (1.4826 × MAD) для высокого порога начала сокращения.", 0.1, 30, 2, 0.25)
        self._add_double(det_form, "offset_sigma", "Порог окончания, σ", detector.get("offset_sigma", 2),
                         "Множитель MAD для низкого порога отпускания. Должен быть меньше onset_sigma — это создаёт гистерезис.", 0.01, 29.9, 2, 0.25)
        self._add_double(det_form, "min_threshold_v2", "Минимальный порог, В²", detector.get("min_threshold_v2", 1e-12),
                         "Абсолютный нижний предел порога, защищающий от срабатываний при почти нулевом шуме. Подбирается по реальным записям.", 0, 1, 12, 1e-12)
        self._add_double(det_form, "min_on_ms", "Подтверждение начала, мс", detector.get("min_on_ms", 25),
                         "Сколько миллисекунд сигнал должен непрерывно превышать высокий порог, чтобы подтвердить сокращение.", 1, 1000, 1, 5)
        self._add_double(det_form, "min_off_ms", "Подтверждение окончания, мс", detector.get("min_off_ms", 60),
                         "Сколько миллисекунд сигнал должен оставаться ниже низкого порога, чтобы зарегистрировать отпускание.", 1, 2000, 1, 5)
        self._add_double(det_form, "refractory_ms", "Refractory, мс", detector.get("refractory_ms", 100),
                         "Период после окончания сокращения, в течение которого новые срабатывания игнорируются.", 0, 3000, 1, 10)
        detector_layout.addLayout(det_form)
        layout.addWidget(detector_box)

        note = QLabel(
            "Важно: калибровка выполняется отдельно для flexor/extensor каждой активной руки. "
            "После подключения держите мышцы расслабленными минимум на время baseline. "
            "Предпросмотр можно выключать независимо от обработки."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _build_preview_tab(self) -> QWidget:
        outer = QVBoxLayout()
        wrapper = QWidget()
        wrapper.setLayout(outer)
        self.preview_tabs = QTabWidget()
        for key in PREVIEW_STAGES:
            page = PreviewPage(key, STAGE_TITLES[key])
            self.preview_pages[key] = page
            self.preview_tabs.addTab(page, STAGE_TITLES[key])
        self.preview_tabs.currentChanged.connect(self._refresh_current_preview)
        outer.addWidget(self.preview_tabs)
        hand_row = QHBoxLayout()
        hand_row.addWidget(QLabel("Рука:"))
        self.hand_select = QComboBox()
        self.hand_select.addItem("Правая", "right")
        self.hand_select.addItem("Левая", "left")
        self.hand_select.currentIndexChanged.connect(self._refresh_current_preview)
        hand_row.addWidget(self.hand_select)
        hand_row.addStretch(1)
        outer.addLayout(hand_row)
        return wrapper

    def _collect_config(self) -> dict[str, Any]:
        cfg = copy.deepcopy(self.config)
        source = cfg.setdefault("source", {})
        source["stream"] = self.fields["stream"].text().strip()
        source["sampling_rate_hz"] = float(self.fields["sampling_rate_hz"].value())
        source["input_units"] = self.fields["input_units"].currentText()
        if not source["stream"]:
            raise ValueError("Имя LSL-потока не может быть пустым.")

        hands = cfg.setdefault("hands", {})
        for hand in ("right", "left"):
            flexor = int(self.fields[f"{hand}_flexor"].value())
            extensor = int(self.fields[f"{hand}_extensor"].value())
            if (flexor == 0) != (extensor == 0):
                raise ValueError(f"Для {hand} руки задайте оба канала или поставьте 0 для обоих.")
            hands[hand] = {"flexor": flexor, "extensor": extensor}

        active_channels = [
            channel for hand in hands.values()
            for channel in (int(hand["flexor"]), int(hand["extensor"])) if channel
        ]
        if len(active_channels) != len(set(active_channels)):
            raise ValueError("Один входной канал нельзя назначить двум разным мышцам.")

        stages = cfg.setdefault("stages", {})
        stages["filtering"] = {
            "enabled": self.fields["filter_enabled"].isChecked(),
            "low_hz": self.fields["low_hz"].value(),
            "high_hz": self.fields["high_hz"].value(),
            "notch_hz": self.fields["notch_hz"].value(),
            "notch_q": self.fields["notch_q"].value(),
            "order": self.fields["filter_order"].value(),
        }
        stages["tkeo"] = {"enabled": self.fields["tkeo_enabled"].isChecked()}
        stages["envelope"] = {
            "enabled": self.fields["envelope_enabled"].isChecked(),
            "cutoff_hz": self.fields["envelope_cutoff_hz"].value(),
            "order": self.fields["envelope_order"].value(),
            "rectification": self.fields["rectification"].currentData(),
        }
        stages["contraction_detector"] = {
            "enabled": self.fields["detector_enabled"].isChecked(),
            "baseline_seconds": self.fields["baseline_seconds"].value(),
            "onset_sigma": self.fields["onset_sigma"].value(),
            "offset_sigma": self.fields["offset_sigma"].value(),
            "min_threshold_v2": self.fields["min_threshold_v2"].value(),
            "min_on_ms": self.fields["min_on_ms"].value(),
            "min_off_ms": self.fields["min_off_ms"].value(),
            "refractory_ms": self.fields["refractory_ms"].value(),
        }
        # Constructing the pipeline validates filter ranges, detector thresholds,
        # channel mapping and dependencies before persisting or sending settings.
        LiveEmgPipeline(cfg)
        return cfg

    def apply_settings(self) -> None:
        try:
            cfg = self._collect_config()
            temporary = self.config_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(self.config_path)
            self.config = cfg
            if self.worker is not None and self.worker.isRunning():
                self.worker.update_config(cfg)
                self.status_label.setText("Настройки сохранены и отправлены в потоковую обработку.")
            else:
                self.status_label.setText("Настройки сохранены. Подключитесь к LSL для проверки сигнала.")
            if not cfg["stages"]["tkeo"]["enabled"] or not cfg["stages"]["envelope"]["enabled"]:
                self.status_label.setText(
                    "Настройки сохранены. Детектор автоматически отключён, пока TKEO и огибающая не включены."
                )
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка настроек", str(exc))

    def toggle_connection(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker = None
            self.connection_button.setText("Подключиться к LSL")
            return
        try:
            cfg = self._collect_config()
            self.config = cfg
            self.worker = LslWorker(cfg)
            self.worker.data_ready.connect(self.on_data)
            self.worker.status_changed.connect(self.status_label.setText)
            self.worker.error.connect(self.on_error)
            self.worker.finished.connect(self.on_worker_finished)
            self.worker.start()
            self.connection_button.setText("Отключиться")
        except Exception as exc:
            QMessageBox.critical(self, "Не удалось подключиться", str(exc))

    def on_worker_finished(self) -> None:
        self.connection_button.setText("Подключиться к LSL")

    def on_error(self, message: str) -> None:
        self.status_label.setText(f"Ошибка: {message}")

    def recalibrate(self) -> None:
        if self.worker is None or not self.worker.isRunning():
            self.status_label.setText("Сначала подключитесь к LSL.")
            return
        self.worker.recalibrate()

    def on_data(self, result: Any) -> None:
        self.latest_result = result
        right = result.detection.right
        left = result.detection.left
        state = (
            f"Калибровка: правая {'готова' if right.ready else 'идёт'}, "
            f"левая {'готова' if left.ready else 'идёт/отключена'} · "
            f"Сокращение: правая {'АКТИВНО' if right.active[-1] else 'нет'}, "
            f"левая {'АКТИВНО' if left.active[-1] else 'нет'}"
        )
        if not self.worker or not self.worker.isRunning():
            return
        if not self.status_label.text().startswith("Ошибка:"):
            self.status_label.setText(state)
        self._refresh_current_preview()

    def _refresh_current_preview(self, *_args: Any) -> None:
        if self.latest_result is None:
            return
        key = self.preview_tabs.tabText(self.preview_tabs.currentIndex())
        stage_key = next(
            (stage for stage, title in STAGE_TITLES.items() if title == key), "raw"
        )
        page = self.preview_pages[stage_key]
        if not page.enabled.isChecked():
            return
        hand = self.hand_select.currentData()
        data = self.latest_result.right if hand == "right" else self.latest_result.left
        values = np.asarray(data[stage_key])
        page.axes.clear()
        fs = self.latest_result.sampling_rate_hz
        x = np.arange(len(values), dtype=np.float64) / fs
        if stage_key == "detector":
            page.axes.plot(x, data["envelope"][:, 0], label="flexor envelope")
            page.axes.plot(x, data["threshold_high"][:, 0], "--", label="flexor onset")
            page.axes.plot(x, data["threshold_low"][:, 0], ":", label="flexor offset")
            page.axes.plot(x, data["envelope"][:, 1], label="extensor envelope")
            page.axes.plot(x, data["threshold_high"][:, 1], "--", label="extensor onset")
            page.axes.plot(x, data["threshold_low"][:, 1], ":", label="extensor offset")
            page.axes.set_ylabel("Энергия, В²")
        else:
            page.axes.plot(x, values[:, 0], label="flexor")
            page.axes.plot(x, values[:, 1], label="extensor")
            page.axes.set_ylabel({
                "raw": "В", "common_mode": "В", "filtered": "В",
                "tkeo": "В²", "rectified": "В²", "envelope": "В²",
            }.get(stage_key, "Значение"))
        page.axes.set_xlabel("Время внутри блока, с")
        page.axes.set_title(STAGE_TITLES[stage_key])
        page.axes.grid(True, alpha=0.25)
        page.axes.legend(loc="upper right")
        page.canvas.draw_idle()

    def closeEvent(self, event: Any) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
        event.accept()


def main() -> None:
    parser = argparse.ArgumentParser(description="Live LSL EMG pipeline laboratory")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    app = QApplication(sys.argv)
    try:
        window = PipelineLabWindow(args.root.resolve())
    except Exception as exc:
        QMessageBox.critical(None, "Ошибка запуска EMG Pipeline Lab", str(exc))
        raise SystemExit(1)
    window.show()
    raise SystemExit(app.exec_())


if __name__ == "__main__":
    main()
