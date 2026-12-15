# Maintainer: StaleUser0101

pkgname=disksee
pkgver=0.2.0
pkgrel=1
install=disksee.install
pkgdesc='A terminal disk usage analyzer for Linux'
arch=('any')
url='https://github.com/StaleUser0101/DiskSee'
license=('MIT')
depends=('python>=3.11' 'python-rich>=14.2.0' 'python-rich<16'
         'python-textual>=8.2.8' 'python-textual<9' 'hicolor-icon-theme')
makedepends=('python-build' 'python-installer' 'python-setuptools>=1:77.0.3')
source=("$url/releases/download/v$pkgver/$pkgname-$pkgver.tar.gz")
sha256sums=('3b212de92ecb88b5ce89b73973cda14794020b5e95fa5728e9d7c4fc3e5374e0')

build() {
  cd "$pkgname-$pkgver"
  python -m build --wheel --no-isolation
}

check() {
  cd "$pkgname-$pkgver"
  PYTHONPATH=src python -m unittest discover -s tests -v
}

package() {
  cd "$pkgname-$pkgver"
  python -m installer --destdir="$pkgdir" dist/*.whl
  install -Dm644 disksee.desktop "$pkgdir/usr/share/applications/disksee.desktop"
  install -Dm644 assets/disksee-icon.png "$pkgdir/usr/share/icons/hicolor/512x512/apps/disksee.png"
  for set in arcade papercraft; do
    install -Dm644 assets/disksee.svg.tpl "$pkgdir/usr/share/omarchy/icons/$set/disksee.svg.tpl"
  done
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
  install -Dm644 THIRD_PARTY_NOTICES.md "$pkgdir/usr/share/licenses/$pkgname/THIRD_PARTY_NOTICES.md"
}
