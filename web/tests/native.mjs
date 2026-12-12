import { spawn } from "node:child_process";
import { mkdtempSync, existsSync, readFileSync } from "node:fs";
import { resolve, join } from "node:path";
import { tmpdir } from "node:os";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const project = fileURLToPath(new URL("../../", import.meta.url));
const binary = join(project, "artifacts/PocketRavenHost/PocketRaven.exe");
const temp = mkdtempSync(join(tmpdir(), "pocket-native-"));
const profile = join(temp, "webview");
const file = join(profile, "EBWebView", "DevToolsActivePort");
const child = spawn(binary, [], {
  cwd: temp,
  windowsHide: true,
  env: {
    ...process.env,
    LOCALAPPDATA: temp,
    WEBVIEW2_USER_DATA_FOLDER: profile,
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:
      "--remote-debugging-port=0 --remote-debugging-address=127.0.0.1",
  },
});
let browser;
try {
  for (let i = 0; i < 120 && !existsSync(file) && child.exitCode === null; i++)
    await sleep(150);
  assert(
    existsSync(file),
    "WebView2 did not start. Child status " + child.exitCode,
  );
  const port = Number(readFileSync(file, "utf8").split(/\r?\n/)[0]);
  browser = await chromium.connectOverCDP("http://127.0.0.1:" + port);
  const p = browser.contexts()[0].pages()[0];
  p.setDefaultTimeout(8000);
  await p.getByText("本机检索").waitFor();
  await p.getByLabel("提问").fill("记一下，周末去北山街散步");
  await p.getByRole("button", { name: "发送", exact: true }).click();
  await p.getByText(/已记下/).waitFor();
  await p.getByRole("button", { name: "设置", exact: true }).click();
  await p.getByText("模型与数据", { exact: true }).click();
  await p.getByText(temp, { exact: false }).waitFor();
  await p.getByText("设备", { exact: true }).click();
  await p.getByText("仅本机").waitFor();
  await p.screenshot({ path: resolve(project, "artifacts/05-desktop.png") });
  console.log(
    "PASS native Tauri WebView2, sidecar, test profile, save note, settings LAN off",
  );
} finally {
  if (browser) await browser.close();
  if (child.exitCode === null) child.kill();
}
