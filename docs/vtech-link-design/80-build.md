# 80 — Build, dependencies and packaging

Serves R35, R36. Reference: `tutk-host/release.sh`, `sync_sdk.sh`, `tutk-host/tools/imports-allowed.txt`.

## Workspace

`vtech_baby/vtech-link/` (a Cargo workspace; `10-architecture.md`):

```
vtech-link/
  Cargo.toml          workspace; [profile.release] panic = "unwind", lto = "thin", codegen-units = 1, strip = "symbols"
  rust-toolchain.toml pinned stable (MSRV recorded here)
  deny.toml           cargo-deny: licences, advisories, duplicate crates, banned crates
  core/  py/  cli/  sim/  fuzz/
  release.sh          the four shipped builds, in containers
  tests/interop/      openssl s_server DTLS test (dev only)
```

## Dependencies

All pure Rust. No `build.rs` compiles C, and nothing links a C library beyond libc.

| Crate | Used for | Crate |
|---|---|---|
| `mio` (`net`, `os-poll`) | the reactor | core |
| `socket2` | socket options before handing the socket to mio | core |
| `if-addrs` | `getifaddrs` | core |
| `dimpl` (`"0.9"`, `default-features = false`, `rust-crypto`; from an upstream revision until a release has the PSK suite, below) | DTLS 1.2 PSK client | core |
| `x25519-dalek` (`static_secrets`) | live-view key exchange (and DTLS ECDHE in the own-client fallback) | core |
| `sha2`, `sha1`, `hmac` | PRF, transcript, connect-record HMAC, PSK | core |
| `chacha20poly1305`, `chacha20` | DTLS records, frame crypto, key unwrap | core |
| `zeroize` | secrets | core |
| `getrandom` | randomness (behind the `Rng` trait) | core |
| `bytes` | owned payload slices | core |
| `bitvec` (or a 64-word array by hand) | packet window | core |
| `log` | logging facade | core |
| `thiserror` | error types | core |
| `aes` (`"0.9"`, the version dimpl uses) | the SoftAP Wi-Fi key derivation | recovery |
| `pyo3` (`abi3-py313`, `extension-module`) | the Python module | py |
| `clap`, `env_logger` | CLI | cli |
| `proptest`, `libfuzzer-sys`/`cargo-fuzz` | tests | dev |

The crypto crates (`x25519-dalek`, `sha1`, `sha2`, `hmac`, `chacha20`, `chacha20poly1305`, `getrandom`, `aes`)
are pinned to the major versions dimpl uses, so the module carries one copy of each. Cargo can't
inherit a dependency's version, so after each dimpl bump `cargo tree -d -e normal` must list only
`syn` (build-time only).

Each added crate is a reviewed decision, as the import allow-list was for `tutk-host`. `cargo deny`
fails the build on an unlisted licence (MIT, Apache-2.0, BSD-3-Clause and Unicode are allowed), a
RustSec advisory, or a banned crate (`openssl`, `openssl-sys`, `ring` and any `*-sys` that builds C).

## dimpl from an upstream revision

dimpl's `main` has the `ECDHE_PSK_CHACHA20_POLY1305_SHA256` suite (`30-dtls.md`), but no release has it yet.
We use Cargo's standard mechanism for an unreleased change: the code depends on the crates.io crate, and
the workspace root swaps in upstream's git repository at a fixed commit.

```toml
# core/Cargo.toml
dimpl = { version = "0.9", default-features = false, features = ["rust-crypto"] }

# Cargo.toml (workspace root)
[patch.crates-io]
dimpl = { git = "https://github.com/algesten/dimpl", rev = "e341a902854d96e1ab8aad910ef5ddea5c1598f8" }
```

- **A commit, not a branch.** `rev` pins the exact commit, so upstream moving `main` never changes a
  build; `Cargo.lock` records it too, and builds run with `--locked`. The fuzz crate and the DTLS prototype
  carry the same entry.
- **The https URL**, so the release containers need no SSH key.
- **The sdist keeps the entry**, so building from it fetches dimpl from GitHub, as the wheel builds do.
- **Moving to a release**: delete the `[patch]` entries and bump the version, once a dimpl release has the
  suite.
- **Offline builds**, if wanted: `release.sh` runs `cargo vendor` before starting the containers and
  passes the vendor directory and its `.cargo/config.toml` in. `vendor/` is not committed.
- Before this, builds used our fork (`Kasoo/dimpl`, tag `vtech-0.9.0-psk.1`); upstream merged the suite and
  the ServerKeyExchange checks it carried.

## The release builds (R35)

| Build | Image | Target | Wheel tag (for reference) |
|---|---|---|---|
| `x86_64-glibc` | `quay.io/pypa/manylinux2014_x86_64` + rustup | `x86_64-unknown-linux-gnu` | manylinux2014 (glibc 2.17) |
| `aarch64-glibc` | `ghcr.io/rust-cross/manylinux2014-cross:aarch64` + rustup (cross, glibc 2.17 sysroot) | `aarch64-unknown-linux-gnu` | manylinux2014 |
| `x86_64-musl` | `docker.io/library/alpine:3.24` + rustup | `x86_64-unknown-linux-musl`, `-C target-feature=-crt-static` | musllinux_1_2 |
| `aarch64-musl` | `ghcr.io/rust-cross/rust-musl-cross:aarch64-musl` + rustup (cross) | `aarch64-unknown-linux-musl`, `-crt-static` | musllinux_1_2 |
| `x86_64-windows` | `docker.io/library/debian:trixie` + rustup, clang, lld (cross, maturin's built-in cargo-xwin) | `x86_64-pc-windows-msvc`, `/Brepro /DEBUG:NONE` | win_amd64 |

- **Windows** (since 2026-12-16) is for the recovery tools only (`RECOVERY.md`); Home Assistant never loads it.
  It is built and checked, never run: no CI job runs Windows. cargo-xwin downloads Microsoft's CRT and SDK import
  libraries at build time; none of it is shipped, and the module links the C runtime dynamically
  (`vcruntime140.dll`, which every python.org Python ships). `release.sh` checks its DLL imports against an
  allowlist (Python's stable ABI `python3.dll`, the C runtime, system DLLs). It is reproducible only with
  `/Brepro` (a content hash in place of the link time) and `/DEBUG:NONE` (no PDB record, whose GUID is random).
  macOS has no build: GitLab's hosted macOS runners need a paid tier. The code compiles for both Apple targets.

- Built with **maturin** 1.16.0 from pip (`maturin build --release --strip --locked --compatibility <tag>`),
  with the toolchain pinned by `rust-toolchain.toml` installed by rustup in every container (Alpine's own
  rust is not used). Musl passes `--auditwheel skip`, since maturin would otherwise graft `libgcc_s` into
  the wheel; `release.sh`'s own `DT_NEEDED` check replaces it. The `.so` is taken out of the wheel: we ship the file, not a wheel (below).
- **abi3, Python ≥ 3.13**: one module per build serves every HA Python from 3.13 onwards (HA runs 3.14
  today: `Python 3.14.6` in the live probe header).
- **Musl must link dynamically** (`-crt-static`), because a Python extension module is loaded into a
  dynamically linked interpreter. `release.sh` sets `RUSTFLAGS` for it.
- **Reproducible**: `--locked`, `SOURCE_DATE_EPOCH` from the commit, `--remap-path-prefix` for the
  source and cargo-home paths. `release.sh` builds twice and compares hashes; all four sets matched on 2026-10-22. It builds a `git archive`
  of one revision, not the working tree.
- **Native aarch64 on an aarch64 host** (since 2026-11-04): a set for the host's arch builds natively,
  so on an arm64 host (GitLab's `saas-linux-small-arm64` runner) the aarch64 sets use
  `quay.io/pypa/manylinux2014_aarch64` and `alpine:3.24` like the x86_64 ones, with no target; an
  aarch64 host can't build the x86_64 sets. The cache is `build/cache/SET-on-aarch64` there, since its
  tools are aarch64 binaries. Natively built modules differ from the cross-built ones, but each is
  reproducible on its own.
- **Cross-compiled aarch64 on an x86_64 host** (since 2026-10-26): every build runs on the host's arch, and the aarch64
  sets link with the rust-cross images' target gcc (`release.sh` sets `CARGO_TARGET_<T>_LINKER`, since
  its own `CARGO_HOME` hides the image's config). Both aarch64 sets take about 108 s together, against
  about 39 min under qemu. The cross musl names libc `libc.so` in `DT_NEEDED`, not Alpine's
  `libc.musl-*.so.1`; musl's loader resolves both to itself, and `tools/ha_import_check.sh` loads the
  module in HA's arm64 image. qemu is now used only by that check, with `--arch` explicit (the local
  `home-assistant:stable` tag can be either arch).

## The import check

`release.sh` checks only what each build links against. `DT_NEEDED` must be `libc.so.6` (or
`libc.musl-*.so.1`), `libgcc_s.so.1`, and on glibc the split-outs (`libpthread`, `libdl`, `librt`,
`libm`, `ld-linux-*`) where the old toolchain uses them. Nothing else is allowed. maturin's auditwheel
check covers this on the glibc sets. The musl sets skip auditwheel (`--auditwheel skip`, because a
repair would graft `libgcc_s`, which the host already has), so this check stands in for it there.

`libgcc_s.so.1` provides the unwinder's `_Unwind_*` symbols, which Rust's unwinding needs on both libcs.
It is in HA's image: on 2026-10-21 `/usr/lib/libgcc_s.so.1` was there, from Alpine's `libgcc`, which
`ffmpeg` and others require (`podman exec homeassistant apk info -r libgcc`). It is also on every glibc
host. If it ever went missing, the fallback is `panic = "abort"` plus a reactor that never panics,
which is a weaker R34.

**No symbol allow-list (decided 2026-10-22).** `tutk-host`'s `release.sh` fails on any imported symbol
outside `tools/imports-allowed.txt`. vtech-link carried that over in Phase 0, then dropped it. The list
mattered for `tutk-host` because it borrows the host's OpenSSL through stand-ins, and because its imports
were meant to match the stock libraries'. Neither applies here: the module is pure Rust, and auditwheel
plus `tools/ha_import_check.sh` (loading the module in the HA image) cover loadability. The last review
(at `40e3d9f`) found every libc import came from std, `socket2`, `if-addrs`, `getrandom` or dimpl's
`der`/`x509_cert`.

## Shipping and loading

- `release.sh` keeps each set's wheel in `dist/<set>/`. CI publishes them in a GitLab release and
  `publish.sh` uploads them to PyPI; `manifest.json` pins that version and pip picks the wheel for the
  host. The package imports the module; it ships no binaries.
- **Why PyPI rather than vendoring the `.so`** (changed 2026-11-06; until then the four builds sat in
  `native/<arch>-<libc>/`): it keeps binaries out of git, where each rebuild added about 8 MB, and it is
  the usual way for a Home Assistant integration. The cost is that Home Assistant needs a package index
  at install, and in a container whenever the container is recreated.
- **Licence notices**: the module compiles in dimpl and the RustCrypto crates (MIT/Apache), whose
  notices must travel with the binaries. `tools/licenses.sh` writes
  `py/THIRD_PARTY_LICENSES.txt` with `cargo about generate`, and the wheel ships it.
- Size: the hello-world was 366–398 KB per build, stripped. The full module at `d1d49ea` is 1.64 MB
  (aarch64) to 1.95 MB (x86_64), against an estimate of about 1 MB. dimpl's certificate-parsing code,
  which a PSK-only client never runs, is part of that. Today's C sets are about 300 KB each; the four
  modules add about 7 MB to the HACS download. All four
  builds are reproducible and pass `tools/ha_import_check.sh` (2026-10-22).
- Size levers, measured 2026-10-22 on x86_64-glibc at `2bd3093` (stripped; each build in its own
  target directory; nightly was 1.101.0 of 2026-10-21):

  | Build | Size | vs today |
  |---|---|---|
  | stable 1.99.1, thin LTO, `opt-level` 3 (today's profile) | 1,945 KB | — |
  | stable, fat LTO | 1,838 KB | −5.5% |
  | nightly, fat LTO, `-Z build-std=std,panic_unwind` | 1,867 KB | −4.0% (bigger than without it) |
  | stable, fat LTO, `opt-level = "s"` | 1,411 KB | −27% |
  | stable, fat LTO, `opt-level = "z"` | 1,379 KB | −29% |
  | nightly, fat LTO, `opt-level = "s"`, `build-std` | 1,360 KB | −30% |
  | stable, fat LTO, `opt-level = "s"`, `panic = "abort"` | 1,317 KB | −32% |
  | nightly, fat LTO, `opt-level = "s"`, `panic = "abort"`, `-Z build-std=std,panic_abort` | 1,247 KB | −36% |

  `build-std` gains about 50 KB only once optimising for size, and needs nightly plus `rust-src`.
  `build-std-features=optimize_for_size` failed to build (two copies of `core`). `panic = "abort"` saves
  about 95 KB more, and `build-std` about 70 KB on top of that. But it gives up R34: a panic in a link's
  reactor or in a Python call would abort the whole process (the worker in Phase 3, Home Assistant from
  Phase 4) instead of closing that link or raising `PanicException`. The abort build still needs
  `libgcc_s.so.1`, so it doesn't remove that dependency either. Per-package `opt-level` overrides (crypto crates at 3) had no
  effect under fat LTO: the final code generation uses the top-level level, and the output was
  byte-identical. The cost of `s`: ChaCha20-Poly1305 on 20 KB buffers (`chacha20poly1305` 0.10, fat
  LTO) runs at 1,783 MB/s at `opt-level` 3, 547 MB/s at `s` and 278 MB/s at `z`. The live streams
  carry 0.35–1.1 Mbit/s, so `s` leaves over 3,000× headroom on x86_64.
- `link.py` loads the module with `ExtensionFileLoader("_vtech_link", path)`. The init symbol is
  `PyInit__vtech_link`, so the module name must stay `_vtech_link`.

## CI

`.github/workflows/validate.yml` gains a Rust job: `cargo fmt --check`, `cargo clippy -D warnings`
(with the parser lints from `70-runtime.md`), `cargo test --workspace`, `cargo deny check`, and
a 60-second fuzz smoke run per target. The four release builds run on tags only.
