"""Capture one console window by title (never the whole desktop)."""
import ctypes
import sys
from ctypes import wintypes

from PIL import Image

title, output = sys.argv[1], sys.argv[2]
user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
user.SetProcessDPIAware()
handle = ctypes.c_void_p
for lib, name, result, args in (
    (user, "GetWindowDC", handle, [handle]),
    (user, "ReleaseDC", ctypes.c_int, [handle, handle]),
    (user, "PrintWindow", wintypes.BOOL, [handle, handle, wintypes.UINT]),
    (user, "GetWindowRect", wintypes.BOOL, [handle, ctypes.POINTER(wintypes.RECT)]),
    (gdi, "CreateCompatibleDC", handle, [handle]),
    (gdi, "CreateCompatibleBitmap", handle, [handle, ctypes.c_int, ctypes.c_int]),
    (gdi, "SelectObject", handle, [handle, handle]),
    (gdi, "GetDIBits", ctypes.c_int, [handle, handle, wintypes.UINT, wintypes.UINT, handle, handle, wintypes.UINT]),
    (gdi, "DeleteObject", wintypes.BOOL, [handle]),
    (gdi, "DeleteDC", wintypes.BOOL, [handle]),
):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args

found = []


@ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def visit(hwnd, _):
    if user.IsWindowVisible(hwnd):
        name, cls = ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(128)
        user.GetWindowTextW(hwnd, name, 512)
        user.GetClassNameW(hwnd, cls, 128)
        if title in name.value and cls.value == "ConsoleWindowClass":
            found.append(hwnd)
    return True


user.EnumWindows(visit, 0)
if len(found) != 1:
    raise SystemExit(f"expected one visible console titled {title}, found {len(found)}")
hwnd = found[0]
box = wintypes.RECT()
user.GetWindowRect(hwnd, ctypes.byref(box))
width, height = box.right - box.left, box.bottom - box.top
window = user.GetWindowDC(hwnd)
memory = gdi.CreateCompatibleDC(window)
bitmap = gdi.CreateCompatibleBitmap(window, width, height)
previous = gdi.SelectObject(memory, bitmap)
painted = user.PrintWindow(hwnd, memory, 2)
gdi.SelectObject(memory, previous)


class Header(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("rest", wintypes.DWORD * 6)]


header = Header(ctypes.sizeof(Header), width, -height, 1, 32)
pixels = ctypes.create_string_buffer(width * height * 4)
lines = gdi.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(header), 0)
gdi.DeleteObject(bitmap)
gdi.DeleteDC(memory)
user.ReleaseDC(hwnd, window)
if not painted or lines != height:
    raise SystemExit("window declined capture")
Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "BGRX", 0, 1).save(output)
print("captured", width, height)
