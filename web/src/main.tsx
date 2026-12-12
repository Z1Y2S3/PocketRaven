import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowUp,
  Check,
  ChevronDown,
  FileText,
  History,
  MapPin,
  Mic,
  Plus,
  Square,
  Volume2,
  NotebookPen,
  Trash2,
} from "lucide-react";
import {
  api,
  names,
  uid,
  notice,
  date,
  replyParts,
  safeLink,
  progress,
  type Row,
  type Settings as Config,
} from "./api";
import { speak, listen, stop, isPlaying } from "./voice";
import { Settings, type Preset } from "./Settings";
import { MapView, Modal, Graph } from "./Views";
import "./styles.css";

const pages = ["对话", "资料库", "图谱", "设置"];
function ensureVoice(items: Preset[]) {
  if (items.length && !items.some((v) => v.id === localStorage.voice))
    localStorage.voice = items[0].id;
}
type Delta = { items: Row[]; cursor: number; more: boolean };
function replyText(answer: string) {
  return replyParts(answer).map((part, i) =>
    i % 2 && safeLink(part) ? (
      <a key={i} href={part} target="_blank" rel="noopener noreferrer">
        {part}
      </a>
    ) : (
      part
    ),
  );
}
type ProgressCache = Map<
  string,
  { final: boolean; data: Awaited<ReturnType<typeof progress>> }
>;
const cancelLabels = {
  stopping: "正在停止",
  waiting: "等待更新",
  retry: "重试停止",
};
type CancelState = keyof typeof cancelLabels;
type ChatRow = Row & { cancel?: CancelState };
function ReplyHeading({
  row,
  cache,
  onCancel,
}: {
  row: ChatRow;
  cache: ProgressCache;
  onCancel: (id: string) => void;
}) {
  const { id, status, cancel } = row;
  const target = useRef<HTMLDivElement>(null);
  const [latestData, setData] = useState(() => cache.get(id)?.data);
  const stopping = cancel === "stopping" || cancel === "waiting";
  const data = !stopping && cache.has(id) ? latestData : null;
  const pending = status === "pending";
  const failed = status === "failed";
  const summary = failed ? "" : data?.summary;
  useEffect(() => {
    if (stopping) return;
    // Only finalize replies seen while pending. Opening history must not fan out requests.
    if (!pending && (!cache.has(id) || cache.get(id)?.final)) return;
    let visible = false;
    let timer = 0;
    let request: AbortController | undefined;
    async function poll(signal: AbortSignal) {
      const latest = await progress(
        id,
        AbortSignal.any([signal, AbortSignal.timeout(4000)]),
      ).catch(() => (pending ? (cache.get(id)?.data ?? null) : null));
      if (signal.aborted || !cache.has(id)) return;
      if (failed && latest) latest.summary = "";
      cache.set(id, { final: !pending, data: latest });
      setData(latest);
      if (pending)
        timer = window.setTimeout(() => poll(signal), latest ? 500 : 1000);
    }
    function pause() {
      clearTimeout(timer);
      request?.abort();
      request = undefined;
    }
    if (!pending) {
      request = new AbortController();
      poll(request.signal);
      return pause;
    }
    function update() {
      if (!visible || document.hidden) return pause();
      if (request) return;
      if (!cache.has(id)) {
        cache.set(id, { final: false, data: null });
        if (cache.size > 100) cache.delete(cache.keys().next().value!);
      }
      request = new AbortController();
      poll(request.signal);
    }
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      update();
    });
    observer.observe(target.current!);
    document.addEventListener("visibilitychange", update);
    return () => {
      pause();
      observer.disconnect();
      document.removeEventListener("visibilitychange", update);
    };
  }, [id, pending, failed, stopping, cache]);
  return (
    <>
      <div className="row wrap reply-heading" ref={target}>
        <strong>口袋渡鸦</strong>
        {!stopping && (pending || data) && (
          <small className="reply-progress" data-pending={pending}>
            {pending && <span role="status">{data?.stage || "等待回答"}</span>}
            {data && (
              <span>
                {pending ? " · " : "用时 "}
                {data.seconds} 秒
              </span>
            )}
          </small>
        )}
        {pending && row.owner === "pc" && (
          <button
            className="cancel-answer"
            disabled={stopping}
            onClick={() => onCancel(id)}
          >
            {!stopping && <Square size={12} aria-hidden />}
            {cancel ? cancelLabels[cancel] : "停止回答"}
          </button>
        )}
      </div>
      {data && (summary || data.steps.length > 0) && (
        <details className="reply-summary">
          <summary>
            {summary ? "思考摘要" : "处理过程"}
            <ChevronDown size={14} aria-hidden />
          </summary>
          <div>
            {summary && <span>{summary}</span>}
            {data.steps.length > 0 && (
              <ol>
                {data.steps.map(({ label, time }) => (
                  <li key={label}>
                    {label}
                    <span>{time} 秒</span>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </details>
      )}
    </>
  );
}
function App() {
  const [page, setPage] = useState("对话"),
    [tab, setTab] = useState("外观");
  const [c, setConfig] = useState<Config>();
  const [rows, setRows] = useState<ChatRow[]>([]);
  const [room, setRoom] = useState("main"),
    [scene, setScene] = useState("日常");
  const [voice, setVoice] = useState(""),
    [q, setQ] = useState(""),
    [msg, setMsg] = useState("");
  const [modal, setModal] = useState(""),
    [edit, setEdit] = useState<Row>(),
    [body, setBody] = useState("");
  const [filter, setFilter] = useState("全部"),
    [category, setCategory] = useState("全部");
  const [search, setSearch] = useState(""),
    [count, setCount] = useState(50),
    [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null),
    cursor = useRef(0),
    session = useRef(0),
    feed = useRef<HTMLDivElement>(null);
  const syncBusy = useRef(false),
    pending = useRef({ id: "", text: "", room: "", scene: "", kind: "" });
  const sceneRef = useRef("日常");
  const progressCache = useRef<ProgressCache>(new Map());
  const cancelling = useRef(new Set<string>());
  const follow = useRef(true);
  const [voices, setVoices] = useState<Preset[]>([]);
  const legacy = useRef<Preset[]>([]);
  const loadId = useRef(0);
  const reload = async () => {
    const id = ++loadId.current;
    const config = await api<Config>("settings");
    if (id !== loadId.current) return;
    let items: Preset[] = config.voicePacks ?? [];
    if (!items.length) {
      try {
        if (!legacy.current.length) {
          const response = await fetch("/voices.json", {
            signal: AbortSignal.timeout(5000),
          });
          if (!response.ok) throw Error();
          const list = await response.json();
          if (!Array.isArray(list)) throw Error();
          legacy.current = list;
        }
        items = legacy.current;
      } catch {
        if (id === loadId.current) notice("无法加载本机音色");
      }
    }
    if (id !== loadId.current) return;
    ensureVoice(items);
    setVoices(items);
    setConfig(config);
  };
  const [speaking, setSpeaking] = useState("");
  function speakReply(text: string) {
    // An older tab may have changed the shared preference since settings loaded.
    ensureVoice(voices);
    speak(text, !!c?.voice);
  }
  function interrupt() {
    session.current++;
    setSpeaking("");
    stop();
  }
  async function cancelReply(id: string) {
    if (cancelling.current.has(id)) return;
    cancelling.current.add(id);
    // A sync event may show this row before the voice submission itself returns.
    if (pending.current.id === id && pending.current.text) session.current++;
    setSpeaking((current) => (current === id ? "" : current));
    progressCache.current.delete(id);
    const mark = (cancel: CancelState) =>
      setRows((items) =>
        items.map((r) =>
          r.id === id && r.status === "pending" ? { ...r, cancel } : r,
        ),
      );
    mark("stopping");
    try {
      const { stopped } = await api<{ stopped: boolean }>(
        "cancel/" + encodeURIComponent(id),
        {},
        false,
        AbortSignal.timeout(6000),
      );
      if (!stopped) mark("waiting");
      sync().catch(notice);
    } catch {
      mark("retry");
    } finally {
      cancelling.current.delete(id);
    }
  }
  function merge(items: Row[]) {
    for (const r of items) {
      if (r.status === "deleted") progressCache.current.delete(r.id);
      if (r.status === "failed") {
        const previous = progressCache.current.get(r.id);
        if (previous) previous.data = null;
      }
    }
    setRows((prev) => {
      const byId = new Map(prev.map((r) => [r.id, r]));
      for (const r of items) {
        if ((byId.get(r.id)?.seq ?? 0) >= r.seq) continue;
        if (r.status === "deleted") byId.delete(r.id);
        else byId.set(r.id, r);
      }
      return [...byId.values()].sort(
        (a, b) => a.created - b.created || a.seq - b.seq,
      );
    });
  }
  async function sync() {
    if (syncBusy.current) return;
    syncBusy.current = true;
    try {
      let more = true;
      while (more) {
        const d: Delta = await api("events?cursor=" + cursor.current);
        if (d.items.length) {
          merge(d.items);
          cursor.current = d.cursor;
        }
        more = d.more;
      }
    } finally {
      syncBusy.current = false;
    }
  }
  useEffect(() => {
    let timer = 0;
    const show = (e: Event) => {
      setMsg((e as CustomEvent).detail);
      clearTimeout(timer);
      timer = window.setTimeout(() => setMsg(""), 4500);
    };
    const state = (e: Event) => setVoice((e as CustomEvent).detail);
    const rejection = (e: PromiseRejectionEvent) => notice(e.reason);
    window.addEventListener("notice", show);
    window.addEventListener("voice", state);
    window.addEventListener("unhandledrejection", rejection);
    reload().catch(notice);
    sync().catch(notice);
    function visibility() {
      if (document.hidden) interrupt();
      else sync().catch(notice);
    }
    document.addEventListener("visibilitychange", visibility);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      clearTimeout(timer);
      window.removeEventListener("notice", show);
      window.removeEventListener("voice", state);
      window.removeEventListener("unhandledrejection", rejection);
    };
  }, []);
  const waiting = rows.some((r) => r.room === room && r.status === "pending");
  useEffect(() => {
    const t = setInterval(
      () => {
        if (!document.hidden)
          sync().catch(() => notice("宿主已断开，正在重连"));
      },
      waiting ? 350 : 1400,
    );
    return () => clearInterval(t);
  }, [waiting]);
  useEffect(() => {
    if (!speaking || !c) return;
    const r = rows.find((r) => r.id === speaking);
    if (r && r.status !== "pending") {
      setSpeaking("");
      if (
        r.owner === "pc" &&
        r.room === room &&
        page === "对话" &&
        !document.hidden
      ) {
        if (r.status === "saved" && r.kind === "note") speakReply("记下了。");
        if (r.status === "done") speakReply(r.answer);
      }
    }
  }, [rows, room, page, speaking, c]);
  function nav(p: string, t?: string) {
    interrupt();
    setPage(p);
    setModal("");
    if (t) setTab(t);
    if (p === "设置") reload();
  }
  function open(r: Row) {
    setEdit(r);
    setBody(r.text);
    setModal("记录");
  }
  function showMap(text = "") {
    setQuestion(text);
    if (c?.map === "off") {
      nav("设置", "MCP 工具");
      notice("请先选择地图服务");
      return;
    }
    setModal("地图");
  }
  async function send(input: string, note = false, read = false) {
    const text = input.trim();
    if (!text || busy) return;
    interrupt();
    const turn = session.current;
    setBusy(true);
    try {
      const kind = note ? "note" : await api<string>("intent", { text });
      if (turn !== session.current && kind !== "turn" && kind !== "note")
        return;
      if (kind === "start" || kind === "stop") {
        setModal(kind === "stop" ? "结束学习" : "开始学习");
        return;
      }
      if (kind === "tools") {
        nav("设置", "MCP 工具");
        return;
      }
      if (kind === "map") {
        showMap(text);
        return;
      }
      const prior = pending.current;
      if (
        text !== prior.text ||
        room !== prior.room ||
        scene !== prior.scene ||
        kind !== prior.kind
      )
        pending.current = { id: uid(), text, room, scene, kind };
      const quick =
        read && kind === "turn" && localStorage.quickVoice === "true";
      const r = await api<Row>(
        quick ? "messages?quick_voice=true" : "messages",
        pending.current,
      );
      if (turn === session.current) follow.current = true;
      if (r.seq > cursor.current) merge([r]);
      if (read && turn === session.current) setSpeaking(r.id);
      pending.current.text = "";
      setQ((draft) => (draft === input ? "" : draft));
      sync().catch(notice);
    } catch (e) {
      notice(e);
    } finally {
      setBusy(false);
    }
  }
  function mic(wake = false) {
    if (busy) return;
    const cancelOnly = voice && !isPlaying();
    interrupt();
    if (cancelOnly) return;
    listen(wake, (text) => {
      if (q) setQ(q + text);
      else {
        setQ(text);
        send(text, false, true);
      }
    });
  }
  function chooseFiles(v: string) {
    sceneRef.current = v || scene;
    file.current?.click();
  }
  async function importFiles(files: File[]) {
    let n = 0;
    for (const f of files) {
      if (!/\.(txt|md|markdown)$/i.test(f.name) || f.size > 480000)
        throw Error(f.name + " 格式不支持或文件过大");
      const text = new TextDecoder("utf-8", { fatal: true }).decode(
        await f.arrayBuffer(),
      );
      await api("messages", {
        id: uid(),
        kind: "source",
        scene: sceneRef.current,
        title: f.name,
        text,
      });
      n++;
      await sync();
    }
    if (n) notice("已处理 " + n + " 份资料");
  }
  const scenes = [...new Set(["日常", scene, ...rows.map((r) => r.scene)])];
  const turns = rows
    .filter((r) => r.room === room && ["note", "turn"].includes(r.kind))
    .slice(-100);
  const showFeed = page === "对话" && turns.length > 0;
  useLayoutEffect(() => {
    const area = feed.current;
    if (!area) return;
    follow.current = true;
    const align = () => {
      if (follow.current) area.scrollTop = area.scrollHeight;
    };
    align();
    const observer = new ResizeObserver(align);
    observer.observe(area);
    observer.observe(area.firstElementChild!);
    return () => observer.disconnect();
  }, [room, showFeed]);
  const rooms = [
    ...new Map(
      rows
        .filter((r) => ["note", "turn"].includes(r.kind))
        .map((r) => [r.room, r]),
    ).values(),
  ].sort((a, b) => b.created - a.created);
  const contents = rows
    .filter(
      (r) =>
        (filter === "全部" || r.scene === filter) &&
        (category === "全部" || r.kind === category) &&
        (r.title + r.text + r.answer)
          .toLowerCase()
          .includes(search.toLowerCase()),
    )
    .reverse();
  const preset = voices.find((v) => v.id === localStorage.voice);
  const close = () => setModal("");
  const record = edit;
  return (
    <>
      <header>
        <div className="bar">
          <button className="brand" onClick={() => nav("对话")}>
            <svg width="34" viewBox="0 0 42 38">
              <path
                fill="var(--blue)"
                d="M2 27 15 12l6-8 10 3 9 7-9 1-5 12-12 4-8 5 4-9z"
              />
              <path fill="var(--edge)" d="m5 30 15-15 6 2-10 11-10 8 4-9z" />
              <circle cx="28" cy="10" r="1.7" fill="white" />
            </svg>
            口袋渡鸦
          </button>
          <nav>
            {pages.map((p) => (
              <button
                key={p}
                aria-current={page === p ? "page" : undefined}
                onClick={() => nav(p)}
              >
                {p}
              </button>
            ))}
          </nav>
          <div className="grow" />
          {c?.url && (
            <button className="connected" onClick={() => nav("设置", "设备")}>
              局域网
            </button>
          )}
        </div>
      </header>
      {page === "对话" && (
        <section className="chat">
          <div className="top row">
            <button onClick={() => nav("设置", "声音")}>
              {c?.voice
                ? preset
                  ? preset.name + " · " + preset.style
                  : "本机语音"
                : "系统语音"}
              <ChevronDown size={15} />
            </button>
            <div className="grow" />
            <button onClick={() => setModal("历史")}>
              <History size={18} />
              历史对话
            </button>
            <button
              aria-label="新对话"
              onClick={() => {
                interrupt();
                setRoom(uid());
                setScene("日常");
              }}
            >
              <Plus size={20} />
            </button>
          </div>
          {!turns.length ? (
            <div className="hero">
              <img
                className={"orb " + (voice ? "live" : "")}
                src="/voice-form.webp"
                alt=""
              />
              <button className="talk" disabled={busy} onClick={() => mic()}>
                {voice ? <Square size={18} /> : <Mic size={21} />}
                {voice || "开始对话"}
              </button>
              {!voice && (
                <button
                  className="wake"
                  disabled={busy}
                  onClick={() => mic(true)}
                >
                  唤醒「{localStorage.wake || "渡鸦"}」
                </button>
              )}
            </div>
          ) : (
            <div
              className="feed"
              ref={feed}
              onScroll={(e) => {
                const area = e.currentTarget;
                follow.current =
                  area.scrollHeight - area.clientHeight - area.scrollTop < 32;
              }}
            >
              <div>
                {turns.map((r) => (
                  <article key={r.id}>
                    <button className="mine" onClick={() => open(r)}>
                      {r.text}
                    </button>
                    {r.kind === "note" ? (
                      <small className="saved">
                        <Check size={14} />
                        已记下 · {r.scene}
                      </small>
                    ) : (
                      <div className="reply">
                        <ReplyHeading
                          row={r}
                          cache={progressCache.current}
                          onCancel={cancelReply}
                        />
                        {r.status !== "pending" && (
                          <p className="body">{replyText(r.answer)}</p>
                        )}
                        {r.sources
                          .filter((s) => safeLink(s.url))
                          .map((s, i) => (
                            <a
                              href={s.url}
                              key={i}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              {s.title} ↗
                            </a>
                          ))}
                        {r.status === "done" && (
                          <button
                            aria-label="朗读"
                            onClick={() => {
                              interrupt();
                              speakReply(r.answer);
                            }}
                          >
                            <Volume2 size={17} />
                          </button>
                        )}
                      </div>
                    )}
                  </article>
                ))}
              </div>
            </div>
          )}
          <div className="compose">
            {voice && turns.length > 0 && (
              <button className="pause" onClick={interrupt}>
                <Square size={14} />
                {voice} · 停止
              </button>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                send(q);
              }}
            >
              <input
                aria-label="提问"
                value={q}
                disabled={busy}
                onChange={(e) => {
                  if (voice && !isPlaying()) interrupt();
                  setQ(e.target.value);
                }}
                placeholder="想聊点什么？"
                maxLength={8000}
              />
              <button
                type="button"
                title="保存速记"
                aria-label="保存速记"
                disabled={!q.trim() || busy}
                onClick={() => send(q, true)}
              >
                <NotebookPen size={20} />
              </button>
              <button
                type="button"
                disabled={busy}
                aria-label="语音"
                onClick={() => mic()}
              >
                <Mic size={20} />
              </button>
              <button
                className="send"
                disabled={!q.trim() || busy}
                aria-label="发送"
              >
                <ArrowUp />
              </button>
            </form>
            <div className="row sub">
              <button onClick={() => setModal("场景")}>
                {scene}
                <ChevronDown size={14} />
              </button>
              <button aria-label="地图" onClick={() => showMap()}>
                <MapPin size={16} />
              </button>
              <div className="grow" />
              <button onClick={() => nav("设置", "模型与数据")}>
                {c ? names[c.model.provider] : "连接中"}
              </button>
            </div>
          </div>
        </section>
      )}
      {page === "设置" && c && (
        <Settings
          voices={voices}
          previewing={!!voice}
          tab={tab}
          setTab={setTab}
          config={c}
          reload={reload}
          onMap={() => showMap()}
        />
      )}
      {page === "资料库" && (
        <section className="page">
          <div className="title">
            <h1>资料库</h1>
            <div className="row wrap">
              <button
                onClick={() => {
                  setEdit(undefined);
                  setBody("");
                  setModal("记忆");
                }}
              >
                添加记忆
              </button>
              <button
                className="primary"
                onClick={() => chooseFiles(filter === "全部" ? scene : filter)}
              >
                导入资料
              </button>
            </div>
          </div>
          <div className="row wrap filters">
            <input
              placeholder="搜索内容"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              aria-label="场景"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              {["全部", ...scenes].map((v) => (
                <option value={v} key={v}>
                  {v === "全部" ? "全部场景" : v}
                </option>
              ))}
            </select>
            <button onClick={() => setModal("场景")}>新建场景</button>
            <select
              aria-label="种类"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option>全部</option>
              <option value="note">速记</option>
              <option value="turn">对话</option>
              <option value="source">文档</option>
              <option value="memory">我的记忆</option>
            </select>
          </div>
          {!contents.length && <p className="empty">暂无记录</p>}
          {contents.slice(0, count).map((r) => (
            <button key={r.id} className="line file" onClick={() => open(r)}>
              <FileText size={18} />
              <span>{r.title || r.text.slice(0, 60)}</span>
              <small>{r.scene}</small>
              <small>{date(r.created)}</small>
            </button>
          ))}
          {contents.length > count && (
            <button onClick={() => setCount(count + 50)}>加载更多</button>
          )}
        </section>
      )}
      {page === "图谱" && (
        <Graph rows={rows} open={open} importFiles={chooseFiles} />
      )}
      <input
        hidden
        type="file"
        multiple
        ref={file}
        accept=".md,.txt,.markdown"
        onChange={(e) => {
          importFiles(Array.from(e.target.files || []));
          e.target.value = "";
        }}
      />
      {modal === "历史" && (
        <Modal title="历史对话" close={close}>
          {rooms.map((r) => (
            <button
              key={r.id}
              className="line file"
              onClick={() => {
                interrupt();
                setRoom(r.room);
                setScene(r.scene);
                close();
              }}
            >
              <span>{r.text.slice(0, 35)}</span>
              <small>{date(r.created)}</small>
            </button>
          ))}
        </Modal>
      )}
      {modal === "场景" && (
        <Modal title="选择场景" close={close}>
          <div className="row wrap">
            {scenes.map((s) => (
              <button
                key={s}
                onClick={() => {
                  interrupt();
                  setScene(s);
                  setFilter(s);
                  close();
                }}
              >
                {s}
              </button>
            ))}
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              const v = String(
                new FormData(e.currentTarget).get("scene"),
              ).trim();
              if (v && v !== "全部") {
                interrupt();
                setScene(v);
                setFilter(v);
                close();
              }
            }}
          >
            <input
              name="scene"
              placeholder="场景名称"
              maxLength={30}
              required
            />
            <button className="primary">确定</button>
          </form>
        </Modal>
      )}
      {["开始学习", "结束学习"].includes(modal) && (
        <Modal title={modal} close={close}>
          <p>
            将向本机 StudyAgent 发送「{modal}
            」指令。请确认当前课程页。音轨采集、模型处理和第三方同步沿用
            StudyAgent 自己的设置。
          </p>
          <div className="row">
            <button onClick={close}>取消</button>
            <button
              className="primary"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                const id = uid();
                try {
                  const r = await api<{ result: string }>("study", {
                    id,
                    expires: Date.now() + 14000,
                    confirmed: true,
                    kind: modal === "开始学习" ? "start" : "stop",
                  });
                  notice(r.result);
                  setQ("");
                } catch (err) {
                  if (err instanceof TypeError || err instanceof DOMException) {
                    const receipt = await api<{ result: string }>(
                      "actions/" + id,
                    ).catch(() => ({ result: "结果未知，请检查 StudyAgent" }));
                    notice(receipt.result);
                  } else notice(err);
                } finally {
                  close();
                  setBusy(false);
                }
              }}
            >
              确认{modal}
            </button>
          </div>
        </Modal>
      )}
      {modal === "地图" && c && (
        <MapView provider={c.map} question={question} close={close} />
      )}
      {modal === "记忆" && (
        <Modal title={"添加记忆 · " + scene} close={close}>
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder="只用于此场景的偏好"
            maxLength={1000}
          />
          <button
            className="primary"
            disabled={!body.trim()}
            onClick={async () => {
              await api("messages", {
                id: uid(),
                scene,
                text: body,
                kind: "memory",
              });
              close();
              sync();
            }}
          >
            确认记住
          </button>
        </Modal>
      )}
      {modal === "记录" && record && (
        <Modal title={record.title || record.scene} close={close}>
          <textarea
            aria-label="原文"
            readOnly={record.kind === "turn"}
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
          <p className="body">{replyText(record.answer)}</p>
          <div className="row">
            <button
              onClick={async () => {
                if (confirm("确认删除此记录？")) {
                  await api("records/" + record.id, {
                    revision: record.revision,
                  });
                  close();
                  sync();
                }
              }}
            >
              <Trash2 size={17} />
              删除
            </button>
            <div className="grow" />
            {record.kind !== "turn" && (
              <button
                className="primary"
                disabled={!body.trim()}
                onClick={async () => {
                  await api("records/" + record.id, {
                    revision: record.revision,
                    text: body,
                  });
                  close();
                  sync();
                }}
              >
                保存修改
              </button>
            )}
          </div>
        </Modal>
      )}
      {msg && (
        <div className="toast" role="status" onClick={() => setMsg("")}>
          {msg}
        </div>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
