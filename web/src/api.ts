export type Row = {
  id: string;
  seq: number;
  room: string;
  scene: string;
  created: number;
  revision: number;
  title: string;
  text: string;
  kind: "note" | "turn" | "source" | "memory";
  owner: string;
  status: string;
  answer: string;
  sources: { url: string; title: string }[];
};
export type Model = {
  provider: string;
  model: string;
  url: string;
  context: boolean;
  key?: string;
};
export type VoicePack = { id: string; name: string; style: string };
export type Settings = {
  storage: string;
  migration: boolean;
  migrationError: boolean;
  free: number;
  map: string;
  verified: boolean;
  voice: boolean;
  voicePacks?: VoicePack[];
  addresses: string[];
  url: string;
  devices: {
    id: string;
    name: string;
    code: string;
    status: string;
    actions: boolean;
  }[];
  model: Model;
};
const token = location.hash.slice(1) || sessionStorage.raven;
if (token) {
  sessionStorage.raven = token;
  history.replaceState(null, "", location.pathname);
}
export async function api<T = void>(
  path: string,
  data?: unknown,
  audio = false,
  signal?: AbortSignal,
): Promise<T> {
  const timeout = AbortSignal.timeout(50000);
  const r = await fetch("/v1/" + path, {
    method: data === undefined ? "GET" : "POST",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!r.ok)
    throw Error((await r.json().catch(() => ({}))).detail || "请求失败");
  return (audio ? r.blob() : r.json()) as Promise<T>;
}
export const uid = () => crypto.randomUUID().replaceAll("-", "");
export async function progress(id: string, signal: AbortSignal) {
  const value = await api<{
    stage: string;
    elapsed_ms: number;
    summary: string;
    steps?: { label: string; ms: number }[];
  } | null>("progress/" + encodeURIComponent(id), undefined, false, signal);
  if (
    !value ||
    typeof value.stage !== "string" ||
    !Number.isFinite(value.elapsed_ms) ||
    value.elapsed_ms < 0
  )
    return null;
  const steps = new Map<string, number>();
  if (Array.isArray(value.steps)) {
    for (const step of value.steps) {
      if (
        typeof step?.label !== "string" ||
        !step.label.trim() ||
        !Number.isFinite(step.ms) ||
        step.ms < 0
      )
        continue;
      const label = step.label.trim();
      steps.set(label, (steps.get(label) ?? 0) + step.ms);
    }
  }
  return {
    stage: value.stage.trim(),
    seconds: (value.elapsed_ms / 1000).toFixed(1),
    summary: typeof value.summary === "string" ? value.summary.trim() : "",
    steps: Array.from(steps, ([label, ms]) => ({
      label,
      time: ms < 100 ? "<0.1" : (ms / 1000).toFixed(1),
    })),
  };
}
// Odd entries are URLs. The reader omits them, the UI validates before linking.
export const replyParts = (answer: string) =>
  answer.split(
    /(https?:\/\/[^\s<>"'()[\]{}“”‘’「」【】（）。，；！？、]+(?<![.,;!:?]))/giu,
  );
export function safeLink(raw: string) {
  if (!/^https:\/\//i.test(raw)) return false;
  try {
    const url = new URL(raw);
    return !!url.hostname && !url.username && !url.password;
  } catch {
    return false;
  }
}
export const names: Record<string, string> = {
  local: "本机检索",
  codex: "Codex",
  compatible: "自定义模型",
  amap: "高德地图",
  baidu: "百度地图",
  off: "未连接",
};
export function notice(reason: unknown) {
  window.dispatchEvent(
    new CustomEvent("notice", {
      detail: reason instanceof Error ? reason.message : String(reason),
    }),
  );
}
export function date(time: number) {
  return new Date(time).toLocaleString("zh-CN", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
