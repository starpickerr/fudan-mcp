"""Build a local Windows OCR helper against the OS WinRT metadata."""
from pathlib import Path
import ctypes
import subprocess


def compile_helper(target):
    buf = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetWindowsDirectoryW(buf, len(buf)) < len(buf):
        raise OSError("无法定位 Windows 目录")
    windows = Path(buf.value)
    framework = windows / 'Microsoft.NET/Framework64/v4.0.30319'
    metadata = windows / 'System32/WinMetadata'
    references = [framework / f'System.{key}.dll'
                  for key in ('Runtime', 'Runtime.InteropServices.WindowsRuntime', 'Threading.Tasks')]
    references += [metadata / f'Windows.{key}.winmd' for key in
                   ('Foundation', 'Graphics', 'Storage', 'Media', 'Globalization')]
    subprocess.run([str(framework / 'csc.exe'), '/nologo', '/target:exe', '/platform:x64',
                    '/out:' + str(target), *('/r:' + str(ref) for ref in references),
                    str(Path(__file__).with_name('ocr.cs'))], check=True, timeout=60,
                   stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
