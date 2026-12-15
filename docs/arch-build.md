# Building DiskSee in a clean Arch chroot

Use Arch devtools on x86-64 with the standard stable core and extra repositories.
Check that the target systems offer the Python minor version used for the build
and the dependency ranges in `PKGBUILD`. Keep the native package separate from
the Python and standalone artifacts.

From the repository root, set `release` to the directory containing the verified
source distribution. Use a fresh working directory with several GiB free.
The following commands assume devtools is on PATH.

```bash
release="$PWD/dist/0.2.0"
(cd "$release" && sha256sum -c SHA256SUMS) || exit 1
work=$(mktemp -d)
mkdir "$work/build" "$work/chroot" "$work/cache"
cp PKGBUILD disksee.install "$release/disksee-0.2.0.tar.gz" "$work/build/"
cd "$work/build" || exit 1
makepkg --verifysource || exit 1
mkarchroot -c "$work/cache" -C /usr/share/devtools/pacman.conf.d/extra.conf \
  -M /usr/share/devtools/makepkg.conf.d/x86_64.conf \
  "$work/chroot/root" base-devel python python-rich python-textual \
  hicolor-icon-theme python-build python-installer python-setuptools || exit 1
PACKAGER=StaleUser0101 makechrootpkg -c -r "$work/chroot" -l clean || exit 1
```

Keep the cache separate because different repositories can ship distinct
packages with the same filename. Retain Pacman signature verification.
Provision the declared dependencies with the root so a build on a `nosuid`
filesystem does not need to invoke sudo as the build account. Keep this list
in sync with `depends` and `makedepends`.
Run as a regular account and allow devtools to elevate for chroot management.
The build runs as the chroot build account. Keep the package checks enabled.
Review the logs and any skipped tests. Inspect the output before staging it.

```bash
pkg=disksee-0.2.0-1-any.pkg.tar.zst
pacman -Qip "$pkg"
pacman -Qlp "$pkg"
bsdtar -xOf "$pkg" .BUILDINFO
pacman -Up --print-format '%n %v' "$pkg"
sha256sum "$pkg" > SHA256SUMS-arch
sha256sum -c SHA256SUMS-arch
```

Check the recipe hash, packager, build paths and chroot dependency inventory.
Keep the generated metadata intact. Verify the MIT license, notices, desktop
entry, install script, PNG and both SVG templates against the source files.
Stage the package and matching manifest together in an unpublished directory.
Retain the previous pair until the new package passes target-system acceptance.
After copying the results, check for active mounts under the work directory
before removing the disposable chroot. On Btrfs, remove nested chroot
subvolumes before their parent.
