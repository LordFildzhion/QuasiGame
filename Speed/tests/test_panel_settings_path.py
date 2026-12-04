import configparser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


PANEL = Path("Resonance/bin/Resonance/SpeedPipelinePanel.qml")
INI = Path("Speed/config/pipeline_settings.ini")
PROBE = """
import QtQuick
import QtCore

Item {
    id: host
    readonly property url ini: Qt.resolvedUrl("../../../Speed/config/pipeline_settings.ini")
    readonly property url jsonConfig: Qt.resolvedUrl("../../../Speed/config/pipeline_config.json")
    Settings { id: editor; location: host.ini; category: "pipeline" }

    Component {
        id: factory
        SpeedPipelinePanel {
            readConfigFile: function(url) {
                if (Qt.url(url).toString() !== host.jsonConfig.toString())
                    return { ok: false, error: "Unexpected JSON location: " + url }
                return { ok: true, serialized: BASE_CONFIG }
            }
        }
    }

    Timer {
        running: true
        interval: 1
        onTriggered: {
            try {
                const panel = factory.createObject(host)
                if (!panel || panel.settingsFileUrl.toString() !== host.ini.toString())
                    throw new Error("Incorrect project INI location")
                const dialog = Array.from(panel.data).find(child => typeof child.recalibrate === "function")
                if (!dialog || dialog.visible)
                    throw new Error("Expected a hidden settings window at startup")
                TEST_ACTION
                Qt.exit(0)
            } catch (error) {
                console.error(error)
                Qt.exit(1)
            }
        }
    }
}
"""


class PanelSettingsPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        cls.qml = shutil.which("qml6") or shutil.which("qml")
        if not cls.qml:
            raise unittest.SkipTest("Qt 6 QML runtime is required")
        version = subprocess.run([cls.qml, "--version"], env=cls.env, capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=10)
        if version.returncode or not re.search(r"\b6\.\d+", version.stdout + version.stderr):
            raise unittest.SkipTest("Qt 6 QML runtime is required")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cwd = Path(temporary.name)
        project = self.cwd / "Сборка SPEED #1 %23"
        panel = project / PANEL
        panel.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[2] / PANEL, panel)
        # The native Resonance plugin exports these names in the panel's QML scope.
        for name in ("String", "Boolean"):
            panel.with_name(name + ".qml").write_text("import QtQml\nQtObject {}\n", encoding="utf-8")
        self.probe = panel.with_name("Probe.qml")
        self.ini = project / INI
        self.ini.parent.mkdir(parents=True)
        self.ini.write_text("[pipeline]\nright_flexor=77\noutput_stage=filtered\n"
                            "filter_low_hz=33\ncommon_mode_enabled=off\nrecalibrate_counter=6\n",
                            encoding="utf-8")
        self.base = json.dumps({
            "source": {"input_units": "uV"},
            "hands": {"right": {"flexor": 17, "extensor": 80}},
            "stages": {"common_mode": {"enabled": True, "algorithm": "nlms"},
                       "filtering": {"low_hz": 25},
                       "envelope": {"cutoff_hz": 9, "rectification": "absolute"}},
        })

    def run_probe(self, action):
        self.probe.write_text(PROBE.replace("BASE_CONFIG", json.dumps(self.base))
                              .replace("TEST_ACTION", action), encoding="utf-8")
        result = subprocess.run([self.qml, str(self.probe)], cwd=self.cwd, env=self.env,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=20)
        log = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, log)
        return log

    def test_startup_loads_before_opening_and_does_not_write(self):
        original = self.ini.read_bytes()
        log = self.run_probe('if (!dialog.settingsLoaded) throw new Error("Startup load failed")')
        self.assertIn("77/80", log)
        self.assertIn("filtered", log)
        self.assertEqual(self.ini.read_bytes(), original)

    def test_reopening_uses_current_ini_and_preserves_json_defaults_on_save(self):
        log = self.run_probe("""
            dialog.show()
            dialog.hide()
            editor.setValue("right_extensor", 82)
            editor.sync()
            dialog.show()
            dialog.recalibrate()
        """)
        self.assertIn("77/82", log)
        saved = configparser.ConfigParser()
        saved.read(self.ini, encoding="utf-8")
        for key, expected in {
            "right_flexor": "77", "right_extensor": "82", "output_stage": "filtered",
            "input_units": "uV", "common_mode_enabled": "false", "common_mode_algorithm": "nlms",
            "filter_low_hz": "33", "envelope_cutoff_hz": "9", "rectification": "absolute",
            "recalibrate_counter": "7",
        }.items():
            with self.subTest(key=key):
                self.assertEqual(saved["pipeline"][key], expected)

    def test_failed_startup_load_preserves_ini(self):
        original = self.ini.read_bytes()
        self.base = "{"
        log = self.run_probe("""
            if (dialog.settingsLoaded || dialog.saveSettings())
                throw new Error("An incomplete load allowed a save")
            dialog.recalibrate()
            dialog.recalibrateGame()
        """)
        self.assertIn("Не удалось загрузить настройки SPEED", log)
        self.assertEqual(self.ini.read_bytes(), original)
