# SkillSwitch platform support

## Desktop releases

The Electron desktop application is configured to build:

- Windows: NSIS installer and portable executable
- macOS: universal DMG and ZIP for Intel and Apple silicon Macs
- Linux: Debian package and AppImage

Pushing a `v*` tag runs `.github/workflows/release.yml`, builds all three desktop targets on their native GitHub-hosted runners, and attaches the assets to a GitHub Release. Running the workflow manually builds artifacts for inspection but does not publish a release.

These packages are not currently signed or notarized. Windows may show an unknown publisher prompt, and macOS may require the user to approve opening the downloaded app. Release signing and Apple notarization require organization-owned certificates and secrets.

## iPhone and Android

The current product is an Electron desktop application. It has no iOS or Android project, mobile navigation, touch-specific screens, or mobile packaging pipeline. Building iPhone/iPad and Android versions requires a separate mobile app adaptation; desktop installers cannot be installed on those devices.

Until that mobile work is done, use the desktop app on Windows, macOS, and Linux. The GitHub release workflow does not claim iOS or Android support.
