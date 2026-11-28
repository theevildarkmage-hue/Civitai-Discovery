# Local core releases and updates

Source builds say Development build and don't offer installation. A managed installation has a separate launcher, pinned Ed25519 public key, signed core release source and separate data directory. It displays its verified version and channel. It does not fall back to a module catalog or an unconfigured public source.

Build and examine local artifacts without publishing them. Windows local commands are shown here.

```powershell
npm ci
npm run build
uv run --locked --extra windows-tray --with pyinstaller==6.22.3 python scripts/build_core_native.py --version 4.0.0 --output artifacts/native
uv run --locked --extra windows-tray --with pyinstaller==6.22.3 python scripts/build_core_native.py --version 4.0.1 --output artifacts/native
uv run --locked python scripts/verify_core_native_upgrade.py artifacts/native/civitai-discovery-4.0.0-windows-x64.zip artifacts/native/civitai-discovery-4.0.1-windows-x64.zip --screenshots artifacts/native/captures
```

The native verification command uses a disposable key, a loopback listener and no production credentials. It verifies installed version, stable restart, archive and settings preservation, automatic check cadence and a corrupt-package rollback. It starts two native artifacts, not a replacement web document.

For an authorized local installation, place the signed `core-releases.json` and immutable ZIP files together in an approved read-only release directory or at a fixed HTTPS base. Pass the pinned raw public key, the dedicated install and data roots, and the desired initial signed version explicitly. Subsequent launches omit `--install-version`. No signing key belongs in the application or project.

```powershell
uv run --locked discovery-launch --install-dir .discovery-install --data-dir .discovery-data --release-key .release-public.key --release-dir .local-releases --install-version 4.0.0 -- --port 8907
```

The managed Windows launcher also accepts `--windows-tray` after the separator. Other normal core launch options can go there, except `--data-dir`, which is controlled by the trusted launcher. A signed-in local owner can turn checks off or on in Settings, trigger a check, stage a verified file, and explicitly confirm a restart. Canceling does not write a pending installation. Don't edit staged archives or receipts to retry an update. Restore the approved source and use Check now. A staged package isn't active until a trial listener starts successfully.

Extracted projections use a private scratch directory. The launcher clears only marked, abandoned projections after verifying that no runtime still holds their lease. Older unmarked scratch is not removed automatically. On a later start with no live projection, staged-version retention keeps the active and pending builds and two additional recent versions marked by Discovery. Unmarked versions and directories containing unrelated files are left untouched.
