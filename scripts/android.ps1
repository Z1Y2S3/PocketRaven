param([string]$Sdk=$env:ANDROID_HOME,[string]$Java=$env:JAVA_HOME,[switch]$Release,[string]$OutputDir="artifacts")
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Join-Path $PSScriptRoot '..')
$root = (Get-Location).Path
$OutputDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (!$Sdk) { $Sdk = "$root/.tooling/android-sdk" }
$env:JAVA_HOME = $Java
$tools = "$Sdk/build-tools/36.0.0"
$api = "$Sdk/platforms/android-36/android.jar"
$work = "$root/.tooling/android-build"
New-Item -ItemType Directory -Force -Path "$OutputDir","$work/classes","$work/dex","$root/.tooling" | Out-Null
$zxing = "$root/.tooling/zxing.jar"
if (!(Test-Path $zxing)) {
  Invoke-WebRequest -Uri 'https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar' -OutFile $zxing
}
if ((Get-FileHash $zxing).Hash -ne '8d8064c1636fdaef7189dd9055c7d59950a8940a12f2293956446ec3c109fd82') {throw 'Invalid ZXing checksum'}
& "$tools/aapt2.exe" compile --dir android/res -o "$work/res.zip"
$manifest = 'android/AndroidManifest.xml'
$src = (Get-ChildItem -Path android/src -Recurse -Filter *.java).FullName
& .venv/Scripts/python.exe scripts/voice_assets.py
$libs = @($zxing,"$work/classes.jar","$root/.tooling/kotlin.jar")
$assets = @('-A',"$work/assets-app",'-0','onnx')
& "$tools/aapt2.exe" link -I $api --manifest $manifest @assets -o "$work/app.apk" "$work/res.zip"
$classPath=@($api)+$libs
& "$Java/bin/javac.exe" --release 11 -encoding UTF-8 -classpath ($classPath -join ';') -d "$work/classes" $src
& "$Java/bin/jar.exe" --create --file "$work/app.jar" -C "$work/classes" .
$jsonJar = "$root/.tooling/android-json.jar"
if (!(Test-Path $jsonJar)) {
  Invoke-WebRequest -Uri 'https://repo.maven.apache.org/maven2/com/vaadin/external/google/android-json/0.0.20131108.vaadin1/android-json-0.0.20131108.vaadin1.jar' -OutFile $jsonJar
}
if ((Get-FileHash $jsonJar).Hash -ne 'dfb7bae2f404cfe0b72b4d23944698cb716b7665171812a0a4d0f5926c0fac79') { throw 'Invalid Android JSON test library checksum' }
$testClasspath = (@("$work/app.jar",$jsonJar) + $classPath) -join ';'
& "$Java/bin/javac.exe" --release 11 -encoding UTF-8 -classpath $testClasspath -d "$work/test" android/test/CheckSpeech.java android/test/CheckMobile.java android/test/CheckPlayback.java android/test/CheckAccount.java
& "$Java/bin/java.exe" -classpath "$testClasspath;$work/test" cn.pocketraven.CheckSpeech
& "$Java/bin/java.exe" -classpath "$testClasspath;$work/test" cn.pocketraven.CheckMobile
& "$Java/bin/java.exe" -classpath "$testClasspath;$work/test" cn.pocketraven.CheckAccount
& "$Java/bin/java.exe" -classpath "$testClasspath;$work/test" cn.pocketraven.CheckPlayback "$work/assets-app"
$env:ANDROID_HOME=$Sdk
& .venv/Scripts/python.exe scripts/check_journal.py
& "$tools/d8.bat" --release --min-api 28 --lib $api --output "$work/dex" "$work/app.jar" @libs
& "$Java/bin/jar.exe" --update --file "$work/app.apk" -C "$work/dex" classes.dex
& "$Java/bin/jar.exe" --update --file "$work/app.apk" -C "$work" lib
& "$tools/zipalign.exe" -f -P 16 4 "$work/app.apk" "$work/aligned.apk"
if ($Release) {
  if (!$env:RAVEN_KEYSTORE -or !$env:RAVEN_KEY_PASSWORD) {throw 'Set RAVEN_KEYSTORE and RAVEN_KEY_PASSWORD'}
  $sign = @('--ks',$env:RAVEN_KEYSTORE,'--ks-pass','env:RAVEN_KEY_PASSWORD')
  $name = 'PocketRaven-android.apk'
} else {
  $key = "$root/.tooling/debug.keystore"
  if (!(Test-Path $key)) {
    & "$Java/bin/keytool.exe" -genkeypair -keystore $key -alias local -storepass android -keypass android -dname 'CN=PocketRaven Local Test' -keyalg RSA -keysize 3072 -validity 3650
  }
  $sign = @('--ks',$key,'--ks-pass','pass:android')
  $name = 'PocketRaven-android-test.apk'
}
& "$tools/apksigner.bat" sign @sign --out "$OutputDir/$name" "$work/aligned.apk"
& "$tools/apksigner.bat" verify --verbose "$OutputDir/$name"
Get-FileHash "$OutputDir/$name"
