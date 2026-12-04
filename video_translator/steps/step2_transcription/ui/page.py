import csv
import json
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from video_translator.common.models import StepId, StepStatus
from video_translator.config.step_defaults import default_value, with_defaults
from video_translator.errors import UserFacingError
from video_translator.steps.step2_transcription.csv_exchange import export_segments
from video_translator.ui.transcript_timeline_dialog import TranscriptTimelineDialog
from video_translator.ui.components import Card, ProviderPanel
from video_translator.ui.specs import DEVICE_FIELD, FieldSpec, ProviderSpec, StepSpec
from video_translator.ui.steps.base import StepPage

from ..ocr_engine import IMAGE_MODES, MODEL_SIZES, OCR_METHODS, SEEK_MODES
from ..ocr_region import resolve_region
from .ocr_region_picker import OcrRegionPicker


class SpeechToTextProviderPanel(ProviderPanel):
    def __init__(self, providers) -> None:
        super().__init__(providers)
        self.region_picker = OcrRegionPicker()
        self.region_picker.set_region(resolve_region({}))
        controls = self.controls[0]
        enabled = controls["ocr_enabled"]
        enabled.setToolTip("Step 1.5 tạo SRT bằng Whisper rồi dùng bản đó để tạo file _ocr.srt.")
        default_model = controls["ocr_default_model"]
        form = self.stack.widget(0).layout()
        if isinstance(form, QFormLayout):
            self._group_fields(form, controls["model"], controls["device"], controls["compute_type"])
            self._group_checkboxes(form, controls["diarization"], controls["merge_contained_adjacent_segments"])
            checkbox_row, _ = form.getWidgetPosition(enabled)
            form.insertRow(checkbox_row + 1, self.region_picker)
            scan_fields = self._group_fields(
                form, controls["ocr_interval_seconds"], controls["ocr_short_interval_seconds"],
                controls["ocr_extension_seconds"],
            )
            ocr_options = self._group_checkboxes(form, controls["ocr_short_fallback"], default_model)
            model_fields = self._group_fields(
                form, controls["ocr_det_model"], controls["ocr_rec_model"],
                controls["ocr_image_mode"], controls["ocr_method"],
            )
            read_fields = self._group_fields(form, controls["ocr_seek_mode"], controls["ocr_text_score"])
            ocr_rows = (self.region_picker, scan_fields, ocr_options, model_fields, read_fields)

            def set_ocr_rows(visible: bool) -> None:
                for row in ocr_rows:
                    form.setRowVisible(row, visible)

            enabled.toggled.connect(set_ocr_rows)
            set_ocr_rows(enabled.isChecked())

        def set_model_controls(use_defaults: bool) -> None:
            controls["ocr_det_model"].setDisabled(use_defaults)
            controls["ocr_rec_model"].setDisabled(use_defaults)

        default_model.toggled.connect(set_model_controls)
        set_model_controls(default_model.isChecked())

    @staticmethod
    def _group_fields(form: QFormLayout, *controls: QWidget) -> QWidget:
        row_index, _ = form.getWidgetPosition(controls[0])
        group = QWidget()
        grid = QGridLayout(group)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        for column, control in enumerate(controls):
            row = form.takeRow(control)
            label = row.labelItem.widget()
            if isinstance(label, QLabel):
                label.setWordWrap(True)
                label.setBuddy(control)
            grid.addWidget(label, 0, column, Qt.AlignmentFlag.AlignBottom)
            grid.addWidget(control, 1, column)
            grid.setColumnStretch(column, 1)
        form.insertRow(row_index, group)
        return group

    @staticmethod
    def _group_checkboxes(form: QFormLayout, first: QWidget, second: QWidget) -> QWidget:
        row_index, _ = form.getWidgetPosition(first)
        form.takeRow(first)
        form.takeRow(second)
        group = QWidget()
        row = QFormLayout(group)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(12)
        row.setVerticalSpacing(4)
        row.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        row.addRow(first, second)
        form.insertRow(row_index, group)
        return group

    def set_preview_video(self, path: str) -> None:
        self.region_picker.set_video(path)

    def set_values(self, values: dict[str, object]) -> None:
        self.region_picker.set_region(resolve_region(values))
        super().set_values(with_defaults(StepId.STT, values))

    def values(self) -> dict[str, object]:
        values = super().values()
        if self.region_picker.region is not None:
            values["ocr_region_normalized"] = list(self.region_picker.region)
        return values


class SpeechToTextStepPage(StepPage):
    SPEC = StepSpec(
        StepId.STT,
        "02",
        "SRT to Segments",
        "Step 1.5 tạo SRT; Step 2 chuyển SRT thành segment cho Step 3.",
        (
            ProviderSpec(default_value(StepId.STT, "provider"), (
                FieldSpec("model", "Model", "choice", default_value(StepId.STT, "model"), ("medium", "large-v2", "large-v3")),
                DEVICE_FIELD,
                FieldSpec("compute_type", "Kiểu tính toán", "choice", default_value(StepId.STT, "compute_type"), ("int8_float32", "float16", "float32")),
                FieldSpec("diarization", "Speaker diarization", "checkbox", default_value(StepId.STT, "diarization")),
                FieldSpec(
                    "merge_contained_adjacent_segments",
                    "Gộp segment liền kề",
                    "checkbox",
                    default_value(StepId.STT, "merge_contained_adjacent_segments"),
                ),
                FieldSpec(
                    "ocr_enabled", "OCR", "checkbox",
                    default_value(StepId.STT, "ocr_enabled"),
                ),
                FieldSpec(
                    "ocr_interval_seconds", "Bước quét SRT > 2 ký tự", "float",
                    default_value(StepId.STT, "ocr_interval_seconds"),
                    minimum=0.01, maximum=60.0, suffix=" giây",
                ),
                FieldSpec(
                    "ocr_short_interval_seconds", "Bước quét SRT ≤ 2 ký tự", "float",
                    default_value(StepId.STT, "ocr_short_interval_seconds"),
                    minimum=0.01, maximum=60.0, suffix=" giây",
                ),
                FieldSpec(
                    "ocr_extension_seconds", "Mở rộng cửa sổ quét mỗi phía", "float",
                    default_value(StepId.STT, "ocr_extension_seconds"),
                    minimum=0.0, maximum=1_000_000.0, suffix=" giây",
                ),
                FieldSpec(
                    "ocr_short_fallback", "SRT ≤ 2 ký tự thiếu OCR: ghi B+ kèm nội dung SRT", "checkbox",
                    default_value(StepId.STT, "ocr_short_fallback"),
                ),
                FieldSpec(
                    "ocr_default_model", "Default V10 (model mặc định RapidOCR)", "checkbox",
                    default_value(StepId.STT, "ocr_default_model"),
                ),
                FieldSpec(
                    "ocr_det_model", "Detection (PP-OCRv6)", "choice",
                    default_value(StepId.STT, "ocr_det_model"), MODEL_SIZES,
                ),
                FieldSpec(
                    "ocr_rec_model", "Recognition (PP-OCRv6)", "choice",
                    default_value(StepId.STT, "ocr_rec_model"), MODEL_SIZES,
                ),
                FieldSpec(
                    "ocr_image_mode", "Xử lý ảnh", "choice",
                    default_value(StepId.STT, "ocr_image_mode"), IMAGE_MODES,
                ),
                FieldSpec(
                    "ocr_method", "Chế độ OCR", "choice",
                    default_value(StepId.STT, "ocr_method"), OCR_METHODS,
                ),
                FieldSpec(
                    "ocr_seek_mode", "Đọc frame", "choice",
                    default_value(StepId.STT, "ocr_seek_mode"), SEEK_MODES,
                ),
                FieldSpec(
                    "ocr_text_score", "Ngưỡng tin cậy OCR", "float",
                    default_value(StepId.STT, "ocr_text_score"), minimum=0.0, maximum=1.0,
                ),
            )),
        ),
    )

    def __init__(self, state) -> None:
        self._chain_running = False
        self._processing = False
        super().__init__(state)

    def refresh(self) -> None:
        super().refresh()
        result = self.state.results.get(StepId.STT)
        if result and result.metadata.get("srt_only"):
            self.status.setText("SRT SẴN SÀNG · CHƯA TẠO SEGMENT")

    def _build_result_column(self) -> QVBoxLayout:
        column = super()._build_result_column()
        self.table.hide()
        column.setAlignment(column.itemAt(0).widget(), Qt.AlignmentFlag.AlignTop)
        column.addStretch(1)
        return column

    def _fit_compact_artifacts(self) -> None:
        self.artifacts.setFixedHeight(76)

    def _show_result(self, result) -> None:
        self._show_result_without_segments(result)

    def _table_cell_changed(self, row: int, column: int) -> None:
        if column != 5:
            super()._table_cell_changed(row, column)

    def _build_header(self) -> QHBoxLayout:
        header = super()._build_header()
        self.rerun_chain_button = QPushButton("Chạy lại Step 2 → 7")
        self.rerun_chain_button.setObjectName("primaryButton")
        self.rerun_chain_button.clicked.connect(
            lambda: self.run_from_here_requested.emit(self.spec.step.value)
        )
        header.addWidget(self.rerun_chain_button)
        return header

    def _refresh_rerun_button(self) -> None:
        if not hasattr(self, "rerun_chain_button"):
            return
        busy = self._processing or self._chain_running
        self.rerun_chain_button.setEnabled(
            not busy and self.state.can_run(self.spec.step)
        )
        self.rerun_chain_button.setText(
            "Đang chạy Step 2 → 7…" if busy else "Chạy lại Step 2 → 7"
        )

    def set_chain_running(self, running: bool) -> None:
        self._chain_running = running
        self._refresh_rerun_button()

    def build_special_card(self) -> Card:
        card = Card("Audio input", "Chọn candidate Voice hoặc Original Mix được tạo ở Step 1.")
        self.audio_input = QComboBox()
        self.audio_input.currentIndexChanged.connect(self._input_changed)
        card.content_layout.addWidget(self.audio_input)
        return card

    def refresh_special(self) -> None:
        current = (self.state.selected_audio_candidate_id, self.state.selected_audio_stem)
        self.audio_input.blockSignals(True)
        self.audio_input.clear()
        selected_index = -1
        for candidate in self.state.audio_candidates.values():
            for stem in candidate.stems:
                if stem not in {"voice", "original"}:
                    continue
                self.audio_input.addItem(
                    f"{candidate.label} · {stem.title()}",
                    (candidate.id, stem),
                )
                value = self.audio_input.itemData(self.audio_input.count() - 1)
                if (
                    isinstance(value, (tuple, list))
                    and len(value) == 2
                    and (str(value[0]), str(value[1])) == current
                ):
                    selected_index = self.audio_input.count() - 1
        self.audio_input.setCurrentIndex(selected_index)
        self.audio_input.blockSignals(False)
        if hasattr(self, "transcript_combo") and not getattr(self, "_processing", False):
            self._refresh_transcripts()
        self._refresh_rerun_button()

    def set_busy(self, busy: bool) -> None:
        self._processing = busy
        super().set_busy(busy)
        self._refresh_rerun_button()
        if hasattr(self, "timeline_button"):
            self.timeline_button.setDisabled(busy)
        if hasattr(self, "import_button"):
            self.import_button.setDisabled(busy)
        if hasattr(self, "export_csv_button"):
            self.export_csv_button.setDisabled(busy)
            self.import_csv_button.setDisabled(busy)
        if not busy and hasattr(self, "transcript_combo"):
            self._refresh_transcripts(prefer_selected=True)

    def build_result_extra(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        title = QLabel("Chọn output transcript")
        title.setObjectName("cardTitle")
        layout.addWidget(title)

        self.transcript_combo = QComboBox()
        self.transcript_combo.currentIndexChanged.connect(self._transcript_changed)
        layout.addWidget(self.transcript_combo)

        self.transcript_info = QLabel("Chưa có transcript")
        self.transcript_info.setObjectName("muted")
        self.transcript_info.setWordWrap(True)
        layout.addWidget(self.transcript_info)

        self.import_button = QPushButton("Nhập TXT/SRT thành output mới")
        self.import_button.clicked.connect(self._import_text_file)
        self.export_csv_button = QPushButton("Xuất CSV")
        self.export_csv_button.clicked.connect(self._export_csv)
        self.import_csv_button = QPushButton("Nhập CSV thành output mới")
        self.import_csv_button.clicked.connect(self._import_csv)
        import_actions = QHBoxLayout()
        import_actions.addWidget(self.import_button)
        import_actions.addWidget(self.export_csv_button)
        import_actions.addWidget(self.import_csv_button)
        import_actions.addStretch()
        layout.addLayout(import_actions)

        actions = QHBoxLayout()
        self.timeline_button = QPushButton("Kiểm tra / sửa timeline")
        self.timeline_button.clicked.connect(self._open_timeline_editor)
        use_button = QPushButton("Dùng làm input Step 3")
        use_button.clicked.connect(self._select_for_step_three)
        open_file = QPushButton("Mở file")
        open_file.clicked.connect(self._open_transcript)
        open_folder = QPushButton("Mở thư mục")
        open_folder.clicked.connect(self._open_transcript_folder)
        delete_button = QPushButton("Xóa transcript")
        delete_button.clicked.connect(self._delete_transcript)
        actions.addWidget(self.timeline_button)
        actions.addWidget(use_button)
        actions.addWidget(open_file)
        actions.addWidget(open_folder)
        actions.addWidget(delete_button)
        actions.addStretch()
        layout.addLayout(actions)
        return container

    def _refresh_transcripts(self, prefer_selected: bool = False) -> None:
        self.transcript_combo.blockSignals(True)
        self.transcript_combo.clear()
        srt_result = self.state.results.get(StepId.STT)
        if srt_result and srt_result.metadata.get("srt_only"):
            self.transcript_combo.addItem("SRT mới nhất · chưa chuyển thành segment", "__srt__")
        for candidate in self.newest_candidates(self.state.transcript_candidates.values()):
            suffix = (
                "  [Input Step 3]"
                if candidate.id == self.state.selected_transcript_candidate_id
                else ""
            )
            self.transcript_combo.addItem(f"{candidate.label}{suffix}", candidate.id)
        self.transcript_combo.setCurrentIndex(0 if self.transcript_combo.count() else -1)
        self.transcript_combo.blockSignals(False)
        self._transcript_changed()

    def _transcript_changed(self, *_: object) -> None:
        if self.transcript_combo.currentData() == "__srt__":
            result = self.state.results.get(StepId.STT)
            path = result.artifacts.get("srt", "") if result else ""
            self.transcript_info.setText(f"SRT đã lưu · Chưa tạo segment cho Step 3\n{path}")
            self.timeline_button.setEnabled(False)
            self.import_button.setEnabled(self.state.can_run(StepId.STT) and not self._processing)
            self.export_csv_button.setEnabled(False)
            self.import_csv_button.setEnabled(False)
            self.show_candidate_result(result)
            return
        candidate = self._current_transcript()
        if not candidate:
            self.transcript_info.setText("Chưa có transcript")
            self.timeline_button.setEnabled(False)
            self.import_button.setEnabled(self.state.can_run(StepId.STT) and not self._processing)
            self.export_csv_button.setEnabled(False)
            self.import_csv_button.setEnabled(False)
            self.show_candidate_result(None)
            return
        status = "Sẵn sàng" if Path(candidate.path).is_file() else "File không tồn tại"
        model = str(candidate.metadata.get("model", ""))
        device = str(candidate.metadata.get("actual_device", ""))
        details = " · ".join(
            value
            for value in (model, device, f"{candidate.segment_count} segment", status)
            if value
        )
        self.transcript_info.setText(f"{details}\n{candidate.path}")
        result = self.state.candidate_result(StepId.STT, candidate.id)
        count = int(result.metadata.get("timeline_error_count", 0)) if result else 0
        self.timeline_button.setText(f"Kiểm tra / sửa timeline ({count})")
        self.timeline_button.setEnabled(result is not None and not self._processing)
        self.import_button.setEnabled(self.state.can_run(StepId.STT) and not self._processing)
        self.export_csv_button.setEnabled(Path(candidate.path).is_file() and not self._processing)
        self.import_csv_button.setEnabled(Path(candidate.path).is_file() and not self._processing)
        self.show_candidate_result(result)

    def _export_csv(self) -> None:
        candidate = self._current_transcript()
        if not candidate:
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Xuất segment Step 2 ra CSV",
            str(Path(candidate.path).parent.parent / f"{candidate.id}.csv"), "CSV (*.csv)",
        )
        if not destination:
            return
        try:
            payload = json.loads(Path(candidate.path).read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
                raise ValueError("Output Step 2 không có danh sách segment hợp lệ.")
            export_segments(payload["segments"], Path(destination))
        except (OSError, ValueError, TypeError, KeyError, UnicodeError, csv.Error) as exc:
            QMessageBox.warning(self, "Không thể xuất CSV", str(exc))
            return
        QMessageBox.information(self, "Đã xuất CSV", f"Đã xuất {destination}")

    def _import_csv(self) -> None:
        candidate = self._current_transcript()
        if not candidate:
            return
        if any(status == StepStatus.RUNNING for status in self.state.statuses.values()):
            QMessageBox.information(self, "Pipeline đang chạy", "Hãy chờ step hiện tại hoàn thành rồi nhập CSV.")
            return
        source, _ = QFileDialog.getOpenFileName(
            self, "Nhập CSV thành output Step 2 mới", "", "CSV (*.csv)",
        )
        if not source:
            return
        try:
            imported = self.state.import_transcript_csv(candidate.id, source)
        except (OSError, ValueError, TypeError, KeyError, UnicodeError, csv.Error) as exc:
            QMessageBox.warning(self, "Không thể nhập CSV", str(exc))
            return
        self._refresh_transcripts(prefer_selected=True)
        QMessageBox.information(
            self, "Đã tạo output Step 2 mới",
            f"Đã nhập {imported.segment_count} segment và chọn làm input Step 3. "
            "Nếu còn lỗi timeline, hãy mở Kiểm tra / sửa timeline.\n\n"
            f"{imported.path}",
        )

    def _import_text_file(self) -> None:
        if any(status == StepStatus.RUNNING for status in self.state.statuses.values()):
            QMessageBox.information(self, "Pipeline đang chạy", "Hãy chờ step hiện tại hoàn thành rồi nhập file.")
            return
        source, _ = QFileDialog.getOpenFileName(
            self, "Nhập text vào Step 2", "", "Text và phụ đề (*.txt *.srt)",
        )
        if not source:
            return
        candidate = self._current_transcript()
        try:
            imported = self.state.import_transcript_text(source, candidate.id if candidate else "")
        except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
            QMessageBox.warning(self, "Nhập transcript thất bại", f"File: {source}\n\n{exc}")
            return
        self._refresh_transcripts(prefer_selected=True)
        status = (
            "Transcript còn lỗi timeline; mở Kiểm tra / sửa timeline trước khi chạy Step 3."
            if self.state.statuses[StepId.STT] == StepStatus.ERROR
            else "Output mới đã được chọn làm input Step 3."
        )
        QMessageBox.information(
            self, "Đã nhập transcript",
            f"Đã tạo {imported.segment_count} segment. {status}\n\n{imported.path}",
        )

    def _open_timeline_editor(self) -> None:
        candidate = self._current_transcript()
        result = self.state.candidate_result(StepId.STT, candidate.id) if candidate else None
        if result is None:
            QMessageBox.information(self, "Không thể mở", "Không đọc được output transcript.")
            return
        dialog = TranscriptTimelineDialog(
            candidate, result.segments,
            candidate.id == self.state.selected_transcript_candidate_id, self,
        )
        dialog.save_requested.connect(
            lambda candidate_id, updates: self._save_timeline(candidate_id, updates, dialog)
        )
        dialog.exec()

    def _save_timeline(self, candidate_id, updates, dialog) -> None:
        try:
            self.state.save_transcript_candidate_edits(candidate_id, updates)
        except UserFacingError as exc:
            message = exc.error_message
            QMessageBox.warning(self, message.title, message.message + "\n" + message.suggestion)
            return
        except OSError as exc:
            QMessageBox.warning(self, "Không thể lưu transcript", str(exc))
            return
        dialog.save_succeeded()
        self._refresh_transcripts(prefer_selected=True)

    def _current_transcript(self):
        return self.state.transcript_candidate(str(self.transcript_combo.currentData() or ""))

    def _select_for_step_three(self) -> None:
        candidate = self._current_transcript()
        if candidate and self.state.select_transcript_candidate(candidate.id):
            self._refresh_transcripts()
            return
        QMessageBox.information(self, "Không thể chọn", "File transcript không tồn tại hoặc không hợp lệ.")

    def _open_transcript(self) -> None:
        candidate = self._current_transcript()
        path = candidate.path if candidate else self._current_srt_path()
        if path and Path(path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_transcript_folder(self) -> None:
        candidate = self._current_transcript()
        path = candidate.path if candidate else self._current_srt_path()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _current_srt_path(self) -> str:
        if self.transcript_combo.currentData() != "__srt__":
            return ""
        result = self.state.results.get(StepId.STT)
        return str(result.artifacts.get("srt", "")) if result else ""

    def _delete_transcript(self) -> None:
        candidate = self._current_transcript()
        if not candidate:
            return
        answer = QMessageBox.question(
            self,
            "Xóa transcript",
            f"Xóa {candidate.label} và file transcript của lần chạy này?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        path = Path(candidate.path)
        if self.state.project:
            root = self.state.project.path("transcripts").resolve()
            target = path.resolve()
            if target.is_relative_to(root) and target.is_file():
                target.unlink()
                if target.parent != root and target.parent.is_dir():
                    shutil.rmtree(target.parent, ignore_errors=True)
        self.state.remove_transcript_candidate(candidate.id)
        self._refresh_transcripts()

    def _input_changed(self, *_: object) -> None:
        value = self.audio_input.currentData()
        if isinstance(value, (tuple, list)) and len(value) == 2:
            self.state.select_audio_input(str(value[0]), str(value[1]))

    def settings(self) -> dict[str, object]:
        values = super().settings()
        values["input_audio"] = self.state.audio_input_path()
        values["input_candidate_id"] = self.state.selected_audio_candidate_id
        values["input_stem"] = self.state.selected_audio_stem
        return values


