"""Writes build/version_info.txt: the details Windows shows in the exe's Properties
(and in SmartScreen / Task Manager). CI passes it to PyInstaller with --version-file."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import playlist_drive_sync as core  # noqa: E402

nums = [int(p) for p in core.VERSION.split(".")] + [0, 0, 0]
v = tuple(nums[:4])
text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'TheFarawayDev'),
      StringStruct('FileDescription', 'SpotiBuild'),
      StringStruct('FileVersion', '{core.VERSION}'),
      StringStruct('InternalName', 'SpotiBuild'),
      StringStruct('LegalCopyright', 'TheFarawayDev'),
      StringStruct('OriginalFilename', 'SpotiBuild.exe'),
      StringStruct('ProductName', 'SpotiBuild'),
      StringStruct('ProductVersion', '{core.VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
out = ROOT / "build" / "version_info.txt"
out.parent.mkdir(exist_ok=True)
out.write_text(text, encoding="utf-8")
print(f"wrote {out}")
