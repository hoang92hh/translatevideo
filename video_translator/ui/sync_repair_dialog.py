from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


_HAN_PATTERN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f\U00030000-\U000323af]")


def _comparison_words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())


def _has_source_repetition(text: str) -> bool:
    normalized = "".join(
        char for char in unicodedata.normalize("NFC", text).casefold()
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )
    # The repeated unit must cover the entire source, not just a phrase inside it.
    for size in range(1, len(normalized) // 2 + 1):
        if len(normalized) % size == 0:
            unit = normalized[:size]
            if unit * (len(normalized) // size) == normalized:
                return True
    return False


class SyncRepairDialog(QDialog):
    ai_requested = Signal(object)
    process_requested = Signal(object)
    borrow_requested = Signal()
    draft_changed = Signal(int, object)
    video_changed = Signal(str)
    model_toggle_requested = Signal()

    SELECT_COLUMN = 0
    STATUS_COLUMN = 1
    SEQ_COLUMN = 2
    ID_COLUMN = 3
    START_COLUMN = 4
    END_COLUMN = 5
    SPEAKER_COLUMN = 6
    SOURCE_COLUMN = 7
    ORIGINAL_COLUMN = 8
    CURRENT_COLUMN = 9
    TIMING_COLUMN = 10
    NOTE_COLUMN = 11
    RESOLVED_ROLE = Qt.ItemDataRole.UserRole.value + 1
    CONTEXT_ROLE = Qt.ItemDataRole.UserRole.value + 2

    def __init__(
        self,
        candidate_id: str,
        payload: dict[str, Any],
        parent=None,
        *,
        show_all: bool = False,
        target_language: str = "",
        videos: list[tuple[str, str]] | None = None,
        video_id: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("syncRepairDialog")
        self.candidate_id = candidate_id
        self._busy = False
        self.show_all = show_all
        self.target_language = target_language
        self._default_visible_indexes: set[int] = set()
        self._row_by_segment_id: dict[int, int] = {}
        self._row_cache: dict[int, dict[str, object]] = {}
        self._model_available = False
        self.setWindowTitle("Xử lý segment quá thời lượng")
        screen = QGuiApplication.screenAt(self.mapToGlobal(self.rect().center()))
        screen = screen or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                max(960, round(available.width() * 0.9)),
                max(540, round(available.height() * 0.9)),
            )
        else:
            self.resize(1280, 720)

        layout = QVBoxLayout(self)
        if videos is not None and not show_all:
            selectors = QHBoxLayout()
            selectors.addWidget(QLabel("Video"))
            self.video_combo = QComboBox()
            for name, item_id in videos:
                self.video_combo.addItem(name, item_id)
            self.video_combo.setCurrentIndex(self.video_combo.findData(video_id))
            self.video_combo.currentIndexChanged.connect(self._video_changed)
            selectors.addWidget(self.video_combo, 1)
            selectors.addWidget(QLabel("Lỗi"))
            self.error_combo = QComboBox()
            self.error_combo.currentIndexChanged.connect(self._error_changed)
            selectors.addWidget(self.error_combo, 1)
            layout.addLayout(selectors)
        description = QLabel(
            "Popup hiển thị segment từng lỗi cùng segment liền trước/sau. Checkbox dùng cho cả AI và tạo voice. "
            "Bạn có thể đổi Start, End, Speaker và sửa cột “Nội dung hiện tại”; nút tạo voice chỉ xử lý các row đã chọn."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        search_actions = QHBoxLayout()
        self.search_input = QLineEdit()
        language_label = f" {target_language}" if target_language else ""
        self.search_input.setPlaceholderText(f"Tìm trong nội dung hiện tại{language_label}…")
        self.search_input.returnPressed.connect(self._apply_search)
        self.search_button = QPushButton("Tìm kiếm")
        self.search_button.clicked.connect(lambda: self._apply_search())
        search_actions.addWidget(self.search_input, 1)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Tất cả", "all")
        self.filter_combo.addItem("Segment liền kề chứa/trùng trên 80%", "duplicates")
        self.filter_combo.addItem("Segment đang lỗi quá thời lượng", "too_long")
        self.filter_combo.addItem("Câu dịch có tiếng Trung", "translation_chinese")
        self.filter_combo.addItem("Câu nguồn chứa ký tự Latin", "source_latin")
        self.filter_combo.addItem("Câu nguồn có 1 âm tiết", "source_single_syllable")
        self.filter_combo.addItem("Câu nguồn có đoạn lặp", "source_repetition")
        self.filter_combo.currentIndexChanged.connect(lambda _index: self._apply_search())
        search_actions.addWidget(self.filter_combo)
        search_actions.addWidget(self.search_button)
        layout.addLayout(search_actions)

        selection_actions = QHBoxLayout()
        self.select_all_button = QPushButton("Chọn tất cả")
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.clear_all_button = QPushButton("Bỏ chọn tất cả")
        self.clear_all_button.clicked.connect(lambda: self._set_all_checked(False))
        selection_actions.addWidget(self.select_all_button)
        selection_actions.addWidget(self.clear_all_button)
        selection_actions.addStretch()
        layout.addLayout(selection_actions)

        self.table = QTableWidget()
        self.table.setColumnCount(12)
        self.table.setHorizontalHeaderLabels(
            (
                "AI",
                "Trạng thái",
                "Seq",
                "Segment",
                "Start",
                "End",
                "Speaker",
                "Câu nguồn",
                "Bản dịch ban đầu",
                "Nội dung hiện tại",
                "Thời lượng",
                "Ghi chú",
            )
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.resizeSection(self.SELECT_COLUMN, 44)
        header.resizeSection(self.STATUS_COLUMN, 120)
        header.resizeSection(self.SEQ_COLUMN, 48)
        header.resizeSection(self.ID_COLUMN, 80)
        header.resizeSection(self.START_COLUMN, 95)
        header.resizeSection(self.END_COLUMN, 95)
        header.resizeSection(self.SPEAKER_COLUMN, 135)
        header.resizeSection(self.SOURCE_COLUMN, 210)
        header.resizeSection(self.ORIGINAL_COLUMN, 220)
        header.resizeSection(self.CURRENT_COLUMN, 260)
        header.resizeSection(self.TIMING_COLUMN, 170)
        self.table.itemChanged.connect(self._item_changed)
        layout.addWidget(self.table, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        actions = QHBoxLayout()
        self.model_button = QPushButton("Nạp model Step 4")
        self.model_button.clicked.connect(self.model_toggle_requested.emit)
        actions.addWidget(self.model_button)
        self.ai_button = QPushButton("AI chỉnh sửa các segment đã chọn")
        self.ai_button.clicked.connect(self._request_ai)
        self.process_button = QPushButton("Tạo lại voice và đồng bộ")
        self.process_button.setObjectName("primaryButton")
        self.process_button.clicked.connect(self._request_process)
        close_button = QPushButton("Đóng")
        close_button.clicked.connect(self.close)
        actions.addWidget(self.ai_button)
        actions.addWidget(self.process_button)
        actions.addStretch()
        actions.addWidget(close_button)
        layout.addLayout(actions)
        self.load_payload(payload)

    def _video_changed(self, _index: int) -> None:
        if not self._busy:
            self.video_changed.emit(str(self.video_combo.currentData() or ""))

    def _error_changed(self, _index: int) -> None:
        if hasattr(self, "error_combo"):
            self.load_payload(self._payload)

    def set_candidate(self, candidate_id: str, payload: dict[str, Any], video_id: str) -> None:
        candidate_changed = candidate_id != self.candidate_id
        self.candidate_id = candidate_id
        self._row_cache.clear()
        self.table.setRowCount(0)
        if hasattr(self, "video_combo"):
            self.video_combo.blockSignals(True)
            self.video_combo.setCurrentIndex(self.video_combo.findData(video_id))
            self.video_combo.blockSignals(False)
        self.search_input.clear()
        if candidate_changed:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(self.filter_combo.findData("all"))
            self.filter_combo.blockSignals(False)
        if hasattr(self, "error_combo"):
            self.error_combo.blockSignals(True)
            self.error_combo.clear()
            self.error_combo.blockSignals(False)
        self.load_payload(payload)

    def set_videos(self, videos: list[tuple[str, str]]) -> None:
        if not hasattr(self, "video_combo"):
            return
        previous = self.video_combo.currentData()
        previous_index = self.video_combo.currentIndex()
        following_ids = [
            self.video_combo.itemData(index)
            for index in range(previous_index + 1, self.video_combo.count())
        ]
        self.video_combo.blockSignals(True)
        self.video_combo.clear()
        for name, video_id in videos:
            self.video_combo.addItem(name, video_id)
        index = self.video_combo.findData(previous)
        if index < 0:
            indexes_by_id = {video_id: index for index, (_, video_id) in enumerate(videos)}
            index = next(
                (indexes_by_id[video_id] for video_id in following_ids if video_id in indexes_by_id),
                0 if videos else -1,
            )
        self.video_combo.setCurrentIndex(index)
        selected = self.video_combo.currentData()
        self.video_combo.blockSignals(False)
        if selected != previous:
            if selected:
                self._video_changed(self.video_combo.currentIndex())
            else:
                self.set_candidate("", {"segments": []}, "")

    def set_model_state(self, loaded: bool, loading: bool, enabled: bool) -> None:
        self._model_available = enabled
        self.model_button.setText(
            "Đang nạp model Step 4…" if loading else
            "Đóng model Step 4" if loaded else "Nạp model Step 4"
        )
        self.model_button.setEnabled(enabled and not loading and not self._busy)
        if hasattr(self, "video_combo"):
            self.video_combo.setEnabled(not loading and not self._busy)

    @staticmethod
    def _status_text(item: dict[str, Any], is_context: bool = False) -> str:
        status = str(item.get("repair_status", ""))
        if is_context and status not in {"awaiting_voice", "too_long", "error"}:
            return "Lân cận"
        return {
            "pending": "Chưa chỉnh sửa",
            "awaiting_voice": "Chờ tạo voice",
            "too_long": "Chưa đạt",
            "error": "Lỗi",
            "resolved": "Đã xử lý",
        }.get(status, "Đã xử lý" if item.get("status") == "ready" else "Chưa chỉnh sửa")

    def load_payload(self, payload: dict[str, Any], *, processed_ids: set[int] | None = None) -> None:
        self._payload = payload
        self._row_cache.update(self._capture_row_state())
        for segment_id in processed_ids or ():
            self._row_cache.pop(segment_id, None)
        preserved = self._row_cache
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        raw = payload.get("segments", [])
        all_segments = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        speaker_choices = {
            str(item.get("speaker_id", "")).strip()
            for item in all_segments
            if str(item.get("speaker_id", "")).strip()
        }
        source_settings = payload.get("source_tts_settings", {})
        if isinstance(source_settings, dict):
            profiles = source_settings.get("speaker_profiles", {})
            if isinstance(profiles, dict):
                speaker_choices.update(str(key) for key in profiles if str(key).strip())
        ordered_speakers = sorted(speaker_choices)
        error_indexes = {
            index for index, item in enumerate(all_segments) if item.get("status") != "ready"
        }
        if hasattr(self, "error_combo"):
            chosen = self.error_combo.currentData()
            self.error_combo.blockSignals(True)
            self.error_combo.clear()
            self.error_combo.addItem("All — toàn bộ lỗi", None)
            for index in sorted(error_indexes):
                item = all_segments[index]
                detail = str(item.get("error", "")).replace("\n", " ").strip()
                label = f"#{int(item.get('id', index + 1)):04d} · {self._status_text(item)}"
                if detail:
                    label += f" · {detail[:80]}"
                self.error_combo.addItem(
                    label, index
                )
            selected = self.error_combo.findData(chosen)
            self.error_combo.setCurrentIndex(max(0, selected))
            self.error_combo.blockSignals(False)
            if self.error_combo.currentData() is not None:
                error_indexes = {int(self.error_combo.currentData())}
        visible_indexes = set(error_indexes)
        visible_indexes.update(
            index for index, item in enumerate(all_segments)
            if item.get("repair_status") == "awaiting_voice"
            or preserved.get(int(item.get("id", index + 1)), {}).get("awaiting_voice")
        )
        for index in error_indexes:
            if index > 0:
                visible_indexes.add(index - 1)
            if index + 1 < len(all_segments):
                visible_indexes.add(index + 1)
        displayed = (
            list(enumerate(all_segments))
            if self.show_all
            else [(index, all_segments[index]) for index in sorted(visible_indexes)]
        )
        self.table.setRowCount(len(displayed))
        self._default_visible_indexes = set(range(len(displayed)))
        self._row_by_segment_id = {}
        for row, (index, item) in enumerate(displayed):
            segment_id = int(item.get("id", row + 1))
            self._row_by_segment_id[segment_id] = row
            is_resolved = item.get("status") == "ready"
            is_context = (
                not self.show_all
                and index in visible_indexes
                and index not in error_indexes
            )
            selector = QTableWidgetItem()
            selector.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            selector.setCheckState(Qt.CheckState.Unchecked)
            selector.setData(Qt.ItemDataRole.UserRole, segment_id)
            selector.setData(self.RESOLVED_ROLE, is_resolved)
            selector.setData(self.CONTEXT_ROLE, is_context)
            self.table.setItem(row, self.SELECT_COLUMN, selector)
            values = (
                (self.STATUS_COLUMN, self._status_text(item, is_context)),
                (self.SEQ_COLUMN, str(item.get("seq", 1 if item.get("status") != "ready" or item.get("corrected_in_step_5") else 0))),
                (self.ID_COLUMN, f"#{segment_id:04d}"),
                (self.SOURCE_COLUMN, str(item.get("source_text", ""))),
                (self.ORIGINAL_COLUMN, str(item.get("original_translated_text", item.get("translated_text", "")))),
                (self.CURRENT_COLUMN, str(item.get("draft_text", item.get("translated_text", "")))),
                (self.TIMING_COLUMN, (
                    f"TTS {float(item.get('prepared_duration', 0)):.2f}s\n"
                    f"Cho phép {float(item.get('allowed_duration', 0)):.2f}s\n"
                    f"Cần {float(item.get('speed_factor', 1)):.2f}x\n"
                    f"Vay {float(item.get('borrowed_before', 0)):.2f}s trước / "
                    f"{float(item.get('borrowed_after', 0)):.2f}s sau"
                )),
                (self.NOTE_COLUMN, str(item.get("error", ""))),
            )
            for column, value in values:
                cell = QTableWidgetItem(value)
                if column != self.CURRENT_COLUMN:
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == self.CURRENT_COLUMN:
                    cell.setData(Qt.ItemDataRole.UserRole, str(item.get("edit_source", "original")))
                self.table.setItem(row, column, cell)
            current_speaker = str(item.get("draft_speaker_id", item.get("speaker_id", ""))).strip() or "SPEAKER_UNKNOWN"
            speaker = QComboBox()
            speaker.addItems(ordered_speakers)
            if speaker.findText(current_speaker) < 0:
                speaker.addItem(current_speaker)
            speaker.setCurrentText(current_speaker)
            speaker.currentTextChanged.connect(lambda _value, target_row=row: self._speaker_changed(target_row))
            self.table.setCellWidget(row, self.SPEAKER_COLUMN, speaker)
            start = self._time_input(float(item.get("draft_start", item.get("start", 0.0))), row)
            end = self._time_input(float(item.get("draft_end", item.get("end", 0.0))), row)
            self.table.setCellWidget(row, self.START_COLUMN, start)
            self.table.setCellWidget(row, self.END_COLUMN, end)
            saved = preserved.get(segment_id)
            if saved:
                selector.setCheckState(
                    Qt.CheckState.Checked if saved["checked"] else Qt.CheckState.Unchecked
                )
                current = self.table.item(row, self.CURRENT_COLUMN)
                if current:
                    current.setText(str(saved["translated_text"]))
                    current.setData(Qt.ItemDataRole.UserRole, saved["edit_source"])
                if saved["awaiting_voice"]:
                    self.table.item(row, self.STATUS_COLUMN).setText("Chờ tạo voice")
                saved_speaker = str(saved["speaker_id"])
                speaker.blockSignals(True)
                if speaker.findText(saved_speaker) < 0:
                    speaker.addItem(saved_speaker)
                speaker.setCurrentText(saved_speaker)
                speaker.blockSignals(False)
                start.blockSignals(True)
                end.blockSignals(True)
                start.setValue(float(saved["start"]))
                end.setValue(float(saved["end"]))
                start.blockSignals(False)
                end.blockSignals(False)
            self.table.setRowHeight(row, 76)
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self._apply_search()
        self._refresh_actions()

    def refresh_payload(self, payload: dict[str, Any], processed_ids: set[int]) -> None:
        """Patch repaired rows in place; rebuild only when row identity is unavailable."""
        self._payload = payload
        if not processed_ids or not self.table.rowCount():
            self.load_payload(payload, processed_ids=processed_ids)
            return
        raw = payload.get("segments", [])
        all_segments = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        by_id = {
            int(item.get("id", -1)): item
            for item in all_segments
            if str(item.get("id", "")).lstrip("-").isdigit()
        }
        if processed_ids - set(by_id):
            self.load_payload(payload, processed_ids=processed_ids)
            return

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            for segment_id in processed_ids:
                row = self._row_by_segment_id.get(segment_id)
                if row is None:
                    continue
                selector = self.table.item(row, self.SELECT_COLUMN)
                if not selector:
                    continue
                item = by_id[segment_id]
                is_resolved = item.get("status") == "ready"
                is_context = bool(selector.data(self.CONTEXT_ROLE))
                selector.setData(self.RESOLVED_ROLE, is_resolved)
                values = {
                    self.STATUS_COLUMN: self._status_text(item, is_context),
                    self.SEQ_COLUMN: str(item.get(
                        "seq",
                        1 if item.get("status") != "ready" or item.get("corrected_in_step_5") else 0,
                    )),
                    self.SOURCE_COLUMN: str(item.get("source_text", "")),
                    self.ORIGINAL_COLUMN: str(item.get(
                        "original_translated_text",
                        item.get("translated_text", ""),
                    )),
                    self.CURRENT_COLUMN: str(item.get("draft_text", item.get("translated_text", ""))),
                    self.TIMING_COLUMN: (
                        f"TTS {float(item.get('prepared_duration', 0)):.2f}s\n"
                        f"Cho phép {float(item.get('allowed_duration', 0)):.2f}s\n"
                        f"Cần {float(item.get('speed_factor', 1)):.2f}x\n"
                        f"Vay {float(item.get('borrowed_before', 0)):.2f}s trước / "
                        f"{float(item.get('borrowed_after', 0)):.2f}s sau"
                    ),
                    self.NOTE_COLUMN: str(item.get("error", "")),
                }
                for column, value in values.items():
                    cell = self.table.item(row, column)
                    if cell:
                        cell.setText(value)
                current = self.table.item(row, self.CURRENT_COLUMN)
                if current:
                    current.setData(Qt.ItemDataRole.UserRole, str(item.get("edit_source", "original")))

                speaker = self.table.cellWidget(row, self.SPEAKER_COLUMN)
                if isinstance(speaker, QComboBox):
                    speaker.blockSignals(True)
                    speaker_id = str(item.get("speaker_id", "")).strip() or "SPEAKER_UNKNOWN"
                    if speaker.findText(speaker_id) < 0:
                        speaker.addItem(speaker_id)
                    speaker.setCurrentText(speaker_id)
                    speaker.blockSignals(False)
                for column, key in ((self.START_COLUMN, "start"), (self.END_COLUMN, "end")):
                    editor = self.table.cellWidget(row, column)
                    if isinstance(editor, QDoubleSpinBox):
                        editor.blockSignals(True)
                        editor.setValue(float(item.get(key, 0.0)))
                        editor.blockSignals(False)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
        self._apply_search()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        has_selectable_rows = self.table.rowCount() > 0
        self.select_all_button.setEnabled(has_selectable_rows and not self._busy)
        self.clear_all_button.setEnabled(has_selectable_rows and not self._busy)
        self._update_summary()

    def _time_input(self, value: float, row: int) -> QDoubleSpinBox:
        editor = QDoubleSpinBox()
        editor.setDecimals(2)
        editor.setRange(0.0, 999999.99)
        editor.setSingleStep(0.01)
        editor.setKeyboardTracking(False)
        editor.setSuffix(" s")
        editor.setValue(max(0.0, value))
        editor.valueChanged.connect(lambda _value, target_row=row: self._time_changed(target_row))
        return editor

    def _capture_row_state(self) -> dict[int, dict[str, object]]:
        if not hasattr(self, "table"):
            return {}
        result: dict[int, dict[str, object]] = {}
        for row in range(self.table.rowCount()):
            selector = self.table.item(row, self.SELECT_COLUMN)
            content = self.table.item(row, self.CURRENT_COLUMN)
            speaker = self.table.cellWidget(row, self.SPEAKER_COLUMN)
            start = self.table.cellWidget(row, self.START_COLUMN)
            end = self.table.cellWidget(row, self.END_COLUMN)
            if (
                not selector
                or not content
                or not isinstance(speaker, QComboBox)
                or not isinstance(start, QDoubleSpinBox)
                or not isinstance(end, QDoubleSpinBox)
            ):
                continue
            result[int(selector.data(Qt.ItemDataRole.UserRole))] = {
                "checked": selector.checkState() == Qt.CheckState.Checked,
                "translated_text": content.text(),
                "edit_source": content.data(Qt.ItemDataRole.UserRole),
                "awaiting_voice": self._awaiting_voice(row),
                "speaker_id": speaker.currentText(),
                "start": start.value(),
                "end": end.value(),
            }
        return result

    def _apply_search(self) -> None:
        query = self.search_input.text().strip().casefold()
        mode = self.filter_combo.currentData()
        texts = [
            self.table.item(row, self.CURRENT_COLUMN).text()
            for row in range(self.table.rowCount())
        ]
        matches = set(self._default_visible_indexes)
        if mode == "duplicates":
            normalized = [_comparison_words(text) for text in texts]
            raw = self._payload.get("segments", [])
            segments = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
            original_indexes = {
                int(item["id"]): index for index, item in enumerate(segments)
                if str(item.get("id", "")).lstrip("-").isdigit()
            }
            row_indexes = {
                row: original_indexes.get(segment_id)
                for segment_id, row in self._row_by_segment_id.items()
            }
            matches = set()
            for row in range(1, len(normalized)):
                previous_index = row_indexes.get(row - 1)
                if (
                    previous_index is not None
                    and row_indexes.get(row) == previous_index + 1
                    and normalized[row]
                    and normalized[row - 1]
                ):
                    left, right = normalized[row - 1], normalized[row]
                    matched = max(
                        sum(block.size for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
                        for a, b in ((left, right), (right, left))
                    )
                    if matched / min(len(left), len(right)) > 0.8:
                        matches.update((row - 1, row))
        elif mode == "too_long":
            raw = self._payload.get("segments", [])
            segments = raw if isinstance(raw, list) else []
            error_ids = {
                int(item["id"])
                for item in segments
                if isinstance(item, dict)
                and str(item.get("id", "")).lstrip("-").isdigit()
                and item.get("status") != "ready"
                and (
                    item.get("repair_status") == "too_long"
                    or item.get("sync_error_type") == "audio_duration"
                )
            }
            matches = {
                row for segment_id, row in self._row_by_segment_id.items()
                if segment_id in error_ids
            }
        elif mode == "translation_chinese":
            matches = {row for row, text in enumerate(texts) if _HAN_PATTERN.search(text)}
        elif mode in {"source_latin", "source_single_syllable", "source_repetition"}:
            matches = set()
            for row in range(self.table.rowCount()):
                source = unicodedata.normalize("NFC", self.table.item(row, self.SOURCE_COLUMN).text())
                if mode == "source_latin":
                    matched_source = any(
                        char.isalpha() and "LATIN" in unicodedata.name(char, "")
                        for char in source
                    )
                elif mode == "source_single_syllable":
                    spoken = "".join(
                        char for char in source
                        if not char.isspace() and not unicodedata.category(char).startswith("P")
                    )
                    matched_source = bool(_HAN_PATTERN.fullmatch(spoken))
                else:
                    matched_source = _has_source_repetition(source)
                if matched_source:
                    matches.add(row)
        if query:
            matches = {row for row in matches if query in texts[row].casefold()}
        if query or mode != "all":
            visible: set[int] = set()
            for row in matches:
                visible.add(row)
                if row > 0:
                    visible.add(row - 1)
                if row + 1 < self.table.rowCount():
                    visible.add(row + 1)
        else:
            visible = set(self._default_visible_indexes)
        visible.update(row for row in range(self.table.rowCount()) if self._awaiting_voice(row))
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, row not in visible)
        self._update_summary()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == self.SELECT_COLUMN:
            self._update_summary()
            return
        if item.column() != self.CURRENT_COLUMN:
            return
        self.table.blockSignals(True)
        try:
            item.setData(Qt.ItemDataRole.UserRole, "manual")
        finally:
            self.table.blockSignals(False)
        self._mark_awaiting_voice(item.row())

    def _speaker_changed(self, row: int) -> None:
        self._mark_awaiting_voice(row)

    def _time_changed(self, row: int) -> None:
        self._mark_awaiting_voice(row)

    def _awaiting_voice(self, row: int) -> bool:
        status = self.table.item(row, self.STATUS_COLUMN)
        return status is not None and status.text() == "Chờ tạo voice"

    def _mark_awaiting_voice(self, row: int) -> None:
        selector = self.table.item(row, self.SELECT_COLUMN)
        status = self.table.item(row, self.STATUS_COLUMN)
        update = self._row_update(row)
        if selector is None or status is None or update is None:
            return
        status.setText("Chờ tạo voice")
        self.draft_changed.emit(int(selector.data(Qt.ItemDataRole.UserRole)), update)
        self._apply_search()

    def selected_ids(self) -> list[int]:
        selected: list[int] = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.SELECT_COLUMN)
            if (
                item
                and item.checkState() == Qt.CheckState.Checked
            ):
                selected.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return selected

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                if checked and self.table.isRowHidden(row):
                    continue
                item = self.table.item(row, self.SELECT_COLUMN)
                if item:
                    item.setCheckState(state)
        finally:
            self.table.blockSignals(False)
        self._update_summary()

    def edited_texts(self) -> dict[int, str]:
        result: dict[int, str] = {}
        for row in range(self.table.rowCount()):
            selector = self.table.item(row, self.SELECT_COLUMN)
            content = self.table.item(row, self.CURRENT_COLUMN)
            if selector and content:
                result[int(selector.data(Qt.ItemDataRole.UserRole))] = content.text().strip()
        return result

    def _row_update(self, row: int) -> dict[str, Any] | None:
        content = self.table.item(row, self.CURRENT_COLUMN)
        speaker = self.table.cellWidget(row, self.SPEAKER_COLUMN)
        start = self.table.cellWidget(row, self.START_COLUMN)
        end = self.table.cellWidget(row, self.END_COLUMN)
        if (content is None or not isinstance(speaker, QComboBox)
                or not isinstance(start, QDoubleSpinBox) or not isinstance(end, QDoubleSpinBox)):
            return None
        return {
            "translated_text": content.text().strip(),
            "speaker_id": speaker.currentText().strip(),
            "start": start.value(),
            "end": end.value(),
            "edit_source": content.data(Qt.ItemDataRole.UserRole) or "manual",
        }

    def _request_ai(self) -> None:
        selected = self.selected_ids()
        if not selected:
            QMessageBox.information(
                self,
                "Chưa chọn segment",
                "Hãy đánh dấu ít nhất một checkbox trước khi dùng AI chỉnh sửa.",
            )
            return
        texts = self.edited_texts()
        self.ai_requested.emit({segment_id: texts[segment_id] for segment_id in selected})

    def _request_process(self) -> None:
        checked = self.selected_ids()
        if not checked:
            QMessageBox.information(
                self,
                "Chưa chọn segment",
                "Hãy đánh dấu ít nhất một checkbox trước khi tạo lại voice.",
            )
            return
        selected_updates = {}
        for segment_id in checked:
            row = self._row_by_segment_id.get(segment_id)
            if row is not None and self._awaiting_voice(row):
                update = self._row_update(row)
                if update is not None:
                    selected_updates[segment_id] = update
        if not selected_updates:
            QMessageBox.information(
                self,
                "Không có segment chờ tạo voice",
                "Chỉ các row đã chọn và có trạng thái “Chờ tạo voice” mới được xử lý. "
                "Hãy sửa nội dung, Start/End hoặc Speaker của row cần tạo lại voice.",
            )
            return
        invalid_time = [
            segment_id
            for segment_id, update in selected_updates.items()
            if float(update["end"]) < float(update["start"])
        ]
        if invalid_time:
            QMessageBox.information(
                self,
                "Thời gian segment chưa hợp lệ",
                "End phải lớn hơn hoặc bằng Start cho: "
                + ", ".join(f"#{item:04d}" for item in invalid_time),
            )
            return
        empty = [
            segment_id
            for segment_id, update in selected_updates.items()
            if (
                float(update["start"]) < float(update["end"])
                and update["translated_text"]
                and not update["speaker_id"]
            )
        ]
        if empty:
            QMessageBox.information(
                self,
                "Thông tin segment chưa hợp lệ",
                "Segment có nội dung và thời lượng lớn hơn 0 phải có speaker: "
                + ", ".join(f"#{item:04d}" for item in empty),
            )
            return
        self.process_requested.emit(selected_updates)

    def apply_ai_results(self, translations: dict[int, str]) -> None:
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                selector = self.table.item(row, self.SELECT_COLUMN)
                if not selector:
                    continue
                segment_id = int(selector.data(Qt.ItemDataRole.UserRole))
                if segment_id not in translations:
                    continue
                content = self.table.item(row, self.CURRENT_COLUMN)
                status = self.table.item(row, self.STATUS_COLUMN)
                if content:
                    content.setText(translations[segment_id])
                    content.setData(Qt.ItemDataRole.UserRole, "ai")
                if status:
                    status.setText("Chờ tạo voice")
        finally:
            self.table.blockSignals(False)
        self._apply_search()

    def set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.table.setEnabled(not busy)
        has_selectable_rows = self.table.rowCount() > 0
        self.select_all_button.setEnabled(not busy and has_selectable_rows)
        self.clear_all_button.setEnabled(not busy and has_selectable_rows)
        self.search_input.setEnabled(not busy)
        self.search_button.setEnabled(not busy)
        self.filter_combo.setEnabled(not busy)
        self.ai_button.setEnabled(not busy)
        self.process_button.setEnabled(not busy)
        if hasattr(self, "video_combo"):
            self.video_combo.setEnabled(not busy)
            self.error_combo.setEnabled(not busy)
        self.model_button.setEnabled(not busy and self._model_available)
        if message:
            self.summary.setText(message)
        else:
            self._update_summary()

    def _update_summary(self) -> None:
        total = self.table.rowCount()
        if not total and hasattr(self, "video_combo") and self.video_combo.count() == 0:
            self.summary.setText("Không còn video lỗi.")
            return
        visible = sum(1 for row in range(total) if not self.table.isRowHidden(row))
        selected = len(self.selected_ids())
        errors = sum(
            1
            for row in range(total)
            if self.table.item(row, self.SELECT_COLUMN)
            and not bool(self.table.item(row, self.SELECT_COLUMN).data(self.RESOLVED_ROLE))
        )
        awaiting = sum(
            1
            for row in range(total)
            if self._awaiting_voice(row)
        )
        self.summary.setText(
            f"Đang hiển thị {visible}/{total} segment · {selected} đã chọn · "
            f"{errors} đang lỗi · {awaiting} chờ tạo voice"
        )

    def closeEvent(self, event) -> None:
        if self._busy:
            QMessageBox.information(self, "Đang xử lý", "Hãy chờ tác vụ hiện tại hoàn thành.")
            event.ignore()
            return
        super().closeEvent(event)


class SyncAllSegmentsDialog(SyncRepairDialog):
    """Editor for all segments of the current Step 5 output."""

    def __init__(self, candidate_id: str, payload: dict[str, Any], parent=None, *, target_language: str = "") -> None:
        super().__init__(
            candidate_id, payload, parent, show_all=True,
            target_language=target_language,
        )
        self.setWindowTitle("Sửa voice/speaker segment khác")
