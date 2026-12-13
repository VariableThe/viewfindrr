#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${PLATFORM_JAR:=${ANDROID_HOME:-}/platforms/android-35/android.jar}"
: "${BUILD_TOOLS:=${ANDROID_HOME:-}/build-tools/35.0.0}"
: "${SIGNING_DIR:=$HOME/.local/share/viewfindrr-remote-local-signing}"
if [[ ! -f "$PLATFORM_JAR" || ! -x "$BUILD_TOOLS/aapt2" ]]; then
  echo 'Set ANDROID_HOME to an SDK containing API 35 and build-tools 35.0.0' >&2
  exit 2
fi
if [[ -n "${ECJ_JAR:-}" ]]; then
  compiler=(java -jar "$ECJ_JAR" -8 -warn:none -proc:none)
else
  compiler=(javac -source 8 -target 8 -proc:none)
fi

mkdir -p build
work=$(mktemp -d "$PWD/build/run.XXXXXXXX")
src=src/win/vrbl/viewfindrr
mkdir -p "$work"/{gen,classes,dex,tests}
zxing=build/zxing-core-3.5.3.jar
if [[ ! -f "$zxing" ]]; then
  curl -fLsS --proto '=https' --proto-redir '=https' --retry 1 \
    https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar \
    -o "$work/core.jar"
  mv "$work/core.jar" "$zxing"
fi
echo "8d8064c1636fdaef7189dd9055c7d59950a8940a12f2293956446ec3c109fd82  $zxing" | shasum -a 256 -c -
if [[ "${1:-}" == --test ]]; then
  : "${TEST_JSON_JAR:=build/json-20250107.jar}"
  if [[ ! -f "$TEST_JSON_JAR" ]]; then
    curl -fLsS --proto '=https' --proto-redir '=https' --retry 1 \
      https://repo.maven.apache.org/maven2/org/json/json/20250107/json-20250107.jar \
      -o "$work/json.jar"
    mv "$work/json.jar" "$TEST_JSON_JAR"
  fi
  echo "85d4c1ab192d3117fd02c7fff1ec0fe63ade45cf56def7fe950ef060cf06e99f  $TEST_JSON_JAR" | shasum -a 256 -c -
  "${compiler[@]}" -encoding UTF-8 -classpath "$zxing:$TEST_JSON_JAR" -d "$work/tests" \
    "$src"/{Pairing,QrDecoder,RemoteClient}.java tests/Loopback.java
  QT_QPA_PLATFORM=offscreen PYTHONPATH=.. ../.venv/bin/python tests/loopback.py \
    "$work/tests:$zxing:$TEST_JSON_JAR"
fi

"$BUILD_TOOLS/aapt2" compile --dir res -o "$work/resources.zip"
"$BUILD_TOOLS/aapt2" link -I "$PLATFORM_JAR" --manifest AndroidManifest.xml -A assets \
  --java "$work/gen" -o "$work/raw.apk" "$work/resources.zip"
"${compiler[@]}" -encoding UTF-8 -bootclasspath "$PLATFORM_JAR:$BUILD_TOOLS/core-lambda-stubs.jar" \
  -classpath "$zxing" -d "$work/classes" "$src"/*.java "$work/gen/win/vrbl/viewfindrr/R.java"
"$BUILD_TOOLS/d8" --release --min-api 26 --lib "$PLATFORM_JAR" --output "$work/dex" \
  "$work"/classes/win/vrbl/viewfindrr/*.class "$zxing"
(cd "$work/dex" && zip -q -0 ../raw.apk classes.dex)
"$BUILD_TOOLS/zipalign" -f -p 4 "$work/raw.apk" "$work/aligned.apk"

# A per-developer sideload key; no distribution secrets or shared passwords in Git.
umask 077
mkdir -p "$SIGNING_DIR"
if [[ ! -f "$SIGNING_DIR/local.p12" ]]; then
  if [[ ! -f "$SIGNING_DIR/local.pass" ]]; then
    python3 -c 'import secrets;print(secrets.token_hex(24))' > "$SIGNING_DIR/local.pass"
  fi
  keytool -genkeypair -keystore "$SIGNING_DIR/local.p12" -storetype PKCS12 \
    -storepass:file "$SIGNING_DIR/local.pass" -alias viewfindrr-remote -keyalg RSA -keysize 3072 \
    -validity 10000 -dname 'CN=Viewfindrr Remote Local Build'
fi
apk="$work/Viewfindrr-Remote.apk"
"$BUILD_TOOLS/apksigner" sign --ks "$SIGNING_DIR/local.p12" --ks-pass "file:$SIGNING_DIR/local.pass" \
  --ks-key-alias viewfindrr-remote --out "$apk" "$work/aligned.apk"
"$BUILD_TOOLS/apksigner" verify --verbose --print-certs "$apk"
"$BUILD_TOOLS/zipalign" -c -p 4 "$apk"
"$BUILD_TOOLS/aapt" dump badging "$apk" | grep -E '^(package:|sdkVersion:|targetSdkVersion:|uses-permission:|launchable-activity:)'
cp "$apk" build/Viewfindrr-Remote.apk
shasum -a 256 build/Viewfindrr-Remote.apk
