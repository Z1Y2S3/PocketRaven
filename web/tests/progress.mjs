import { chromium } from "playwright-core";
import { build } from "vite";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

// Serve only an in-memory frontend build and local fixtures, without a real host or model.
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
  p.setDefaultTimeout(6500);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  const events = [],
    calls = [];
  function push(
    id,
    text,
    status = "pending",
    answer = "",
    room = "main",
    owner = "pc",
  ) {
    const seq = events.length + 1;
    events.push({
      id,
      seq,
      created: seq,
      room,
      scene: "日常",
      owner,
      kind: "turn",
      revision: 1,
      text,
      title: "",
      sources: [],
      status,
      answer,
    });
  }
  push("other", "另一个会话", "pending", "", "side");
  push("older", "上方待答");
  for (let i = 0; i < 25; i++)
    push("old" + i, "以往问题" + i, "done", "已回答");
  push("latest", "周末去哪儿走走？");
  let latestDone = false,
    otherDone = false,
    failures = 0;
  const summary =
    "检查地点与路线。<b>保持纯文本</b> https://example.org/" + "a".repeat(80);
  const cancelCalls = [],
    speechCalls = [];
  const cancelGate = Promise.withResolvers();
  const submitGate = Promise.withResolvers();
  let delayed = false;
  const spoken = "这次回答先完成";
  await p.route("**/*", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname;
    assert.equal(url.origin, "http://127.0.0.1");
    if (!path.startsWith("/v1/")) {
      assert.equal(req.method(), "GET");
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
    assert.equal(req.headers().authorization, "Bearer test");
    const send = (json) => route.fulfill({ json });
    if (req.method() === "POST") {
      if (path === "/v1/listen") return send({ id: "mock" });
      if (path === "/v1/stop/mock") return send({});
      if (path === "/v1/intent") return send("turn");
      if (path === "/v1/messages") {
        const { id, text, room } = req.postDataJSON();
        push(id, text, "pending", "", room);
        const row = events.at(-1);
        if (delayed) await submitGate.promise;
        return send(row);
      }
      if (path === "/v1/voice") {
        speechCalls.push(req.postDataJSON());
        return route.fulfill({ status: 503 });
      }
      if (path.startsWith("/v1/cancel/")) {
        const id = path.split("/").at(-1);
        assert.deepEqual(req.postDataJSON(), {});
        cancelCalls.push(id);
        if (id === "cancel") {
          if (cancelCalls.length === 1) return route.fulfill({ status: 503 });
          await cancelGate.promise;
          return send({ stopped: true });
        }
        const row = events.find((r) => r.id === id);
        assert.equal(row.text, spoken);
        if (!delayed) push(id, spoken, "done", "完成但不自动朗读。", row.room);
        return send({ stopped: false });
      }
      throw Error(path);
    }
    assert.equal(req.method(), "GET");
    if (path === "/v1/listen/mock")
      return send([{ kind: "question", text: spoken }]);
    if (path === "/v1/settings")
      return send({ voice: true, model: { provider: "local" }, devices: [] });
    if (path === "/v1/events") {
      const items = events.slice(Number(url.searchParams.get("cursor")));
      return send({ items, cursor: events.length, more: false });
    }
    if (path.startsWith("/v1/progress/")) {
      const id = path.split("/").at(-1);
      calls.push({ id, time: Date.now() });
      if (id === "cancel")
        return send({
          stage: "等待模型响应",
          elapsed_ms: 2560,
          summary: "待停止的摘要",
          steps: [{ label: "检索资料", ms: 240 }],
        });
      if (id === "other") {
        if (otherDone)
          return send({
            stage: "请求失败",
            elapsed_ms: 4321,
            summary: "不可展示的旧摘要",
            steps: [
              { label: "连接 Codex", ms: 14 },
              { label: "联网搜索", ms: 250 },
              { label: "等待模型响应", ms: 3125 },
              { label: "联网搜索", ms: 850 },
              { label: "", ms: 140 },
              { label: "不可展示", ms: -1 },
            ],
          });
        if (++failures === 1)
          return route.fulfill({
            status: 503,
            json: { detail: "不可展示的内部错误" },
          });
        if (failures === 2)
          return route.fulfill({
            contentType: "application/json",
            body: "null",
          });
        return send({
          stage: "等待模型",
          elapsed_ms: 3123,
          summary: failures === 3 ? " " : "前一条摘要",
        });
      }
      if (calls.length === 1)
        return send({ stage: "排队中", elapsed_ms: 350, summary: "" });
      return send({
        stage: latestDone ? "完成" : "检索知识库",
        elapsed_ms: latestDone ? 5275 : 2317,
        summary: latestDone ? "已核对路线。" : summary,
        steps: [{ label: "检索本机资料", ms: 425, extra: "不可展示" }],
        internal: "不可展示的额外字段",
      });
    }
    throw Error(path);
  });
  const click = (name) =>
    p.getByRole("button", { name, exact: true }).first().click();
  const latest = p.locator("article").last();
  const phase = latest.locator(".reply-progress");
  const feed = p.locator(".feed");
  await p.goto("http://127.0.0.1/#test");
  await phase.getByText("检索知识库").waitFor();
  assert((await phase.innerText()).includes("2.3 秒"));
  assert(calls[1].time - calls[0].time >= 450);
  assert(calls.every((v) => v.id === "latest"));
  assert.equal(await latest.locator("details[open]").count(), 0);
  await latest.locator("summary").click();
  assert.equal(await latest.locator("summary").innerText(), "思考摘要");
  assert.equal(await latest.locator("details div > span").innerText(), summary);
  assert.equal(await latest.locator("details li span").innerText(), "0.4 秒");
  assert.equal(await latest.locator("details a,details b").count(), 0);
  assert.equal(
    await p.evaluate(() => document.body.scrollWidth <= innerWidth),
    true,
  );
  assert.equal(
    await feed.evaluate((el) => el.scrollWidth <= el.clientWidth),
    true,
  );
  assert(!(await p.locator("body").textContent()).includes("不可展示"));
  await feed.evaluate((el) => (el.scrollTop = el.scrollHeight / 2));
  async function noPolling() {
    const n = calls.length;
    await p.waitForTimeout(700);
    assert.equal(calls.length, n);
  }
  await p.waitForTimeout(100);
  await noPolling();
  const top = await feed.evaluate((el) => el.scrollTop);
  latestDone = true;
  push("latest", "周末去哪儿走走？", "done", "可以沿着湖边走一走。");
  await phase.getByText("用时 5.3 秒").waitFor();
  assert.equal(
    await latest.locator("details div > span").innerText(),
    "已核对路线。",
  );
  assert.equal(await feed.evaluate((el) => el.scrollTop), top);
  await noPolling();
  await click("历史对话");
  await p.locator("dialog button").filter({ hasText: "另一个会话" }).click();
  await phase.getByText("等待模型").waitFor();
  assert.equal(await latest.locator("summary").count(), 0);
  assert.equal(await p.locator(".toast").count(), 0);
  await latest.getByText("思考摘要").waitFor();
  await p.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      value: true,
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await noPolling();
  otherDone = true;
  push("other", "另一个会话", "failed", "本轮回答未完成。", "side");
  await p.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await phase.getByText("用时 4.3 秒").waitFor();
  await latest.getByText("本轮回答未完成。").waitFor();
  await latest.getByText("处理过程").click();
  assert.deepEqual(await latest.locator("details li span").allInnerTexts(), [
    "<0.1 秒",
    "1.1 秒",
    "3.1 秒",
  ]);
  assert(!(await p.locator("body").textContent()).includes("不可展示"));
  assert(!(await p.locator("body").textContent()).includes("前一条摘要"));
  await click("历史对话");
  await p
    .locator("dialog button")
    .filter({ hasText: "周末去哪儿走走" })
    .click();
  await phase.getByText("用时 5.3 秒").waitFor();
  await noPolling();
  push("latest", "", "deleted");
  await p.getByText("周末去哪儿走走？").waitFor({ state: "detached" });
  push("latest", "重建记录", "done", "新答案");
  await latest.getByText("新答案").waitFor();
  assert.equal(
    await latest.locator(".reply-progress, .reply-summary").count(),
    0,
  );
  await noPolling();
  assert(calls.every((v) => v.id === "latest" || v.id === "other"));
  push("phone", "手机发起", "pending", "", "main", "phone");
  push("cancel", "本机待停");
  const pending = p.locator("article").filter({ hasText: "本机待停" });
  const stop = pending.getByRole("button", { name: "停止回答" });
  await pending.scrollIntoViewIfNeeded();
  await pending.getByText("思考摘要").click();
  await pending.getByText("待停止的摘要").waitFor();
  assert.equal(
    await p
      .locator("article")
      .filter({ hasText: "手机发起" })
      .getByText("停止回答")
      .count(),
    0,
  );
  assert(await stop.isVisible());
  assert(await feed.evaluate((el) => el.scrollWidth <= el.clientWidth));
  await stop.click();
  const retry = pending.getByRole("button", { name: "重试停止" });
  await retry.evaluate((el) => {
    el.click();
    el.click();
  });
  const stopping = pending.getByRole("button", { name: "正在停止" });
  assert(await stopping.isDisabled());
  assert.equal(await pending.locator("details").count(), 0);
  assert.deepEqual(cancelCalls, ["cancel", "cancel"]);
  const count = () => calls.filter(({ id }) => id === "cancel").length;
  const beforeStop = count();
  await click("新对话");
  await click("开始对话");
  await latest.getByText(spoken).waitFor();
  const spokenId = events.at(-1).id;
  await click("停止回答");
  await latest.getByText("完成但不自动朗读。").waitFor();
  assert.deepEqual(cancelCalls, ["cancel", "cancel", spokenId]);
  assert.equal(await latest.getByText("停止回答").count(), 0);
  await click("历史对话");
  await p.locator("dialog button").filter({ hasText: "本机待停" }).click();
  assert(await stopping.isDisabled());
  const cancelled = p.waitForResponse("**/v1/cancel/cancel");
  cancelGate.resolve();
  await cancelled;
  push("cancel", "本机待停", "failed", "已停止回答。");
  await pending.getByText("已停止回答。").waitFor();
  assert.equal(await pending.locator("details,.reply-progress").count(), 0);
  assert.equal(await pending.locator(".reply button").count(), 0);
  assert.equal(count(), beforeStop);

  // A synced pending event can arrive before the original POST response.
  delayed = true;
  await click("新对话");
  await click("开始对话");
  await latest.getByText(spoken).waitFor();
  const early = events.at(-1);
  assert(await p.getByLabel("提问").isDisabled());
  await click("停止回答");
  assert(await latest.getByRole("button", { name: "等待更新" }).isDisabled());
  assert.equal(await latest.getByText("已停止回答。").count(), 0);
  push(early.id, spoken, "done", "稍后同步的回答。", early.room);
  await latest.getByText("稍后同步的回答。").waitFor();
  const submitted = p.waitForResponse("**/v1/messages");
  submitGate.resolve();
  await submitted;
  await p.waitForResponse("**/v1/events?*");
  assert(await p.getByLabel("提问").isEnabled());
  assert.equal(cancelCalls.at(-1), early.id);
  assert.deepEqual(speechCalls, []);
  console.log(
    "PASS local cancellation, retry, duplicate clicks, room switch, late completion and silence",
  );
  assert.deepEqual(errors, []);
  console.log(
    "PASS visible pending only, plain summary, elapsed, completion, failure, visibility, history, scroll and narrow layout",
  );
} finally {
  await browser.close();
}
