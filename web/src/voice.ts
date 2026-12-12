import { api, notice, replyParts } from "./api";
let playback: AbortController | undefined;
let generation = 0;
let listener = "";
export const isPlaying = () => !!playback;
const set = (state = "") => {
  window.dispatchEvent(new CustomEvent("voice", { detail: state }));
};
export function stop() {
  generation++;
  if (listener) api("stop/" + listener, {}).catch(() => {});
  listener = "";
  playback?.abort();
  playback = undefined;
  window.speechSynthesis?.cancel();
  set();
}

function phrases(text: string, native: boolean) {
  const chars = Array.from(text);
  const parts: string[] = [];
  // Start at a natural pause, then grow within the previous clip's playback time.
  const first = chars
    .slice(0, 18)
    .findLastIndex((c) => /[。！？，；!?;,]/.test(c));
  let size = native && first >= 11 ? first + 1 : 28;
  for (let i = 0; i < chars.length; ) {
    const limit = i + size;
    const minimum = i + Math.floor(size * 0.6);
    let end = Math.min(limit, chars.length);
    if (end < chars.length) {
      // Prefer a sentence, then a clause, before a forced cut.
      for (const boundary of [/[。！？；!?;\n]/, /[，、：,\s]/]) {
        let j = limit;
        while (j >= minimum && !boundary.test(chars[j - 1])) j--;
        if (j >= minimum) {
          end = j;
          break;
        }
      }
    }
    if (size < 28 && chars.length - end <= 3) end = chars.length;
    const part = chars.slice(i, end).join("").trim();
    if (part) parts.push(part);
    if (size < 28) size = Math.min(28, Math.max(16, end - i + 4));
    i = end;
  }
  return parts;
}

function audioContext(signal: AbortSignal) {
  const ctx = new AudioContext();
  signal.addEventListener("abort", () => void ctx.close(), { once: true });
  return ctx;
}

export async function preview(id: string) {
  stop();
  const { signal } = (playback = new AbortController());
  set("正在加载样音");
  try {
    const ctx = audioContext(signal);
    await ctx.resume();
    const sample = await api<Blob>(
      "voice-samples/" + encodeURIComponent(id),
      undefined,
      true,
      signal,
    );
    const buffer = await ctx.decodeAudioData(await sample.arrayBuffer());
    if (signal.aborted) return;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.onended = () => {
      if (!signal.aborted) stop();
    };
    source.start();
    localStorage.voice = id;
    set("正在试听");
  } catch {
    if (signal.aborted) return;
    stop();
    notice("样音播放失败，请重试");
  }
}

async function playLocal(parts: string[], signal: AbortSignal) {
  const voice = localStorage.voice || "day";
  const ctx = audioContext(signal);
  await ctx.resume();
  let nextAt = 0;
  let previous = Promise.resolve();
  for (const [index, text] of parts.entries()) {
    if (signal.aborted) return;
    const request = api<Blob>("voice", { text, voice }, true, signal);
    const started = performance.now();
    const timer =
      index === 0
        ? window.setInterval(() => {
            if (!signal.aborted)
              set(
                "正在合成语音 · " +
                  Math.floor((performance.now() - started) / 1000) +
                  " 秒",
              );
          }, 1000)
        : undefined;
    const wav = await request.finally(() => clearInterval(timer));
    const buffer = await ctx.decodeAudioData(await wav.arrayBuffer());
    if (signal.aborted) return;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    const ended = new Promise<void>((resolve) => {
      const finish = () => resolve();
      signal.addEventListener("abort", finish, { once: true });
      source.onended = () => {
        signal.removeEventListener("abort", finish);
        if (
          !signal.aborted &&
          index + 1 < parts.length &&
          nextAt <= ctx.currentTime
        )
          set("正在缓冲");
        resolve();
      };
    });
    const start = Math.max(nextAt, ctx.currentTime + 0.01);
    source.start(start);
    nextAt = start + buffer.duration;
    set("正在朗读");
    // The audio clock joins both buffers. Fetch another only when the older one ends.
    await previous;
    previous = ended;
  }
  await previous;
}

export async function speak(text: string, native: boolean) {
  stop();
  const parts = phrases(
    replyParts(text)
      .filter((_, i) => i % 2 === 0)
      .join(" "),
    native,
  );
  if (!parts.length) return;
  const { signal } = (playback = new AbortController());
  set("正在准备语音");
  try {
    if (native) {
      await playLocal(parts, signal);
    } else {
      const synth = window.speechSynthesis;
      if (synth && !synth.getVoices().length) {
        await new Promise<void>((resolve) => {
          const loaded = () => {
            clearTimeout(timer);
            synth.removeEventListener("voiceschanged", loaded);
            resolve();
          };
          const timer = setTimeout(loaded, 1500);
          synth.addEventListener("voiceschanged", loaded);
        });
      }
      const voice = synth
        ?.getVoices()
        .find((v) => v.localService && /^zh(-|$)/i.test(v.lang));
      if (!voice) throw Error("未找到本地中文朗读音色，请安装本机语音包");
      for (const part of parts) {
        if (signal.aborted) return;
        const utterance = new SpeechSynthesisUtterance(part);
        utterance.lang = voice.lang;
        utterance.voice = voice;
        set("正在朗读");
        await new Promise<void>((resolve, reject) => {
          utterance.onend = () => resolve();
          utterance.onerror = () =>
            reject(Error("系统朗读失败，请检查本机语音包"));
          speechSynthesis.speak(utterance);
        });
      }
    }
  } catch (e) {
    if (!signal.aborted) notice(e);
  } finally {
    if (!signal.aborted) stop();
  }
}
export async function listen(wake: boolean, submit: (text: string) => void) {
  stop();
  const gen = generation;
  set("正在启动");
  const phrase = wake ? localStorage.wake || "渡鸦" : "__dictate";
  try {
    const { id } = await api<{ id: string }>("listen", {
      phrase,
      voice: localStorage.voice,
    });
    if (gen !== generation) {
      await api("stop/" + id, {});
      return;
    }
    listener = id;
    while (gen === generation) {
      const events = await api<{ kind: string; text: string }[]>(
        "listen/" + id,
      );
      if (gen !== generation) break;
      for (const e of events) {
        if (e.kind === "ready") set(wake ? "等待「" + phrase + "」" : "正在听");
        if (e.kind === "wake") set("正在听");
        if (e.kind === "error")
          throw Error("请检查麦克风与 Windows 中文语音识别包");
        if (e.kind === "question") {
          stop();
          submit(e.text);
          return;
        }
        if (e.kind === "done") {
          stop();
          return;
        }
      }
    }
  } catch (e) {
    if (gen === generation) {
      stop();
      notice(e);
    }
  }
}
window.addEventListener("pagehide", stop);
