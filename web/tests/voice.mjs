import { chromium } from "playwright-core";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

// A 320 ms mono WAV exercises the actual audio decoder and playback clock.
const wav = Buffer.alloc(44 + 10240);
wav.write("RIFF");
wav.writeUInt32LE(wav.length - 8, 4);
wav.write("WAVEfmt ", 8);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(16000, 24);
wav.writeUInt32LE(32000, 28);
wav.writeUInt16LE(2, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(wav.length - 44, 40);
// Keep the synthetic immediate answer playing long enough to exercise interruption.
const instantWav = Buffer.concat([wav, Buffer.alloc(3 * 32000)]);
instantWav.writeUInt32LE(instantWav.length - 8, 4);
instantWav.writeUInt32LE(instantWav.length - 44, 40);

const browser = await chromium.launch({
  executablePath:
    process.env.CHROME ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
  headless: true,
  args: ["--mute-audio"],
});
try {
  const p = await browser.newPage();
  p.setDefaultTimeout(10000);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  await p.addInitScript(() => {
    localStorage.voice ??= "pop";
    window.starts = [];
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (at) {
      window.starts.push({
        at,
        duration: this.buffer.duration,
        ctx: this.context,
      });
      return start.call(this, at);
    };
  });
  const answer =
    "过了桥可以去湖边散散步，逛累了就找个地方歇一歇。" +
    "在这里你可以和我聊聊最近的生活。你可以和我聊天、问问题，" +
    "过了桥可以去湖边散散步，逛累了就找个地方歇一歇。".repeat(16) +
    "🐦聊完啦。";
  assert(answer.length > 380);
  const events = [],
    submitted = [],
    samples = [],
    voices = [];
  let voicePacks, legacyGate, sampleGate;
  let sampleError = "";
  let legacyLoads = 0;
  const savedModels = [];
  const identity = "我是口袋渡鸦，你的个人语音助手。";
  const progressIds = new Set();
  const echo = Promise.withResolvers();
  let ready = false;
  let modelConfig = { provider: "local", context: false, url: "", model: "" };
  let catalog;
  let rejectModel = false;
  let question = "回答长句";
  let hold = false;
  let reject = false;
  const { promise, resolve } = Promise.withResolvers();
  await p.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    assert.equal(url.origin, "http://127.0.0.1");
    const respond = (json) => route.fulfill({ json });
    if (!path.startsWith("/v1/")) {
      if (path === "/favicon.ico") return route.fulfill({ status: 204 });
      if (path === "/voices.json") {
        legacyLoads++;
        if (legacyGate) await legacyGate.promise;
      }
      return route.fulfill({
        path: fileURLToPath(
          new URL(
            "../dist" + (path === "/" ? "/index.html" : path),
            import.meta.url,
          ),
        ),
      });
    }
    if (path === "/v1/settings")
      return respond({
        voice: true,
        voicePacks,
        model: modelConfig,
        free: 0,
        devices: [],
      });
    if (path === "/v1/models") {
      if (!catalog)
        return route.fulfill({
          status: 409,
          json: { detail: "请先登录本机 Codex" },
        });
      return respond(catalog);
    }
    if (path === "/v1/model") {
      if (rejectModel)
        return route.fulfill({
          status: 422,
          json: { detail: "当前账号不可使用该模型" },
        });
      savedModels.push(req.postDataJSON());
      modelConfig = { ...req.postDataJSON() };
      delete modelConfig.key;
      return respond({});
    }
    if (path === "/v1/events") {
      const items = events.slice(Number(url.searchParams.get("cursor")));
      // The immediate reply must start without waiting for its next sync event.
      if (items.some((row) => row.answer === identity)) await echo.promise;
      return respond({
        items,
        cursor: events.length,
        more: false,
      });
    }
    if (path === "/v1/listen") {
      ready = question === "你是谁";
      return respond({ id: "mock" });
    }
    if (path.startsWith("/v1/progress/")) {
      progressIds.add(path.split("/").at(-1));
      return respond(null);
    }
    if (path === "/v1/listen/mock") {
      if (ready) {
        ready = false;
        return respond([{ kind: "ready" }]);
      }
      return respond([{ kind: "question", text: question }, { kind: "done" }]);
    }
    if (path === "/v1/stop/mock") return respond({});
    if (path === "/v1/intent")
      return respond(question.startsWith("记下") ? "note" : "turn");
    if (path === "/v1/messages") {
      const msg = req.postDataJSON();
      submitted.push({ kind: msg.kind, query: url.search });
      const row = {
        ...msg,
        seq: events.length + 1,
        created: Date.now(),
        revision: 1,
        title: "",
        owner: "pc",
        sources: [],
        answer: "",
        status: msg.kind === "note" ? "saved" : "pending",
      };
      if (msg.text === "你是谁") {
        assert.equal(msg.kind, "turn");
        row.status = "done";
        row.answer = identity;
      }
      events.push(row);
      if (question === "回答长句")
        events.push({ ...row, seq: events.length + 1, status: "done", answer });
      return respond(row);
    }
    if (path.startsWith("/v1/voice-samples/")) {
      assert.equal(req.method(), "GET");
      assert.equal(req.headers().authorization, "Bearer test");
      assert.equal(req.postData(), null);
      assert.equal(url.search, "");
      samples.push(path.split("/").at(-1));
      if (sampleError === "http") return route.fulfill({ status: 503 });
      if (sampleGate && path.endsWith("/melo")) await sampleGate.promise;
      return route.fulfill({
        body: sampleError === "decode" ? "invalid" : instantWav,
        contentType: "audio/wav",
      });
    }
    if (path === "/v1/voice") {
      voices.push(req.postDataJSON());
      if (hold) await promise;
      if (reject)
        return route.fulfill({ status: 503, json: { detail: "语音合成失败" } });
      return route.fulfill({
        body: voices.at(-1).text === identity ? instantWav : wav,
        contentType: "audio/wav",
      });
    }
    throw Error(path);
  });
  const click = (name) =>
    p.getByRole("button", { name, exact: true }).first().click();
  const pause = p.locator(".pause");
  await p.goto("http://127.0.0.1/#test");
  await p.getByText(/朝阳/).waitFor();
  assert.equal(await p.evaluate(() => localStorage.voice), "day");
  await click("开始对话");
  await p.waitForFunction(() => window.starts.length === 2);
  assert.equal(voices.length, 2);
  assert.equal(voices[0].text, "过了桥可以去湖边散散步，");
  assert.equal(voices[1].text, "逛累了就找个地方歇一歇。");
  await pause.waitFor({ state: "hidden", timeout: 20000 });
  assert.equal(voices[3].text, "你可以和我聊天、问问题，");
  assert.equal(voices.map((r) => r.text).join(""), answer);
  assert(
    voices.every((r) => r.voice === "day" && Array.from(r.text).length <= 40),
  );
  assert(
    await p.evaluate(() =>
      window.starts.every(
        ({ ctx, at }, i, a) =>
          ctx === a[0].ctx &&
          (i === 0 || Math.abs(a[i - 1].at + a[i - 1].duration - at) < 0.0001),
      ),
    ),
  );
  assert(await p.evaluate(() => window.starts[0].ctx.state === "closed"));
  console.log(
    "PASS full reply",
    answer.length,
    "UTF-16 units across",
    voices.length,
    "segments, one timeline",
  );

  hold = true;
  const n = voices.length;
  await click("朗读");
  await pause.filter({ hasText: /正在合成语音 · \d+ 秒/ }).waitFor();
  await pause.click();
  hold = false;
  resolve();
  await pause.waitFor({ state: "hidden" });
  question = "延迟回答";
  await click("语音");
  await p.locator(".reply-progress[data-pending=true]").waitFor();
  await click("新对话");
  const delayed = events.at(-1);
  events.push({
    ...delayed,
    seq: events.length + 1,
    status: "done",
    answer: "不应播报",
  });
  question = "记下新计划";
  await click("开始对话");
  await p.getByText(/已记下/).waitFor();
  await p.waitForFunction((n) => window.starts.length > n, n);
  await pause.waitFor({ state: "hidden" });
  assert.equal(await p.evaluate(() => window.starts.length), n + 1);
  assert.equal(voices.at(-1).text, "记下了。");
  assert(!voices.some((r) => r.text === "不应播报"));
  events.push({
    ...delayed,
    id: "mobile",
    owner: "phone",
    room: events.at(-1).room,
    answer:
      "详情见 https://example.org/report?a=1&b=2。 http://unsafe.example https://user:pass@example.org",
    status: "done",
    seq: events.length + 1,
    sources: [{ url: "javascript:alert(1)", title: "无效来源" }],
  });
  const link = p.locator(".reply a");
  await link.waitFor();
  assert.equal(await link.count(), 1);
  assert.equal(
    await link.getAttribute("href"),
    "https://example.org/report?a=1&b=2",
  );
  assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
  assert.equal(await link.getAttribute("target"), "_blank");
  assert.equal(await p.evaluate(() => window.starts.length), n + 1);
  await click("朗读");
  await p.waitForFunction((n) => window.starts.length > n, n + 1);
  await pause.waitFor({ state: "hidden" });
  assert.equal(voices.at(-1).text.replaceAll(" ", ""), "详情见。");

  question = "你是谁";
  await click("新对话");
  const before = await p.evaluate(() => window.starts.length);
  await click("开始对话");
  await p.getByText(identity, { exact: true }).waitFor();
  await p.waitForFunction((n) => window.starts.length === n + 1, before);
  assert.equal(await p.locator(".reply-progress").count(), 0);
  assert.equal(voices.at(-1).text, identity);
  await pause.click();
  await p.waitForFunction(() => window.starts.at(-1).ctx.state === "closed");
  const syncEcho = p.waitForResponse("**/v1/events?*");
  echo.resolve();
  await syncEcho;
  await click("语音");
  await p.waitForFunction((n) => window.starts.length === n + 2, before);
  assert.equal(await p.getByText(identity, { exact: true }).count(), 2);
  await click("新对话");
  await p.waitForFunction(() => window.starts.at(-1).ctx.state === "closed");
  await p.waitForResponse("**/v1/events?*");
  const instantTurns = events.filter((r) => r.answer === identity);
  assert.equal(instantTurns.length, 2);
  assert(instantTurns.every((r) => !progressIds.has(r.id)));
  assert.equal(voices.filter((r) => r.text === identity).length, 2);
  assert.equal(await p.evaluate(() => window.starts.length), before + 2);
  assert.equal(await p.locator("article").count(), 0);
  console.log(
    "PASS immediate spoken identity, no progress or sync replay, stop and room switch",
  );
  await click("设置");
  await click("声音");
  const quick = p.getByRole("switch", { name: "Codex 语音快答" });
  assert.equal(await quick.isChecked(), false);
  assert(submitted.every((item) => item.query === ""));
  assert.equal(await p.getByText("选用并试听").count(), 3);
  reject = true;
  await click("选用并试听");
  await p.getByText("语音合成失败").waitFor();
  reject = false;
  await p.getByText("选用并试听").last().click();
  await click("停止试听");
  assert.equal(await p.evaluate(() => localStorage.voice), "tide");
  await click("模型与数据");
  await click("自定义模型");
  const address = p.getByLabel("接口地址"),
    key = p.getByLabel("密钥", { exact: true }),
    model = p.getByPlaceholder("模型 ID");
  await click("智谱 GLM");
  assert.equal(
    await address.inputValue(),
    "https://open.bigmodel.cn/api/paas/v4",
  );
  assert.equal(await model.inputValue(), "glm-4.7-flash");
  await key.fill("mock-only-glm");
  await p.getByRole("checkbox").check();
  await click("DeepSeek");
  assert.equal(await key.inputValue(), "");
  assert.equal(await p.getByRole("checkbox").isChecked(), false);
  assert.equal(await address.inputValue(), "https://api.deepseek.com");
  assert.equal(await model.inputValue(), "deepseek-flash");
  await key.fill("mock-only-deep");
  await address.fill("https://example.org/v1");
  assert.equal(await key.inputValue(), "");
  await click("智谱 GLM");
  assert.equal(await key.inputValue(), "");
  await model.fill("custom-model");
  await key.fill("mock-only-glm");
  assert.deepEqual(savedModels, []);
  await click("保存设置");
  await p.getByText("已保存模型设置").waitFor();
  assert.deepEqual(savedModels, [
    {
      provider: "compatible",
      context: false,
      url: "https://open.bigmodel.cn/api/paas/v4",
      model: "custom-model",
      key: "mock-only-glm",
    },
  ]);
  assert.equal(await key.inputValue(), "");
  console.log("PASS GLM/DeepSeek presets, secret isolation, explicit save");
  const select = p.getByRole("combobox", { name: "Codex 模型" });
  const save = p.getByRole("button", { name: "保存设置", exact: true });
  await click("Codex");
  await p.getByText("请先登录本机 Codex").waitFor();
  assert(await save.isDisabled());
  assert.equal(await model.count(), 0);
  catalog = ["gpt-6.3-astra", "gpt-6.3-astra", "test-small"];
  await click("重试");
  await p.getByText("刷新模型").waitFor();
  assert.deepEqual(
    await select
      .locator("option")
      .evaluateAll((nodes) => nodes.map((n) => n.value)),
    ["", "gpt-6.3-astra", "test-small"],
  );
  await select.selectOption("test-small");
  await p.getByText("修改尚未生效").waitFor();
  await p.getByText("已保存 · 自定义模型 / custom-model").waitFor();
  rejectModel = true;
  await click("保存设置");
  await p.getByText("当前账号不可使用该模型").waitFor();
  assert.equal(await select.inputValue(), "test-small");
  assert.equal(savedModels.length, 1);
  rejectModel = false;
  await select.selectOption("");
  await click("保存设置");
  await p.getByText("已保存 · Codex / 默认模型").waitFor();
  assert.equal(savedModels.at(-1).model, "");
  modelConfig.model = "GPT-6.3 Astra";
  await p.reload();
  await click("Codex");
  await p.getByText("刷新模型").waitFor();
  assert.equal(await select.inputValue(), "gpt-6.3-astra");
  assert.equal(savedModels.length, 2);
  for (const ids of [["test-small"], ["gpt-6.3-astra", "GPT-6.3-AStra"]]) {
    catalog = ids;
    const loaded = p.waitForResponse("**/v1/models");
    await click("刷新模型");
    await loaded;
    await select
      .getByText(ids.at(-1), { exact: true })
      .waitFor({ state: "attached" });
    await p.getByText(/无法在当前账号中匹配/).waitFor();
    assert(await save.isDisabled());
    assert.equal(
      await select.locator("option:checked").textContent(),
      "请重新选择模型",
    );
    assert.equal(savedModels.length, 2);
  }
  await select.selectOption("gpt-6.3-astra");
  await click("保存设置");
  await p
    .getByText("已保存 · Codex / gpt-6.3-astra", { exact: true })
    .waitFor();
  assert.equal(savedModels.at(-1).model, "gpt-6.3-astra");
  console.log(
    "PASS Codex catalog-only choice, retry, failed save, default, unique/ambiguous/missing aliases",
  );
  await click("声音");
  await quick.click();
  await p.reload();
  await click("设置");
  await click("声音");
  assert(await quick.isChecked());
  await click("对话");
  await click("新对话");
  await click("开始对话");
  await p.getByText(identity, { exact: true }).waitFor();
  await pause.click();
  await p.getByLabel("提问").fill(question);
  await click("发送");
  await p.locator("article").nth(1).waitFor();
  question = "记下周末安排";
  await click("语音");
  await p.getByText(question, { exact: true }).waitFor();
  assert.deepEqual(submitted.slice(-3), [
    { kind: "turn", query: "?quick_voice=true" },
    { kind: "turn", query: "" },
    { kind: "note", query: "" },
  ]);
  await click("设置");
  await click("声音");
  await quick.click();
  assert.equal(await quick.isChecked(), false);
  console.log(
    "PASS quick voice defaults off, persists, excludes text and notes",
  );
  // A late legacy catalogue must not overwrite a newer server list.
  await p.evaluate(() => (localStorage.voice = "day"));
  voicePacks = [];
  legacyGate = Promise.withResolvers();
  const legacyRequest = p.waitForRequest("**/voices.json");
  await p.reload();
  await legacyRequest;
  const legacyResponse = p.waitForResponse("**/voices.json");
  voicePacks = [
    { id: "chaowen", name: "音色甲", style: "甲样音" },
    { id: "melo", name: "音色乙", style: "乙样音" },
    { id: "xiao_ya", name: "音色丙", style: "丙样音" },
  ];
  await click("设置");
  await click("声音");
  await p.getByText("甲样音").waitFor();
  legacyGate.resolve();
  await legacyResponse;
  const chosen = () => p.evaluate(() => localStorage.voice);
  const pack = (name) => p.locator(".line").filter({ hasText: name });
  const tryPack = (name) => pack(name).getByText("选用并试听").click();
  assert.deepEqual(
    await p.locator(".line h3").filter({ hasText: /音色/ }).allTextContents(),
    voicePacks.map((v) => v.name),
  );
  assert.equal(await p.getByText("选用并试听").count(), 3);
  assert.equal(await chosen(), "chaowen");
  const voiceCount = voices.length,
    messageCount = submitted.length;
  sampleError = "http";
  await tryPack("音色乙");
  await p.getByText("样音播放失败，请重试").waitFor();
  assert.equal(await chosen(), "chaowen");

  sampleError = "";
  sampleGate = Promise.withResolvers();
  const waiting = p.waitForRequest("**/voice-samples/melo");
  await tryPack("音色乙");
  await waiting;
  await tryPack("音色丙");
  await p.waitForFunction(() => window.starts.length === 1);
  sampleGate.resolve();
  sampleGate = undefined;
  assert.equal(await chosen(), "xiao_ya");
  await tryPack("音色乙");
  await p.waitForFunction(
    () => window.starts.length === 2 && window.starts[0].ctx.state === "closed",
  );
  await click("停止试听");
  await p.waitForFunction(() => window.starts[1].ctx.state === "closed");
  assert.equal(await chosen(), "melo");
  const loads = legacyLoads;
  await p.reload();
  await p.getByText("音色乙 · 乙样音").waitFor();
  await click("设置");
  await click("声音");
  sampleError = "decode";
  await tryPack("音色丙");
  await p.getByText("样音播放失败，请重试").waitFor();
  assert.equal(await chosen(), "melo");
  assert.equal(legacyLoads, loads);
  assert.deepEqual(samples, ["melo", "melo", "xiao_ya", "melo", "xiao_ya"]);
  assert.equal(voices.length, voiceCount);
  assert.equal(submitted.length, messageCount);

  await click("对话");
  await click("新对话");
  question = "你是谁";
  await click("开始对话");
  await p.waitForFunction(() => window.starts.length === 1);
  assert.deepEqual(voices.at(-1), { voice: "melo", text: identity });
  await pause.click();
  question = "记下试音结果";
  await click("语音");
  await p.waitForFunction(() => window.starts.length === 2);
  assert.deepEqual(voices.at(-1), { voice: "melo", text: "记下了。" });
  await p.evaluate(() => (localStorage.voice = "night"));
  await click("朗读");
  await p.waitForFunction(() => window.starts.length === 3);
  assert.deepEqual(voices.at(-1), { voice: "chaowen", text: identity });
  console.log(
    "PASS authenticated original samples, migration, switch, stop, errors and short replies",
  );
  assert.deepEqual(errors, []);
  console.log(
    "PASS cancellation, delayed replies, voice note, migration, preview error and recovery",
  );
} finally {
  await browser.close();
}
