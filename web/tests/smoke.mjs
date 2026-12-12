import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { once } from "node:events";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const dir = mkdtempSync(join(tmpdir(), "raven-e2e-"));
const exe = process.env.RAVEN_HOST;
const child = spawn(
  exe || resolve(root, ".venv/Scripts/python.exe"),
  [...(exe ? [] : ["run.py"]), "--data", dir, "--sidecar", "--port", "0"],
  { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] },
);
let browser;
const errors = [];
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
    headless: true,
  });
  const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
  p.on("response", (r) => {
    if (r.status() >= 400)
      errors.push(r.status() + " " + new URL(r.url()).pathname);
  });
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text().replace(/#\S+/g, ""));
  });
  p.setDefaultTimeout(6500);
  const click = (name) =>
    p.getByRole("button", { name, exact: true }).first().click();
  const capture = (name) =>
    p.screenshot({ path: resolve(root, "artifacts/" + name + ".png") });
  await p.goto(url);
  await p.getByText("本机检索").waitFor();
  await p.locator(".orb").evaluate((img) => img.decode());
  assert.equal(new URL(p.url()).hash, "");
  await capture("01-home");
  await p.getByLabel("提问").fill("周末去北山街散步");
  await click("保存速记");
  await p.getByText(/已记下/).waitFor();
  await p.getByLabel("提问").fill("北山街");
  await click("发送");
  await p
    .locator(".reply .body")
    .getByText("周末去北山街散步")
    .or(p.locator(".reply .body").filter({ hasText: "周末去北山街散步" }))
    .first()
    .waitFor();
  await p.getByLabel("提问").fill("保留输入");
  await click("设置");
  for (const name of ["暖杏", "松柏", "雾紫", "晴空蓝", "极光夜"])
    await click(name);
  assert(
    await p
      .locator('.palette[aria-pressed="false"]')
      .evaluateAll((nodes) =>
        nodes.every(
          (n) =>
            getComputedStyle(n).color === getComputedStyle(document.body).color,
        ),
      ),
  );
  await capture("02-appearance");
  await click("对话");
  assert.equal(await p.getByLabel("提问").inputValue(), "保留输入");
  await click("资料库");
  await p.locator("input[type=file]").setInputFiles([
    {
      name: "西湖散步.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("从北山街出发，走向西湖断桥。"),
    },
    {
      name: "杭州路线.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("沿 [[西湖散步]] 行走至北山街。"),
    },
  ]);
  await p.getByText("杭州路线.md").waitFor();
  await click("图谱");
  const frame = p.frameLocator("iframe");
  await frame.locator("#source option").nth(4).waitFor({ state: "attached" });
  await frame.locator("#plus").click();
  await frame.locator("#explicit").click();
  await p.waitForTimeout(450);
  await capture("03-graph");
  await click("设置");
  await click("设备");
  await p.getByText("仅本机").waitFor();
  let actions = false;
  const changes = [];
  await p.route("**/v1/settings", async (route) => {
    const response = await route.fetch();
    const settings = await response.json();
    settings.devices = [{ id: "trial", name: "测试机", actions }];
    await route.fulfill({ response, json: settings });
  });
  await p.route("**/v1/devices/trial/actions", async (route) => {
    actions = route.request().postDataJSON().actions;
    changes.push(actions);
    await route.fulfill({ json: null });
  });
  p.once("dialog", (dialog) => dialog.dismiss());
  await click("开启只读测试");
  assert.deepEqual(changes, []);
  p.once("dialog", (dialog) => dialog.accept());
  await click("开启只读测试");
  await click("关闭只读测试");
  await p.getByText("开启只读测试").waitFor();
  assert.deepEqual(changes, [true, false]);
  await p.unroute("**/v1/devices/trial/actions");
  await p.unroute("**/v1/settings");
  await click("MCP 工具");
  await click("接入");
  await click("取消");
  await click("接入");
  await click("确认授权");
  await click("查询");
  assert.equal(
    await p.getByRole("button", { name: "按地标查询" }).isDisabled(),
    true,
  );
  await click("关闭");
  await click("断开");
  await click("声音");
  await p.getByLabel("唤醒词").fill("蓝渡鸦");
  await click("保存");
  await p.reload();
  await p.getByText("周末去北山街散步", { exact: true }).first().waitFor();
  assert.equal(
    await p.evaluate(() => document.documentElement.dataset.theme),
    "aurora",
  );
  await click("新对话");
  await p.getByText("唤醒「蓝渡鸦」").waitFor();
  await p.setViewportSize({ width: 390, height: 844 });
  assert.equal(
    await p.evaluate(() => document.body.scrollWidth <= innerWidth),
    true,
  );
  await capture("04-narrow");
  assert.deepEqual(errors, []);
  console.log(
    "PASS voice home, note, retrieval, themes, draft, graph, map consent, wake, reload, narrow layout",
  );
} finally {
  if (errors.length) console.log(errors.slice(0, 4));
  await browser?.close();
  child.stdin.end();
}
