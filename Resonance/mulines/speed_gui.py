from __future__ import annotations

import argparse
import json
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk


class SpeedControlWindow:
    def __init__(self, root: tk.Tk, project_root: Path) -> None:
        self.root = root
        self.project_root = project_root
        self.config_path = project_root / "params" / "speed_configurator.json"
        self.control_path = project_root / "params" / "speed_runtime_control.json"
        self.status_path = project_root / "params" / "speed_runtime_status.json"
        self.root.title("SPEED — EMG realtime control")
        self.root.geometry("520x620")
        self.root.minsize(480, 560)

        with self.config_path.open("r", encoding="utf-8-sig") as file:
            config = json.load(file)
        filt = config.get("filter", {})
        channels = config.get("channels", {})
        self.vars: dict[str, tk.Variable] = {
            "low_hz": tk.StringVar(value=str(filt.get("low_hz", 20))),
            "high_hz": tk.StringVar(value=str(filt.get("high_hz", 200))),
            "notch_hz": tk.StringVar(value=str(filt.get("notch_hz", 50))),
            "notch_q": tk.StringVar(value=str(filt.get("notch_q", 30))),
            "order": tk.StringVar(value=str(filt.get("order", 4))),
            "rms_window_ms": tk.StringVar(value=str(filt.get("rms_window_ms", 20))),
            "attack_ms": tk.StringVar(value=str(filt.get("attack_ms", 8))),
            "release_ms": tk.StringVar(value=str(filt.get("release_ms", 25))),
            "tkeo_enabled": tk.BooleanVar(value=bool(filt.get("tkeo_enabled", False))),
            "left_wrist_channel": tk.StringVar(value=str(channels.get("left_wrist_channel", 0))),
            "right_wrist_channel": tk.StringVar(value=str(channels.get("right_wrist_channel", 0))),
            "display_mode": tk.StringVar(value="filtered"),
        }
        self.recalibration = 0
        self._build()
        self.apply_settings(show_message=False)
        self.root.after(250, self.refresh_status)

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Фильтр и TKEO", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Параметры применяются к работающему обработчику без перезапуска SPEED.",
            wraplength=470,
        ).pack(anchor="w", pady=(2, 10))

        filters = ttk.LabelFrame(outer, text="Полосовой фильтр / огибающая", padding=10)
        filters.pack(fill="x")
        fields = [
            ("low_hz", "Нижняя частота, Гц"),
            ("high_hz", "Верхняя частота, Гц"),
            ("notch_hz", "Notch, Гц (0 = выкл.)"),
            ("notch_q", "Notch Q"),
            ("order", "Порядок"),
            ("rms_window_ms", "Окно энергии, мс"),
            ("attack_ms", "Attack, мс"),
            ("release_ms", "Release, мс"),
        ]
        for row, (key, label) in enumerate(fields):
            ttk.Label(filters, text=label).grid(row=row // 2, column=(row % 2) * 2, sticky="w", padx=(0, 6), pady=4)
            ttk.Entry(filters, textvariable=self.vars[key], width=9).grid(row=row // 2, column=(row % 2) * 2 + 1, sticky="w", padx=(0, 12), pady=4)
        ttk.Checkbutton(filters, text="Включить TKEO", variable=self.vars["tkeo_enabled"]).grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(8, 2)
        )

        sensors = ttk.LabelFrame(outer, text="Каналы датчиков на запястье (нумерация с 1, 0 = не задан)", padding=10)
        sensors.pack(fill="x", pady=10)
        for row, (key, label) in enumerate((
            ("left_wrist_channel", "Левая рука"),
            ("right_wrist_channel", "Правая рука"),
        )):
            ttk.Label(sensors, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(sensors, textvariable=self.vars[key], width=10).grid(row=row, column=1, sticky="w", padx=8)

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(2, 8))
        ttk.Button(actions, text="Применить в realtime", command=self.apply_settings).pack(side="left")
        ttk.Button(actions, text="Перекалибровать детектор", command=self.recalibrate).pack(side="left", padx=8)

        display = ttk.LabelFrame(outer, text="Монитор сигнала", padding=10)
        display.pack(fill="both", expand=True)
        ttk.Label(display, text="Показывать:").pack(anchor="w")
        mode = ttk.Frame(display)
        mode.pack(anchor="w", pady=4)
        ttk.Radiobutton(mode, text="Отфильтрованная огибающая / TKEO", variable=self.vars["display_mode"], value="filtered").pack(side="left")
        ttk.Radiobutton(mode, text="Входной сигнал", variable=self.vars["display_mode"], value="raw").pack(side="left", padx=8)
        self.readout = ttk.Label(display, text="Ожидание данных SPEED…", font=("Consolas", 11))
        self.readout.pack(anchor="w", pady=12)
        self.status = ttk.Label(outer, text="Изменения ещё не применены", foreground="#555")
        self.status.pack(anchor="w", pady=(8, 0))
        ttk.Label(
            outer,
            text="Примечание: TKEO усиливает локальную энергию EMG, но сам по себе не гарантирует удаление сердечного артефакта. Сравнивайте сигнал с выключенным/включённым TKEO на записи.",
            wraplength=475,
        ).pack(anchor="w", pady=(8, 0))

    def _number(self, key: str, cast=float):
        try:
            return cast(self.vars[key].get())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Некорректное значение поля {key}") from exc

    def _write_control(self, payload: dict) -> None:
        temporary = self.control_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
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
                    "tkeo_enabled": bool(self.vars["tkeo_enabled"].get()),
                },
                "channels": {
                    "left_wrist_channel": self._number("left_wrist_channel", int),
                    "right_wrist_channel": self._number("right_wrist_channel", int),
                },
                "recalibrate": self.recalibration,
                "display_mode": self.vars["display_mode"].get(),
            }
            self._write_control(payload)
            self.status.configure(text="Настройки отправлены в обработчик; ожидание подтверждения…")
            if show_message:
                self.status.configure(text="Настройки применены (если SPEED запущен).")
        except (ValueError, OSError) as exc:
            messagebox.showerror("Ошибка настроек", str(exc), parent=self.root)

    def recalibrate(self) -> None:
        self.recalibration += 1
        self.apply_settings(show_message=False)
        self.status.configure(text="Запрошен сброс тихой калибровки детектора.")

    def refresh_status(self) -> None:
        try:
            with self.status_path.open("r", encoding="utf-8") as file:
                status = json.load(file)
            if self.vars["display_mode"].get() == "raw":
                left, right = status["left_raw"], status["right_raw"]
                label = "Вход (V)"
            else:
                left, right = status["left_filtered"], status["right_filtered"]
                label = "Огибающая (V)"
            self.readout.configure(
                text=(f"{label}\nЛевый канал:  {left:+.6e}\nПравый канал: {right:+.6e}\n"
                      f"TKEO: {'ON' if status['tkeo_enabled'] else 'OFF'}\n"
                      f"Запястье L/R: {status['left_wrist_channel']} / {status['right_wrist_channel']}\n"
                      f"Запястье raw: {status.get('left_wrist_raw', 0.0):+.3e} / {status.get('right_wrist_raw', 0.0):+.3e} V")
            )
        except (OSError, ValueError, KeyError):
            pass
        self.root.after(250, self.refresh_status)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = tk.Tk()
    SpeedControlWindow(root, args.root.resolve())
    root.mainloop()


if __name__ == "__main__":
    main()
