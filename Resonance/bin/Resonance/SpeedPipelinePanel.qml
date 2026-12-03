import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtCore
import QtQuick.Window

Item {
    id: root
    implicitWidth: 250
    implicitHeight: 44
    signal previewRequested(int viewerIndex, string streamName)
    // quickStimulus.bat launches the executable by absolute path. Use argv[0]
    // to derive the project settings path instead of relying on QML's qrc URL
    // or on the process working directory.
    readonly property url settingsFileUrl: {
        const args = Qt.application.arguments
        // Normalize visually identical Cyrillic "С" and whitespace after the Windows drive colon.
        let executablePath = String(args.length > 0 ? args[0] : "").trim().replace(/\\/g, "/")
        executablePath = executablePath.replace(/^([A-Za-z\u0421\u0441]):\s*\//, function(match, drive) {
            const normalizedDrive = (drive === "\u0421" || drive === "\u0441") ? "C" : drive
            return normalizedDrive + ":/"
        })
        const separator = executablePath.lastIndexOf("/")
        if (separator < 0 || !/^[A-Za-z]:\//.test(executablePath))
            return ""
            return ""
        const executableDirectory = executablePath.substring(0, separator)
        return "file:///" + encodeURI(
            executableDirectory + "/../../Speed/config/pipeline_settings.ini")
    }

    ToolButton {
        anchors.fill: parent
        text: "⚙  Настройки обработки ЭМГ (SPEED)…"
        onClicked: {
            settingsWindow.show()
            settingsWindow.raise()
            settingsWindow.requestActivate()
        }
    }

    Window {
        id: settingsWindow
        title: "SPEED — обработка ЭМГ"
        width: 680
        height: 900
        minimumWidth: 560
        minimumHeight: 620
        visible: false
        modality: Qt.NonModal
        flags: Qt.Window
        onVisibleChanged: {
            if (visible)
                Qt.callLater(loadSettings)
        }

    Settings {
        id: settings
        location: root.settingsFileUrl
        category: "pipeline"
    }

    function settingBool(key, defaultValue) {
        const value = settings.value(key, defaultValue)
        if (typeof value === "boolean")
            return value
        if (typeof value === "number")
            return value !== 0
        const normalized = String(value).trim().toLowerCase()
        if (["1", "true", "yes", "on"].indexOf(normalized) !== -1)
            return true
        if (["0", "false", "no", "off", ""].indexOf(normalized) !== -1)
            return false
        return Boolean(defaultValue)
    }

    function loadSettings() {
        if (root.settingsFileUrl.toString() === "") {
            statusLabel.text = "Не удалось определить абсолютный путь к pipeline_settings.ini. Аргументы запуска: "
                    + Qt.application.arguments.join(" ")
            console.error("SPEED panel: quickStimulus executable path is missing from argv[0]")
            return
        }
        // Refresh QSettings from the exact file used by the Python adapter.
        settings.sync()
        console.log("SPEED panel: absolute settings location =", settings.location.toString())
        const stages = ["raw", "common_mode", "filtered", "tkeo", "rectified", "envelope", "detector", "hand_strength"]
        const selectedStage = String(settings.value("output_stage", "envelope"))
        outputStage.currentIndex = Math.max(0, stages.indexOf(selectedStage))

        rightFlexor.text = String(settings.value("right_flexor", "65"))
        rightExtensor.text = String(settings.value("right_extensor", "66"))
        leftFlexor.text = String(settings.value("left_flexor", "0"))
        leftExtensor.text = String(settings.value("left_extensor", "0"))
        inputUnits.currentIndex = Math.max(0, ["V", "mV", "uV"].indexOf(
            String(settings.value("input_units", "V"))))

        commonModeEnabled.checked = settingBool("common_mode_enabled", false)
        commonModeAlgorithm.currentIndex = Math.max(0, ["car", "nlms"].indexOf(
            String(settings.value("common_mode_algorithm", "car"))))
        commonModeCarStrength.text = String(settings.value("common_mode_car_strength", "0.5"))
        filteringEnabled.checked = settingBool("filtering_enabled", true)
        filterLowHz.text = String(settings.value("filter_low_hz", "20"))
        filterHighHz.text = String(settings.value("filter_high_hz", "200"))
        notchHz.text = String(settings.value("notch_hz", "50"))
        notchQ.text = String(settings.value("notch_q", "30"))
        filterOrder.text = String(settings.value("filter_order", "4"))

        tkeoEnabled.checked = settingBool("tkeo_enabled", true)
        envelopeEnabled.checked = settingBool("envelope_enabled", true)
        envelopeCutoffHz.text = String(settings.value("envelope_cutoff_hz", "5"))
        envelopeOrder.text = String(settings.value("envelope_order", "2"))
        rectification.currentIndex = Math.max(0, ["positive", "absolute"].indexOf(
            String(settings.value("rectification", "positive"))))

        detectorEnabled.checked = settingBool("detector_enabled", true)
        baselineSeconds.text = String(settings.value("baseline_seconds", "1"))
        onsetSigma.text = String(settings.value("onset_sigma", "4"))
        offsetSigma.text = String(settings.value("offset_sigma", "2"))
        minThresholdV2.text = String(settings.value("min_threshold_v2", "1e-12"))
        minOnMs.text = String(settings.value("min_on_ms", "25"))
        minOffMs.text = String(settings.value("min_off_ms", "60"))
        refractoryMs.text = String(settings.value("refractory_ms", "100"))

        const loadedRightFlexor = String(settings.value("right_flexor", "<missing>"))
        const loadedRightExtensor = String(settings.value("right_extensor", "<missing>"))
        const loadedStage = String(settings.value("output_stage", "<missing>"))
        statusLabel.text = "Прочитано из " + settings.location.toString()
                + " | правая рука: " + loadedRightFlexor + "/" + loadedRightExtensor
                + " | выход: " + loadedStage
        console.log("SPEED panel: loaded values right =", loadedRightFlexor, loadedRightExtensor,
                    "output_stage =", loadedStage)
    }

    function saveSettings() {
        const channelFields = [rightFlexor, rightExtensor, leftFlexor, leftExtensor]
        const channelValues = []
        for (let i = 0; i < channelFields.length; ++i) {
            const raw = channelFields[i].text.trim()
            const value = Number(raw)
            if (raw === "" || !Number.isInteger(value) || value < 0) {
                statusLabel.text = "Не сохранено: номера каналов должны быть целыми числами от 0. Ноль отключает руку."
                return false
            }
            channelValues.push(value)
        }

        const [rf, re, lf, le] = channelValues
        if ((rf === 0) !== (re === 0) || (lf === 0) !== (le === 0)) {
            statusLabel.text = "Не сохранено: для каждой руки укажи оба канала или поставь 0 в оба поля."
            return false
        }
        const activeChannels = channelValues.filter(value => value > 0)
        if (new Set(activeChannels).size !== activeChannels.length) {
            statusLabel.text = "Не сохранено: один входной канал нельзя назначить двум датчикам."
            return false
        }

        const numericFields = [
            filterLowHz, filterHighHz, notchHz, notchQ, filterOrder,
            commonModeCarStrength, envelopeCutoffHz, envelopeOrder, baselineSeconds, onsetSigma,
            offsetSigma, minThresholdV2, minOnMs, minOffMs, refractoryMs
        ]
        for (let i = 0; i < numericFields.length; ++i) {
            const raw = numericFields[i].text.trim()
            const value = Number(raw)
            if (raw === "" || !isFinite(value)) {
                statusLabel.text = "Не сохранено: проверь числовые параметры обработки."
                return false
            }
        }

        settings.setValue("output_stage", outputStage.currentValue)
        settings.setValue("right_flexor", Number(rightFlexor.text))
        settings.setValue("right_extensor", Number(rightExtensor.text))
        settings.setValue("left_flexor", Number(leftFlexor.text))
        settings.setValue("left_extensor", Number(leftExtensor.text))
        settings.setValue("input_units", inputUnits.currentText)

        const carStrength = Number(commonModeCarStrength.text)
        if (carStrength < 0 || carStrength > 1) {
            statusLabel.text = "Не сохранено: сила CAR должна быть в диапазоне от 0 до 1."
            return false
        }
        settings.setValue("common_mode_enabled", commonModeEnabled.checked)
        settings.setValue("common_mode_algorithm", commonModeAlgorithm.currentValue)
        settings.setValue("common_mode_car_strength", carStrength)
        settings.setValue("filtering_enabled", filteringEnabled.checked)
        settings.setValue("filter_low_hz", Number(filterLowHz.text))
        settings.setValue("filter_high_hz", Number(filterHighHz.text))
        settings.setValue("notch_hz", Number(notchHz.text))
        settings.setValue("notch_q", Number(notchQ.text))
        settings.setValue("filter_order", Number(filterOrder.text))

        settings.setValue("tkeo_enabled", tkeoEnabled.checked)
        settings.setValue("envelope_enabled", envelopeEnabled.checked)
        settings.setValue("envelope_cutoff_hz", Number(envelopeCutoffHz.text))
        settings.setValue("envelope_order", Number(envelopeOrder.text))
        settings.setValue("rectification", rectification.currentText)

        settings.setValue("detector_enabled", detectorEnabled.checked)
        settings.setValue("baseline_seconds", Number(baselineSeconds.text))
        settings.setValue("onset_sigma", Number(onsetSigma.text))
        settings.setValue("offset_sigma", Number(offsetSigma.text))
        settings.setValue("min_threshold_v2", Number(minThresholdV2.text))
        settings.setValue("min_on_ms", Number(minOnMs.text))
        settings.setValue("min_off_ms", Number(minOffMs.text))
        settings.setValue("refractory_ms", Number(refractoryMs.text))
        settings.sync()

        // Read every written setting back from disk. This catches a wrong
        // location/category instead of reporting success after writing elsewhere.
        const expectedSettings = [
            ["right_flexor", rf, "number"],
            ["right_extensor", re, "number"],
            ["left_flexor", lf, "number"],
            ["left_extensor", le, "number"],
            ["input_units", inputUnits.currentText, "string"],
            ["output_stage", outputStage.currentValue, "string"],
            ["common_mode_enabled", commonModeEnabled.checked, "boolean"],
            ["common_mode_algorithm", commonModeAlgorithm.currentValue, "string"],
            ["common_mode_car_strength", carStrength, "number"],
            ["filtering_enabled", filteringEnabled.checked, "boolean"],
            ["filter_low_hz", Number(filterLowHz.text), "number"],
            ["filter_high_hz", Number(filterHighHz.text), "number"],
            ["notch_hz", Number(notchHz.text), "number"],
            ["notch_q", Number(notchQ.text), "number"],
            ["filter_order", Number(filterOrder.text), "number"],
            ["tkeo_enabled", tkeoEnabled.checked, "boolean"],
            ["envelope_enabled", envelopeEnabled.checked, "boolean"],
            ["envelope_cutoff_hz", Number(envelopeCutoffHz.text), "number"],
            ["envelope_order", Number(envelopeOrder.text), "number"],
            ["rectification", rectification.currentText, "string"],
            ["detector_enabled", detectorEnabled.checked, "boolean"],
            ["baseline_seconds", Number(baselineSeconds.text), "number"],
            ["onset_sigma", Number(onsetSigma.text), "number"],
            ["offset_sigma", Number(offsetSigma.text), "number"],
            ["min_threshold_v2", Number(minThresholdV2.text), "number"],
            ["min_on_ms", Number(minOnMs.text), "number"],
            ["min_off_ms", Number(minOffMs.text), "number"],
            ["refractory_ms", Number(refractoryMs.text), "number"]
        ]
        for (let i = 0; i < expectedSettings.length; ++i) {
            const item = expectedSettings[i]
            let actual
            if (item[2] === "boolean")
                actual = settingBool(item[0], !item[1])
            else if (item[2] === "number")
                actual = Number(settings.value(item[0], NaN))
            else
                actual = String(settings.value(item[0], "__missing__"))
            if (actual !== item[1]) {
                statusLabel.text = "Ошибка проверки записи параметра " + item[0]
                        + " в " + settings.location.toString() + ". Настройки не подтверждены."
                console.error("SPEED panel: settings read-back mismatch", item[0],
                              "expected =", item[1], "actual =", actual)
                return false
            }
        }
        statusLabel.text = "Сохранено и проверено: " + settings.location.toString()
                + ". SPEED применит изменения автоматически на следующем блоке данных."
        return true
    }

    function recalibrateGame() {
        if (!saveSettings())
            return
        const current = Number(settings.value("game_recalibrate_counter", 0))
        settings.setValue("game_recalibrate_counter", current + 1)
        settings.sync()
        statusLabel.text = "Калибровка силы игры сброшена. После калибровки покоя выполни по 3 сильных сокращения каждой подключённой рукой."
    }

    function recalibrate() {
        if (!saveSettings())
            return
        const current = Number(settings.value("recalibrate_counter", 0))
        settings.setValue("recalibrate_counter", current + 1)
        settings.sync()
        statusLabel.text = "Запрошен перезапуск калибровки покоя детектора."
    }

    Component.onCompleted: Qt.callLater(loadSettings)

    ScrollView {
        id: scroll
        anchors.fill: parent
        anchors.margins: 12
        clip: true

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 7

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: "Активный файл настроек: Speed/config/pipeline_settings.ini. Измени параметры и нажми «Сохранить настройки». SPEED подхватит сохранённые значения автоматически на следующем блоке данных."
                ToolTip.visible: hovered
                ToolTip.text: "pipeline_config.json содержит базовые значения по умолчанию. Рабочие значения, которые меняет эта панель, хранятся только в pipeline_settings.ini."
            }

            GroupBox {
                title: "Входные каналы"
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 3
                    Label { text: "Рука" }
                    Label { text: "Сгибатель" }
                    Label { text: "Разгибатель" }
                    Label { text: "Правая" }
                    TextField {
                        id: rightFlexor
                        text: "65"
                        selectByMouse: true
                        Layout.fillWidth: true
                        Layout.minimumWidth: 72
                        ToolTip.visible: hovered
                        ToolTip.text: "Номер входного канала сгибателя правой руки. Нумерация с 1; 0 отключает руку только вместе с парным каналом."
                    }
                    TextField {
                        id: rightExtensor
                        text: "66"
                        selectByMouse: true
                        Layout.fillWidth: true
                        Layout.minimumWidth: 72
                        ToolTip.visible: hovered
                        ToolTip.text: "Номер входного канала разгибателя правой руки. Нумерация с 1; 0 отключает руку только вместе с парным каналом."
                    }
                    Label { text: "Левая" }
                    TextField {
                        id: leftFlexor
                        text: "0"
                        selectByMouse: true
                        Layout.fillWidth: true
                        Layout.minimumWidth: 72
                        ToolTip.visible: hovered
                        ToolTip.text: "Номер входного канала сгибателя левой руки. Нумерация с 1; 0 отключает левую руку, если разгибатель тоже равен 0."
                    }
                    TextField {
                        id: leftExtensor
                        text: "0"
                        selectByMouse: true
                        Layout.fillWidth: true
                        Layout.minimumWidth: 72
                        ToolTip.visible: hovered
                        ToolTip.text: "Номер входного канала разгибателя левой руки. Нумерация с 1; 0 отключает левую руку, если сгибатель тоже равен 0."
                    }
                    Label { text: "Единицы" }
                    ComboBox {
                        id: inputUnits
                        model: ["V", "mV", "uV"]
                        Layout.columnSpan: 2
                        ToolTip.visible: hovered
                        ToolTip.text: "Единицы амплитуды входного потока. SPEED переводит значения в вольты перед обработкой."
                    }
                }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: "Частота дискретизации берётся из подключённого потока Resonance автоматически."
                    }
                }
            }

            GroupBox {
                title: "Этапы"
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    CheckBox {
                        id: commonModeEnabled
                        text: "Подавление общей составляющей"
                        ToolTip.visible: hovered
                        ToolTip.text: "Включает выбранный ниже алгоритм подавления общей составляющей отдельно для каждой руки."
                    }
                    Label { text: "Алгоритм подавления" }
                    ComboBox {
                        id: commonModeAlgorithm
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: "CAR — среднее двух каналов", value: "car" },
                            { label: "NLMS — адаптивный фильтр", value: "nlms" }
                        ]
                        ToolTip.visible: hovered
                        ToolTip.text: "CAR вычитает общую синфазную часть двух электродов. NLMS использует соседний канал как адаптивную опору."
                    }
                    Label { text: "Сила CAR (0–1)" }
                    TextField {
                        id: commonModeCarStrength
                        text: "0.5"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Доля среднего сигнала, вычитаемая из каждого канала. 0 — без вычитания; 1 — полное вычитание среднего. Используется только CAR."
                    }
                    CheckBox {
                        id: filteringEnabled
                        text: "Фильтрация"
                        ToolTip.visible: hovered
                        ToolTip.text: "Включает или обходит Butterworth band-pass и опциональный Notch-фильтр."
                    }
                    CheckBox {
                        id: tkeoEnabled
                        text: "TKEO"
                        ToolTip.visible: hovered
                        ToolTip.text: "Включает потоковый оператор Тигера—Кайзера. При отключении детектор сокращения автоматически отключается."
                    }
                    CheckBox {
                        id: envelopeEnabled
                        text: "Выпрямление и огибающая"
                        ToolTip.visible: hovered
                        ToolTip.text: "Включает выпрямление TKEO и низкочастотное сглаживание энергетической огибающей."
                    }
                    CheckBox {
                        id: detectorEnabled
                        text: "Детектор сокращения"
                        ToolTip.visible: hovered
                        ToolTip.text: "Включает адаптивный двухпороговый детектор. Для калибровки нужен спокойный участок без сокращения мышц."
                    }
                }
            }

            GroupBox {
                title: "Параметры фильтра"
                Layout.fillWidth: true
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    Label { text: "Нижняя частота, Гц" }
                    TextField {
                        id: filterLowHz
                        text: "20"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Нижняя граница Butterworth band-pass. Должна быть положительной и ниже верхней границы."
                    }
                    Label { text: "Верхняя частота, Гц" }
                    TextField {
                        id: filterHighHz
                        text: "200"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Верхняя граница Butterworth band-pass. Должна быть выше нижней границы и ниже частоты Найквиста."
                    }
                    Label { text: "Notch, Гц (0 = выкл.)" }
                    TextField {
                        id: notchHz
                        text: "50"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Частота режекторного фильтра. 0 отключает Notch; иначе частота должна быть ниже Найквиста."
                    }
                    Label { text: "Notch Q" }
                    TextField {
                        id: notchQ
                        text: "30"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Добротность режекторного фильтра. Чем выше Q, тем уже полоса подавления."
                    }
                    Label { text: "Порядок фильтра" }
                    TextField {
                        id: filterOrder
                        text: "4"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Порядок Butterworth band-pass, целое число от 1 до 10."
                    }
                }
            }

            GroupBox {
                title: "Параметры огибающей"
                Layout.fillWidth: true
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    Label { text: "Срез НЧ, Гц" }
                    TextField {
                        id: envelopeCutoffHz
                        text: "5"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Частота среза низкочастотного фильтра огибающей. Должна быть между 0 и Найквистом."
                    }
                    Label { text: "Порядок фильтра" }
                    TextField {
                        id: envelopeOrder
                        text: "2"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Порядок Butterworth low-pass для огибающей, целое число от 1 до 10."
                    }
                    Label { text: "Выпрямление" }
                    ComboBox {
                        id: rectification
                        model: ["positive", "absolute"]
                        ToolTip.visible: hovered
                        ToolTip.text: "positive обрезает отрицательные оценки TKEO до нуля; absolute берёт модуль."
                    }
                }
            }

            GroupBox {
                title: "Параметры детектора"
                Layout.fillWidth: true
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    Label { text: "Калибровка покоя, с" }
                    TextField {
                        id: baselineSeconds
                        text: "1"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Длительность начального участка покоя для оценки медианы и MAD. Во время этого участка мышцы должны быть расслаблены."
                    }
                    Label { text: "Порог включения, σ" }
                    TextField {
                        id: onsetSigma
                        text: "4"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Множитель робастного шума для верхнего порога включения."
                    }
                    Label { text: "Порог выключения, σ" }
                    TextField {
                        id: offsetSigma
                        text: "2"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Множитель робастного шума для нижнего порога выключения; должен быть меньше onset sigma."
                    }
                    Label { text: "Минимальный порог, В²" }
                    TextField {
                        id: minThresholdV2
                        text: "1e-12"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Нижняя граница порогов в единицах V², защищает от нулевой оценки шума."
                    }
                    Label { text: "Подтверждение включения, мс" }
                    TextField {
                        id: minOnMs
                        text: "25"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Минимальная длительность превышения верхнего порога для регистрации начала сокращения."
                    }
                    Label { text: "Подтверждение выключения, мс" }
                    TextField {
                        id: minOffMs
                        text: "60"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Минимальная длительность ниже нижнего порога для завершения сокращения."
                    }
                    Label { text: "Refractory, мс" }
                    TextField {
                        id: refractoryMs
                        text: "100"
                        Layout.fillWidth: true
                        ToolTip.visible: hovered
                        ToolTip.text: "Период после выключения, в течение которого новый onset не регистрируется."
                    }
                }
            }

            GroupBox {
                title: "Подключение к игре"
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: "SPEED отправляет в игру одно UDP-событие после завершения каждого сокращения (127.0.0.1:8765). При каждом запуске SPEED выполни 3 сильных привычных сокращения каждой подключённой рукой. Эти повторы используются только для калибровки и не отправляются в игру. Следующие сокращения нормализуются относительно максимума калибровочных повторов в диапазон 0–1."
                    }
                    Button {
                        text: "Перекалибровать силу для игры"
                        onClicked: settingsWindow.recalibrateGame()
                    }
                }
            }

            GroupBox {
                title: "Единственный выход SPEED"
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: "В SPEED публикуется один поток SPEED_signal. Для «Сила руки» выводится максимум огибающей активного сгибателя/разгибателя, пропущенный через триггер детектора; значение дублируется в двух слотах руки. Единицы — В²."
                    }
                    Label { text: "Этап на выходе" }
                    ComboBox {
                        id: outputStage
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: "Исходный сигнал", value: "raw" },
                            { label: "Общий компонент (bypass)", value: "common_mode" },
                            { label: "После фильтра", value: "filtered" },
                            { label: "TKEO", value: "tkeo" },
                            { label: "Выпрямленный TKEO", value: "rectified" },
                            { label: "Огибающая", value: "envelope" },
                            { label: "Детектор (0/1)", value: "detector" },
                            { label: "Сила руки (огибающая, В²)", value: "hand_strength" }
                        ]
                        ToolTip.visible: hovered
                        ToolTip.text: "Выбери, какой этап обработки будет передаваться через единственный выход SPEED_signal. Смена этапа не создаёт новый поток."
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Button {
                            text: "Открыть SPEED_signal в графике 1"
                            onClicked: root.previewRequested(1, "SPEED_signal")
                        }
                        Button {
                            text: "Открыть SPEED_signal в графике 2"
                            onClicked: root.previewRequested(2, "SPEED_signal")
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Button {
                    text: "Сохранить настройки"
                    onClicked: settingsWindow.saveSettings()
                }
                Button {
                    text: "Перекалибровать детектор"
                    onClicked: settingsWindow.recalibrate()
                }
            }

            Label {
                id: statusLabel
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: "Ожидание чтения Speed/config/pipeline_settings.ini…"
            }
        }
    }
    }
}
