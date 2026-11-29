from __future__ import annotations

import json
import math
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QRunnable,
    QSignalBlocker,
    QSortFilterProxyModel,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
)
from ..batch_project import BatchProject, BatchProjectService
from ..common.models import Segment, TranslationCandidate
from ..steps.step3_translation.adjacent_cleanup import collapse_adjacent_translations
from ..steps.step3_translation.quality import (
    MANUAL_ISSUE_LABELS,
    ReviewVideo,
    assess_manual_segments,
    manual_issue_ids,
)


class TranslationTableModel(QAbstractTableModel):
    checked_rows_changed = Signal()

    CHECK, ID, SPEAKER, START, END, SOURCE, TRANSLATION, ISSUE = range(8)
    HEADERS = ("", "ID", "Speaker", "Start", "End", "Source", "Translation", "Cần kiểm tra")
    EDIT_FIELDS = {
        SPEAKER: "speaker_id", START: "start", END: "end",
        SOURCE: "source_text", TRANSLATION: "translated_text",
    }

    def __init__(
        self,
        segments: list[dict[str, object]],
        editable: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.segments = segments
        self.editable = editable
        self.checked_rows: set[int] = set()
        self.mark_saved()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.segments)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self.segments):
            return None
        if index.column() == self.CHECK:
            if role == Qt.ItemDataRole.CheckStateRole:
                return Qt.CheckState.Checked if index.row() in self.checked_rows else Qt.CheckState.Unchecked
            return None
        segment = self.segments[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            values = (
                "",
                str(segment["id"]),
                str(segment["speaker_id"]),
                f"{float(segment['start']):.2f}",
                f"{float(segment['end']):.2f}",
                str(segment["source_text"]),
                str(segment["translated_text"]),
                str(segment.get("issue_label", "")),
            )
            if role == Qt.ItemDataRole.EditRole and index.column() in (self.START, self.END):
                return str(segment[self.EDIT_FIELDS[index.column()]])
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == self.ISSUE:
            return segment.get("issue_label")
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() <= self.END:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def setData(
        self,
        index: QModelIndex,
        value: Any,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if not index.isValid() or not 0 <= index.row() < len(self.segments):
            return False
        column = index.column()
        row = index.row()
        if role == Qt.ItemDataRole.CheckStateRole and column == self.CHECK:
            raw_state = value.value if isinstance(value, Qt.CheckState) else value
            checked = raw_state == Qt.CheckState.Checked.value
            if checked == (row in self.checked_rows):
                return False
            if checked:
                self.checked_rows.add(row)
            else:
                self.checked_rows.discard(row)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
            self.checked_rows_changed.emit()
            return True

        if role != Qt.ItemDataRole.EditRole or not self.editable or column not in self.EDIT_FIELDS:
            return False
        key = self.EDIT_FIELDS[column]
        updated_value = str(value)
        if key in ("speaker_id", "translated_text"):
            updated_value = updated_value.strip()
        if column in (self.START, self.END):
            try:
                updated_value = float(updated_value)
            except ValueError:
                return False
            if not math.isfinite(updated_value) or updated_value < 0:
                return False
        segment = self.segments[row]
        if segment[key] == updated_value:
            return False
        segment[key] = updated_value
        self.setData(self.index(row, self.CHECK), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        self.dataChanged.emit(index, index, [role, Qt.ItemDataRole.DisplayRole])
        return True

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        flags = super().flags(index)
        if not index.isValid():
            return flags
        if index.column() == self.CHECK:
            return flags | Qt.ItemFlag.ItemIsUserCheckable
        if self.editable and index.column() in self.EDIT_FIELDS:
            return flags | Qt.ItemFlag.ItemIsEditable
        return flags

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def set_checked_rows(self, rows: set[int]) -> None:
        changed = self.checked_rows ^ rows
        if not changed:
            return
        self.checked_rows = rows
        self.dataChanged.emit(
            self.index(min(changed), self.CHECK), self.index(max(changed), self.CHECK),
            [Qt.ItemDataRole.CheckStateRole],
        )
        self.checked_rows_changed.emit()

    def updates(self) -> dict[int, dict[str, object]]:
        return {
            int(segment["id"]): {
                field: segment[field]
                for field in self.EDIT_FIELDS.values()
                if segment[field] != original[field]
            }
            for segment, original in zip(self.segments, self._original, strict=True)
        }

    def mark_saved(self) -> None:
        self._original = [segment.copy() for segment in self.segments]

    def load_segments(self, segments: list[dict[str, object]]) -> None:
        self.beginResetModel()
        self.segments = segments
        self.checked_rows.clear()
        self.mark_saved()
        self.endResetModel()
        self.checked_rows_changed.emit()


class TranslationIssueFilter(QSortFilterProxyModel):
    allowed_ids: set[int] | None = None

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        if self.allowed_ids is not None and model.segments[source_row]["id"] not in self.allowed_ids:
            return False
        return super().filterAcceptsRow(source_row, source_parent)


class RowCheckHeader(QHeaderView):
    def __init__(self, table: QTableView, model: TranslationTableModel) -> None:
        super().__init__(Qt.Orientation.Horizontal, table)
        self.select_all = QCheckBox(self.viewport())
        self.select_all.setObjectName("scriptEditorSelectAll")
        self.select_all.setAccessibleName("Chọn tất cả các dòng")
        self.select_all.setToolTip("Chọn hoặc bỏ chọn mọi dòng của video hiện tại.")
        self.select_all.clicked.connect(
            lambda: model.set_checked_rows(
                set(range(model.rowCount())) if self.select_all.isChecked() else set()
            )
        )
        self.model_rows = model
        model.checked_rows_changed.connect(self._sync_check_state)
        self.sectionResized.connect(self._place_checkbox)
        self.geometriesChanged.connect(self._place_checkbox)
        table.horizontalScrollBar().valueChanged.connect(self._place_checkbox)
        self._sync_check_state()

    def _sync_check_state(self) -> None:
        count = len(self.model_rows.checked_rows)
        total = self.model_rows.rowCount()
        state = Qt.CheckState.Unchecked
        if count:
            state = Qt.CheckState.Checked if count == total else Qt.CheckState.PartiallyChecked
        self.select_all.setCheckState(state)
        # Keep the visual partial state without cycling into it on user clicks.
        self.select_all.setTristate(state == Qt.CheckState.PartiallyChecked)
        self.select_all.setEnabled(bool(total))

    def _place_checkbox(self, *_args) -> None:
        if not self.count():
            return
        self.select_all.adjustSize()
        x = self.sectionViewportPosition(0) + (self.sectionSize(0) - self.select_all.width()) // 2
        y = (self.viewport().height() - self.select_all.height()) // 2
        self.select_all.move(x, y)


class _ReviewScanSignals(QObject):
    ready = Signal(object)


class TranslationReviewScan(QRunnable):
    def __init__(self, project: BatchProject, cancelled: Event) -> None:
        super().__init__()
        self.project = project
        self.cancelled = cancelled
        self.signals = _ReviewScanSignals()

    def run(self) -> None:
        videos: list[ReviewVideo] = []
        for video in self.project.ordered_videos():
            if self.cancelled.is_set():
                return
            try:
                project = BatchProjectService.read_video(self.project, video.id)
                if project is None or not project.selected_translation_candidate_id:
                    continue
                candidate = next(
                    (row for row in project.translation_candidates
                     if row.get("id") == project.selected_translation_candidate_id),
                    None,
                )
                if candidate is None:
                    continue
                rows, error = TranslationEditorDialog._read_segments(str(candidate.get("path", "")))
                if error:
                    continue
                assessed = assess_manual_segments(
                    [Segment(**row) for row in rows], self.project.target_language,
                )
                counts = {key: len(ids) for key, ids in manual_issue_ids(assessed).items()}
                videos.append(ReviewVideo(video.id, video.name, counts))
            except (AttributeError, OSError, ValueError, TypeError, KeyError):
                continue
        if not self.cancelled.is_set():
            self.signals.ready.emit(videos)


class TranslationEditorDialog(QDialog):
    save_requested = Signal(str, object)
    video_requested = Signal(str)

    def __init__(
        self, candidate: TranslationCandidate | None, editable: bool, parent=None, *, target_language="Vietnamese",
        current_video_id: str = "", current_video_name: str = "",
        video_choices: list[tuple[str, str]] | None = None, review_loading: bool = False,
    ) -> None:
        super().__init__(parent)
        self.candidate_id = candidate.id if candidate is not None else ""
        self.current_video_id = current_video_id
        self._current_video_name = current_video_name or "Video hiện tại"
        self._video_names = dict(video_choices or ())
        if not self._video_names and current_video_id:
            self._video_names[current_video_id] = self._current_video_name
        self._review_videos: dict[str, ReviewVideo] = {}
        self._review_loading = review_loading
        segments, load_error = self._read_segments(candidate.path) if candidate is not None else ([], "")
        self.target_language = target_language

        title = "Xem và chỉnh sửa kịch bản"
        self.setWindowTitle(f"{title} · {candidate.label}" if candidate is not None else title)
        self.resize(1360, 840)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)

        self.output_info = QLabel(
            f"{len(segments)} segment · {candidate.path}" if candidate is not None else "Chưa có bản dịch"
        )
        self.output_info.setObjectName("muted")
        self.output_info.setWordWrap(True)
        root.addWidget(self.output_info)

        self.status_label = QLabel(load_error)
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(bool(load_error))
        root.addWidget(self.status_label)

        review_row = QHBoxLayout()
        self.review_label = QLabel()
        self.review_video_combo = QComboBox()
        self.review_video_combo.activated.connect(self._choose_review_video)
        review_row.addWidget(self.review_label)
        review_row.addWidget(self.review_video_combo, 1)
        self.only_error_videos = QCheckBox("Chỉ hiện video có lỗi")
        self.only_error_videos.setObjectName("scriptEditorOnlyErrors")
        self.only_error_videos.toggled.connect(self._toggle_error_videos)
        review_row.addWidget(self.only_error_videos)
        root.addLayout(review_row)

        self.model = TranslationTableModel(segments, editable and not load_error, self)
        self.proxy_model = TranslationIssueFilter(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy_model.setFilterKeyColumn(-1)

        search_row = QHBoxLayout()
        search_label = QLabel("Tìm kiếm")
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Nhập ID, speaker, nội dung nguồn hoặc bản dịch…"
        )
        self.search_input.setClearButtonEnabled(True)
        self.match_info = QLabel()
        self.match_info.setObjectName("muted")
        search_row.addWidget(search_label)
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.match_info)
        root.addLayout(search_row)
        filter_row = QHBoxLayout()
        self.issue_filter = QComboBox()
        self.issue_filter.addItem("Tất cả", "all")
        self.issue_filter.addItem("Trùng liền kề", "duplicates")
        self.issue_filter.addItem("Còn chữ Trung Quốc", "chinese")
        self.issue_filter.setToolTip("Lọc trùng tìm câu dịch liền kề giống từ 70% hoặc chứa nhau.")
        refresh_button = QPushButton("Đánh giá lại")
        refresh_button.setAutoDefault(False)
        refresh_button.clicked.connect(self._refresh_manual_issues)
        self.cleanup_button = QPushButton("Tự động xử lý trùng lặp")
        self.cleanup_button.setAutoDefault(False)
        self.cleanup_button.setToolTip("Cập nhật bản dịch và thời gian của các câu liền kề bị trùng.")
        self.cleanup_button.setEnabled(self.model.editable and target_language == "Vietnamese")
        self.cleanup_button.clicked.connect(self._auto_cleanup_adjacent)
        filter_row.addStretch()
        filter_row.addWidget(self.issue_filter)
        filter_row.addWidget(refresh_button)
        filter_row.addWidget(self.cleanup_button)
        root.addLayout(filter_row)

        self.table = QTableView()
        self.table.setObjectName("scriptEditorTable")
        header = RowCheckHeader(self.table, self.model)
        self.table.setHorizontalHeader(header)
        self.table.setModel(self.proxy_model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.clicked.connect(self._edit_cell)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        header.setResizeContentsPrecision(100)
        header.setSectionResizeMode(self.model.CHECK, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(self.model.CHECK, 32)
        for column in range(self.model.ID, self.model.END + 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.model.SOURCE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.model.TRANSLATION, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.model.ISSUE, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(self.model.ISSUE, 225)
        root.addWidget(self.table, 1)
        self.search_input.textChanged.connect(self._filter_changed)
        self.issue_filter.currentIndexChanged.connect(self._refresh_manual_issues)
        self.proxy_model.rowsInserted.connect(self._update_match_info)
        self.proxy_model.rowsRemoved.connect(self._update_match_info)
        self._refresh_manual_issues()

        actions = QHBoxLayout()
        actions.addStretch()
        self.save_button = QPushButton("Lưu thay đổi")
        self.save_button.setEnabled(self.model.editable)
        self.save_button.clicked.connect(self._request_save)
        close_button = QPushButton("Đóng")
        close_button.clicked.connect(self.reject)
        actions.addWidget(self.save_button)
        actions.addWidget(close_button)
        root.addLayout(actions)

    @Slot(object)
    def set_review_videos(self, videos: list[ReviewVideo]) -> None:
        self._review_videos = {**{video.id: video for video in videos}, **self._review_videos}
        self._review_loading = False
        self._populate_review_videos()

    def load_video(self, candidate: TranslationCandidate | None, video_id: str, video_name: str) -> str:
        segments, error = self._read_segments(candidate.path) if candidate is not None else ([], "")
        if error:
            return error
        self.candidate_id = candidate.id if candidate is not None else ""
        self.current_video_id = video_id
        self._current_video_name = video_name
        title = "Xem và chỉnh sửa kịch bản"
        if candidate is not None:
            self.setWindowTitle(f"{title} · {candidate.label}")
            self.output_info.setText(f"{len(segments)} segment · {candidate.path}")
        else:
            self.setWindowTitle(f"{title} · {video_name}")
            self.output_info.setText(f"{video_name} · Chưa có bản dịch")
        self.status_label.hide()
        self.proxy_model.allowed_ids = None
        self.model.editable = candidate is not None
        self.model.load_segments(segments)
        self.save_button.setEnabled(self.model.editable)
        self.cleanup_button.setEnabled(self.model.editable and self.target_language == "Vietnamese")
        self._refresh_manual_issues()
        self.table.scrollToTop()
        return ""

    def _populate_review_videos(self) -> None:
        mode = self.issue_filter.currentData()
        only_errors = self.only_error_videos.isChecked()
        with QSignalBlocker(self.review_video_combo):
            self.review_video_combo.clear()
            for video_id, name in self._video_names.items():
                review = self._review_videos.get(video_id)
                count = review.issue_counts[mode] if review is not None else 0
                if not only_errors or count:
                    label = f"{name} · {count} segment cần kiểm tra" if count else name
                    self.review_video_combo.addItem(label, video_id)
            current_index = self.review_video_combo.findData(self.current_video_id)
            self.review_video_combo.setPlaceholderText(f"Đang xem {self._current_video_name}")
            self.review_video_combo.setCurrentIndex(current_index)

        count = self.review_video_combo.count()
        if self._review_loading:
            label = f"{count} video · Đang kiểm tra lỗi…"
        elif only_errors:
            label = f"{count} video có lỗi" if count else "Không có video phù hợp"
        else:
            label = f"{count} video"
        self.review_label.setText(label)
        self.only_error_videos.setEnabled(bool(self._video_names) and not self._review_loading)
        self.review_video_combo.setEnabled(count > (1 if current_index >= 0 else 0))

    def _toggle_error_videos(self, checked: bool) -> None:
        self._populate_review_videos()
        first = self.review_video_combo.itemData(0) if self.review_video_combo.count() else None
        if not first or first == self.current_video_id:
            return
        if self._confirm_video_change():
            # Saving can reset the issue filter and change the first matching video.
            first = self.review_video_combo.itemData(0) if self.review_video_combo.count() else None
            if not first or self._switch_video(first):
                return
        with QSignalBlocker(self.only_error_videos):
            self.only_error_videos.setChecked(not checked)
        self._populate_review_videos()

    def _edit_cell(self, index: QModelIndex) -> None:
        if index.flags() & Qt.ItemFlag.ItemIsEditable:
            self.table.edit(index)

    @staticmethod
    def _read_segments(manifest_path: str) -> tuple[list[dict[str, object]], str]:
        try:
            payload = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Dữ liệu bản dịch không hợp lệ")
            raw_segments = payload.get("segments", [])
            if not isinstance(raw_segments, list):
                raise ValueError("Danh sách segment không hợp lệ")
            segments = []
            for index, item in enumerate(raw_segments, start=1):
                if not isinstance(item, dict):
                    continue
                segments.append(
                    {
                        "id": int(item.get("id", index)),
                        "speaker_id": str(item.get("speaker_id", "")),
                        "start": float(item.get("start", 0.0)),
                        "end": float(item.get("end", 0.0)),
                        "source_text": str(
                            item.get("source_text", item.get("text", ""))
                        ),
                        "translated_text": str(item.get("translated_text", "")),
                    }
                )
            if not segments:
                raise ValueError("Output không có segment để hiển thị")
            return segments, ""
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return [], f"Không thể đọc file bản dịch: {exc}"

    def _request_save(self) -> None:
        if not self.model.editable:
            self.status_label.setText("Bản dịch này chưa sẵn sàng để chỉnh sửa.")
            self.status_label.setVisible(True)
            return
        self.table.clearFocus()
        updates = self.model.updates()
        if any(updates.values()):
            self.save_requested.emit(self.candidate_id, updates)
        else:
            self.status_label.setText("Chưa có thay đổi để lưu.")
            self.status_label.setVisible(True)

    def _filter_changed(self, text: str) -> None:
        self.proxy_model.setFilterFixedString(text.strip())
        self._update_match_info()

    def _update_match_info(self, *_args) -> None:
        self.match_info.setText(
            f"Đang hiển thị {self.proxy_model.rowCount()} / "
            f"{self.model.rowCount()} segment"
        )

    def save_succeeded(self) -> None:
        self.model.mark_saved()
        self.model.set_checked_rows(set())
        self.search_input.clear()
        with QSignalBlocker(self.issue_filter):
            self.issue_filter.setCurrentIndex(0)
        review_counts = self._refresh_manual_issues()
        if self.current_video_id:
            self._review_videos[self.current_video_id] = ReviewVideo(
                self.current_video_id, self._current_video_name, review_counts,
            )
            self._populate_review_videos()
        self.table.clearSelection()
        self.table.setCurrentIndex(QModelIndex())
        self.table.scrollToTop()
        self.status_label.setText("Đã lưu thay đổi.")
        self.status_label.setVisible(True)

    def _auto_cleanup_adjacent(self) -> None:
        if not self.model.editable or self.target_language != "Vietnamese":
            return
        self.table.clearFocus()
        segments = [
            Segment(**{key: value for key, value in item.items() if key != "issue_label"})
            for item in self.model.segments
        ]
        count = collapse_adjacent_translations(segments)
        if count:
            checked_rows = self.model.checked_rows.copy()
            for row, segment in enumerate(segments):
                item = self.model.segments[row]
                values = {"start": segment.start, "end": segment.end, "translated_text": segment.translated_text}
                if any(item[key] != value for key, value in values.items()):
                    item.update(values)
                    checked_rows.add(row)
            self.model.set_checked_rows(checked_rows)
            self.model.dataChanged.emit(
                self.model.index(0, self.model.START),
                self.model.index(len(segments) - 1, self.model.TRANSLATION),
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole],
            )
            self._refresh_manual_issues()
        self.status_label.setText(
            f"Đã xử lý {count} cặp liền kề; bấm Lưu thay đổi để ghi file."
            if count else "Không tìm thấy cặp liền kề cần xử lý."
        )
        self.status_label.setVisible(True)

    def _refresh_manual_issues(self, *_args) -> dict[str, int]:
        segments = self.model.segments
        assessed = assess_manual_segments([
            Segment(**{key: value for key, value in item.items() if key != "issue_label"})
            for item in segments
        ], self.target_language)
        reasons = {int(item["id"]): item["issues"] for item in assessed}
        details = {int(item["id"]): item for item in assessed}
        mode = self.issue_filter.currentData()
        issue_ids = manual_issue_ids(assessed)
        context_ids = issue_ids[mode]
        visible = set(context_ids)
        if mode != "chinese":
            for items in (iter(segments), reversed(segments)):
                neighbor = None
                for item in items:
                    if item["id"] in context_ids and neighbor is not None:
                        visible.add(neighbor)
                    if str(item["translated_text"]).strip():
                        neighbor = item["id"]
        for item in segments:
            item["issue_label"] = "; ".join(
                MANUAL_ISSUE_LABELS[reason] for reason in reasons.get(item["id"], [])
            ) or ("Câu lân cận" if item["id"] in visible else "")
            detail = details.get(item["id"], {})
            if detail.get("related_ids"):
                ids = ", ".join(str(value) for value in detail["related_ids"])
                item["issue_label"] += f" · ID {ids} · giống {detail['similarity_percent']:g}%"
        if segments:
            self.model.dataChanged.emit(
                self.model.index(0, self.model.ISSUE), self.model.index(len(segments) - 1, self.model.ISSUE)
            )
        self.proxy_model.allowed_ids = None if mode == "all" else visible
        self.proxy_model.invalidateFilter()
        self._update_match_info()
        self.issue_filter.setItemText(1, f"Trùng liền kề ({len(issue_ids['duplicates'])})")
        self.issue_filter.setItemText(2, f"Còn chữ Trung Quốc ({len(issue_ids['chinese'])})")
        self._populate_review_videos()
        return {key: len(ids) for key, ids in issue_ids.items()}

    def _confirm_discard(self) -> bool:
        if not any(self.model.updates().values()):
            return True
        answer = QMessageBox.question(
            self,
            "Bỏ thay đổi chưa lưu",
            "Kịch bản có thay đổi chưa lưu. Bạn có muốn bỏ các thay đổi này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _choose_review_video(self, index: int) -> None:
        video_id = str(self.review_video_combo.itemData(index) or "")
        if not video_id or video_id == self.current_video_id:
            return
        self._populate_review_videos()
        if self._confirm_video_change():
            self._switch_video(video_id)

    def _switch_video(self, video_id: str) -> bool:
        if video_id != self.current_video_id:
            self.video_requested.emit(video_id)
        return video_id == self.current_video_id

    def _confirm_video_change(self) -> bool:
        self.table.clearFocus()
        if any(self.model.updates().values()):
            warning = QMessageBox(self)
            warning.setIcon(QMessageBox.Icon.Warning)
            warning.setWindowTitle("Kịch bản chưa lưu")
            warning.setText("Video hiện tại còn thay đổi chưa lưu. Bạn có muốn lưu rồi chuyển video?")
            save = warning.addButton("Lưu và chuyển", QMessageBox.ButtonRole.AcceptRole)
            stay = warning.addButton("Ở lại", QMessageBox.ButtonRole.RejectRole)
            warning.setDefaultButton(stay)
            warning.exec()
            if warning.clickedButton() is not save:
                return False
            self._request_save()
            if any(self.model.updates().values()):
                return False
        elif self.model.checked_rows:
            QMessageBox.information(
                self, "Còn dòng được đánh dấu",
                "Video hiện tại còn dòng được tích. Hãy xem lại hoặc bỏ tích trước khi chuyển video.",
            )
            return False
        return True

    def reject(self) -> None:
        if self._confirm_discard():
            super().reject()
