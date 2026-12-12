# 口袋渡鸦 · Pocket Raven

以语音为主的个人助手，包含 Windows 桌面客户端、本机 Web 界面和可独立直连模型的 Android 客户端。会话、速记和资料默认保存在本机。配对后可在局域网同步问答，手机直连不要求电脑在线。

## 下载 0.4.5 测试版

[Windows x64 安装包](https://github.com/Z1Y2S3/PocketRaven/releases/download/v0.4.5/PocketRaven-Setup.exe) · [Android arm64 测试包](https://github.com/Z1Y2S3/PocketRaven/releases/download/v0.4.5/PocketRaven-android-test.apk) · [SHA-256 校验值](https://github.com/Z1Y2S3/PocketRaven/releases/download/v0.4.5/SHA256SUMS.txt)

Windows 需要 WebView2，安装前请退出旧版。Android 需要 Android 9 或以上版本，升级时保留旧应用和数据。Windows 安装程序尚未签名，APK 使用测试签名。私有仓库的下载链接需要登录有访问权限的账号。

- [安装与使用说明](docs/使用说明.md)
- [架构与协议](docs/工程交接.md)
- [验收记录和已知限制](docs/验收记录.md)

## 开发

Windows x64，Python 3.12、uv、Node 22.12+、npm。仓库的三个锁文件分别固定 Python、Web 和 Rust 依赖。首次须联网获取依赖，编译产物和私钥不进入版本库。

    uv sync --locked --python 3.12
    npm.cmd --prefix web ci
    npm.cmd --prefix web run build
    .\.venv\Scripts\python.exe run.py

本机默认使用 127.0.0.1 的 54931 端口，不开启 LAN。用 --data 指定独立数据目录，--port 0 供测试分配端口。浏览器从宿主启动，直接打开静态 HTML 没有登录凭据。不把 Codex App Server 暴露为网络服务。

## 验证

    .\.venv\Scripts\ruff.exe check host tests run.py scripts
    .\.venv\Scripts\ruff.exe format --check host tests run.py scripts
    .\.venv\Scripts\python.exe -m pytest -q --junitxml=artifacts/tests.xml
    npm.cmd --prefix web test
    node web/tests/progress.mjs
    node web/tests/models.mjs
    node web/tests/voice.mjs
    .\.venv\Scripts\python.exe -m scripts.bench

浏览器测试使用 Chrome 和临时配置。可用 CHROME 覆盖路径。压测使用临时目录，不打开已有数据库。语音测试依赖 Windows 中文识别包和已安装的可选音色包。

## 构建

Windows 使用 Rust MSVC stable、Microsoft C++ 编译工具与 Windows SDK、WebView2 和 NSIS 3。请在开发者 PowerShell 中执行，若 makensis.exe 不在 PATH 中，用 -MakeNsis 指定路径。桌面启动器与宿主必须位于同一目录。

    .\scripts\windows.ps1
    $env:RAVEN_HOST = "$PWD\artifacts\PocketRavenHost\PocketRavenHost.exe"
    npm.cmd --prefix web test
    node web/tests/native.mjs
    .\.venv\Scripts\python.exe scripts/voice_check.py

Android 使用 JDK 17、Android SDK Platform 36 和 Build Tools 36.0.0。配置 JAVA_HOME 和 ANDROID_HOME，或将路径传给脚本。脚本从 Maven Central 下载 ZXing Core 3.5.3 并核对 SHA-256，首次生成仅供本地开发的签名，禁止用其发布。

    uv sync --locked --group android
    .\scripts\android.ps1 -Java $env:JAVA_HOME -Sdk $env:ANDROID_HOME

构建会校验仅供 JVM 测试的 Android JSON 依赖，并在本地运行音频、账号、模型协议与内存库同步测试，不连接手机。

默认构建输出 artifacts/PocketRaven-android-test.apk。应用标识固定为 cn.pocketraven，支持 Android 9 及以上 arm64-v8a，内置离线中文识别。脚本校验 sherpa-onnx 1.12.28、Kotlin 标准库和中文流式模型。诊断样本 android/voice/command.pcm 是本地合成的单声道 16 kHz PCM16，不含真人录音。模型结构和使用方式参考 [sherpa-onnx 流式 Zipformer CTC](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-ctc/zipformer-ctc-models.html)。默认唤醒使用 [sherpa-onnx 关键词检测](https://k2-fsa.github.io/sherpa/onnx/kws/pretrained_models/index.html) 的中文模型。手机端内置 [Kokoro 1.1 中文音色](https://k2-fsa.github.io/sherpa/onnx/tts/all/Chinese-English/kokoro-multi-lang-v1_1.html)，只提取与桌面旧版兼容的 3 个音色。打包从 android/voice 复制既有试听片段，从 host/shortcuts 提取问候、在吗、身份和速记确认的 PCM，不再合成新录音。打包时使用 ONNX 工具同步更新说话人索引并检查计算图的哈希值。覆盖更新须保留签名并递增版本号，发布前需复核模型与音色授权。

获准使用正式 Android 密钥后，发布构建可使用 -Release，从外部读取 RAVEN_KEYSTORE、RAVEN_KEY_PASSWORD。切勿把证书或密钥文件写入仓库。Windows 安装包当前没有 Authenticode 签名。

## 准备 GitHub Release

两个构建脚本均支持 `-OutputDir`。发布时将两端测试包放在同一个新目录，运行校验脚本。只上传两个安装包和 SHA256SUMS.txt，不上传测试库或开发工具。

    .\scripts\windows.ps1 -OutputDir artifacts/v0.4.5
    .\scripts\android.ps1 -OutputDir artifacts/v0.4.5
    .\.venv\Scripts\python.exe scripts/bundle.py

## 交互验收

在完全隔离的测试库里验证扫码与授权。以本机实际局域网 IPv4 地址替换下方示例，确保测试机和电脑可直连。脚本只打开口袋渡鸦测试页。它不会在手机上安装、自动批准设备或读取手机文件。关闭测试窗口后终止宿主。

    node web/tests/pair.mjs 192.168.1.10

新安装的 Piper 与 MeloTTS 直接使用上游试听文件。三包位于本机 speech 目录，模型和样音来源、校验值见 host/voice_packs.json，按个人非商业使用处理。旧版兼容用的 12 条 WAV 随 Windows 包分发。Android 构建也会复用这些固定短答。

Windows 本机音色是可选组件。需要时可单独运行 host/install_voices.py，它在当前用户目录安装独立语音运行时与校验过的模型。模型不随本次构建分发。地图只接受配置页或环境变量 AMAP_MAP_KEY、BAIDU_MAP_AK 提供的凭据。

## 组件

前端使用 React、TypeScript、D3 和 Lucide，桌面外壳使用 Tauri，服务端使用 FastAPI、SQLite FTS5，Android 用原生 Java。Web 图谱保留 [D3 许可证](web/public/graph/d3-LICENSE.txt)。Android 扫码使用 [ZXing](https://github.com/zxing/zxing) 的 Core 库。正式发布前还需生成所有分发组件及模型的完整许可证清单。
