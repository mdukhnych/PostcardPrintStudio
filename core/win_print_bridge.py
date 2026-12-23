"""Native Windows print driver bridge (winspool.drv + gdi32.dll) for Media Type (Glossy/Matte/Plain)
and full DEVMODEW synchronization with Windows printer drivers.

Allows Postcard Print Studio to:
1. Enumerate the exact paper/media types supported by each installed Windows printer
   (DC_MEDIATYPENAMES / DC_MEDIATYPES, e.g. Plain Paper, Photo Paper (Glossy), Photo Paper (Matte)).
2. Open the native Windows Printing Preferences dialog (DocumentPropertiesW with DM_IN_PROMPT)
   preserving the printer driver's entire private DEVMODEW buffer (dmDriverExtra).
3. Print full-page 1:1 physical sheets directly through GDI CreateDCW + StretchDIBits using
   that validated DEVMODEW so Glossy/Matte/Plain media profiles, duplex, paper size, and
   copies are genuinely honored by the printer driver.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PIL import Image

from core.models.layout import SheetFormat, SheetOrientation
from core.models.printing import DuplexMode, FlipMode

logger = logging.getLogger(__name__)

# Win32 Print Spooler & GDI constants
DC_MEDIATYPENAMES = 34
DC_MEDIATYPES = 35

DM_OUT_BUFFER = 0x00000002
DM_IN_PROMPT = 0x00000004
DM_IN_BUFFER = 0x00000008

DM_ORIENTATION = 0x00000001
DM_PAPERSIZE = 0x00000002
DM_COPIES = 0x00000100
DM_DUPLEX = 0x00001000
DM_MEDIATYPE = 0x02000000

DMORIENT_PORTRAIT = 1
DMORIENT_LANDSCAPE = 2
DMPAPER_A4 = 9
DMPAPER_A5 = 11
DMDUP_SIMPLEX = 1
DMDUP_VERTICAL = 2    # Long-edge duplex binding
DMDUP_HORIZONTAL = 3  # Short-edge duplex binding

PHYSICALWIDTH = 110
PHYSICALHEIGHT = 111
PHYSICALOFFSETX = 112
PHYSICALOFFSETY = 113
LOGPIXELSX = 88
LOGPIXELSY = 90

DIB_RGB_COLORS = 0
SRCCOPY = 0x00CC0020
BI_RGB = 0
HALFTONE = 4


@dataclass(frozen=True)
class PrinterMediaType:
    media_id: int
    name: str


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmOrientation", ctypes.c_short),
        ("dmPaperSize", ctypes.c_short),
        ("dmPaperLength", ctypes.c_short),
        ("dmPaperWidth", ctypes.c_short),
        ("dmScale", ctypes.c_short),
        ("dmCopies", ctypes.c_short),
        ("dmDefaultSource", ctypes.c_short),
        ("dmPrintQuality", ctypes.c_short),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class DOCINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_int),
        ("lpszDocName", wintypes.LPCWSTR),
        ("lpszOutput", wintypes.LPCWSTR),
        ("lpszDatatype", wintypes.LPCWSTR),
        ("fwType", wintypes.DWORD),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _WinPrintError(Exception):
    pass


def _is_windows() -> bool:
    return sys.platform == "win32"


def query_printer_media_types(printer_name: str) -> list[PrinterMediaType]:
    """Query exact media/paper types (Plain, Glossy Photo, Matte Photo, ...) from Windows driver."""
    if not _is_windows() or not printer_name:
        return []
    try:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        dev_caps = winspool.DeviceCapabilitiesW
        dev_caps.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.WORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        dev_caps.restype = wintypes.DWORD

        n_names = int(dev_caps(printer_name, None, DC_MEDIATYPENAMES, None, None))
        n_ids = int(dev_caps(printer_name, None, DC_MEDIATYPES, None, None))
        if n_names <= 0 or n_names == 0xFFFFFFFF or n_names > 256:
            return []

        name_buf = ctypes.create_unicode_buffer(n_names * 64)
        res_n = int(dev_caps(printer_name, None, DC_MEDIATYPENAMES, name_buf, None))
        if res_n <= 0 or res_n == 0xFFFFFFFF:
            return []

        names = [
            name_buf[i * 64 : (i + 1) * 64].split("\x00", 1)[0].strip()
            for i in range(n_names)
        ]

        ids: list[int] = []
        if n_ids == n_names:
            id_buf = (wintypes.DWORD * n_ids)()
            res_i = int(dev_caps(printer_name, None, DC_MEDIATYPES, id_buf, None))
            if res_i == n_names:
                ids = [int(v) for v in id_buf]

        if len(ids) != len(names):
            ids = list(range(1, len(names) + 1))

        seen: set[int] = set()
        result: list[PrinterMediaType] = []
        for mid, nm in zip(ids, names):
            if nm and mid not in seen:
                seen.add(mid)
                result.append(PrinterMediaType(media_id=mid, name=nm))
        return result
    except Exception as exc:
        logger.debug("query_printer_media_types failed for '%s': %s", printer_name, exc)
        return []


def _configure_winspool_funcs(winspool):
    winspool.OpenPrinterW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    winspool.OpenPrinterW.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    winspool.DocumentPropertiesW.argtypes = [
        wintypes.HWND,
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    winspool.DocumentPropertiesW.restype = ctypes.c_long


def get_default_devmode(printer_name: str) -> bytes | None:
    """Retrieve the printer driver's complete DEVMODEW buffer (including dmDriverExtra)."""
    if not _is_windows() or not printer_name:
        return None
    try:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        _configure_winspool_funcs(winspool)
        h = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(h), None):
            return None
        try:
            sz = winspool.DocumentPropertiesW(None, h, printer_name, None, None, 0)
            if sz <= 0:
                return None
            buf = ctypes.create_string_buffer(sz)
            rc = winspool.DocumentPropertiesW(None, h, printer_name, buf, None, DM_OUT_BUFFER)
            if rc != 1:
                return None
            return buf.raw
        finally:
            winspool.ClosePrinter(h)
    except Exception as exc:
        logger.debug("get_default_devmode failed for '%s': %s", printer_name, exc)
        return None


def read_devmode_media_type(devmode_bytes: bytes | None) -> int | None:
    if not devmode_bytes or len(devmode_bytes) < ctypes.sizeof(DEVMODEW):
        return None
    buf = ctypes.create_string_buffer(devmode_bytes, len(devmode_bytes))
    dm = DEVMODEW.from_buffer(buf)
    if dm.dmFields & DM_MEDIATYPE:
        return int(dm.dmMediaType)
    return int(dm.dmMediaType) if dm.dmMediaType > 0 else None


def build_validated_devmode(
    printer_name: str,
    sheet_format: SheetFormat,
    orientation: SheetOrientation,
    copies: int = 1,
    duplex_mode: DuplexMode = DuplexMode.SIMPLEX_FRONT_ONLY,
    flip_mode: FlipMode = FlipMode.LONG_EDGE,
    media_type_id: int | None = None,
    base_devmode: bytes | None = None,
) -> bytes | None:
    """Apply paper size, orientation, copies, duplex, and media type onto DEVMODEW
    and validate via DocumentPropertiesW so the driver syncs its private dmDriverExtra."""
    if not _is_windows() or not printer_name:
        return None
    raw = base_devmode or get_default_devmode(printer_name)
    if not raw or len(raw) < ctypes.sizeof(DEVMODEW):
        return None

    try:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        _configure_winspool_funcs(winspool)
        h = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(h), None):
            return None
        try:
            buf = ctypes.create_string_buffer(raw, len(raw))
            dm = DEVMODEW.from_buffer(buf)
            dm.dmFields |= DM_PAPERSIZE | DM_ORIENTATION | DM_COPIES | DM_DUPLEX
            dm.dmPaperSize = DMPAPER_A5 if sheet_format == SheetFormat.A5 else DMPAPER_A4
            dm.dmOrientation = (
                DMORIENT_LANDSCAPE
                if orientation == SheetOrientation.LANDSCAPE
                else DMORIENT_PORTRAIT
            )
            dm.dmCopies = max(1, min(999, int(copies)))

            if duplex_mode == DuplexMode.AUTO_DUPLEX:
                dm.dmDuplex = (
                    DMDUP_HORIZONTAL
                    if flip_mode == FlipMode.SHORT_EDGE
                    else DMDUP_VERTICAL
                )
            else:
                dm.dmDuplex = DMDUP_SIMPLEX

            if media_type_id is not None and media_type_id > 0:
                dm.dmFields |= DM_MEDIATYPE
                dm.dmMediaType = int(media_type_id)

            rc = winspool.DocumentPropertiesW(
                None, h, printer_name, buf, buf, DM_IN_BUFFER | DM_OUT_BUFFER
            )
            if rc != 1:
                return None
            return buf.raw
        finally:
            winspool.ClosePrinter(h)
    except Exception as exc:
        logger.warning("build_validated_devmode failed for '%s': %s", printer_name, exc)
        return None


def show_native_printer_properties(
    printer_name: str,
    parent_hwnd: int = 0,
    base_devmode: bytes | None = None,
) -> bytes | None:
    """Open the native Windows Printing Preferences dialog (exact driver UI shown in Windows)
    and return the updated DEVMODEW bytes if user clicked OK, or None if Cancelled."""
    if not _is_windows() or not printer_name:
        return None
    raw = base_devmode or get_default_devmode(printer_name)
    if not raw:
        return None
    try:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        _configure_winspool_funcs(winspool)
        h = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(h), None):
            return None
        try:
            in_buf = ctypes.create_string_buffer(raw, len(raw))
            out_buf = ctypes.create_string_buffer(len(raw))
            rc = winspool.DocumentPropertiesW(
                wintypes.HWND(parent_hwnd) if parent_hwnd else None,
                h,
                printer_name,
                out_buf,
                in_buf,
                DM_IN_PROMPT | DM_IN_BUFFER | DM_OUT_BUFFER,
            )
            if rc == 1:  # IDOK
                return out_buf.raw
            return None
        finally:
            winspool.ClosePrinter(h)
    except Exception as exc:
        logger.warning("show_native_printer_properties failed: %s", exc)
        return None


def _pil_to_dib_bgr24(img: Image.Image) -> tuple[BITMAPINFOHEADER, bytes]:
    """Convert PIL RGB image to a 4-byte-aligned top-down 24-bit BGR DIB for StretchDIBits."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    arr = np.asarray(rgb, dtype=np.uint8)
    bgr = arr[:, :, ::-1]  # RGB -> BGR
    row_bytes = w * 3
    stride = (row_bytes + 3) & ~3
    if stride == row_bytes:
        dib_bytes = np.ascontiguousarray(bgr).tobytes()
    else:
        padded = np.zeros((h, stride), dtype=np.uint8)
        padded[:, :row_bytes] = bgr.reshape(h, row_bytes)
        dib_bytes = padded.tobytes()

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # Negative height = top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 24
    bmi.biCompression = BI_RGB
    bmi.biSizeImage = len(dib_bytes)
    return bmi, dib_bytes


def print_pil_pages_win32_gdi(
    printer_name: str,
    devmode_bytes: bytes,
    pages_pil: list[Image.Image],
    job_name: str,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> None:
    """Print full-page 1:1 physical sheets directly to a Windows printer using validated DEVMODEW.

    Offsets by (-PHYSICALOFFSETX, -PHYSICALOFFSETY) across (PHYSICALWIDTH, PHYSICALHEIGHT)
    so printed millimeter coordinates align 1:1 with the physical paper edges with zero auto-scaling.
    """
    if not _is_windows():
        raise _WinPrintError("Win32 GDI printing is only available on Windows.")
    if not pages_pil:
        raise _WinPrintError("Немає сторінок для друку.")

    gdi32 = ctypes.WinDLL("gdi32.dll", use_last_error=True)
    gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    gdi32.CreateDCW.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.GetDeviceCaps.restype = ctypes.c_int
    gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(DOCINFOW)]
    gdi32.StartDocW.restype = ctypes.c_int
    gdi32.EndDoc.argtypes = [wintypes.HDC]
    gdi32.EndDoc.restype = ctypes.c_int
    gdi32.AbortDoc.argtypes = [wintypes.HDC]
    gdi32.AbortDoc.restype = ctypes.c_int
    gdi32.StartPage.argtypes = [wintypes.HDC]
    gdi32.StartPage.restype = ctypes.c_int
    gdi32.EndPage.argtypes = [wintypes.HDC]
    gdi32.EndPage.restype = ctypes.c_int
    gdi32.StretchDIBits.argtypes = [
        wintypes.HDC,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.DWORD,
    ]
    gdi32.StretchDIBits.restype = ctypes.c_int

    dm_buf = ctypes.create_string_buffer(devmode_bytes, len(devmode_bytes))
    hdc = gdi32.CreateDCW("WINSPOOL", printer_name, None, dm_buf)
    if not hdc:
        raise _WinPrintError(
            f"Не вдалося відкрити контекст принтера «{printer_name}». "
            "Перевірте, чи принтер увімкнений та доступний."
        )

    doc_started = False
    try:
        phys_w = gdi32.GetDeviceCaps(hdc, PHYSICALWIDTH)
        phys_h = gdi32.GetDeviceCaps(hdc, PHYSICALHEIGHT)
        off_x = gdi32.GetDeviceCaps(hdc, PHYSICALOFFSETX)
        off_y = gdi32.GetDeviceCaps(hdc, PHYSICALOFFSETY)

        if phys_w <= 0 or phys_h <= 0:
            raise _WinPrintError("Драйвер принтера повернув некоректні фізичні розміри сторінки.")

        gdi32.SetStretchBltMode(hdc, HALFTONE)

        di = DOCINFOW()
        di.cbSize = ctypes.sizeof(DOCINFOW)
        di.lpszDocName = job_name
        di.lpszOutput = None
        di.lpszDatatype = None
        di.fwType = 0

        if gdi32.StartDocW(hdc, ctypes.byref(di)) <= 0:
            raise _WinPrintError(
                f"Не вдалося розпочати завдання друку на «{printer_name}»."
            )
        doc_started = True

        total = len(pages_pil)
        for idx, pil_img in enumerate(pages_pil):
            if cancel_check and cancel_check():
                gdi32.AbortDoc(hdc)
                doc_started = False
                raise InterruptedError("Друк скасовано користувачем.")

            if gdi32.StartPage(hdc) <= 0:
                raise _WinPrintError("Помилка початку нової сторінки принтера.")

            bmi, dib_bytes = _pil_to_dib_bgr24(pil_img)
            src_w, src_h = pil_img.size
            drawn = gdi32.StretchDIBits(
                hdc,
                -off_x,
                -off_y,
                phys_w,
                phys_h,
                0,
                0,
                src_w,
                src_h,
                dib_bytes,
                ctypes.byref(bmi),
                DIB_RGB_COLORS,
                SRCCOPY,
            )
            if drawn <= 0:
                raise _WinPrintError("Помилка передачі зображення сторінки на принтер.")

            if gdi32.EndPage(hdc) <= 0:
                raise _WinPrintError("Помилка завершення сторінки принтера.")

            if progress_cb:
                progress_cb(idx + 1, total)

        gdi32.EndDoc(hdc)
        doc_started = False
    except Exception:
        if doc_started:
            try:
                gdi32.AbortDoc(hdc)
            except Exception:
                pass
        raise
    finally:
        gdi32.DeleteDC(hdc)
