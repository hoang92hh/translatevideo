from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPen, QPixmap, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..batch_project import BatchProject, BatchProjectService, InputVideo
from ..config.step_defaults import default_value, with_defaults
from ..config.tts_reference import DEFAULT_VIENEU_REFERENCE_VOICE
from ..config.prompt_templates import load_prompt_template
from ..steps.step4_tts.providers import provider_id, provider_value, load_provider_symbol
from ..common.models import StepId
from ..ui.components import Card, FilePicker, ProviderPanel
from ..steps.step5_alignment.ui import AudioSyncStepPage
from ..steps.step6_render.ui import BuildAudioStepPage
from ..steps.step7_export.subtitle_position_picker import SubtitlePositionPicker
from ..steps.step7_export.subtitle_style import subtitle_region
from ..steps.step1_separation.ui import ExtractStepPage
from ..steps.step2_transcription.ui.page import SpeechToTextProviderPanel, SpeechToTextStepPage
from ..ui.translation_components import TranslationProviderSelector
from ..ui.tts_components.base import device_control, speed_control


LANGUAGES = ("Chinese", "English", "Vietnamese", "Spanish", "Japanese", "Korean")
VIENEU_PROVIDER = provider_id("vieneu")
PIPER_PROVIDER = provider_id("piper")
MELO_OPENVOICE_PROVIDER = provider_id("melo")
EDGE_TTS_PROVIDER = provider_id("edge")
VIENEU_VOICES = tuple(provider_value("vieneu", "VOICES"))
MELO_SPEAKERS = tuple(provider_value("melo", "SPEAKERS"))
EDGE_VOICES = tuple(provider_value("edge", "VOICES"))
PiperModelPicker = load_provider_symbol(
    "piper", "video_translator.steps.step4_tts.providers.piper.ui", "PiperModelPicker"
)
native_parameter = load_provider_symbol(
    "piper", "video_translator.steps.step4_tts.providers.piper.ui", "native_parameter"
)


def _scroll_page(title: str, description: str, content: QWidget) -> QWidget:
    page = QWidget()
    root = QVBoxLayout(page)
    heading = QLabel(title)
    heading.setObjectName("pageTitle")
    helper = QLabel(description)
    helper.setObjectName("muted")
    helper.setWordWrap(True)
    root.addWidget(heading)
    root.addWidget(helper)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 12, 12, 12)
    layout.addWidget(content)
    layout.addStretch()
    scroll.setWidget(body)
    root.addWidget(scroll, 1)
    return page


class SingleVoiceTtsSettings(QWidget):
    def __init__(self) -> None:
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = Card(
            "Một giọng chung",
            "Mọi speaker và mọi video trong project sử dụng cùng một cấu hình giọng đọc.",
        )
        self.provider = QComboBox()
        self.provider.addItems((VIENEU_PROVIDER, PIPER_PROVIDER, MELO_OPENVOICE_PROVIDER, EDGE_TTS_PROVIDER))
        self.provider.setCurrentText(str(default_value(StepId.TTS, "provider")))
        card.content_layout.addWidget(self.provider)
        self.stack = QStackedWidget()
        self.reference_pages: dict[str, dict[str, QWidget]] = {}
        self._add_reference_page(VIENEU_PROVIDER, VIENEU_VOICES, "Giọng")
        self._add_piper_page()
        self._add_reference_page(MELO_OPENVOICE_PROVIDER, MELO_SPEAKERS, "Giọng nền")
        self._add_edge_page()
        card.content_layout.addWidget(self.stack)
        self.deep_validation = QCheckBox("Deep Validation (kiểm tra WAV nghi vấn bằng Faster-Whisper)")
        self.deep_validation.setChecked(bool(default_value(StepId.TTS, "deep_validation")))
        self.deep_validation.setToolTip(
            "Mặc định tắt để giữ tốc độ. Chỉ nhận dạng lại các segment bị Fast Validation đánh dấu nghi vấn."
        )
        card.content_layout.addWidget(self.deep_validation)
        gain_form = QFormLayout()
        self.tts_auto_normalize = QCheckBox("Auto Normalize (chống vỡ tiếng)")
        self.tts_auto_normalize.setChecked(bool(default_value(StepId.TTS, "tts_auto_normalize")))
        gain_control = QWidget()
        gain_layout = QHBoxLayout(gain_control)
        gain_layout.setContentsMargins(0, 0, 0, 0)
        self.tts_gain_slider = QSlider(Qt.Orientation.Horizontal)
        self.tts_gain_slider.setRange(-20, 20)
        self.tts_gain_slider.setSingleStep(1)
        self.tts_gain_slider.setPageStep(2)
        self.tts_gain_slider.setValue(round(float(default_value(StepId.TTS, "tts_gain_db")) * 2))
        self.tts_gain_label = QLabel()
        self.tts_gain_label.setMinimumWidth(65)
        self.tts_gain_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.tts_gain_slider.valueChanged.connect(
            lambda value: self.tts_gain_label.setText(f"{value / 2:+.1f} dB")
        )
        self.tts_gain_label.setText(f"{float(default_value(StepId.TTS, 'tts_gain_db')):+.1f} dB")
        gain_layout.addWidget(self.tts_gain_slider, 1)
        gain_layout.addWidget(self.tts_gain_label)
        self.tts_auto_normalize.toggled.connect(gain_control.setEnabled)
        gain_form.addRow("Điều chỉnh âm lượng", self.tts_auto_normalize)
        gain_form.addRow("Mức điều chỉnh voice", gain_control)
        card.content_layout.addLayout(gain_form)
        self.provider.currentIndexChanged.connect(self.stack.setCurrentIndex)
        root.addWidget(card)

    def _add_reference_page(self, provider: str, voices: tuple[str, ...], label: str) -> None:
        page = QWidget()
        form = QFormLayout(page)
        voice = QComboBox()
        voice.addItems(voices)
        voice.setCurrentText(str(default_value(StepId.TTS, "voice", provider)))
        speed = speed_control()
        device = device_control()
        reference = FilePicker(DEFAULT_VIENEU_REFERENCE_VOICE if provider == VIENEU_PROVIDER else "")
        consent = QCheckBox("Tôi có quyền sử dụng giọng tham chiếu")
        consent.setChecked(bool(default_value(StepId.TTS, "voice_consent")))
        form.addRow(label, voice)
        form.addRow("Tốc độ", speed)
        form.addRow("Thiết bị", device)
        form.addRow("File giọng tham chiếu", reference)
        form.addRow("Quyền sử dụng", consent)
        if provider == VIENEU_PROVIDER:
            sampling = QWidget()
            row = QHBoxLayout(sampling)
            row.setContentsMargins(0, 0, 0, 0)
            self.vieneu_sampling = {}
            for key, label, minimum, maximum, tooltip in (
                ("temperature", "Temperature", 0.0, 2.0, "0 luôn chọn token có xác suất cao nhất."),
                ("top_k", "Top K", 0, 1024, "0 tắt giới hạn số token được xét."),
                ("top_p", "Top P", 0.01, 1.0, "1.00 tắt giới hạn theo tổng xác suất."),
            ):
                control = QSpinBox() if key == "top_k" else QDoubleSpinBox()
                control.setRange(minimum, maximum)
                if isinstance(control, QDoubleSpinBox):
                    control.setDecimals(2)
                    control.setSingleStep(0.01)
                control.setValue(default_value(StepId.TTS, key, provider))
                control.setToolTip(tooltip)
                name = QLabel(label)
                name.setBuddy(control)
                row.addWidget(name)
                row.addWidget(control)
                self.vieneu_sampling[key] = control
            row.addStretch()
            form.addRow(sampling)
        self.reference_pages[provider] = {
            "voice": voice,
            "speed": speed,
            "device": device,
            "reference": reference,
            "consent": consent,
        }
        self.stack.addWidget(page)

    def _add_piper_page(self) -> None:
        page = QWidget()
        form = QFormLayout(page)
        self.piper_model = PiperModelPicker()
        self.piper_model.field.setText(str(default_value(StepId.TTS, "model_path", PIPER_PROVIDER)))
        self.piper_speaker = QSpinBox()
        self.piper_speaker.setRange(0, 999)
        self.piper_speaker.setValue(int(default_value(StepId.TTS, "piper_speaker_id", PIPER_PROVIDER)))
        self.piper_length = native_parameter(0.1, 4.0, default_value(StepId.TTS, "length_scale", PIPER_PROVIDER))
        self.piper_noise = native_parameter(0.0, 2.0, default_value(StepId.TTS, "noise_scale", PIPER_PROVIDER))
        self.piper_noise_w = native_parameter(0.0, 2.0, default_value(StepId.TTS, "noise_w_scale", PIPER_PROVIDER))
        self.piper_volume = native_parameter(0.0, 4.0, default_value(StepId.TTS, "volume", PIPER_PROVIDER))
        self.piper_normalize = QCheckBox("Chuẩn hóa biên độ đầu ra")
        self.piper_normalize.setChecked(bool(default_value(StepId.TTS, "normalize_audio", PIPER_PROVIDER)))
        form.addRow("Voice model Piper (.onnx)", self.piper_model)
        form.addRow("Speaker ID trong model", self.piper_speaker)
        form.addRow("Độ dài âm vị", self.piper_length)
        form.addRow("Độ biến thiên", self.piper_noise)
        form.addRow("Biến thiên trường độ", self.piper_noise_w)
        form.addRow("Âm lượng", self.piper_volume)
        form.addRow("Xử lý đầu ra", self.piper_normalize)
        self.stack.addWidget(page)

    def _add_edge_page(self) -> None:
        page = QWidget()
        form = QFormLayout(page)
        self.edge_voice = QComboBox()
        self.edge_voice.addItems(EDGE_VOICES)
        self.edge_voice.setCurrentText(str(default_value(StepId.TTS, "voice", EDGE_TTS_PROVIDER)))
        self.edge_speed = speed_control()
        form.addRow("Giọng online", self.edge_voice)
        form.addRow("Tốc độ", self.edge_speed)
        self.stack.addWidget(page)

    def values(self) -> dict[str, Any]:
        provider = self.provider.currentText()
        base: dict[str, Any] = {
            "provider": provider,
                "single_voice": default_value(StepId.TTS, "single_voice"),
            "deep_validation": self.deep_validation.isChecked(),
            "tts_auto_normalize": self.tts_auto_normalize.isChecked(),
            "tts_gain_db": self.tts_gain_slider.value() / 2,
            "speaker_profiles": {},
            "speaker_group_profiles": {},
            "speaker_profile_assignments": {},
        }
        if provider in self.reference_pages:
            controls = self.reference_pages[provider]
            voice = controls["voice"].currentText()
            reference = controls["reference"].value()
            profile = {"voice": voice, "reference_voice": reference}
            if provider == VIENEU_PROVIDER:
                base.update({key: control.value() for key, control in self.vieneu_sampling.items()})
            return {
                **base,
                "voice": voice,
                "speed": controls["speed"].value(),
                "device": controls["device"].currentText(),
                "reference_voice": reference,
                "voice_consent": controls["consent"].isChecked(),
                "shared_speaker_profile": profile,
            }
        if provider == PIPER_PROVIDER:
            model = self.piper_model.value()
            speaker_id = self.piper_speaker.value()
            return {
                **base,
                "voice": model,
                "model_path": model,
                "speed": default_value(StepId.TTS, "speed"),
                "device": default_value(StepId.TTS, "device", PIPER_PROVIDER),
                "length_scale": self.piper_length.value(),
                "noise_scale": self.piper_noise.value(),
                "noise_w_scale": self.piper_noise_w.value(),
                "volume": self.piper_volume.value(),
                "normalize_audio": self.piper_normalize.isChecked(),
                "shared_speaker_profile": {
                    "voice": model,
                    "model_path": model,
                    "piper_speaker_id": speaker_id,
                },
            }
        voice = self.edge_voice.currentText()
        return {
            **base,
            "voice": voice,
            "speed": self.edge_speed.value(),
            "shared_speaker_profile": {"voice": voice},
        }

    def set_values(self, values: dict[str, Any]) -> None:
        provider = str(values.get("provider", default_value(StepId.TTS, "provider")))
        values = with_defaults(StepId.TTS, values)
        self.deep_validation.setChecked(bool(values["deep_validation"]))
        self.tts_auto_normalize.setChecked(bool(values["tts_auto_normalize"]))
        self.tts_gain_slider.setValue(round(float(values["tts_gain_db"]) * 2))
        index = self.provider.findText(provider)
        self.provider.setCurrentIndex(index if index >= 0 else 0)
        profile = values.get("shared_speaker_profile", {})
        profile = profile if isinstance(profile, dict) else {}
        if provider in self.reference_pages:
            controls = self.reference_pages[provider]
            controls["voice"].setCurrentText(str(values.get("voice", profile.get("voice", ""))))
            controls["speed"].setValue(float(values["speed"]))
            controls["device"].setCurrentText(str(values["device"]))
            controls["reference"].field.setText(
                str(values.get("reference_voice", profile.get("reference_voice", "")))
            )
            controls["consent"].setChecked(bool(values["voice_consent"]))
            if provider == VIENEU_PROVIDER:
                for key, control in self.vieneu_sampling.items():
                    control.setValue(values[key])
        elif provider == PIPER_PROVIDER:
            self.piper_model.field.setText(str(values.get("model_path", profile.get("model_path", ""))))
            self.piper_speaker.setValue(int(profile.get("piper_speaker_id", values["piper_speaker_id"]) or 0))
            self.piper_length.setValue(float(values["length_scale"]))
            self.piper_noise.setValue(float(values["noise_scale"]))
            self.piper_noise_w.setValue(float(values["noise_w_scale"]))
            self.piper_volume.setValue(float(values["volume"]))
            self.piper_normalize.setChecked(bool(values["normalize_audio"]))
        elif provider == EDGE_TTS_PROVIDER:
            self.edge_voice.setCurrentText(str(values.get("voice", profile.get("voice", ""))))
            self.edge_speed.setValue(float(values["speed"]))


_SUBTITLE_FONT_PATTERN = re.compile(r"[\w .-]{1,80}")
_SUBTITLE_EMPHASIS = (
    ("subtitle_bold", "B", "Đậm", "font-weight: bold;"),
    ("subtitle_italic", "I", "Nghiêng", "font-style: italic;"),
    ("subtitle_underline", "U", "Gạch chân", "text-decoration: underline;"),
    ("subtitle_strikeout", "S", "Gạch ngang", "text-decoration: line-through;"),
)


def _subtitle_tool(label: str) -> QToolButton:
    button = QToolButton()
    button.setFixedSize(28, 26)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setAccessibleName(label)
    button.setToolTip(label)
    return button


class _SubtitleColorButton(QToolButton):
    color_changed = Signal()

    def __init__(self, label: str) -> None:
        super().__init__()
        self.setFixedSize(28, 26)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(label)
        self.clicked.connect(self._choose_color)

    def set_color(self, value: str) -> None:
        self.color_value = value
        self.setToolTip(f"{self.accessibleName()} ({value})")
        swatch = QPixmap(16, 12)
        color = QColor(value)
        swatch.fill(color if color.isValid() else QColor("#ffffff"))
        painter = QPainter(swatch)
        painter.setPen(QColor("#8f9bb0"))
        painter.drawRect(0, 0, swatch.width() - 1, swatch.height() - 1)
        painter.end()
        self.setIcon(QIcon(swatch))

    def _choose_color(self) -> None:
        current = QColor(self.color_value)
        color = QColorDialog.getColor(
            current if current.isValid() else QColor("#ffffff"),
            self, self.accessibleName(), QColorDialog.ColorDialogOption.DontUseNativeDialog,
        )
        if color.isValid():
            self.set_color(color.name().upper())
            self.color_changed.emit()


def _subtitle_alignment_icon(index: int, vertical: bool) -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setPen(QPen(QColor("#e8edf6"), 1))
    if vertical:
        painter.drawLine(2, 1, 13, 1)
        painter.drawLine(2, 14, 13, 14)
        y = (4, 7, 10)[index]
        painter.drawLine(3, y, 12, y)
        painter.drawLine(5, y + 2, 10, y + 2)
    else:
        for y, width in enumerate((12, 7, 12, 7)):
            x = (2, (16 - width) // 2, 14 - width)[index]
            painter.drawLine(x, 3 + y * 3, x + width - 1, 3 + y * 3)
    painter.end()
    return QIcon(pixmap)


class RenderSettings(QWidget):
    def __init__(self) -> None:
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        device_card = Card("Thiết bị render", "Chọn bộ mã hóa video khi cần render lại khung hình.")
        self.render_device = QComboBox()
        self.render_device.addItem("GPU (NVENC)", "GPU")
        self.render_device.addItem("CPU (libx264)", "CPU")
        self.render_device.setToolTip(
            "Chọn bộ mã hóa video khi cần render lại khung hình (khi có burn subtitle hoặc kéo dài thời lượng)."
        )
        device_label = QLabel("Thiết bị render")
        device_label.setBuddy(self.render_device)
        device_row = QHBoxLayout()
        device_row.addWidget(device_label)
        device_row.addWidget(self.render_device)
        device_row.addStretch()
        device_card.content_layout.addLayout(device_row)
        root.addWidget(device_card)

        output_card = Card("Thành phần video", "Thiết lập chung áp dụng cho mọi video đầu ra trong batch.")
        voice_volume_control, self.voice_volume = self._volume_control(
            round(float(default_value(StepId.RENDER, "voice_volume")) * 100)
        )
        self.original_voice = QCheckBox("Trộn voice gốc")
        self.original_voice.setChecked(bool(default_value(StepId.RENDER, "include_original_voice")))
        original_voice_volume_control, self.original_voice_volume = self._volume_control(
            round(float(default_value(StepId.RENDER, "original_voice_volume")) * 100)
        )
        self.background = QCheckBox("Trộn background")
        self.background.setChecked(bool(default_value(StepId.RENDER, "include_background")))
        for control in (self.original_voice, self.background):
            control.setToolTip("Áp dụng khi Step 1 có tách track âm thanh tương ứng.")
        background_volume_control, self.background_volume = self._volume_control(
            round(float(default_value(StepId.RENDER, "background_volume")) * 100)
        )
        self.subtitle = QCheckBox("Tạo subtitle SRT")
        self.burn_subtitle = QCheckBox("Burn subtitle vào video")
        audio_grid = QGridLayout()
        voice_label = QLabel("Âm lượng voice mới")
        voice_label.setBuddy(self.voice_volume)
        for column, (label, control) in enumerate((
            (voice_label, voice_volume_control),
            (self.original_voice, original_voice_volume_control),
            (self.background, background_volume_control),
        )):
            audio_grid.addWidget(label, 0, column)
            audio_grid.addWidget(control, 1, column)
            audio_grid.setColumnStretch(column, 1)
        output_card.content_layout.addLayout(audio_grid)
        export_options = QHBoxLayout()
        export_options.addWidget(self.subtitle)
        export_options.addWidget(self.burn_subtitle)
        export_options.addStretch()
        output_card.content_layout.addLayout(export_options)
        root.addWidget(output_card)

        self.subtitle_position_card = Card("Vị trí phụ đề trên video")
        self.position_picker = SubtitlePositionPicker()
        self.subtitle_position_card.content_layout.addWidget(self.position_picker)
        alignment_row = QHBoxLayout()
        alignment_row.setSpacing(4)
        self.subtitle_alignment = {}
        for axis, title, options in (
            ("horizontal", "Căn ngang", (("left", "trái"), ("center", "giữa"), ("right", "phải"))),
            ("vertical", "Căn dọc", (("top", "trên"), ("middle", "giữa"), ("bottom", "dưới"))),
        ):
            alignment_row.addWidget(QLabel(title))
            group = QButtonGroup(self)
            buttons = {}
            for index, (value, label) in enumerate(options):
                button = _subtitle_tool(f"{title} {label}")
                button.setCheckable(True)
                button.setIcon(_subtitle_alignment_icon(index, axis == "vertical"))
                group.addButton(button)
                buttons[value] = button
                alignment_row.addWidget(button)
            self.subtitle_alignment[f"subtitle_align_{axis}"] = buttons
            alignment_row.addSpacing(8)
        self.subtitle_blur_original = QCheckBox("Làm mờ chữ gốc")
        self.subtitle_blur_original.setToolTip("Làm mờ vùng đã khoanh và đặt phụ đề mới vào giữa vùng.")
        self.subtitle_blur_separate = QCheckBox("Dùng khung riêng để làm mờ chữ gốc")
        self.subtitle_blur_strength = QSpinBox()
        self.subtitle_blur_strength.setRange(1, 80)
        self.subtitle_blur_strength.setFixedWidth(54)
        self.subtitle_blur_strength.setToolTip("Tăng giá trị để làm mờ mạnh hơn.")
        blur_label = QLabel("Độ mờ")
        blur_label.setBuddy(self.subtitle_blur_strength)
        alignment_row.addWidget(self.subtitle_blur_original)
        alignment_row.addWidget(blur_label)
        alignment_row.addWidget(self.subtitle_blur_strength)
        alignment_row.addStretch()
        self.subtitle_position_card.content_layout.addLayout(alignment_row)
        self.subtitle_position_card.content_layout.addWidget(self.subtitle_blur_separate)
        root.addWidget(self.subtitle_position_card)

        self.subtitle_blur_card = Card("Vùng xử lý chữ gốc")
        self.subtitle_restore_background = QCheckBox("Xóa chữ cũ và phục hồi nền")
        self.subtitle_restore_background.setToolTip("Ước lượng nền từ các điểm ảnh quanh vùng đã khoanh.")
        self.subtitle_blur_card.content_layout.addWidget(self.subtitle_restore_background)
        self.blur_picker = SubtitlePositionPicker(blur_only=True)
        self.subtitle_blur_card.content_layout.addWidget(self.blur_picker)
        self.subtitle_blur_card.setProperty("subtitleControls", True)
        root.addWidget(self.subtitle_blur_card)

        self.subtitle_style_card = Card(
            "Định dạng phụ đề",
        )
        self.subtitle_style_card.setProperty("subtitleControls", True)
        self.subtitle_position_card.setProperty("subtitleControls", True)
        self.subtitle_font = QComboBox()
        self.subtitle_font.setEditable(True)
        self.subtitle_font.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.subtitle_font.addItems([
            family for family in QFontDatabase.families() if _SUBTITLE_FONT_PATTERN.fullmatch(family)
        ])
        self.subtitle_font.setFixedWidth(210)
        self.subtitle_font.setAccessibleName("Font phụ đề")
        self.subtitle_font.setToolTip("Chọn hoặc nhập tên font đã cài trên máy render.")
        self.subtitle_auto_size = QCheckBox("Tự động")
        self.subtitle_auto_size.setToolTip("Tự động chỉnh cỡ chữ theo độ phân giải (52 px tại 1080p).")
        self.subtitle_font_size = QSpinBox()
        self.subtitle_font_size.setRange(12, 240)
        self.subtitle_font_size.setSuffix(" px")
        self.subtitle_font_size.setFixedWidth(76)
        self.subtitle_auto_size.toggled.connect(self.subtitle_font_size.setDisabled)
        self.subtitle_text_color = _SubtitleColorButton("Màu chữ")
        self.subtitle_outline_color = _SubtitleColorButton("Màu viền")
        self.subtitle_outline_size = QSpinBox()
        self.subtitle_outline_size.setRange(0, 12)
        self.subtitle_outline_size.setSuffix(" px")
        self.subtitle_outline_size.setFixedWidth(64)
        self.subtitle_outline_size.setAccessibleName("Độ dày viền")
        self.subtitle_outline_size.setToolTip("Độ dày viền tại 1080p.")
        self.subtitle_shadow_color = _SubtitleColorButton("Màu bóng")
        self.subtitle_shadow_size = QSpinBox()
        self.subtitle_shadow_size.setRange(0, 12)
        self.subtitle_shadow_size.setSuffix(" px")
        self.subtitle_shadow_size.setFixedWidth(64)
        self.subtitle_shadow_size.setAccessibleName("Độ lệch bóng")
        self.subtitle_shadow_size.setToolTip("Độ lệch bóng tại 1080p.")
        self.subtitle_max_lines = QSpinBox()
        self.subtitle_max_lines.setRange(1, 3)
        self.subtitle_max_lines.setFixedWidth(48)
        self.subtitle_emphasis = {}
        for key, glyph, label, style in _SUBTITLE_EMPHASIS:
            button = _subtitle_tool(label)
            button.setText(glyph)
            button.setCheckable(True)
            button.setStyleSheet(f"QToolButton {{ {style} }}")
            self.subtitle_emphasis[key] = button

        for fields in (
            (("Font", self.subtitle_font), ("Cỡ", self.subtitle_font_size),
             ("", self.subtitle_auto_size),
             *(("", button) for button in self.subtitle_emphasis.values()),
             ("Màu chữ", self.subtitle_text_color)),
            (("Viền", self.subtitle_outline_color), ("", self.subtitle_outline_size),
             ("Bóng", self.subtitle_shadow_color), ("", self.subtitle_shadow_size),
             ("Số dòng tối đa", self.subtitle_max_lines)),
        ):
            row = QHBoxLayout()
            row.setSpacing(4)
            for title, control in fields:
                if title:
                    label = QLabel(title)
                    label.setBuddy(control)
                    row.addWidget(label)
                row.addWidget(control)
            row.addStretch()
            self.subtitle_style_card.content_layout.addLayout(row)
        root.addWidget(self.subtitle_style_card)

        self.subtitle.toggled.connect(self._update_subtitle_controls)
        self.burn_subtitle.toggled.connect(self._update_subtitle_controls)
        self.set_values({})
        self.subtitle_blur_original.toggled.connect(self._update_replacement_preview)
        self.subtitle_blur_separate.toggled.connect(self._update_subtitle_controls)
        self.subtitle_blur_separate.toggled.connect(self._update_replacement_preview)
        self.subtitle_restore_background.toggled.connect(self._update_replacement_preview)
        self.subtitle_auto_size.toggled.connect(self._update_replacement_preview)
        self.subtitle_font.currentTextChanged.connect(self._update_replacement_preview)
        for control in (
            self.subtitle_blur_strength, self.subtitle_font_size, self.subtitle_outline_size,
            self.subtitle_shadow_size,
        ):
            control.valueChanged.connect(self._update_replacement_preview)
        for control in (self.subtitle_text_color, self.subtitle_outline_color, self.subtitle_shadow_color):
            control.color_changed.connect(self._update_replacement_preview)
        for button in self.subtitle_emphasis.values():
            button.toggled.connect(self._update_replacement_preview)

    def _update_replacement_preview(self, *_: object) -> None:
        separate_blur = self.subtitle_blur_separate.isChecked()
        replace_original = self.subtitle_blur_original.isChecked() and not separate_blur
        self.subtitle_blur_original.setDisabled(separate_blur)
        restore_background = separate_blur and self.subtitle_restore_background.isChecked()
        self.subtitle_blur_strength.setEnabled((separate_blur and not restore_background) or replace_original)
        for buttons in self.subtitle_alignment.values():
            for button in buttons.values():
                button.setEnabled(not replace_original)
        settings = self.values()
        self.position_picker.set_preview_settings(settings)
        self.blur_picker.set_preview_settings(settings)

    def _update_subtitle_controls(self) -> None:
        create_srt = self.subtitle.isChecked()
        self.burn_subtitle.setEnabled(create_srt)
        show_burn_settings = create_srt and self.burn_subtitle.isChecked()
        self.subtitle_position_card.setVisible(show_burn_settings)
        self.subtitle_blur_card.setVisible(show_burn_settings and self.subtitle_blur_separate.isChecked())
        self.subtitle_style_card.setVisible(show_burn_settings)

    def set_preview_video(self, path: str) -> None:
        self.position_picker.set_video(path)
        self.blur_picker.set_video(path)

    @staticmethod
    def _volume_control(value: int) -> tuple[QWidget, QSlider]:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        control = QSlider(Qt.Orientation.Horizontal)
        control.setRange(0, 100)
        control.setValue(value)
        value_label = QLabel(f"{value}%")
        value_label.setMinimumWidth(44)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        control.valueChanged.connect(lambda current: value_label.setText(f"{current}%"))
        layout.addWidget(control, 1)
        layout.addWidget(value_label)
        return container, control

    def values(self) -> dict[str, Any]:
        region = self.position_picker.region
        blur_region = self.blur_picker.region
        return {
            "provider": default_value(StepId.RENDER, "provider"),
            "include_video": default_value(StepId.RENDER, "include_video"),
            "render_device": str(self.render_device.currentData() or default_value(StepId.RENDER, "render_device")),
            "include_voice": default_value(StepId.RENDER, "include_voice"),
            "voice_volume": self.voice_volume.value() / 100,
            "include_original_voice": self.original_voice.isChecked(),
            "original_voice_volume": self.original_voice_volume.value() / 100,
            "include_background": self.background.isChecked(),
            "background_volume": self.background_volume.value() / 100,
            "subtitle": self.subtitle.isChecked(),
            "burn_subtitle": self.subtitle.isChecked() and self.burn_subtitle.isChecked(),
            "subtitle_font": self.subtitle_font.currentText().strip(),
            "subtitle_auto_size": self.subtitle_auto_size.isChecked(),
            "subtitle_font_size": self.subtitle_font_size.value(),
            "subtitle_text_color": self.subtitle_text_color.color_value.strip(),
            "subtitle_outline_color": self.subtitle_outline_color.color_value.strip(),
            "subtitle_outline_size": self.subtitle_outline_size.value(),
            "subtitle_shadow_color": self.subtitle_shadow_color.color_value.strip(),
            "subtitle_shadow_size": self.subtitle_shadow_size.value(),
            **{
                key: next(value for value, button in buttons.items() if button.isChecked())
                for key, buttons in self.subtitle_alignment.items()
            },
            **{key: button.isChecked() for key, button in self.subtitle_emphasis.items()},
            "subtitle_region_normalized": list(region) if region is not None else None,
            "subtitle_blur_original": self.subtitle_blur_original.isChecked(),
            "subtitle_blur_separate": self.subtitle_blur_separate.isChecked(),
            "subtitle_restore_background": self.subtitle_restore_background.isChecked(),
            "subtitle_blur_region_normalized": list(blur_region) if blur_region is not None else None,
            "subtitle_blur_strength": self.subtitle_blur_strength.value(),
            "subtitle_max_lines": self.subtitle_max_lines.value(),
        }

    def set_values(self, values: dict[str, Any]) -> None:
        values = with_defaults(StepId.RENDER, values)
        device_value = str(values.get("render_device", default_value(StepId.RENDER, "render_device"))).upper()
        device_index = self.render_device.findData("CPU" if device_value == "CPU" else "GPU")
        self.render_device.setCurrentIndex(device_index if device_index >= 0 else 0)
        self.voice_volume.setValue(round(float(values["voice_volume"]) * 100))
        self.original_voice.setChecked(bool(values["include_original_voice"]))
        self.original_voice_volume.setValue(round(float(values["original_voice_volume"]) * 100))
        self.background.setChecked(bool(values["include_background"]))
        self.background_volume.setValue(round(float(values["background_volume"]) * 100))
        self.subtitle.setChecked(bool(values["subtitle"]))
        self.burn_subtitle.setChecked(bool(values["burn_subtitle"]))
        self.subtitle_font.setCurrentText(str(values["subtitle_font"]))
        self.subtitle_auto_size.setChecked(bool(values["subtitle_auto_size"]))
        self.subtitle_font_size.setValue(int(values["subtitle_font_size"]))
        self.subtitle_text_color.set_color(str(values["subtitle_text_color"]))
        self.subtitle_outline_color.set_color(str(values["subtitle_outline_color"]))
        self.subtitle_outline_size.setValue(int(values["subtitle_outline_size"]))
        self.subtitle_shadow_color.set_color(str(values["subtitle_shadow_color"]))
        self.subtitle_shadow_size.setValue(int(values["subtitle_shadow_size"]))
        for key, buttons in self.subtitle_alignment.items():
            selected = str(values[key])
            buttons.get(selected, buttons[default_value(StepId.RENDER, key)]).setChecked(True)
        for key, button in self.subtitle_emphasis.items():
            button.setChecked(bool(values[key]))
        self.subtitle_max_lines.setValue(int(values["subtitle_max_lines"]))
        self.subtitle_blur_original.setChecked(bool(values["subtitle_blur_original"]))
        self.subtitle_blur_separate.setChecked(bool(values["subtitle_blur_separate"]))
        self.subtitle_restore_background.setChecked(bool(values["subtitle_restore_background"]))
        self.subtitle_blur_strength.setValue(int(values["subtitle_blur_strength"]))
        self.position_picker.load_region(subtitle_region(values["subtitle_region_normalized"]))
        self.blur_picker.load_region(subtitle_region(values["subtitle_blur_region_normalized"]))
        self._update_subtitle_controls()
        self._update_replacement_preview()


class ProjectSettingsDialog(QDialog):
    def __init__(self, project: BatchProject | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("projectSettingsDialog")
        self.project = project
        self._first_show = True
        self.setWindowTitle("Thiết lập project" if project else "Tạo project mới")
        self.setMinimumSize(1100, 700)
        self.resize(1500, 900)
        root = QVBoxLayout(self)
        body = QHBoxLayout()
        self.navigation = QListWidget()
        self.navigation.setFixedWidth(235)
        self.stack = QStackedWidget()
        body.addWidget(self.navigation)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        self.step_panels: dict[StepId, ProviderPanel] = {}
        self._build_project_page()
        self._add_provider_page(ExtractStepPage.SPEC)
        self._add_provider_page(SpeechToTextStepPage.SPEC)
        self._build_translation_page()
        self._build_tts_page()
        self._add_provider_page(AudioSyncStepPage.SPEC)
        self._add_provider_page(BuildAudioStepPage.SPEC)
        self._build_render_page()
        self.navigation.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.navigation.setCurrentRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Lưu thiết lập" if project else "Tạo project"
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        if project:
            self._load_project(project)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._first_show:
            return
        self._first_show = False
        screen = self.screen()
        if screen:
            available = screen.availableGeometry()
            width = min(1600, max(self.minimumWidth(), round(available.width() * 0.94)))
            height = min(1000, max(self.minimumHeight(), round(available.height() * 0.92)))
            self.resize(width, height)
            self.move(available.center() - self.rect().center())

    def _add_section(self, label: str, page: QWidget) -> None:
        self.navigation.addItem(label)
        self.stack.addWidget(page)

    def _build_project_page(self) -> None:
        content = QWidget()
        layout = QVBoxLayout(content)
        card = Card("Thông tin project", "Chọn folder input và các video nằm trực tiếp trong folder.")
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Ví dụ: gioi-thieu-san-pham")
        self.input_folder = QLineEdit()
        self.input_folder.editingFinished.connect(self._default_location_from_input)
        input_row = QWidget()
        input_layout = QHBoxLayout(input_row)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.addWidget(self.input_folder)
        self.choose_input_button = QPushButton("Chọn thư mục")
        self.choose_input_button.clicked.connect(self._choose_input_folder)
        input_layout.addWidget(self.choose_input_button)
        self.location = QLineEdit(str(Path.cwd() / "projects"))
        location_row = QWidget()
        location_layout = QHBoxLayout(location_row)
        location_layout.setContentsMargins(0, 0, 0, 0)
        location_layout.addWidget(self.location)
        self.choose_location_button = QPushButton("Chọn nơi lưu")
        self.choose_location_button.clicked.connect(self._choose_location)
        location_layout.addWidget(self.choose_location_button)
        self.source_language = QComboBox()
        self.source_language.addItems(LANGUAGES)
        self.source_language.setCurrentText("Chinese")
        self.target_language = QComboBox()
        self.target_language.addItems(LANGUAGES)
        self.target_language.setCurrentText("Vietnamese")
        self.story_group_size = QSpinBox()
        self.story_group_size.setRange(1, 10000)
        self.story_group_size.setValue(10)
        self.story_group_size.setSuffix(" video")
        self.story_group_size.valueChanged.connect(self._refresh_video_groups)
        form.addRow("Tên project", self.name)
        form.addRow("Thư mục input", input_row)
        form.addRow("Lưu project tại", location_row)
        form.addRow("Ngôn ngữ nguồn", self.source_language)
        form.addRow("Ngôn ngữ đích", self.target_language)
        form.addRow("Số video mỗi Group", self.story_group_size)
        card.content_layout.addLayout(form)
        layout.addWidget(card)
        video_actions = QHBoxLayout()
        self.video_up_button = QPushButton("Di chuyển lên")
        self.video_down_button = QPushButton("Di chuyển xuống")
        self.video_up_button.clicked.connect(lambda: self._move_video(-1))
        self.video_down_button.clicked.connect(lambda: self._move_video(1))
        video_actions.addWidget(self.video_up_button)
        video_actions.addWidget(self.video_down_button)
        save_label = "Lưu thiết lập" if self.project else "Tạo project"
        order_hint = QLabel(f"Thứ tự chung cho Videos, Outputs và các chế độ batch. Lưu bằng nút {save_label}.")
        order_hint.setWordWrap(True)
        video_actions.addWidget(order_hint, 1)
        layout.addLayout(video_actions)
        self.video_table = QTableWidget(0, 5)
        self.video_table.setHorizontalHeaderLabels(["Chọn", "STT", "Group", "Video", "Trạng thái"])
        self.video_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.video_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.video_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.video_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.video_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.video_table.verticalHeader().setVisible(False)
        self.video_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.video_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.video_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.video_table.setSortingEnabled(False)
        self.video_table.itemSelectionChanged.connect(self._update_video_actions)
        self.video_table.itemChanged.connect(self._video_item_changed)
        layout.addWidget(self.video_table, 1)
        self._update_video_actions()
        self._add_section("Project & Input", _scroll_page("Project & Input", "Thông tin chung và danh sách video.", content))

    def _add_provider_page(self, spec) -> None:
        panel_type = SpeechToTextProviderPanel if spec.step == StepId.STT else ProviderPanel
        panel = panel_type(spec.providers)
        self.step_panels[spec.step] = panel
        self._add_section(
            f"Step {spec.number}",
            _scroll_page(f"Step {spec.number} — {spec.title}", spec.description, panel),
        )

    def _build_translation_page(self) -> None:
        self.translation = TranslationProviderSelector()
        self._add_section(
            "Step 03",
            _scroll_page(
                "Step 03 — Translation",
                "Chọn provider mặc định và prompt template dùng riêng cho project.",
                self.translation,
            ),
        )

    def _build_tts_page(self) -> None:
        self.tts = SingleVoiceTtsSettings()
        self._add_section(
            "Step 04",
            _scroll_page("Step 04 — Text to Speech", "Một giọng duy nhất cho mọi speaker.", self.tts),
        )

    def _build_render_page(self) -> None:
        self.render = RenderSettings()
        self._add_section(
            "Step 07",
            _scroll_page("Step 07 — Render & Export", "Thiết lập video đầu ra.", self.render),
        )

    def _choose_input_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục input", self.input_folder.text())
        if not folder:
            return
        self.input_folder.setText(folder)
        self._default_location_from_input()
        if not self.name.text().strip():
            self.name.setText(Path(folder).name)
        self._load_videos(folder)

    def _choose_location(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn nơi lưu project", self.location.text())
        if folder:
            self.location.setText(folder)

    def _default_location_from_input(self) -> None:
        folder = self.input_folder.text().strip()
        if folder and not self.project:
            self.location.setText(str(Path(folder).expanduser().resolve().parent))

    def _load_videos(self, folder: str, selected: set[str] | None = None) -> None:
        try:
            videos = BatchProjectService.scan_input_folder(folder)
        except Exception as exc:
            QMessageBox.critical(self, "Không thể đọc thư mục input", str(exc))
            return
        if self.project:
            available = {str(Path(video.path).resolve()): video for video in videos}
            existing = []
            for record in self.project.ordered_videos():
                path = str(Path(record.source_path).resolve())
                existing.append(available.pop(path, InputVideo(path, record.name, status=record.status)))
            # Newly discovered files always appear after the existing project videos.
            videos = [*existing, *available.values()]
        signals_were_blocked = self.video_table.signalsBlocked()
        self.video_table.blockSignals(True)
        try:
            self.video_table.setRowCount(0)
            for video in videos:
                row = self.video_table.rowCount()
                self.video_table.insertRow(row)
                checked = QTableWidgetItem()
                checked.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                checked.setCheckState(
                    Qt.CheckState.Checked if selected is None or video.path in selected else Qt.CheckState.Unchecked
                )
                checked.setData(Qt.ItemDataRole.UserRole, video.path)
                self.video_table.setItem(row, 0, checked)
                self.video_table.setItem(row, 1, QTableWidgetItem(str(row + 1)))
                self.video_table.setItem(row, 2, QTableWidgetItem(""))
                name = QTableWidgetItem(video.name)
                name.setToolTip(video.path)
                self.video_table.setItem(row, 3, name)
                self.video_table.setItem(row, 4, QTableWidgetItem(video.status))
        finally:
            self.video_table.blockSignals(signals_were_blocked)
        self._refresh_video_groups()
        if self.video_table.rowCount():
            self.video_table.setCurrentCell(0, 3)
            self.video_table.selectRow(0)
        self._update_video_actions()

    def _update_video_actions(self) -> None:
        row = self.video_table.currentRow()
        self.video_up_button.setEnabled(row > 0)
        self.video_down_button.setEnabled(0 <= row < self.video_table.rowCount() - 1)

    def _video_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            self._refresh_video_groups()

    def _update_video_previews(self) -> None:
        selected = self._selected_videos()
        path = selected[0] if selected else ""
        panel = self.step_panels.get(StepId.STT)
        if isinstance(panel, SpeechToTextProviderPanel):
            panel.set_preview_video(path)
        self.render.set_preview_video(path)

    def _refresh_video_groups(self, *_args: object) -> None:
        if not hasattr(self, "video_table"):
            return
        size = max(1, self.story_group_size.value())
        position = 0
        signals_were_blocked = self.video_table.signalsBlocked()
        self.video_table.blockSignals(True)
        try:
            for row in range(self.video_table.rowCount()):
                checked = self.video_table.item(row, 0)
                group = self.video_table.item(row, 2)
                if group is None:
                    continue
                if checked is not None and checked.checkState() == Qt.CheckState.Checked:
                    position += 1
                    group.setText(str((position - 1) // size + 1))
                else:
                    group.setText("—")
        finally:
            self.video_table.blockSignals(signals_were_blocked)
        self._update_video_previews()

    def _move_video(self, offset: int) -> None:
        row = self.video_table.currentRow()
        target = row + offset
        if row < 0 or not 0 <= target < self.video_table.rowCount():
            return
        self.video_table.blockSignals(True)
        try:
            current = [self.video_table.takeItem(row, column) for column in range(self.video_table.columnCount())]
            other = [self.video_table.takeItem(target, column) for column in range(self.video_table.columnCount())]
            for column, item in enumerate(current):
                self.video_table.setItem(target, column, item)
            for column, item in enumerate(other):
                self.video_table.setItem(row, column, item)
            for index in range(self.video_table.rowCount()):
                self.video_table.item(index, 1).setText(str(index + 1))
            self._refresh_video_groups()
            self.video_table.setCurrentCell(target, 3)
            self.video_table.selectRow(target)
            self.video_table.scrollToItem(self.video_table.item(target, 3))
        finally:
            self.video_table.blockSignals(False)
        self._update_video_actions()

    def video_order_paths(self) -> list[str]:
        return [
            str(self.video_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
            for row in range(self.video_table.rowCount())
        ]

    def _selected_videos(self) -> list[str]:
        return [
            str(self.video_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
            for row in range(self.video_table.rowCount())
            if self.video_table.item(row, 0).checkState() == Qt.CheckState.Checked
        ]

    def _translation_values(self) -> dict[str, Any]:
        values = dict(self.translation.settings())
        story_provider = getattr(self, "_story_provider", "")
        if story_provider:
            values["story_provider"] = story_provider
        return values

    def settings_values(self) -> dict[str, dict[str, Any]]:
        return {
            StepId.EXTRACT.value: self.step_panels[StepId.EXTRACT].values(),
            StepId.STT.value: self.step_panels[StepId.STT].values(),
            StepId.TRANSLATE.value: self._translation_values(),
            StepId.TTS.value: self.tts.values(),
            StepId.SYNC.value: self.step_panels[StepId.SYNC].values(),
            StepId.BUILD_AUDIO.value: self.step_panels[StepId.BUILD_AUDIO].values(),
            StepId.RENDER.value: self.render.values(),
        }

    def values(self) -> dict[str, Any]:
        return {
            "name": self.name.text().strip(),
            "input_folder": self.input_folder.text().strip(),
            "selected_videos": self._selected_videos(),
            "parent_folder": self.location.text().strip(),
            "source_language": self.source_language.currentText(),
            "target_language": self.target_language.currentText(),
            "batch_settings": self.settings_values(),
            "story_group_size": self.story_group_size.value(),
        }

    def _load_project(self, project: BatchProject) -> None:
        self._story_provider = str(
            project.batch_settings.get(StepId.TRANSLATE.value, {}).get("story_provider", "")
        )
        self.name.setText(project.name)
        self.name.setReadOnly(True)
        self.input_folder.setText(project.input_folder)
        self.input_folder.setReadOnly(True)
        self.choose_input_button.setEnabled(False)
        self.location.setText(str(project.root_path.parent))
        self.location.setReadOnly(True)
        self.choose_location_button.setEnabled(False)
        self.source_language.setCurrentText(project.source_language)
        self.target_language.setCurrentText(project.target_language)
        self.story_group_size.setValue(project.story_group_size)
        existing_paths = {str(Path(video.source_path).resolve()) for video in project.videos}
        self._existing_video_paths = existing_paths
        self._load_videos(project.input_folder, existing_paths)
        for row in range(self.video_table.rowCount()):
            item = self.video_table.item(row, 0)
            path = str(item.data(Qt.ItemDataRole.UserRole)) if item else ""
            if item and str(Path(path).resolve()) in existing_paths:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        settings = project.batch_settings
        for step, panel in self.step_panels.items():
            panel.set_values(dict(settings.get(step.value, {})))
        self._set_translation_values(dict(settings.get(StepId.TRANSLATE.value, {})))
        self.tts.set_values(dict(settings.get(StepId.TTS.value, {})))
        self.render.set_values(dict(settings.get(StepId.RENDER.value, {})))

    def _set_translation_values(self, values: dict[str, Any]) -> None:
        values = with_defaults(StepId.TRANSLATE, values)
        provider = str(values["provider"])
        component = self.translation.set_default_provider(provider)
        shared = self.translation.shared_settings
        for key, target in (("model", component), ("proper_name_mode", shared)):
            control = getattr(target, key, None)
            if isinstance(control, QComboBox):
                control.setCurrentText(str(values[key]))
        for key in ("batch_size", "video_story_group_size"):
            control = getattr(shared, key, None)
            if isinstance(control, QSpinBox):
                control.setValue(int(values[key]))
        all_project_segments = shared.all_project_segments
        if isinstance(all_project_segments, QCheckBox):
            all_project_segments.setChecked(
                bool(values["all_project_segments"])
            )
        auto_adjacent_cleanup = shared.auto_adjacent_cleanup
        if isinstance(auto_adjacent_cleanup, QCheckBox):
            auto_adjacent_cleanup.setChecked(bool(values["auto_adjacent_cleanup"]))
        shared.review_step3.setChecked(bool(values["review_step3"]))
        speaker_context = getattr(component, "speaker_context_translation", None)
        if isinstance(speaker_context, QCheckBox):
            speaker_context.setChecked(bool(values["speaker_context_translation"]))
        project_url = getattr(component, "project_url", None)
        if isinstance(project_url, QLineEdit):
            project_url.setText(str(values["project_url"]))
        self.translation.set_prompt_template(
            str(values["prompt_template"])
        )

    def _validate_and_accept(self) -> None:
        if not self.name.text().strip():
            self.navigation.setCurrentRow(0)
            QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng nhập tên project.")
            return
        if not self.location.text().strip():
            self.navigation.setCurrentRow(0)
            QMessageBox.warning(self, "Thiếu nơi lưu", "Vui lòng chọn nơi lưu project.")
            return
        if not Path(self.input_folder.text().strip()).is_dir():
            self.navigation.setCurrentRow(0)
            QMessageBox.warning(self, "Thiếu input", "Vui lòng chọn thư mục input hợp lệ.")
            return
        if not self._selected_videos():
            self.navigation.setCurrentRow(0)
            QMessageBox.warning(self, "Chưa chọn video", "Vui lòng chọn ít nhất một video.")
            return
        if self.source_language.currentText() == self.target_language.currentText():
            self.navigation.setCurrentRow(0)
            QMessageBox.warning(self, "Ngôn ngữ không hợp lệ", "Ngôn ngữ nguồn và đích cần khác nhau.")
            return
        translation = self._translation_values()
        try:
            load_prompt_template(
                str(translation.get("provider", default_value(StepId.TRANSLATE, "provider"))),
                str(translation.get("prompt_template", default_value(StepId.TRANSLATE, "prompt_template"))),
            )
        except (OSError, ValueError) as exc:
            self.navigation.setCurrentRow(3)
            QMessageBox.warning(self, "Prompt không hợp lệ", str(exc))
            return
        tts = self.tts.values()
        if tts.get("provider") == PIPER_PROVIDER and not tts.get("model_path"):
            self.navigation.setCurrentRow(4)
            QMessageBox.warning(self, "Thiếu model Piper", "Vui lòng chọn voice model Piper (.onnx).")
            return
        if tts.get("reference_voice") and not tts.get("voice_consent"):
            self.navigation.setCurrentRow(4)
            QMessageBox.warning(self, "Chưa xác nhận quyền giọng", "Hãy xác nhận quyền sử dụng giọng tham chiếu.")
            return
        font = self.render.subtitle_font.currentText().strip()
        if not _SUBTITLE_FONT_PATTERN.fullmatch(font):
            self.navigation.setCurrentRow(self.navigation.count() - 1)
            QMessageBox.warning(self, "Font phụ đề không hợp lệ", "Hãy nhập tên font bằng chữ, số, dấu cách, dấu chấm hoặc gạch nối.")
            return
        for control in (
            self.render.subtitle_text_color,
            self.render.subtitle_outline_color,
            self.render.subtitle_shadow_color,
        ):
            if not re.fullmatch(r"#[0-9A-Fa-f]{6}", control.color_value.strip()):
                self.navigation.setCurrentRow(self.navigation.count() - 1)
                QMessageBox.warning(self, "Màu phụ đề không hợp lệ", "Hãy mở ô màu phụ đề và chọn lại màu.")
                return
        self.accept()






