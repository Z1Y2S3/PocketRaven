import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import { build } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const { output } = await build({
  root,
  logLevel: "error",
  build: { write: false },
});
const browser = await chromium.launch({
  executablePath:
    process.env.CHROME ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
  headless: true,
  args: ["--mute-audio"],
});
try {
  const p = await browser.newPage({ viewport: { width: 390, height: 844 } });
  p.setDefaultTimeout(5000);
  const errors = [],
    calls = [];
  let saved = { provider: "local", model: "", context: false, url: "" };
  let gate,
    failure = "";
  p.on("pageerror", (e) => errors.push(e.message));
  await p.route("**/*", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname;
    assert.equal(url.origin, "http://127.0.0.1");
    if (!path.startsWith("/v1/")) {
      const name = path === "/" ? "index.html" : path.slice(1);
      const file = output.find((v) => v.fileName === name);
      if (file)
        return route.fulfill({
          contentType: name.endsWith(".js")
            ? "text/javascript"
            : name.endsWith(".css")
              ? "text/css"
              : "text/html",
          body: file.code ?? file.source,
        });
      if (name === "favicon.ico") return route.fulfill({ status: 204 });
      return route.fulfill({ path: root + "public/" + name });
    }
    assert.equal(req.headers().authorization, "Bearer mock");
    const send = (json) => route.fulfill({ json });
    if (path === "/v1/events")
      return send({ items: [], cursor: 0, more: false });
    if (path === "/v1/settings")
      return send({ model: saved, devices: [], free: 0 });
    assert(["/v1/model", "/v1/model/test"].includes(path));
    assert.equal(req.method(), "POST");
    assert.equal(url.search, "");
    const data = req.postDataJSON();
    calls.push({ path, data });
    if (gate) await gate.promise;
    if (failure)
      return route.fulfill({ status: 422, json: { detail: failure } });
    if (path === "/v1/model/test") return send({ ok: true });
    saved = { ...data };
    delete saved.key;
    return send({});
  });
  const button = (name) => p.getByRole("button", { name, exact: true });
  const test = button("测试连接"),
    save = button("保存设置");
  const address = p.getByLabel("接口地址"),
    key = p.getByLabel("密钥", { exact: true });
  const model = p.getByPlaceholder("模型 ID"),
    context = p.getByRole("checkbox");
  const glm = "https://open.bigmodel.cn/api/paas/v4",
    deep = "https://api.deepseek.com";
  const secret = "mock-only-secret";
  await p.goto("http://127.0.0.1/#mock");
  await button("设置").click();
  await button("模型与数据").click();
  await button("自定义模型").click();
  assert.equal(await test.count(), 0);
  await button("智谱 GLM").click();
  assert.equal(await model.inputValue(), "glm-4.7-flash");
  await key.fill(secret);
  await context.check();
  await address.fill(deep);
  assert.equal(await key.inputValue(), "");
  assert.equal(await context.isChecked(), false);
  for (const base of [deep, deep + "/v1", glm]) {
    for (const suffix of ["", "/", "/chat/completions", "/chat/completions/"]) {
      await address.fill(base + suffix);
      assert(await test.isVisible());
    }
  }
  for (const url of [
    deep + ".example.org",
    deep + "@example.org",
    deep + "?x=1",
    deep + "/v2",
    glm + "/other",
    "http://api.deepseek.com",
    "https://example.org/v1",
  ]) {
    await address.fill(url);
    assert.equal(await test.count(), 0);
    assert(await save.isEnabled());
  }
  await key.fill(secret);
  await context.check();
  await button("DeepSeek").click();
  assert.equal(await context.isChecked(), false);
  assert.equal(await key.inputValue(), "");
  assert.equal(await model.inputValue(), "deepseek-flash");
  assert.equal(calls.length, 0);
  await p.getByText(/可能消耗额度/).waitFor();
  await model.fill("edited-model");
  await context.check();
  await key.fill(secret);
  assert.equal(await context.isChecked(), false);
  await context.check();
  const body = {
    provider: "compatible",
    model: "edited-model",
    url: deep,
    key: secret,
    context: true,
  };
  const locked = async () => {
    for (const el of [
      button("本机检索"),
      button("智谱 GLM"),
      address,
      key,
      model,
      context,
    ])
      assert(await el.isDisabled());
  };
  gate = Promise.withResolvers();
  const request = p.waitForRequest("**/v1/model/test");
  await test.evaluate((el) => {
    el.click();
    el.click();
  });
  await request;
  await locked();
  assert(await save.isDisabled());
  gate.resolve();
  await p.getByText("连接成功", { exact: true }).waitFor();
  await p.getByText("修改尚未生效").waitFor();
  assert.equal(saved.provider, "local");
  assert.deepEqual(calls, [
    { path: "/v1/model/test", data: { ...body, context: false } },
  ]);
  assert.equal(await key.inputValue(), secret);
  assert.equal(await context.isChecked(), true);
  assert(
    !(await p.evaluate(
      (s) => JSON.stringify([localStorage, sessionStorage]).includes(s),
      secret,
    )),
  );

  gate = Promise.withResolvers();
  const saving = p.waitForRequest("**/v1/model");
  await save.click();
  await saving;
  await locked();
  assert(await test.isDisabled());
  gate.resolve();
  gate = undefined;
  await p.getByText("已保存模型设置").waitFor();
  assert.deepEqual(calls.at(-1), { path: "/v1/model", data: body });
  assert.equal(await key.inputValue(), "");
  assert.equal(await p.getByText("连接成功", { exact: true }).count(), 0);
  await test.click();
  await p.getByText("连接成功", { exact: true }).waitFor();
  assert.deepEqual(calls.at(-1).data, { ...body, key: "", context: false });
  // Changing accounts on the same endpoint requires fresh consent.
  assert(await context.isChecked());
  const replacement = "mock-other-account";
  await key.fill(replacement);
  assert.equal(await context.isChecked(), false);
  assert.equal(await p.getByText("连接成功", { exact: true }).count(), 0);
  await save.click();
  await save.waitFor();
  assert.deepEqual(calls.at(-1).data, {
    ...body,
    key: replacement,
    context: false,
  });
  assert.equal(saved.context, false);
  await key.fill(secret);
  await context.check();
  await test.click();
  await p.getByText("连接成功", { exact: true }).waitFor();
  assert.deepEqual(calls.at(-1).data, { ...body, context: false });
  assert(await context.isChecked());
  await save.click();
  await save.waitFor();
  assert.equal(saved.context, true);
  await button("智谱 GLM").click();
  assert.equal(await p.getByText("连接成功", { exact: true }).count(), 0);
  failure = "请先填写密钥";
  await test.click();
  await p.getByRole("alert").filter({ hasText: failure }).waitFor();
  assert.equal(calls.at(-1).data.url, glm);
  await key.fill(secret);
  failure = "鉴权失败 " + secret;
  for (const action of [test, save]) {
    await action.click();
    await p.getByRole("alert").waitFor();
    assert(!(await p.locator("body").innerText()).includes(secret));
  }
  await address.fill("https://example.org/v1");
  failure = "";
  await save.click();
  await p.getByText("已保存 · 自定义模型 / glm-4.7-flash").waitFor();
  assert.equal(saved.url, "https://example.org/v1");
  assert.equal(calls.filter((c) => c.path === "/v1/model/test").length, 5);
  saved = { ...saved, url: glm, model: "glm-4.5-flash" };
  await p.reload();
  await button("设置").click();
  await button("模型与数据").click();
  assert.equal(await model.inputValue(), "glm-4.5-flash");
  assert(await p.evaluate(() => document.body.scrollWidth <= innerWidth));
  assert.deepEqual(errors, []);
  console.log(
    "PASS official model probes, consent reset, secret isolation, save/test locking and error redaction",
  );
} finally {
  await browser.close();
}
