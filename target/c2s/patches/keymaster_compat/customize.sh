# Experimental: prepare legacy security HAL data directories before the
# synchronous earlyBootEnded call. Keep all security barriers in place.
if [[ "$TARGET_CODENAME" == "c2s" ]]; then
    LOG "- Preparing c2s Keymaster/TEEgris data directories before earlyBootEnded"
    python3 - "$WORK_DIR" <<'PY' || exit 1
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
init = root / "system/system/etc/init/hw/init.rc"
anchor = "exec - system system -- /system/bin/vdc keymaster earlyBootEnded"
entries = (
    ("android.hardware.keymaster@4.0-service.rc", "mkdir /data/vendor/keymaster 0775 system system"),
    ("teegris_v4.rc", "mkdir /data/vendor/tee 0700 system system"),
)

def require(condition, message):
    if not condition:
        raise SystemExit("c2s keymaster_compat: " + message)

for name, command in entries:
    vendor = root / "vendor/etc/init" / name
    require(vendor.is_file(), f"missing {vendor}")
    action = None
    matched = False
    for line in vendor.read_text().splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            action = line.strip()
        if action == "on post-fs-data" and line.split() == command.split():
            matched = True
    require(matched, f"expected vendor post-fs-data command absent in {name}")

require(init.is_file() and not init.is_symlink(), f"invalid init path: {init}")
original = init.read_text()
lines = original.splitlines(keepends=True)
positions = [i for i, line in enumerate(lines) if line.split() == anchor.split()]
require(len(positions) == 1, "expected exactly one earlyBootEnded exec")
idx = positions[0]
start = next((i for i in range(idx - 1, -1, -1)
              if lines[i].strip() and not lines[i][0].isspace()
              and not lines[i].startswith("#")), -1)
require(start >= 0 and lines[start].strip() == "on post-fs-data",
        "earlyBootEnded is not inside the expected post-fs-data action")
require(any(line.split()[:5] == ["mkdir", "/data/vendor", "0771", "root", "root"]
            for line in lines[start:idx]), "parent /data/vendor is not prepared first")
indent = re.match(r"[ \t]+", lines[idx]).group()
commands = [command for _, command in entries] + [
    "restorecon /data/vendor/keymaster", "restorecon /data/vendor/tee"]
block = "".join(indent + line + "\n" for line in [
    "# c2s: prepare legacy Keymaster and TEEgris directories before earlyBootEnded",
    *commands,
])
prefix = "".join(lines[:idx])
if prefix.endswith(block):
    print("c2s keymaster_compat: already applied")
else:
    require(not any(line.split()[:2] in (["mkdir", "/data/vendor/keymaster"],
                                         ["mkdir", "/data/vendor/tee"])
                    for line in lines[start:idx]), "unexpected pre-existing directory setup; review manually")
    init.write_text(prefix + block + "".join(lines[idx:]))
    print("c2s keymaster_compat: inserted directory setup before earlyBootEnded")
print("c2s keymaster_compat: vendor modes/owners and synchronous security barrier preserved")
PY
fi
