#!/usr/bin/env python3
"""Enforce the integrated system_ext layout of the Exynos 990 c2s."""
import argparse
import gzip
import hashlib
from pathlib import Path, PurePosixPath
import stat
import struct
import subprocess
import zipfile

REQUIRED = {'/system', '/vendor', '/product', '/odm'}


def is_fstab(name):
    base = PurePosixPath(name).name
    return base == 'fstab' or base.startswith('fstab.')


def fields(line):
    return line.split(b'#', 1)[0].split()


def separate_system_ext(row):
    return len(row) >= 2 and row[1] == b'/system_ext'


def verify(files):
    if not files:
        raise ValueError('No regular fstab files found in ramdisk')
    mounts = set()
    for name, data in files:
        for line in data.splitlines():
            row = fields(line)
            if separate_system_ext(row):
                raise ValueError(f'{name}: incompatible separate /system_ext mount')
            if len(row) >= 5 and b'first_stage_mount' in row[4].split(b','):
                mounts.add(row[1].decode('ascii'))
    missing = REQUIRED - mounts
    if missing:
        raise ValueError(f'Missing first-stage mounts: {sorted(missing)}')
    print('Verified fstab(s): ' + ', '.join(name for name, _ in files))


def fix_source(root):
    paths = sorted(p for p in root.rglob('*') if p.is_file() and not p.is_symlink() and is_fstab(p.name))
    for path in paths:
        original = path.read_bytes()
        fixed = b''.join(line for line in original.splitlines(keepends=True)
                         if not separate_system_ext(fields(line)))
        if fixed != original:
            path.write_bytes(fixed)
            print(f'Corrected {path.relative_to(root)}')
    verify([(str(p.relative_to(root)), p.read_bytes()) for p in paths])


def ramdisk(boot):
    if len(boot) < 48 or boot[:8] != b'ANDROID!':
        raise ValueError('Expected Android boot image')
    kernel_size, ramdisk_size, page, version = (struct.unpack_from('<I', boot, i)[0] for i in (8, 16, 36, 40))
    if version not in (0, 1, 2) or page < 512 or page > 65536 or page & (page - 1):
        raise ValueError(f'Unsupported boot header: version={version}, page={page}')
    start = page + ((kernel_size + page - 1) // page) * page
    if not ramdisk_size or start + ramdisk_size > len(boot):
        raise ValueError('Missing or truncated ramdisk')
    data = boot[start:start + ramdisk_size]
    if data.startswith(b'\x1f\x8b'):
        return gzip.decompress(data)
    if data[:4] in (b'\x02\x21\x4c\x18', b'\x04\x22\x4d\x18'):
        return subprocess.run(['lz4', '-d', '-c'], input=data, stdout=subprocess.PIPE, check=True).stdout
    if data[:6] in (b'070701', b'070702'):
        return data
    raise ValueError(f'Unsupported ramdisk compression: {data[:8].hex()}')


def fstabs(cpio):
    pos = 0
    result = []
    trailer = False
    while pos < len(cpio):
        if cpio[pos] == 0:
            pos += 1
            continue
        if cpio[pos:pos+6] not in (b'070701', b'070702') or pos + 110 > len(cpio):
            raise ValueError('Invalid newc CPIO header')
        mode = int(cpio[pos+14:pos+22], 16)
        size = int(cpio[pos+54:pos+62], 16)
        namesize = int(cpio[pos+94:pos+102], 16)
        name_end = pos + 110 + namesize
        start = (name_end + 3) & ~3
        end = start + size
        if namesize < 1 or end > len(cpio) or cpio[name_end-1] != 0:
            raise ValueError('Truncated CPIO entry')
        name = cpio[pos+110:name_end-1].decode('utf-8')
        if name == 'TRAILER!!!':
            trailer = True
        elif stat.S_ISREG(mode) and is_fstab(name):
            result.append((name, cpio[start:end]))
        pos = (end + 3) & ~3
    if not trailer:
        raise ValueError('Missing CPIO trailer')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--fix-source', type=Path)
    group.add_argument('--boot', type=Path)
    group.add_argument('--zip', type=Path)
    args = parser.parse_args()
    try:
        if args.fix_source:
            fix_source(args.fix_source)
            return
        if args.zip:
            with zipfile.ZipFile(args.zip) as archive:
                if archive.namelist().count('boot.img') != 1:
                    raise ValueError('Expected exactly one root boot.img in ROM ZIP')
                boot = archive.read('boot.img')
        else:
            boot = args.boot.read_bytes()
        print('boot.img SHA256: ' + hashlib.sha256(boot).hexdigest())
        verify(fstabs(ramdisk(boot)))
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f'c2s boot validation failed: {exc}\n')


if __name__ == '__main__':
    main()
