# SynoCommunity package

The recipe for [spksrc](https://github.com/SynoCommunity/spksrc): copy `cross/`, `spk/` and `docs/` over a clone of it, run `make -C cross/mirror-drive-manager digests`, then `make -C spk/mirror-drive-manager all-supported`.

The workflow `synocommunity.yml` does this in their build container, with the source of the commit instead of a release.
