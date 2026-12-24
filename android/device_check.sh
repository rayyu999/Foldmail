#!/usr/bin/env bash
# Run only on the disposable Linux CI runner. No credentials or external mail.
set -euo pipefail
export PATH="$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"
export JAVA_HOME="$JAVA_HOME_21_X64"
image="system-images;android-35;google_apis;x86_64"
# Recent command-line tools and the emulator can default to different AVD roots.
export ANDROID_AVD_HOME="$RUNNER_TEMP/avd"
mkdir -p "$ANDROID_AVD_HOME"
# Some system images enforce a 7.2 GiB minimum regardless of the AVD setting.
if [[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]; then
    sudo rm -rf /usr/share/dotnet /usr/local/lib/ghcup /opt/ghc
    df -h "$RUNNER_TEMP"
fi
sudo chmod 666 /dev/kvm
sdkmanager "emulator" "$image" >/dev/null
echo no | avdmanager create avd --name foldmail --package "$image" --device pixel_6 --force
if [[ ! -f "$ANDROID_AVD_HOME/foldmail.ini" ]]; then
    ini=$(find "$HOME" "$RUNNER_TEMP" -type f -name foldmail.ini -print -quit)
    [[ -n "$ini" ]] || { avdmanager list avd; exit 1; }
    export ANDROID_AVD_HOME="$(dirname "$ini")"
fi
emulator -list-avds
# The Pixel profile defaults to a data partition larger than the runner's free disk.
config="$ANDROID_AVD_HOME/foldmail.avd/config.ini"
sed -i '/^disk.dataPartition.size[[:space:]]*=/d' "$config"
echo 'disk.dataPartition.size=2G' >> "$config"
emulator -avd foldmail -gpu swiftshader_indirect -no-snapshot -no-window -no-audio -no-boot-anim \
    -camera-back none -camera-front none -cores 2 -memory 2048 -partition-size 2048 > "$RUNNER_TEMP/emulator.log" 2>&1 &
pid=$!
trap 'adb emu kill >/dev/null 2>&1 || true' EXIT
for check in {1..150}; do
    if ! kill -0 "$pid" 2>/dev/null; then tail -45 "$RUNNER_TEMP/emulator.log"; exit 1; fi
    if [[ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d "\r")" == 1 ]]; then break; fi
    sleep 2
done
[[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == 1 ]] || { tail -45 "$RUNNER_TEMP/emulator.log"; exit 1; }
adb shell input keyevent 82
for name in window_animation_scale transition_animation_scale animator_duration_scale; do
    adb shell settings put global "$name" 0
done
mkdir -p screenshots
export JAVA_HOME="$JAVA_HOME_17_X64"
# A tiny, higher-version APK signed by the same disposable key as the debug app.
# The fixture belongs to the instrumentation APK only. Never sign it with a release key.
tools="$ANDROID_HOME/build-tools/35.0.0"
release=app/build/outputs/apk/release/app-release-unsigned.apk
"$tools/aapt" dump badging "$release" > "$RUNNER_TEMP/foldmail-manifest.txt"
for permission in CAMERA RECEIVE_BOOT_COMPLETED POST_NOTIFICATIONS; do
    grep -F "uses-permission: name='android.permission.$permission'" "$RUNNER_TEMP/foldmail-manifest.txt"
done
if grep -E "^(uses-feature|uses-implied-feature): name='android.hardware.camera|^uses-permission: name='android.permission.(READ_MEDIA_IMAGES|READ_EXTERNAL_STORAGE|WRITE_EXTERNAL_STORAGE)'" "$RUNNER_TEMP/foldmail-manifest.txt"; then
    echo "The scanner must allow installation without a camera and need no storage permission."
    exit 1
fi
mkdir -p app/src/androidTest/assets
cat > "$RUNNER_TEMP/AndroidManifest.xml" <<'EOF'
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.foldmail.android.debug" android:versionCode="39999" android:versionName="0.3.9">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="36" />
    <application android:label="Foldmail" android:hasCode="false" />
</manifest>
EOF
"$tools/aapt2" link -I "$ANDROID_HOME/platforms/android-36/android.jar" \
    --manifest "$RUNNER_TEMP/AndroidManifest.xml" -o "$RUNNER_TEMP/fixture.apk"
# AGP may use ANDROID_USER_HOME or the XDG config directory on Linux.
gradle --console=plain -q :app:signingReport > "$RUNNER_TEMP/signing-report.txt"
debug_store=$(awk '/^Variant: debug$/ {debug=1; next} debug && /^Store: / {sub(/^Store: /,""); print; exit}' "$RUNNER_TEMP/signing-report.txt")
[[ -r "$debug_store" ]] || { echo "Missing debug keystore in Gradle signing report"; exit 1; }
"$tools/apksigner" sign --ks "$debug_store" --ks-key-alias androiddebugkey \
    --ks-pass pass:android --key-pass pass:android --v4-signing-enabled false \
    --out app/src/androidTest/assets/update-fixture.apk "$RUNNER_TEMP/fixture.apk"
if ! gradle --console=plain :app:connectedDebugAndroidTest; then
    adb exec-out screencap -p > screenshots/test-failure.png || true
    adb logcat -d -s AndroidRuntime:E TestRunner:E chromium:E | tail -90
    exit 1
fi
grep -rql 'denialKeepsImagePickerAvailableAndScanNeverNavigates' app/build/outputs/androidTest-results/connected
grep -rql 'noActivityJobReadsAndUpdatesAnEncryptedMailbox' app/build/outputs/androidTest-results/connected
grep -rql 'persistedJobFollowsSettingsEvenWhenNotificationPermissionIsDenied' app/build/outputs/androidTest-results/connected
echo "Verified the Android transfer and mail receiving instrumentation ran on API 35."
adb pull /sdcard/foldmail-remote-image.png screenshots/remote-image.png
# Gradle reinstalls the target and resets AppOps. Run the authorized-source
# scenario separately, after the final install, on this disposable AVD only.
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r -t app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell appops set com.foldmail.android.debug REQUEST_INSTALL_PACKAGES allow
adb shell appops get com.foldmail.android.debug REQUEST_INSTALL_PACKAGES
adb shell am instrument -w -e installFixture true \
    -e class 'com.foldmail.android.PhoneTest#verifiedDownloadOpensSystemUpdateConfirmationAndCanBeCancelled' \
    com.foldmail.android.debug.test/androidx.test.runner.AndroidJUnitRunner | tee "$RUNNER_TEMP/confirmation.txt"
if ! grep -Fq 'OK (1 test)' "$RUNNER_TEMP/confirmation.txt"; then
    adb logcat -d -s ActivityManager:I ActivityTaskManager:I FoldmailTest:I | grep -Ei 'foldmail|packageinstaller' | tail -32 || true
    adb pull /sdcard/foldmail-confirmation.png screenshots/failed-confirmation.png || true
    exit 1
fi
adb pull /sdcard/foldmail-confirmation.png screenshots/confirmation.png
adb uninstall com.foldmail.android.debug.test
adb uninstall com.foldmail.android.debug
# Smoke-check the unmodified release code with a throwaway, runner-only signature.
keytool -genkeypair -noprompt -keystore "$RUNNER_TEMP/smoke.p12" -storetype PKCS12 \
    -alias smoke -keyalg RSA -keysize 2048 -validity 2 -dname 'CN=Foldmail CI only' \
    -storepass android -keypass android
"$ANDROID_HOME/build-tools/35.0.0/apksigner" sign --ks "$RUNNER_TEMP/smoke.p12" \
    --ks-key-alias smoke --ks-pass pass:android --key-pass pass:android \
    --out "$RUNNER_TEMP/phone.apk" app/build/outputs/apk/release/app-release-unsigned.apk
if [[ "${GITHUB_REF_NAME:-}" == release/v0.3.6-beta.5 ]]; then
    # Exercise a real in-place upgrade using a disposable key for BOTH builds.
    # Release signing stays offline. Pin the old public APK to its published digest.
    curl --fail --location --retry 3 --max-time 90 --proto '=https' \
        'https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.4/Foldmail-0.3.6-beta.4-Android.apk' \
        -o "$RUNNER_TEMP/old.apk"
    echo "b3930c46a27196de6d5143afb35942123ea84d9ef82920f1e743b14d2d1d8d7d  $RUNNER_TEMP/old.apk" | sha256sum -c -
    "$tools/apksigner" sign --ks "$RUNNER_TEMP/smoke.p12" --ks-key-alias smoke \
        --ks-pass pass:android --key-pass pass:android --v4-signing-enabled false \
        --out "$RUNNER_TEMP/previous.apk" "$RUNNER_TEMP/old.apk"
    adb install "$RUNNER_TEMP/previous.apk"
    adb shell dumpsys package com.foldmail.android > "$RUNNER_TEMP/before.txt"
    grep -F 'versionCode=30413 ' "$RUNNER_TEMP/before.txt"
    adb install -r "$RUNNER_TEMP/phone.apk"
    adb shell dumpsys package com.foldmail.android > "$RUNNER_TEMP/after.txt"
    grep -F 'versionCode=30414 ' "$RUNNER_TEMP/after.txt"
else
    adb install "$RUNNER_TEMP/phone.apk"
fi
adb shell am start -W -n com.foldmail.android/.MainActivity
for check in {1..12}; do
    adb shell uiautomator dump /sdcard/window.xml >/dev/null || true
    if adb exec-out cat /sdcard/window.xml | grep '体验示例收件箱' | grep '使用 Microsoft 登录' >/dev/null; then
        # Accessibility updates can precede the WebView's first composited frame.
        sleep 4
        adb shell uiautomator dump /sdcard/ready.xml >/dev/null || continue
        adb exec-out cat /sdcard/ready.xml | grep '体验示例收件箱' | grep '使用 Microsoft 登录' >/dev/null || continue
        adb exec-out screencap -p > screenshots/welcome.png
        echo "Release APK displayed account choices on Android."
        exit 0
    fi
    sleep 1
done
adb exec-out screencap -p > screenshots/startup.png
adb logcat -d -s AndroidRuntime:E chromium:E | tail -45
exit 1
