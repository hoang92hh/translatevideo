import json
import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from video_translator.common.models import StepId, StepResult
from video_translator.config.step_defaults import default_value
from video_translator.steps.step4_tts.service import release_tts_session
from video_translator.steps.step4_tts.providers import provider_id
from video_translator.steps.step5_alignment.state import resolve_sync_candidate
from video_translator.ui.sync_repair_dialog import SyncRepairDialog
from video_translator.ui.specs import FieldSpec, ProviderSpec, StepSpec
from video_translator.ui.steps.base import StepPage


class AudioSyncStepPage(StepPage):
    ai_rewrite_requested = Signal(str, object)
    batch_repair_requested = Signal(str, object)
    neighbor_borrow_requested = Signal(str)
    tts_model_toggle_requested = Signal()
    repair_video_requested = Signal(str)
    repair_list_refresh_requested = Signal()
    repair_dialog_closed = Signal()

    SPEC = StepSpec(
        StepId.SYNC,
        "05",
        "Audio Sync",
        "Căn thời lượng audio mới vào timestamp của video gốc.",
        (
            ProviderSpec(
                default_value(StepId.SYNC, "provider"),
                (
                    FieldSpec("max_speed", "Tốc độ tối đa", "float", default_value(StepId.SYNC, "max_speed")),
                    FieldSpec(
                        "following_gap_seconds",
                        "Tận dụng khoảng lặng phía sau tối đa (giây; 0 = tắt)",
                        "float",
                        default_value(StepId.SYNC, "following_gap_seconds"),
                        minimum=0.0,
                        maximum=3600.0,
                    ),
                    FieldSpec(
                        "auto_extend_video",
                        "Auto Extend Video to Match TTS",
                        "checkbox",
                        default_value(StepId.SYNC, "auto_extend_video"),
                    ),
                    FieldSpec(
                        "video_extension_mode",
                        "Chế độ kéo dài hình ảnh",
                        "choice",
                        default_value(StepId.SYNC, "video_extension_mode"),
                        ("Freeze Frame", "Slow Motion", "Hybrid"),
                    ),
                    FieldSpec(
                        "min_video_speed",
                        "Tốc độ video tối thiểu",
                        "float",
                        default_value(StepId.SYNC, "min_video_speed"),
                    ),
                    FieldSpec(
                        "max_freeze_duration",
                        "Freeze tối đa mỗi segment (giây)",
                        "float",
                        default_value(StepId.SYNC, "max_freeze_duration"),
                        minimum=0.0,
                    ),
                ),
            ),
        ),
    )

    def __init__(self, state) -> None:
        self._candidate_payload: dict[str, object] = {}
        self._loaded_manifest_signature: tuple[str, int, int] | None = None
        self._repairing = False
        self._repair_dialog: SyncRepairDialog | None = None
        self._tts_model_loaded = False
        self._tts_model_loading = False
        self._repair_videos: list[tuple[str, str]] = []
        super().__init__(state)

    def build_result_extra(self) -> QWidget:
        # Step 5 có thể chứa hàng trăm segment. Không hiển thị bảng chung của
        # StepPage để tránh dựng hàng nghìn cell mỗi khi đổi candidate.
        self.table.setVisible(False)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        title = QLabel("Kiểm tra output Audio Sync")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        self.sync_combo = QComboBox()
        self.sync_combo.currentIndexChanged.connect(self._candidate_changed)
        layout.addWidget(self.sync_combo)
        self.sync_info = QLabel("Chưa có output Step 5")
        self.sync_info.setObjectName("muted")
        self.sync_info.setWordWrap(True)
        layout.addWidget(self.sync_info)

        error_title = QLabel("Segment cần xử lý")
        error_title.setObjectName("cardTitle")
        layout.addWidget(error_title)
        self.error_info = QLabel("Không có segment đang lỗi")
        self.error_info.setObjectName("muted")
        self.error_info.setWordWrap(True)
        layout.addWidget(self.error_info)
        actions = QHBoxLayout()
        self.repair_button = QPushButton("Xem và chỉnh sửa Step 5")
        self.repair_button.clicked.connect(self._open_repair_dialog)
        use_button = QPushButton("Dùng làm input Step 6")
        use_button.clicked.connect(self._select_for_step_six)
        open_manifest = QPushButton("Mở manifest")
        open_manifest.clicked.connect(self._open_manifest)
        open_folder = QPushButton("Mở thư mục")
        open_folder.clicked.connect(self._open_folder)
        delete_button = QPushButton("Xóa output")
        delete_button.clicked.connect(self._delete_output)
        for button in (self.repair_button, use_button, open_manifest, open_folder, delete_button):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        return container

    def _show_result(self, result: StepResult) -> None:
        self._show_result_without_segments(result)

    def refresh_special(self) -> None:
        if hasattr(self, "sync_combo") and not self._repairing:
            self._refresh_candidates(prefer_current=self._repair_dialog is not None)

    def set_busy(self, busy: bool) -> None:
        super().set_busy(busy)
        if not busy and hasattr(self, "sync_combo"):
            self._refresh_candidates(prefer_current=True)

    def _refresh_candidates(self, prefer_current: bool = False, *, candidate_id: str = "") -> None:
        preferred_id = candidate_id or (self.sync_combo.currentData() if prefer_current else None)
        self.sync_combo.blockSignals(True)
        self.sync_combo.clear()
        for candidate in self.newest_candidates(self.state.sync_candidates.values()):
            suffix = "  [Input Step 6]" if candidate.id == self.state.selected_sync_candidate_id else ""
            if candidate.error_count:
                suffix += f"  [Cần sửa: {candidate.error_count}]"
            self.sync_combo.addItem(f"{candidate.label}{suffix}", candidate.id)
        preferred_index = self.sync_combo.findData(preferred_id) if preferred_id else -1
        self.sync_combo.setCurrentIndex(
            preferred_index if preferred_index >= 0 else (0 if self.sync_combo.count() else -1)
        )
        self.sync_combo.blockSignals(False)
        self._candidate_changed()

    def _current_candidate(self):
        return self.state.sync_candidate(str(self.sync_combo.currentData() or ""))

    def current_tts_settings(self) -> dict[str, object]:
        settings = self._candidate_payload.get("source_tts_settings", {})
        return dict(settings) if isinstance(settings, dict) else {}

    def _candidate_changed(self, *_: object) -> None:
        candidate = self._current_candidate()
        if not candidate:
            self._candidate_payload = {}
            self._loaded_manifest_signature = None
            self._update_tts_model_button()
            self.sync_info.setText("Chưa có output Step 5")
            self._fill_segments([])
            self.show_candidate_result(None)
            return
        manifest = Path(candidate.path)
        try:
            stat = manifest.stat()
            signature = (str(manifest.resolve()), stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = None
        if signature and signature == self._loaded_manifest_signature and self._candidate_payload:
            self.show_candidate_result(
                self.state.candidate_result(StepId.SYNC, candidate.id)
            )
            return
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Dữ liệu manifest không hợp lệ.")
        except (OSError, ValueError, TypeError) as exc:
            self._candidate_payload = {}
            self._loaded_manifest_signature = None
            self.sync_info.setText(f"Không thể đọc manifest: {exc}")
            self._fill_segments([])
            self.show_candidate_result(None)
            return
        self._candidate_payload = payload
        self._loaded_manifest_signature = signature
        self._update_tts_model_button()
        errors = int(payload.get("error_count", 0))
        status = "Hoàn thành" if not errors else f"Cần sửa {errors} segment"
        plan = payload.get("video_timing_plan", {})
        extension_text = ""
        if isinstance(plan, dict) and bool(plan.get("enabled", False)):
            extension = float(plan.get("total_extension", 0.0))
            edits = plan.get("edits", [])
            edit_count = len(edits) if isinstance(edits, list) else 0
            extension_text = (
                f" · Video +{extension:.2f}s/{edit_count} đoạn ({plan.get('mode', 'Hybrid')})"
            )
        self.sync_info.setText(
            f"{status} · {candidate.segment_count} segment{extension_text}\n{candidate.folder}"
        )
        raw_segments = payload.get("segments", [])
        self._fill_segments(raw_segments if isinstance(raw_segments, list) else [])
        self.show_candidate_result(
            self.state.candidate_result(StepId.SYNC, candidate.id)
        )

    def _fill_segments(self, segments: list[object]) -> None:
        valid = [item for item in segments if isinstance(item, dict)]
        errors = [item for item in valid if item.get("status") != "ready"]
        if errors:
            self.error_info.setText(
                f"{len(errors)} segment đang lỗi. "
                "Mở popup để AI chỉnh sửa theo checkbox hoặc sửa nội dung thủ công."
            )
        else:
            self.error_info.setText("Không có segment đang lỗi.")
        self.repair_button.setEnabled(self.state.project is not None and not self._repairing)

    def _segments(self) -> list[dict[str, object]]:
        raw = self._candidate_payload.get("segments", [])
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []

    def _open_repair_dialog(self) -> None:
        if self._repair_dialog and self._repair_dialog.isVisible():
            self._repair_dialog.raise_()
            self._repair_dialog.activateWindow()
            return
        project = self.state.project
        if project is None or self._repairing:
            return
        video_id = project.video_id or project.id
        self.repair_list_refresh_requested.emit()
        dialog = SyncRepairDialog(
            self,
            target_language=self.state.target_language,
            videos=self._repair_videos,
            video_id=video_id,
        )
        dialog.ai_requested.connect(lambda texts: self.ai_rewrite_requested.emit(dialog.candidate_id, texts))
        dialog.process_requested.connect(lambda texts: self.batch_repair_requested.emit(dialog.candidate_id, texts))
        dialog.draft_changed.connect(
            lambda segment_id, update: self._save_repair_draft(dialog.candidate_id, segment_id, update)
        )
        dialog.model_toggle_requested.connect(self.tts_model_toggle_requested.emit)
        dialog.video_changed.connect(self.repair_video_requested.emit)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(
            lambda *_args, target=dialog: self._clear_repair_dialog(target)
        )
        self._repair_dialog = dialog
        dialog.show()
        QTimer.singleShot(0, dialog, lambda: self.show_repair_video(video_id))

    def begin_repair_video_scan(self, videos: list[tuple[str, str]]) -> None:
        self._repair_videos = videos
        if self._repair_dialog and self._repair_dialog.isVisible():
            self._repair_dialog.set_error_scan_loading(True)

    def finish_repair_video_scan(self, videos: list[tuple[str, str]], error_video_ids: set[str]) -> None:
        self._repair_videos = videos
        if self._repair_dialog and self._repair_dialog.isVisible():
            self._repair_dialog.set_scanned_videos(videos, error_video_ids)

    def show_repair_video(self, video_id: str) -> None:
        dialog = self._repair_dialog
        if not dialog or not dialog.isVisible():
            return
        candidate = resolve_sync_candidate(self.state.sync_candidates, self.state.selected_sync_candidate_id)
        candidate_id = ""
        if candidate:
            self._refresh_candidates(candidate_id=candidate.id)
            if self._candidate_payload:
                candidate_id = candidate.id
        if dialog.candidate_id and dialog.candidate_id != candidate_id:
            release_tts_session(dialog.candidate_id)
        dialog.set_candidate(candidate_id, dict(self._candidate_payload) if candidate_id else {}, video_id)
        self._update_tts_model_button()

    def _clear_repair_dialog(self, dialog: SyncRepairDialog) -> None:
        if dialog.candidate_id:
            release_tts_session(dialog.candidate_id)
        if self._repair_dialog is dialog:
            self._repair_dialog = None
            self.repair_dialog_closed.emit()

    def set_tts_model_state(self, loaded: bool, loading: bool = False, message: str = "") -> None:
        self._tts_model_loaded = loaded
        self._tts_model_loading = loading
        self._update_tts_model_button()

    def _update_tts_model_button(self) -> None:
        settings = self._candidate_payload.get("source_tts_settings", {})
        provider = str(settings.get("provider", "")) if isinstance(settings, dict) else ""
        if self._repair_dialog:
            self._repair_dialog.set_model_state(
                self._tts_model_loaded, self._tts_model_loading,
                self._tts_model_loaded or bool(self._current_candidate()) and bool(provider) and provider != provider_id("edge"),
            )

    def _save_repair_draft(self, candidate_id: str, segment_id: int, update: dict[str, Any]) -> None:
        candidate = self.state.sync_candidate(candidate_id)
        try:
            if candidate is None:
                raise ValueError("Không tìm thấy output Step 5.")
            manifest = Path(candidate.path)
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            segment = next(
                (item for item in payload["segments"] if isinstance(item, dict)
                 and int(item.get("id", -1)) == segment_id),
                None,
            )
            if segment is None:
                raise ValueError(f"Không tìm thấy segment #{segment_id:04d}.")
            segment.update(
                draft_text=update["translated_text"],
                draft_speaker_id=update["speaker_id"],
                draft_start=update["start"],
                draft_end=update["end"],
                edit_source=update["edit_source"],
                repair_status="awaiting_voice",
            )
            temporary = manifest.with_suffix(f"{manifest.suffix}.part")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(manifest)
            self._candidate_payload = payload
            self._loaded_manifest_signature = None
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self._repair_dialog or self, "Không thể lưu bản nháp", str(exc))

    def set_repair_busy(self, busy: bool, message: str = "") -> None:
        self._repairing = busy
        self._update_tts_model_button()
        self.repair_button.setEnabled(not busy and self.state.project is not None)
        self.repair_button.setText("Đang xử lý…" if busy else "Xem và chỉnh sửa Step 5")
        if self._repair_dialog:
            self._repair_dialog.set_busy(busy, message)
        can_run = not busy and self.state.can_run(StepId.SYNC)
        self.run_button.setEnabled(can_run)
        self.run_from_here_button.setEnabled(can_run)

    def ai_rewrite_finished(self, translations: dict[int, str], message: str) -> None:
        self.set_repair_busy(False)
        for item in self._segments():
            segment_id = int(item.get("id", -1))
            if segment_id in translations:
                item["draft_text"] = translations[segment_id]
                item["edit_source"] = "ai"
                item["repair_status"] = "awaiting_voice"
        self._loaded_manifest_signature = None
        if self._repair_dialog:
            self._repair_dialog.apply_ai_results(translations)
            self._repair_dialog.set_busy(False, message)

    def repair_finished(self, candidate_id: str, processed_ids: set[int] | None = None) -> None:
        self.set_repair_busy(False)
        self._loaded_manifest_signature = None
        self._refresh_candidates(prefer_current=True)
        target = self.sync_combo.findData(candidate_id)
        if target >= 0:
            self.sync_combo.setCurrentIndex(target)
        if self._repair_dialog and self._repair_dialog.candidate_id == candidate_id:
            self._repair_dialog.refresh_payload(
                dict(self._candidate_payload), processed_ids or set(),
            )
            self.repair_list_refresh_requested.emit()

    def _select_for_step_six(self) -> None:
        candidate = self._current_candidate()
        if candidate and self.state.select_sync_candidate(candidate.id):
            self._refresh_candidates()
            return
        QMessageBox.information(
            self,
            "Output chưa sẵn sàng",
            "Hãy kiểm tra manifest và các file âm thanh của những segment đã đồng bộ.",
        )

    def _open_manifest(self) -> None:
        candidate = self._current_candidate()
        if candidate and Path(candidate.path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(candidate.path))

    def _open_folder(self) -> None:
        candidate = self._current_candidate()
        if candidate and Path(candidate.folder).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(candidate.folder))

    def _delete_output(self) -> None:
        candidate = self._current_candidate()
        if not candidate:
            return
        answer = QMessageBox.question(
            self,
            "Xóa output Audio Sync",
            f"Xóa {candidate.label} và toàn bộ file của lần chạy này?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        target = Path(candidate.folder).resolve()
        if self.state.project:
            root = self.state.project.path("synchronized_audio").resolve()
            if target.is_relative_to(root) and target != root and target.is_dir():
                shutil.rmtree(target)
        self.state.remove_sync_candidate(candidate.id)
        self._refresh_candidates()



