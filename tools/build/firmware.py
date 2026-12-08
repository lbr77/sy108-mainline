#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build one OpenWrt profile and collect its firmware and source metadata."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from workspace import PROJECT, OUT, OPENWRT, run

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('profile', choices=('main', 'recovery'))
p.add_argument('--jobs', type=int, default=int(os.environ.get('SY108_JOBS', 6)))
p.add_argument('--configure-only', action='store_true')
a = p.parse_args()
tree = OPENWRT
# A reused build tree may still contain the retired SY108 LuCI patch.
# Verify the upstream views before packaging the independent extension.
subprocess.run([
    'git', '-C', str(tree / 'feeds/luci'), 'diff', '--exit-code', 'HEAD', '--',
    'modules/luci-mod-system/htdocs/luci-static/resources/view/system/flash.js',
    'modules/luci-mod-system/htdocs/luci-static/resources/view/system/reboot.js',
], check=True)
shutil.copytree(
    PROJECT / 'integration/openwrt/target/linux/sprd',
    tree / 'target/linux/sprd',
    dirs_exist_ok=True,
)
lock = json.loads((PROJECT / 'manifests/kernel.json').read_text())
archive_path = Path(
    subprocess.check_output([sys.executable, str(PROJECT / 'tools/build/kernel-source.py')], text=True).strip()
)
revision = subprocess.check_output(['git', '-C', str(PROJECT), 'rev-parse', 'HEAD'], text=True).strip()
build_id = subprocess.check_output(['git', '-C', str(PROJECT), 'describe', '--always', '--dirty'], text=True).strip()
common = [
    f'LINUX_SOURCE={archive_path.name}',
    'LINUX_SITE=file:///downloads',
    'BUILD_KEY=',
    f'SY108_BUILD_ID={build_id}',
]
shutil.copyfile(PROJECT / f'configs/openwrt-{a.profile}.config', tree / '.config')
run(['make', 'defconfig', *common])
if a.configure_only:
    raise SystemExit(0)
# Build the feed host tool before the target image rule consumes it.
run(['make', f'-j{a.jobs}', 'V=s', 'tools/install', *common])
run(['make', f'-j{a.jobs}', 'V=s', 'package/feeds/sy108/sy108-image/host/compile', *common])
bin_dir = tree / 'bin/targets/sprd/udx710'
# Image outputs are profile-specific. Keep package/toolchain caches, but do not
# let an earlier profile's firmware appear in this profile's checksums/listing.
if bin_dir.is_dir():
    for source in bin_dir.iterdir():
        if source.is_file():
            source.unlink()
run(['make', f'-j{a.jobs}', 'V=s', *common])
output = OUT / 'images' / a.profile
output.mkdir(parents=True, exist_ok=True)
for previous in output.iterdir():
    if previous.is_file():
        previous.unlink()
for source in bin_dir.iterdir():
    if source.is_file():
        shutil.copy2(source, output / source.name)
kernel = tree / f'build_dir/target-aarch64_cortex-a55_musl/linux-sprd_udx710/linux-{lock["version"]}'
# OpenWrt derives the target triplet from the selected profile.
if not kernel.is_dir():
    candidates = list((tree / 'build_dir').glob(f'target-*/linux-sprd_udx710/linux-{lock["version"]}'))
    if len(candidates) != 1:
        raise RuntimeError('Missing or ambiguous built kernel')
    kernel = candidates[0]
shutil.copyfile(kernel / 'arch/arm64/boot/Image', output / 'Image')
shutil.copyfile(kernel / '.config', output / 'kernel.config')
dtb = 'udx710-sy108' + ('-recovery' if a.profile == 'recovery' else '') + '.dtb'
shutil.copyfile(kernel / 'arch/arm64/boot/dts/sprd' / dtb, output / 'board.dtb')
if a.profile == 'main':
    shutil.copyfile(bin_dir / 'openwrt-sprd-udx710-sy108-kernel.bin', output / 'boot.bin')
    roots = list(bin_dir.glob('*rootfs.squashfs'))
    if len(roots) != 1:
        raise RuntimeError('Missing or ambiguous SquashFS')
    shutil.copyfile(roots[0], output / 'rootfs.squashfs')
    upgrades = list(bin_dir.glob('*sysupgrade.bin'))
    if len(upgrades) != 1:
        raise RuntimeError('Missing or ambiguous sysupgrade image')
    shutil.copyfile(upgrades[0], output / 'sysupgrade.bin')
else:
    roots = list(bin_dir.glob('*.cpio.gz'))
    if len(roots) != 1:
        raise RuntimeError('Missing or ambiguous Recovery root archive')
    shutil.copyfile(roots[0], output / 'rootfs.cpio.gz')
    base = '/output/images/recovery'
    host = '/output/openwrt-build/staging_dir/host/share/sy108-image/tools/image/capsule.py'
    run([
        'python3', host, '--image', base + '/Image', '--dtb', base + '/board.dtb',
        '--ramdisk', base + '/rootfs.cpio.gz', '--target', 'recovery', '--output', base + '/boot.bin',
    ])
shutil.copyfile(tree / '.config', output / 'openwrt.config')
metadata = {
    'profile': a.profile,
    'kernel': lock,
    'component_commit': revision,
    'integration_commit': revision,
    'openwrt_commit': json.loads((PROJECT / 'manifests/openwrt.json').read_text())['upstream_commit'],
    'build_id': build_id,
    'local_sources': True,
    'source_dirty': '-dirty' in build_id,
}
(output / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
print(output)
