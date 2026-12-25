r"""Создаёт version_info.txt (свойства exe) из единственного файла версии VERSION.

Запускается из build_exe.bat перед PyInstaller: python tools\make_version_info.py
Печатает версию, чтобы её можно было прочитать в bat.
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TEMPLATE = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({a}, {b}, {c}, 0),
    prodvers=({a}, {b}, {c}, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', 'Den4ik2442'),
         StringStruct('FileDescription', 'PC Cleaner - open source junk cleaner'),
         StringStruct('FileVersion', '{v}.0'),
         StringStruct('InternalName', 'PCCleaner'),
         StringStruct('LegalCopyright', 'MIT License'),
         StringStruct('OriginalFilename', 'PCCleaner.exe'),
         StringStruct('ProductName', 'PC Cleaner'),
         StringStruct('ProductVersion', '{v}.0')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def read_version() -> str:
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8-sig") as fh:
        return fh.read().strip().split()[0]


def main() -> int:
    v = read_version()
    parts = v.split(".")
    if not all(p.isdigit() for p in parts) or not 1 <= len(parts) <= 3:
        sys.stderr.write(f"Bad VERSION: {v!r}\n")
        return 1
    nums = [int(p) for p in parts] + [0] * (3 - len(parts))
    text = TEMPLATE.format(a=nums[0], b=nums[1], c=nums[2], v=".".join(str(n) for n in nums))
    with open(os.path.join(ROOT, "scripts", "version_info.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if "--short" in sys.argv:
        sys.stdout.write("_".join(str(n) for n in (nums if nums[2] else nums[:2])) + "\n")
    else:
        sys.stdout.write(v + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
