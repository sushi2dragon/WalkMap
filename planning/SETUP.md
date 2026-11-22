# Local setup

Windows tools are project-local and ignored by Git. Installed for the first development run: Google platform-tools, command-line tools 11076708, Android platform 35, build-tools 35.0.0, Gradle 8.10.2, GitHub CLI, Python virtual environment. Java comes from the existing Android Studio `jbr` installation. Do not copy these caches into GitHub.

## Fresh checkout

1. Install Python 3.13 and a JDK compatible with Android Gradle Plugin 8.8.2 (17 or newer). Update scripts/build-android.ps1 JAVA_HOME if needed.
2. `python -m venv .venv`; `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
3. Obtain platform-tools and command-line tools from [Google](https://developer.android.com/tools). Put adb in `.tools/platform-tools` and sdkmanager in `.tools/android-sdk/cmdline-tools/latest/bin`.
4. Review and accept Google's SDK licenses; install `platforms;android-35` and `build-tools;35.0.0` with sdkmanager and project-local SDK root.
5. Obtain [Gradle 8.10.2](https://services.gradle.org/distributions/gradle-8.10.2-bin.zip), extract to `.tools/gradle-8.10.2`.
6. Run `scripts/build-android.ps1`, `scripts/start-server.ps1`, then `scripts/connect-phone.ps1 -Install`.

USB debugging: Settings → About phone → Software information → tap Build number seven times; then Developer options → USB debugging. Connect a data-capable cable, unlock phone and approve this PC. ADB should show `device`, not `unauthorized`.

Default receiver binds loopback only. USB reverse forwards the phone's localhost:8765 to the PC. For optional Wi-Fi use `scripts/start-server.ps1 -Lan` and enter the PC LAN address in the app; allow the selected port on Windows private-network firewall only if needed. Wireless mode is unencrypted local-development transport; TLS pairing is a later gate. No hosted server or cloud processing is configured.

Wireless pairing is now supported by `scripts/connect-phone.ps1 -Wireless -Address <laptop-private-IPv4>`. Start the LAN receiver first, connect one authorized phone briefly by USB, and run pairing while capture/upload are idle. On the phone confirm the LAN URL, enable **Allow cleartext on trusted LAN**, and use **Check receiver**. The command removes USB reverse, so uploads to the displayed LAN address do not depend on the cable. USB can then be unplugged. If the app was already open, manually update fields if necessary. Running the pairing command without `-Wireless` restores USB mode. See [actual wireless proof and current settings](WIRELESS_CAPTURE.md).

Pairing token is stored in ignored `data/.token`. Do not paste it into issues, URLs, screenshots or the shared changelog. Dashboard prompts for it. App stores no token permanently. Close app to stop foreground recording; pending packet behavior is shown by the UI.

`scripts/check-storage.ps1` counts the whole project including tooling, clones, caches and raw data. Stop growth at 30 GB and ask for SSD relocation. Current scaffold is far below the threshold; long captures must be monitored separately by the receiver's quota.
