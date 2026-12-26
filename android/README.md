# DocKnife for Android

The same engine as the desktop app, with a phone interface.

- `../docknife/` is the engine. The app packs it without `ui/` and `__main__.py` (see `app/build.gradle.kts`).
- `app/src/main/python/docknife_bridge.py` turns `docknife.api.Session` calls into JSON for Kotlin. It only
  translates; decisions belong in `docknife/api.py`, so both apps behave the same. `tests/test_android_bridge.py`
  runs it on the desktop.
- `app/src/main/java/app/breadknife/` is the Kotlin/Compose interface: page grid (long-press to select, long-press
  and drag to move), the Redact tab with the rules, a page viewer for drawing boxes (finger in draw mode, a
  stylus always), and the export, OCR and crop dialogs.
- `wheels/` builds PyMuPDF, pikepdf and Pillow for Android; there are no Android builds of them on PyPI.
- Python on the phone comes from [Chaquopy](https://chaquo.com/chaquopy/) (MIT licence).

## Build

GitHub Actions builds it: `.github/workflows/android-app.yml` takes the wheels from the latest successful
"Android wheels" run and attaches `docknife-android-debug` (an APK for 64-bit ARM phones) to its run.

Locally, with the Android SDK, JDK 17 and Python 3.13: put the `arm64_v8a` wheels in `android/build/wheels`, then
`./gradlew assembleDebug`.

After changing the icon drawing in `docknife/ui/app_icon.py`: `python android/make_launcher_icon.py`.

## Install on a phone

Get the APK from the [releases page](https://github.com/Loafean/DocKnife/releases), open it on the phone and
allow installing from that source. After that the app finds new releases itself (About > "Check for updates
automatically", or "Check now") and installs them after you confirm.

The only network use is that check: `Updater.kt` asks GitHub's API for the latest release and downloads its APK,
checking size and SHA-256. Documents, rules and pages never leave the phone.

## Releasing a version

1. Once: make the release key with `python android/make_release_key.py` (run outside the repo) and add the two
   values it prints as Actions secrets, `BK_KEYSTORE` and `BK_KEYSTORE_PASSWORD`. Back up the `.p12` file and
   password offline: Android only installs updates signed with the same key, so losing it means every phone has
   to uninstall the app, and its saved rules, to get the next version.
2. Raise `__version__` in `docknife/__init__.py` (the APK's version is read from it) and merge that to main.
   `.github/workflows/release.yml` then builds both apps, signs the APK and publishes release `v<version>` with
   the APK and the Windows zip by itself.
   (Pushing a tag `v<version>`, or publishing a release with that tag on the website, works too.)

Test builds from `android-app.yml` are signed with a debug key, so they can't update a release install (or the
other way round).
