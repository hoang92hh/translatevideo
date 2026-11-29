"""Pick the rectangular area used to render subtitles on a video frame."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox

from ...ui.video_frame_preview import FrameRegion, FrameRegionPicker


_DEFAULT_REGION: FrameRegion = (0.1, 0.8, 0.8, 0.13)


class SubtitlePositionPicker(FrameRegionPicker):
    def __init__(self) -> None:
        super().__init__(
            "Hãy chọn video trong Project & Input để xem trước.",
            "Tua đến khung hình phù hợp, rồi kéo chuột để khoanh vùng hiển thị phụ đề.",
        )
        self._legacy_anchor: tuple[float, float] | None = None
        self.custom = QCheckBox("Dùng khung đã khoanh")
        self.layout().addWidget(self.custom)
        self.custom.toggled.connect(self._update_mode)
        self.region_changed.connect(self._region_edited)
        self.load_region(None, None)

    def load_region(self, region: FrameRegion | None, legacy_anchor: tuple[float, float] | None) -> None:
        with QSignalBlocker(self):
            self.set_region(region if region is not None else _DEFAULT_REGION)
        self._legacy_anchor = legacy_anchor if region is None else None
        self.custom.setChecked(region is not None or legacy_anchor is not None)
        self._update_mode(self.custom.isChecked())

    def selected_region(self) -> FrameRegion | None:
        if self.custom.isChecked() and self._legacy_anchor is None:
            return self.region
        return None

    def legacy_anchor(self) -> tuple[float, float] | None:
        return self._legacy_anchor

    def _region_edited(self, _region: FrameRegion) -> None:
        self._legacy_anchor = None
        self.custom.setChecked(True)

    def _update_mode(self, enabled: bool) -> None:
        for field in self.coordinate_fields:
            field.setEnabled(enabled)
        if not enabled:
            self._legacy_anchor = None
        self.canvas.region = self.selected_region()
        self.canvas.update()
