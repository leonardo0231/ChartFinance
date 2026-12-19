# ChartFinance for Android

The Android app pairs with the ChartFinance service on a Windows computer. A native Expo shell handles connection, host status, and Android file sharing. The chart workspace runs in a single WebView and loads the existing chart, editor, and research modules on demand. Windows remains responsible for market data, saved workspaces, backtests, and MT5 execution.

The workspace includes market charts and watchlists, synchronized layouts, drawings, saved Python and Pine indicators, script editing and previews, Replay, backtests and sweeps, annotated chart analysis, orders and positions, signal monitoring, MT5 mirroring, and strategy deployments. Chart analysis uses completed bars and deterministic indicator evidence in English or Persian. The gateway excludes the model catalog and model-generated briefs.

## Build the workspace

From the repository root, install the desktop web dependencies and build the separate Android workspace bundle.

```powershell
npm --prefix web ci
npm --prefix web exec -- vite build --config mobile/workspace/vite.config.mts
```

Follow the [Windows host setup](host/README.md) to start a fixture host or pair with the MT5 service. Pairing uses a short-lived code from the host. Broker credentials stay in the Windows terminal.

## Build the Android app

Install Node.js 24, JDK 17 and the Android SDK. Set `JAVA_HOME` and `ANDROID_HOME` to their install locations, then build from the repository root.

```powershell
Set-Location mobile/app
npm ci
npm run typecheck
npm run lint
npx --yes @expo/agent-cli@latest prebuild --platform android --template expo-template-bare-minimum@56.0.38
Set-Location android
.\gradlew.bat :app:assembleRelease '-PreactNativeArchitectures=arm64-v8a,x86_64'
adb install -r .\app\build\outputs\apk\release\app-release.apk
```

The local APK is under `mobile/app/android/app/build/outputs/apk/release`. Its local debug signing key is suitable for installation testing. Set up distribution signing independently if distributing the app. The APK needs the paired Windows host to load market and trading features.

Keep the checkout and Gradle cache paths short on Windows, or use Ninja 1.12 or newer with Windows long-path support enabled. [Ninja releases](https://github.com/ninja-build/ninja/releases)

From the repository root, run `node mobile/workspace/smoke.mjs` after building the workspace to exercise the narrow-screen workflows through an isolated fixture host. Run `python -m pytest mobile/host/test_gateway.py -q` with the project's Python environment to check the gateway.

## Account linking and automation

Sign in to your account in Windows MT5 and start the ChartFinance service in MT5 mode. After pairing the phone, confirm the account in the workspace execution-mode dialog. In **Signals**, arm the bundled XAUUSD M15 chart execution on Demo or create a deployment from a saved strategy revision. Live strategy execution uses the existing host opt-in and account confirmation. Select **Disarm** to stop future submissions. Authorization and execution run on Windows and continue while Android is disconnected. [Windows and broker setup](host/README.md#link-an-mt5-account-and-run-automation)
