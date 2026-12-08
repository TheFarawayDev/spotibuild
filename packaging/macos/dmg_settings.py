# dmgbuild settings for SpotiBuild's disk image:
#   dmgbuild -s packaging/macos/dmg_settings.py -D app=dist/SpotiBuild.app \
#            -D background=build/dmg/background.tiff "SpotiBuild" SpotiBuild-macOS-….dmg
import os.path

app = defines["app"]  # noqa: F821  (dmgbuild provides `defines`)
format = "UDZO"
compression_level = 9
filesystem = "HFS+"
files = [app]
symlinks = {"Applications": "/Applications"}
_res = os.path.join(app, "Contents", "Resources")
_icns = sorted(f for f in os.listdir(_res) if f.endswith(".icns")) if os.path.isdir(_res) else []
icon = os.path.join(_res, _icns[0]) if _icns else None  # the disk's own icon in Finder
background = defines.get("background", "builtin-arrow")  # noqa: F821
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
window_rect = ((200, 140), (660, 400))
default_view = "icon-view"
show_icon_preview = False
icon_size = 112
text_size = 13
arrange_by = None
icon_locations = {os.path.basename(app): (170, 215), "Applications": (490, 215)}
hide_extension = [os.path.basename(app)]
