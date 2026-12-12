/* Interactive release check. Never touches the user's desktop data or a different app. */
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { once } from "node:events";
import { mkdtempSync } from "node:fs";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

const root = fileURLToPath(new URL("../../", import.meta.url));
const dir = mkdtempSync(join(tmpdir(), "raven-handset-"));
const ip = process.argv[2];
if (!ip) throw Error("Provide the local LAN address");
const child = spawn(
  resolve(root, "artifacts/PocketRavenHost/PocketRavenHost.exe"),
  ["--data", dir, "--sidecar", "--port", "0"],
  { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] },
);
let browser;
try {
  const lines = createInterface({ input: child.stdout });
  const [url] = await Promise.race([
    once(lines, "line"),
    once(child, "exit").then(() => {
      throw Error("Host exited early");
    }),
  ]);
  browser = await chromium.launch({
    executablePath:
      process.env.CHROME ||
      "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: false,
    args: ["--no-first-run"],
  });
  const p = await browser.newPage({ viewport: { width: 1100, height: 790 } });
  const click = (name) =>
    p.getByRole("button", { name, exact: true }).first().click();
  await p.goto(url);
  await click("设置");
  await click("设备");
  await p.getByLabel("网卡").selectOption(ip);
  await click("开启局域网");
  await click("生成配对码");
  await p.getByAltText("一次性配对码").waitFor();
  console.log("QR ready. Only confirm if the codes match on both screens.");
  const status = async () =>
    p.evaluate(async () => {
      const get = async (path) =>
        (
          await fetch("/v1/" + path, {
            headers: { Authorization: "Bearer " + sessionStorage.raven },
          })
        ).json();
      const [settings, events] = await Promise.all([
        get("settings"),
        get("events"),
      ]);
      return {
        lan: Boolean(settings.url),
        pending: settings.devices.filter((d) => d.code).length,
        paired: settings.devices.filter((d) => !d.code).length,
        notes: events.items.filter((r) => r.kind === "note" && r.owner !== "pc")
          .length,
        turns: events.items.filter((r) => r.kind === "turn").length,
      };
    });
  let prev = "";
  for (let i = 0; i < 900 && !p.isClosed(); i++) {
    const current = JSON.stringify(await status());
    if (prev !== current) {
      console.log(current);
      prev = current;
    }
    await sleep(1000);
  }
} finally {
  await browser?.close();
  child.stdin.end();
}
