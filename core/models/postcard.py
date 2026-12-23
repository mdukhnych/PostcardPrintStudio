"""Postcard project, front/back side, and design element models in physical mm coordinates."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from core.models.printing import PrintSettings


class ImageFitMode(str, Enum):
    FILL = "fill"
    FIT = "fit"
    STRETCH = "stretch"
    CUSTOM_CROP = "custom_crop"

    def label_uk(self) -> str:
        labels = {
            ImageFitMode.FILL: "Заповнити (Fill)",
            ImageFitMode.FIT: "Вписати (Fit)",
            ImageFitMode.STRETCH: "Розтягнути (Stretch)",
            ImageFitMode.CUSTOM_CROP: "Вільне обрізання (Custom Crop)",
        }
        return labels[self]


class BackLayoutPreset(str, Enum):
    TEXT_TOP_IMAGE_BOTTOM = "text_top_image_bottom"
    IMAGE_TOP_TEXT_BOTTOM = "image_top_text_bottom"
    TEXT_LEFT_IMAGE_RIGHT = "text_left_image_right"
    IMAGE_LEFT_TEXT_RIGHT = "image_left_text_right"
    FREE = "free"

    def label_uk(self) -> str:
        labels = {
            BackLayoutPreset.TEXT_TOP_IMAGE_BOTTOM: "Текст зверху, зображення знизу",
            BackLayoutPreset.IMAGE_TOP_TEXT_BOTTOM: "Зображення зверху, текст знизу",
            BackLayoutPreset.TEXT_LEFT_IMAGE_RIGHT: "Текст ліворуч, зображення праворуч",
            BackLayoutPreset.IMAGE_LEFT_TEXT_RIGHT: "Зображення ліворуч, текст праворуч",
            BackLayoutPreset.FREE: "Вільне розміщення",
        }
        return labels[self]


class ElementType(str, Enum):
    TEXT = "text"
    IMAGE = "image"


class HorizontalAlign(str, Enum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


class VerticalAlign(str, Enum):
    TOP = "top"
    MIDDLE = "middle"
    BOTTOM = "bottom"


@dataclass
class CropRect:
    """Normalized crop rectangle (0.0..1.0) in source image space."""

    x: float = 0.0
    y: float = 0.0
    w: float = 1.0
    h: float = 1.0

    def clamped(self) -> CropRect:
        x = max(0.0, min(0.99, float(self.x)))
        y = max(0.0, min(0.99, float(self.y)))
        w = max(0.01, min(1.0 - x, float(self.w)))
        h = max(0.01, min(1.0 - y, float(self.h)))
        return CropRect(x=x, y=y, w=w, h=h)

    def to_dict(self) -> dict[str, float]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CropRect:
        if not data:
            return cls()
        return cls(
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            w=float(data.get("w", 1.0)),
            h=float(data.get("h", 1.0)),
        ).clamped()


@dataclass
class FrontSideDesign:
    """Configuration for the front face of the postcard."""

    image_asset_id: str | None = None
    image_source_name: str = ""
    fit_mode: ImageFitMode = ImageFitMode.FILL
    background_color: str = "#FFFFFF"
    zoom: float = 1.0
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    crop_rect: CropRect = field(default_factory=CropRect)

    def reset_transform(self) -> None:
        self.zoom = 1.0
        self.offset_x_mm = 0.0
        self.offset_y_mm = 0.0
        self.crop_rect = CropRect()

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_asset_id": self.image_asset_id,
            "image_source_name": self.image_source_name,
            "fit_mode": self.fit_mode.value,
            "background_color": self.background_color,
            "zoom": self.zoom,
            "offset_x_mm": self.offset_x_mm,
            "offset_y_mm": self.offset_y_mm,
            "crop_rect": self.crop_rect.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FrontSideDesign:
        if not data:
            return cls()
        return cls(
            image_asset_id=data.get("image_asset_id"),
            image_source_name=str(data.get("image_source_name", "")),
            fit_mode=ImageFitMode(data.get("fit_mode", ImageFitMode.FILL.value)),
            background_color=str(data.get("background_color", "#FFFFFF")),
            zoom=max(0.1, float(data.get("zoom", 1.0))),
            offset_x_mm=float(data.get("offset_x_mm", 0.0)),
            offset_y_mm=float(data.get("offset_y_mm", 0.0)),
            crop_rect=CropRect.from_dict(data.get("crop_rect")),
        )


@dataclass
class BackgroundSettings:
    """Background fill (solid color and/or image) for the back side."""

    color: str = "#FFFFFF"
    image_asset_id: str | None = None
    image_source_name: str = ""
    fit_mode: ImageFitMode = ImageFitMode.FILL  # FILL, FIT, or CUSTOM_CROP
    crop_rect: CropRect = field(default_factory=CropRect)

    def to_dict(self) -> dict[str, Any]:
        return {
            "color": self.color,
            "image_asset_id": self.image_asset_id,
            "image_source_name": self.image_source_name,
            "fit_mode": self.fit_mode.value,
            "crop_rect": self.crop_rect.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BackgroundSettings:
        if not data:
            return cls()
        mode = ImageFitMode(data.get("fit_mode", ImageFitMode.FILL.value))
        if mode not in (ImageFitMode.FILL, ImageFitMode.FIT, ImageFitMode.CUSTOM_CROP):
            mode = ImageFitMode.FILL
        return cls(
            color=str(data.get("color", "#FFFFFF")),
            image_asset_id=data.get("image_asset_id"),
            image_source_name=str(data.get("image_source_name", "")),
            fit_mode=mode,
            crop_rect=CropRect.from_dict(data.get("crop_rect")),
        )


@dataclass
class TextProperties:
    """Typography and text box formatting settings (sizes in pt, padding in mm)."""

    text: str = "Вітаємо!\nВаш текст листівки"
    font_family: str = "Arial"
    font_size_pt: float = 12.0
    bold: bool = False
    italic: bool = False
    underline: bool = False
    color: str = "#1E293B"
    horizontal_align: HorizontalAlign = HorizontalAlign.CENTER
    vertical_align: VerticalAlign = VerticalAlign.MIDDLE
    line_spacing: float = 1.25
    letter_spacing_pt: float = 0.0
    padding_top_mm: float = 2.0
    padding_bottom_mm: float = 2.0
    padding_left_mm: float = 2.0
    padding_right_mm: float = 2.0
    word_wrap: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "font_family": self.font_family,
            "font_size_pt": self.font_size_pt,
            "bold": self.bold,
            "italic": self.italic,
            "underline": self.underline,
            "color": self.color,
            "horizontal_align": self.horizontal_align.value,
            "vertical_align": self.vertical_align.value,
            "line_spacing": self.line_spacing,
            "letter_spacing_pt": self.letter_spacing_pt,
            "padding_top_mm": self.padding_top_mm,
            "padding_bottom_mm": self.padding_bottom_mm,
            "padding_left_mm": self.padding_left_mm,
            "padding_right_mm": self.padding_right_mm,
            "word_wrap": self.word_wrap,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> TextProperties:
        if not data:
            return cls()
        return cls(
            text=str(data.get("text", "")),
            font_family=str(data.get("font_family", "Arial")),
            font_size_pt=max(4.0, float(data.get("font_size_pt", 12.0))),
            bold=bool(data.get("bold", False)),
            italic=bool(data.get("italic", False)),
            underline=bool(data.get("underline", False)),
            color=str(data.get("color", "#1E293B")),
            horizontal_align=HorizontalAlign(
                data.get("horizontal_align", HorizontalAlign.CENTER.value)
            ),
            vertical_align=VerticalAlign(
                data.get("vertical_align", VerticalAlign.MIDDLE.value)
            ),
            line_spacing=max(0.6, float(data.get("line_spacing", 1.25))),
            letter_spacing_pt=float(data.get("letter_spacing_pt", 0.0)),
            padding_top_mm=max(0.0, float(data.get("padding_top_mm", 2.0))),
            padding_bottom_mm=max(0.0, float(data.get("padding_bottom_mm", 2.0))),
            padding_left_mm=max(0.0, float(data.get("padding_left_mm", 2.0))),
            padding_right_mm=max(0.0, float(data.get("padding_right_mm", 2.0))),
            word_wrap=bool(data.get("word_wrap", True)),
        )


@dataclass
class ImageProperties:
    """Properties for an image element placed on the back side."""

    asset_id: str = ""
    source_name: str = ""
    keep_aspect_ratio: bool = True
    fit_mode: ImageFitMode = ImageFitMode.FIT
    scale: float = 1.0
    crop_rect: CropRect = field(default_factory=CropRect)
    padding_mm: float = 0.0
    horizontal_align: HorizontalAlign = HorizontalAlign.CENTER
    vertical_align: VerticalAlign = VerticalAlign.MIDDLE

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "source_name": self.source_name,
            "keep_aspect_ratio": self.keep_aspect_ratio,
            "fit_mode": self.fit_mode.value,
            "scale": self.scale,
            "crop_rect": self.crop_rect.to_dict(),
            "padding_mm": self.padding_mm,
            "horizontal_align": self.horizontal_align.value,
            "vertical_align": self.vertical_align.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ImageProperties:
        if not data:
            return cls()
        return cls(
            asset_id=str(data.get("asset_id", "")),
            source_name=str(data.get("source_name", "")),
            keep_aspect_ratio=bool(data.get("keep_aspect_ratio", True)),
            fit_mode=ImageFitMode(data.get("fit_mode", ImageFitMode.FIT.value)),
            scale=max(0.1, float(data.get("scale", 1.0))),
            crop_rect=CropRect.from_dict(data.get("crop_rect")),
            padding_mm=max(0.0, float(data.get("padding_mm", 0.0))),
            horizontal_align=HorizontalAlign(
                data.get("horizontal_align", HorizontalAlign.CENTER.value)
            ),
            vertical_align=VerticalAlign(
                data.get("vertical_align", VerticalAlign.MIDDLE.value)
            ),
        )


@dataclass
class DesignElement:
    """An element on the postcard back side stored in physical mm coordinates."""

    element_id: str
    element_type: ElementType
    position_x: float  # mm from postcard left edge
    position_y: float  # mm from postcard top edge
    width: float  # mm
    height: float  # mm
    rotation: float = 0.0  # clockwise degrees
    z_index: int = 0
    properties: dict[str, Any] = field(default_factory=dict)
    name: str = ""
    locked: bool = False
    visible: bool = True

    def __post_init__(self) -> None:
        if not self.name:
            self.name = "Текст" if self.element_type == ElementType.TEXT else "Зображення"

    def text_props(self) -> TextProperties:
        return TextProperties.from_dict(self.properties)

    def set_text_props(self, props: TextProperties) -> None:
        self.properties = props.to_dict()

    def image_props(self) -> ImageProperties:
        return ImageProperties.from_dict(self.properties)

    def set_image_props(self, props: ImageProperties) -> None:
        self.properties = props.to_dict()

    @classmethod
    def create_text(
        cls,
        x_mm: float,
        y_mm: float,
        width_mm: float,
        height_mm: float,
        props: TextProperties | None = None,
        z_index: int = 0,
        name: str = "Текстовий блок",
    ) -> DesignElement:
        return cls(
            element_id=f"el_{uuid.uuid4().hex[:10]}",
            element_type=ElementType.TEXT,
            position_x=x_mm,
            position_y=y_mm,
            width=width_mm,
            height=height_mm,
            rotation=0.0,
            z_index=z_index,
            properties=(props or TextProperties()).to_dict(),
            name=name,
        )

    @classmethod
    def create_image(
        cls,
        x_mm: float,
        y_mm: float,
        width_mm: float,
        height_mm: float,
        props: ImageProperties,
        z_index: int = 0,
        name: str = "Зображення",
    ) -> DesignElement:
        return cls(
            element_id=f"el_{uuid.uuid4().hex[:10]}",
            element_type=ElementType.IMAGE,
            position_x=x_mm,
            position_y=y_mm,
            width=width_mm,
            height=height_mm,
            rotation=0.0,
            z_index=z_index,
            properties=props.to_dict(),
            name=name,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "element_type": self.element_type.value,
            "position_x": self.position_x,
            "position_y": self.position_y,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "z_index": self.z_index,
            "properties": dict(self.properties),
            "name": self.name,
            "locked": self.locked,
            "visible": self.visible,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DesignElement:
        return cls(
            element_id=str(data.get("element_id") or f"el_{uuid.uuid4().hex[:10]}"),
            element_type=ElementType(data["element_type"]),
            position_x=float(data["position_x"]),
            position_y=float(data["position_y"]),
            width=max(1.0, float(data["width"])),
            height=max(1.0, float(data["height"])),
            rotation=float(data.get("rotation", 0.0)),
            z_index=int(data.get("z_index", 0)),
            properties=dict(data.get("properties", {})),
            name=str(data.get("name", "")),
            locked=bool(data.get("locked", False)),
            visible=bool(data.get("visible", True)),
        )


@dataclass
class BackSideDesign:
    """Back side of the postcard (optional; can be blank, text, images, or both)."""

    enabled: bool = False
    background: BackgroundSettings = field(default_factory=BackgroundSettings)
    layout_preset: BackLayoutPreset = BackLayoutPreset.FREE
    elements: list[DesignElement] = field(default_factory=list)

    def has_content(self) -> bool:
        """Return True if the back side actually has printable content or non-white background."""
        if not self.enabled:
            return False
        if any(el.visible for el in self.elements):
            return True
        if self.background.image_asset_id:
            return True
        if self.background.color.upper() != "#FFFFFF":
            return True
        return False

    def sorted_elements(self) -> list[DesignElement]:
        return sorted(self.elements, key=lambda e: e.z_index)

    def next_z_index(self) -> int:
        if not self.elements:
            return 0
        return max(e.z_index for e in self.elements) + 1

    def normalize_z_indices(self) -> None:
        for idx, el in enumerate(self.sorted_elements()):
            el.z_index = idx

    def get_element(self, element_id: str) -> DesignElement | None:
        for el in self.elements:
            if el.element_id == element_id:
                return el
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "background": self.background.to_dict(),
            "layout_preset": self.layout_preset.value,
            "elements": [e.to_dict() for e in self.elements],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BackSideDesign:
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            background=BackgroundSettings.from_dict(data.get("background")),
            layout_preset=BackLayoutPreset(
                data.get("layout_preset", BackLayoutPreset.FREE.value)
            ),
            elements=[DesignElement.from_dict(e) for e in data.get("elements", [])],
        )


@dataclass
class PostcardProject:
    """Root serializable project document."""

    project_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    name: str = "Новий проєкт"
    postcard_width_mm: float = 100.0
    postcard_height_mm: float = 150.0
    lock_aspect_ratio: bool = False
    display_unit: str = "mm"
    front_side: FrontSideDesign = field(default_factory=FrontSideDesign)
    back_side: BackSideDesign = field(default_factory=BackSideDesign)
    print_settings: PrintSettings = field(default_factory=PrintSettings)
    schema_version: int = 1
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def referenced_asset_ids(self) -> set[str]:
        """Return all image asset IDs currently referenced anywhere in the project."""
        ids: set[str] = set()
        if self.front_side.image_asset_id:
            ids.add(self.front_side.image_asset_id)
        if self.back_side.background.image_asset_id:
            ids.add(self.back_side.background.image_asset_id)
        for el in self.back_side.elements:
            if el.element_type == ElementType.IMAGE:
                aid = el.image_props().asset_id
                if aid:
                    ids.add(aid)
        return ids

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "name": self.name,
            "postcard_width_mm": self.postcard_width_mm,
            "postcard_height_mm": self.postcard_height_mm,
            "lock_aspect_ratio": self.lock_aspect_ratio,
            "display_unit": self.display_unit,
            "front_side": self.front_side.to_dict(),
            "back_side": self.back_side.to_dict(),
            "print_settings": self.print_settings.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PostcardProject:
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            project_id=str(data.get("project_id") or uuid.uuid4().hex),
            name=str(data.get("name", "Новий проєкт")),
            postcard_width_mm=float(data.get("postcard_width_mm", 100.0)),
            postcard_height_mm=float(data.get("postcard_height_mm", 150.0)),
            lock_aspect_ratio=bool(data.get("lock_aspect_ratio", False)),
            display_unit=str(data.get("display_unit", "mm")),
            front_side=FrontSideDesign.from_dict(data.get("front_side")),
            back_side=BackSideDesign.from_dict(data.get("back_side")),
            print_settings=PrintSettings.from_dict(data.get("print_settings", {})),
            created_at=str(data.get("created_at", datetime.now(timezone.utc).isoformat())),
            updated_at=str(data.get("updated_at", datetime.now(timezone.utc).isoformat())),
        )
