# Code Signing & Notarization Guide (`recovery-tool`)

Unsigned standalone executables work locally on your own machine, but operating systems display security warnings ("Windows protected your PC" / macOS Gatekeeper "unidentified developer") when distributed to other users unless signed.

## Windows (Authenticode Signing)

1. Obtain a Code Signing certificate (`.pfx` or hardware token / Azure Trusted Signing).
2. Build `dist/recovery-tool.exe` via:
   ```powershell
   python scripts/build.py
   ```
3. Sign with `signtool.exe` (Windows SDK):
   ```powershell
   signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /f YourCert.pfx dist\recovery-tool.exe
   ```
4. Verify signature:
   ```powershell
   signtool verify /pa dist\recovery-tool.exe
   ```

## macOS (Developer ID Signing & Apple Notarization)

1. Enroll in the Apple Developer Program and install a **Developer ID Application** certificate in Keychain Access.
2. Build `dist/recovery-tool.app` on macOS:
   ```bash
   python3 scripts/build.py
   ```
3. Sign all nested binaries inside the `.app` bundle with Hardened Runtime (`--options runtime`):
   ```bash
   codesign --deep --force --verify --verbose --options runtime \
     --sign "Developer ID Application: YOUR NAME (TEAM_ID)" \
     dist/recovery-tool.app
   ```
4. Package as `.dmg`:
   ```bash
   python3 scripts/build.py --dmg
   codesign --force --sign "Developer ID Application: YOUR NAME (TEAM_ID)" dist/recovery-tool-macos.dmg
   ```
5. Submit for notarization and staple the ticket:
   ```bash
   xcrun notarytool submit dist/recovery-tool-macos.dmg --keychain-profile "AC_PASSWORD" --wait
   xcrun stapler staple dist/recovery-tool-macos.dmg
   ```

> Note: Building Apple Silicon (`arm64`) and Intel (`x86_64`) macOS binaries requires running `scripts/build.py` on each target architecture (or using `universal2` Python + universal wheels).
