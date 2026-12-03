import configparser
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

SpeedPipelinePanel {
    id: panel
    Timer {
        running: true
        interval: 1
        onTriggered: {
            const expected = Qt.resolvedUrl("../../../Speed/config/pipeline_settings.ini")
            if (panel.settingsFileUrl.toString() !== expected.toString()) {
                console.error("Unexpected settings location:", panel.settingsFileUrl)
                Qt.exit(1)
                return
            }
            for (const child of panel.data) {
                if (typeof child.recalibrate === "function") {
                    child.loadSettings()
                    child.recalibrate()
                    Qt.exit(0)
                    return
                }
            }
            console.error("SPEED settings window not found")
            Qt.exit(1)
        }
    }
}
"""


class PanelSettingsPathTests(unittest.TestCase):
    def test_panel_reads_and_updates_the_project_ini(self):
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        qml = shutil.which("qml6") or shutil.which("qml")
        if not qml:
            self.skipTest("Qt 6 QML runtime is required")
        version = subprocess.run([qml, "--version"], env=env, capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=10)
        if version.returncode or not re.search(r"\b6\.\d+", version.stdout + version.stderr):
            self.skipTest("Qt 6 QML runtime is required")

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "Сборка SPEED #1 %23"
            panel = project / PANEL
            panel.parent.mkdir(parents=True)
            shutil.copyfile(Path(__file__).resolve().parents[2] / PANEL, panel)
            ini = project / INI
            ini.parent.mkdir(parents=True)
            ini.write_text("[pipeline]\nright_flexor=77\nright_extensor=80\n"
                           "output_stage=raw\nrecalibrate_counter=6\n", encoding="utf-8")
            probe = panel.with_name("Probe.qml")
            probe.write_text(PROBE, encoding="utf-8")

            result = subprocess.run([qml, str(probe)], cwd=directory, env=env, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            saved = configparser.ConfigParser()
            saved.read(ini, encoding="utf-8")
            self.assertEqual(saved["pipeline"]["right_flexor"], "77")
            self.assertEqual(saved["pipeline"]["right_extensor"], "80")
            self.assertEqual(saved["pipeline"]["output_stage"], "raw")
            self.assertEqual(saved["pipeline"]["recalibrate_counter"], "7")
