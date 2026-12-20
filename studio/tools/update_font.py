"""Refresh the bundled OFL Noto Sans SC subset when UI text changes.

Build-time only. The installed application never downloads fonts.
"""
from pathlib import Path
import argparse
from io import BytesIO
import re
import urllib.parse
import urllib.request
from fontTools.ttLib import TTFont

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--local', action='store_true', help='Rebuild names from already downloaded font files')
args = parser.parse_args()

root = Path(__file__).resolve().parents[1]
source = "".join(p.read_text(encoding="utf-8") for p in (root/"power_utrace_studio").glob("*.py"))
# The language selector draws Hangul with the bundled Korean font.
source = "".join(ch for ch in source if not "\uac00" <= ch <= "\ud7a3")
chars = "".join(sorted(set(chr(c) for c in range(32, 127)) | {c for c in source if ord(c) > 127}))
target = root/"power_utrace_studio/assets"
target.mkdir(exist_ok=True)
fonts = {}
for weight, filename in ((400, "NotoSansSC-studio.ttf"),
                         (600, "NotoSansSC-SemiBold-studio.ttf"),
                         (700, "NotoSansSC-Bold-studio.ttf")):
    if args.local:
        data = (target/filename).read_bytes()
    else:
        url = f"https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@{weight}&text=" + urllib.parse.quote(chars)
        css = urllib.request.urlopen(url, timeout=30).read().decode("utf-8")
        font_url = re.search(r"url\(([^)]+)\)", css).group(1)
        data = urllib.request.urlopen(font_url, timeout=40).read()
    font = TTFont(BytesIO(data))
    suffix = {400: '', 600: ' SemiBold', 700: ' Bold'}[weight]
    family = 'Power uTrace UI'+suffix
    # Private family names prevent Windows matching a preinstalled Noto
    # family instead of this subset. Preserve copyright/license name entries.
    names = {1: family, 2: 'Regular', 3: family+' 1.0', 4: family,
             6: family.replace(' ', '')+'-Regular', 16: family, 17: 'Regular'}
    for record in font['name'].names:
        if record.nameID in names:
            record.string = names[record.nameID].encode(record.getEncoding())
    for name_id, value in names.items():
        font['name'].setName(value, name_id, 3, 1, 0x409)
    output = BytesIO()
    font.save(output)
    fonts[filename] = output.getvalue()
for filename, font in fonts.items():
    (target/filename).write_bytes(font)
    print(f"Bundled {filename}: {len(font)} bytes")
(target/"font-charset.txt").write_text(chars, encoding="utf-8")
print(f"Bundled {len(chars)} characters in regular, semibold and bold faces")
