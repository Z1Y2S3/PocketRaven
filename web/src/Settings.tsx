import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronRight,
  Laptop,
  Smartphone,
  ShieldCheck,
  MonitorSpeaker,
  ToggleLeft,
  ToggleRight,
} from "lucide-react";
import {
  api,
  names,
  notice,
  type Settings as Config,
  type Model,
  type VoicePack,
} from "./api";
import { preview, speak, stop } from "./voice";
declare function displayTheme(name: string): void;
const tabs = ["外观", "声音", "设备", "MCP 工具", "模型与数据"];
function WavePreview({ theme }: { theme?: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    function draw() {
      const { clientWidth: w, clientHeight: h } = canvas;
      const scale = Math.min(devicePixelRatio, 2);
      canvas.width = w * scale;
      canvas.height = h * scale;
      const ctx = canvas.getContext("2d")!;
      ctx.scale(scale, scale);
      const style = getComputedStyle(canvas);
      const gradient = ctx.createLinearGradient(0, 0, w, h);
      ["--sky", "--blue", "--edge"].forEach((color, i) =>
        gradient.addColorStop(i / 2, style.getPropertyValue(color).trim()),
      );
      ctx.strokeStyle = gradient;
      ctx.lineWidth = 1.2;
      const size = Math.min(w * 0.3, h * 0.37);
      ctx.translate(w / 2, h / 2);
      ctx.rotate(-0.33);
      for (let n = 0; n < 96; n++) {
        const phase = n / 95;
        ctx.beginPath();
        for (let i = 0; i <= 300; i++) {
          const a = (i * Math.PI) / 150,
            r =
              size *
              (1 +
                0.1 * Math.cos(3 * a + phase * 4.7) +
                0.035 * Math.sin(5 * a));
          ctx.lineTo(
            r * Math.cos(a),
            r * Math.sin(a) * Math.cos(phase * 2.7) +
              size * 0.19 * Math.sin(a * 2 + phase * 5),
          );
        }
        ctx.globalAlpha = 0.45 + 0.3 * phase;
        ctx.stroke();
      }
    }
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [theme]);
  return <canvas ref={ref} aria-hidden="true" />;
}
const palettes = {
  blue: "晴空蓝",
  aurora: "极光夜",
  apricot: "暖杏",
  pine: "松柏",
  iris: "雾紫",
};
export type Preset = VoicePack & { sample?: string };
type Props = {
  voices: Preset[];
  previewing: boolean;
  config: Config;
  reload: () => Promise<void>;
  tab: string;
  setTab: (v: string) => void;
  onMap: () => void;
};

function Devices({ config: c, reload }: Props) {
  const [ip, setIp] = useState(c.addresses[0]);
  const [qr, setQr] = useState<{ svg: string; expires: number }>();
  const [allow, setAllow] = useState("");
  useEffect(() => {
    const t = setInterval(() => {
      reload().catch(notice);
      setQr((q) => (q && q.expires > Date.now() ? q : undefined));
    }, 2400);
    return () => clearInterval(t);
  }, []);
  async function change(path: string, body = {}) {
    await api(path, body);
    setQr(undefined);
    await reload();
  }
  return (
    <>
      <div className="line">
        <Laptop />
        <div>
          <h3>局域网接续</h3>
          <small>{c.url || "仅本机"}</small>
        </div>
        <div className="grow" />
        {c.url ? (
          <button onClick={() => change("lan", { ip: "" })}>停止连接</button>
        ) : (
          <>
            <select
              aria-label="网卡"
              value={ip}
              onChange={(e) => setIp(e.target.value)}
            >
              {c.addresses.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
            <button
              className="primary"
              disabled={!ip}
              onClick={() => change("lan", { ip })}
            >
              开启局域网
            </button>
          </>
        )}
      </div>
      <div className="line">
        <Laptop />
        本机网页
        <div className="grow" />
        <button onClick={() => api("browser", {})}>在浏览器中打开</button>
      </div>
      {c.url && (
        <div className="line">
          <Smartphone />
          <h3>连接手机</h3>
          <div className="grow" />
          <button
            className="primary"
            onClick={async () => setQr(await api("invite", {}))}
          >
            生成配对码
          </button>
        </div>
      )}
      {qr && !c.devices.some((d) => d.code) && (
        <div className="center">
          <img
            className="qr"
            alt="一次性配对码"
            src={"data:image/svg+xml;base64," + qr.svg}
          />
          <p>使用口袋渡鸦扫码 · 两分钟内有效</p>
        </div>
      )}
      {c.devices.map((d) => (
        <div className="line wrap" key={d.id}>
          <Smartphone />
          <div>
            <h3>{d.name}</h3>
            <small>
              共享全部会话与资料 {d.actions ? " · 可查电脑状态" : ""}
            </small>
          </div>
          <div className="grow" />
          {!d.code && (
            <button
              onClick={() => {
                if (
                  d.actions ||
                  confirm("允许此手机查看电脑在线状态和记录总数？")
                )
                  change("devices/" + d.id + "/actions", {
                    actions: !d.actions,
                  });
              }}
            >
              {d.actions ? "关闭只读测试" : "开启只读测试"}
            </button>
          )}
          {d.code && (
            <>
              <strong className="code">{d.code}</strong>
              <label>
                <input
                  type="checkbox"
                  checked={allow === d.id}
                  onChange={(e) => setAllow(e.target.checked ? d.id : "")}
                />
                只读测试
              </label>
              <button
                className="primary"
                onClick={() =>
                  change("approve/" + d.id, { actions: allow === d.id })
                }
              >
                号码一致，允许连接
              </button>
            </>
          )}
          <button
            onClick={() => {
              if (
                d.code ||
                confirm(
                  "解除配对后，此设备将无法继续同步。已下载的副本仍保留。",
                )
              )
                change("revoke/" + d.id);
            }}
          >
            {d.code ? "拒绝" : "解除配对"}
          </button>
        </div>
      ))}
    </>
  );
}

function Tools({ config: c, reload, onMap }: Props) {
  const [target, setTarget] = useState("");
  const [key, setKey] = useState("");
  async function configure(provider: string) {
    await api("provider", { provider, key: provider === "off" ? "" : key });
    setTarget("");
    setKey("");
    await reload();
  }
  return (
    <>
      <h2>地图服务</h2>
      {["amap", "baidu"].map((v) => (
        <div key={v}>
          <div className="line wrap">
            <span className={"badge " + v}>{v === "amap" ? "高" : "百"}</span>
            <div>
              <h3>{names[v]}</h3>
              <small>地标、周边与路线 · 只读 · 本次运行</small>
            </div>
            <div className="grow" />
            {c.map === v ? (
              <>
                <small>{c.verified ? "查询成功" : "已授权，待验证"}</small>
                <button onClick={onMap}>查询</button>
                <button onClick={() => configure("off")}>断开</button>
              </>
            ) : (
              <button
                onClick={() => {
                  setKey("");
                  setTarget(v);
                }}
              >
                {c.map === "off" ? "接入" : "切换至此服务"}
              </button>
            )}
          </div>
          {v === target && (
            <div className="panel">
              <h3>授权{names[v]}处理本次提交的地点</h3>
              <p>
                密钥存入系统凭据库。留空使用已有凭据或环境变量。定位需逐次确认。
              </p>
              <div className="row wrap">
                <input
                  placeholder={
                    v === "amap" ? "高德 Web 服务 Key" : "百度地图 AK"
                  }
                  type="password"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
                <button
                  onClick={() => {
                    setTarget("");
                    setKey("");
                  }}
                >
                  取消
                </button>
                <button className="primary" onClick={() => configure(v)}>
                  确认授权
                </button>
              </div>
            </div>
          )}
        </div>
      ))}
      <h2>其他能力</h2>
      <div className="line">
        <ShieldCheck />
        <div>
          <h3>联网搜索</h3>
          <small>由 Codex 按需发起</small>
        </div>
        <div className="grow" />
        {c.model.provider === "codex" ? "已开启" : "未启用 Codex"}
      </div>
      <div className="line">
        <MonitorSpeaker />
        QQ 音乐
        <div className="grow" />
        <small>尚未接入</small>
      </div>
    </>
  );
}
const compatiblePresets = [
  {
    name: "智谱 GLM",
    url: "https://open.bigmodel.cn/api/paas/v4",
    model: "glm-4.7-flash",
  },
  {
    name: "DeepSeek",
    url: "https://api.deepseek.com",
    model: "deepseek-flash",
    v1: true,
  },
];
function officialPreset(address: string) {
  const base = address
    .trim()
    .replace(/\/$/, "")
    .replace(/\/chat\/completions$/, "");
  return compatiblePresets.find(
    ({ url, v1 }) => base === url || (v1 && base === url + "/v1"),
  );
}
function safeModelError(
  error: unknown,
  key: string | undefined,
  fallback: string,
) {
  const secret = key?.trim().replace(/^Bearer\s+/i, "");
  if (
    !(error instanceof Error) ||
    !error.message ||
    (secret && error.message.includes(secret)) ||
    /\bBearer\s+\S+|\bsk-[\w-]+|[\w.-]{32,}/i.test(error.message)
  )
    return fallback;
  return error.message;
}
function codexId(value: string, models: string[]) {
  if (!value || models.includes(value)) return value;
  const normalized = (id: string) =>
    id
      .trim()
      .toLowerCase()
      .replace(/[\s_-]+/g, "-");
  const matches = models.filter((id) => normalized(id) === normalized(value));
  return matches.length === 1 ? matches[0] : undefined;
}
function Data({ config: c, reload }: Props) {
  const [draft, setDraft] = useState<Model>();
  const m = draft ?? c.model;
  const [operation, setOperation] = useState<"save" | "test">();
  const inFlight = useRef(false);
  const busy = !!operation;
  const [tested, setTested] = useState(false);
  const [failure, setFailure] = useState("");
  const [models, setModels] = useState<string[]>();
  const [catalogError, setCatalogError] = useState("");
  const [attempt, retry] = useState(0);
  const codex = m.provider === "codex";
  const compatible = m.provider === "compatible";
  const preset = compatible && officialPreset(m.url);
  useEffect(() => {
    setModels(undefined);
    setCatalogError("");
    if (!codex) return;
    const request = new AbortController();
    api<string[]>("models", undefined, false, request.signal)
      .then((ids) => {
        if (request.signal.aborted) return;
        if (
          !Array.isArray(ids) ||
          !ids.every((id) => typeof id === "string" && id.trim())
        )
          throw Error("模型目录格式无效");
        setModels([...new Set(ids)]);
      })
      .catch((e) => {
        if (!request.signal.aborted)
          setCatalogError(
            e instanceof TypeError || e instanceof DOMException
              ? "连接失败，请稍后重试"
              : e.message,
          );
      });
    return () => request.abort();
  }, [codex, attempt]);
  const selected = codex ? codexId(m.model, models ?? []) : m.model;
  const disabled =
    busy ||
    selected === undefined ||
    (codex && !models) ||
    (compatible && (!m.model.trim() || !m.url.trim()));
  const changed =
    m.provider !== c.model.provider ||
    selected !== c.model.model ||
    m.url !== c.model.url ||
    m.context !== c.model.context ||
    !!m.key;
  function setM(next: Model) {
    setFailure("");
    setTested(false);
    setDraft(next);
  }
  async function submitModel(test: boolean) {
    if (inFlight.current || disabled || (test && !preset)) return;
    inFlight.current = true;
    setOperation(test ? "test" : "save");
    setFailure("");
    setTested(false);
    let saved = false;
    try {
      const payload = compatible
        ? {
            provider: m.provider,
            model: m.model.trim(),
            url: m.url.trim(),
            key: m.key?.trim() ?? "",
            context: !test && m.context,
          }
        : { ...m, model: selected };
      if (test) {
        const result = await api<{ ok: boolean }>("model/test", payload);
        if (result?.ok !== true) throw Error("未能确认连接，请重试。");
        setTested(true);
        return;
      }
      await api("model", payload);
      saved = true;
      await reload();
      setDraft(undefined);
      notice("已保存模型设置");
    } catch (e) {
      if (saved) {
        setDraft({ ...m, model: selected, key: "" });
        setFailure("设置已保存，暂时无法刷新。请重新打开设置核对。");
      } else if (e instanceof TypeError || e instanceof DOMException) {
        setFailure(
          test
            ? "测试连接中断，请稍后重试。"
            : "连接中断，未能确认保存结果。请重新打开设置核对。",
        );
      } else {
        setFailure(
          safeModelError(
            e,
            m.key,
            test
              ? "测试连接失败，请检查密钥和模型。"
              : "模型设置未保存，请重试。",
          ),
        );
      }
    } finally {
      inFlight.current = false;
      setOperation(undefined);
    }
  }
  const [path, setPath] = useState(""),
    [password, setPassword] = useState(""),
    [archive, setArchive] = useState("");
  return (
    <>
      <div className="row wrap">
        <h2>对话模型</h2>
        <small>
          已保存 · {names[c.model.provider]}
          {c.model.provider !== "local" &&
            " / " + (c.model.model || "默认模型")}
        </small>
      </div>
      <div className="row wrap">
        {Object.entries(names)
          .slice(0, 3)
          .map(([id, name]) => (
            <button
              key={id}
              aria-pressed={m.provider === id}
              disabled={busy}
              className={m.provider === id ? "primary" : undefined}
              onClick={() => {
                if (m.provider !== id)
                  setM(
                    c.model.provider === id
                      ? c.model
                      : { provider: id, model: "", url: "", context: false },
                  );
              }}
            >
              {name}
            </button>
          ))}
      </div>
      {m.provider !== "local" && (
        <div className="form">
          {compatible && (
            <>
              <div className="row wrap">
                {compatiblePresets.map(({ name, url, model }) => (
                  <button
                    key={name}
                    disabled={busy}
                    className={
                      preset && preset.url === url ? "primary" : undefined
                    }
                    onClick={() =>
                      setM({
                        provider: "compatible",
                        url,
                        model,
                        key: "",
                        context: false,
                      })
                    }
                  >
                    {name}
                  </button>
                ))}
              </div>
              <label>
                接口地址
                <input
                  disabled={busy}
                  value={m.url}
                  placeholder="https://…/v1"
                  onChange={(e) =>
                    setM({ ...m, url: e.target.value, key: "", context: false })
                  }
                />
              </label>
              <label>
                密钥
                <input
                  key={m.url}
                  disabled={busy}
                  type="password"
                  autoComplete="off"
                  value={m.key || ""}
                  placeholder="留空沿用本机同一地址的密钥"
                  onChange={(e) =>
                    setM({ ...m, key: e.target.value, context: false })
                  }
                />
              </label>
            </>
          )}
          {codex ? (
            <>
              <label>
                模型
                <select
                  aria-label="Codex 模型"
                  value={models ? (selected ?? " ") : " "}
                  disabled={!models || busy}
                  onChange={(e) => setM({ ...m, model: e.target.value })}
                >
                  {(!models || selected === undefined) && (
                    <option value=" " disabled>
                      {models
                        ? "请重新选择模型"
                        : catalogError
                          ? "目录加载失败"
                          : "正在读取模型目录…"}
                    </option>
                  )}
                  <option value="">跟随本机 Codex 默认模型</option>
                  {models?.map((id) => (
                    <option key={id} value={id}>
                      {id}
                    </option>
                  ))}
                </select>
              </label>
              {(catalogError || models) && (
                <div className="row wrap">
                  {catalogError && <small role="alert">{catalogError}</small>}
                  {models && selected === undefined && (
                    <small role="alert">
                      无法在当前账号中匹配「{m.model}」，请重新选择。
                    </small>
                  )}
                  <button disabled={busy} onClick={() => retry((n) => n + 1)}>
                    {catalogError ? "重试" : "刷新模型"}
                  </button>
                </div>
              )}
            </>
          ) : (
            <label>
              模型
              <input
                value={m.model}
                disabled={busy}
                placeholder="模型 ID"
                onChange={(e) => setM({ ...m, model: e.target.value })}
              />
            </label>
          )}
          <label>
            <input
              type="checkbox"
              disabled={busy}
              checked={m.context}
              onChange={(e) => setM({ ...m, context: e.target.checked })}
            />
            附带当前场景的相关资料、记忆及最近对话
          </label>
          <small>
            {m.provider === "codex"
              ? "提问交由本机 Codex 账号处理，并可按需联网搜索。"
              : "电脑和手机各自保存密钥。保存不会测试连接，后续电脑提问将发往所选服务。"}
          </small>
          {preset && (
            <small id="test-note">
              测试会发送一条短请求，可能消耗额度。不附带资料或历史，不保存设置。
            </small>
          )}
        </div>
      )}
      <div className="row wrap save">
        <button
          className="primary"
          disabled={disabled}
          onClick={() => submitModel(false)}
        >
          {operation === "save" ? "正在保存…" : "保存设置"}
        </button>
        {preset && (
          <button
            aria-describedby="test-note"
            disabled={disabled}
            onClick={() => submitModel(true)}
          >
            {operation === "test" ? "正在测试…" : "测试连接"}
          </button>
        )}
        {tested && <small role="status">连接成功</small>}
        {failure ? (
          <small role="alert">{failure}</small>
        ) : (
          changed &&
          !busy &&
          selected !== undefined && <small>修改尚未生效</small>
        )}
      </div>
      <h2>存储</h2>
      <div className="line wrap">
        <div>
          <h3>本机数据库</h3>
          <small>{c.storage}</small>
        </div>
        <div className="grow" />
        <small>可用 {(c.free / 1073741824).toFixed(1)} GB</small>
      </div>
      <div className="form">
        <input
          placeholder="本机文件夹的完整路径"
          value={path}
          onChange={(e) => setPath(e.target.value)}
        />
        <button
          disabled={!path}
          onClick={async () => {
            if (
              !confirm(
                "重启后将数据库和配对凭据迁入指定空目录。旧目录保留，请选择仅你可访问的位置。",
              )
            )
              return;
            await api("migrate", { path });
            await reload();
          }}
        >
          迁移至空目录
        </button>
        {c.migration ? (
          <small>下次启动时迁移</small>
        ) : (
          c.migrationError && <small>上次迁移失败，原库仍在使用</small>
        )}
        <input
          type="password"
          placeholder="备份密码，至少 12 位"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <button
          disabled={!path || password.length < 12}
          onClick={async () => {
            const r = await api<{ path: string }>("backup", { path, password });
            setPassword("");
            setArchive(r.path);
          }}
        >
          在指定文件夹创建加密备份
        </button>
        {archive && <small>已备份至 {archive}</small>}
      </div>
      <div className="line">
        云端同步
        <div className="grow" />
        <small>未部署</small>
      </div>
    </>
  );
}
export function Settings(props: Props) {
  const { tab, setTab, config: c } = props;
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const [phrase, setPhrase] = useState(localStorage.wake || "渡鸦");
  const [previewId, setPreviewId] = useState("");
  const [quickVoice, setQuickVoice] = useState(
    localStorage.quickVoice === "true",
  );
  const { voices, previewing } = props;
  const voiceIds = voices.map((v) => v.id).join(",");
  useEffect(() => stop, [voiceIds]);
  function apply(key: string) {
    localStorage.setItem("pocket-raven-theme", key);
    displayTheme(key);
    setTheme(key);
  }
  return (
    <section className="page">
      <div className="title">
        <h1>设置</h1>
        <div className="tabs">
          {tabs.map((t) => (
            <button
              key={t}
              aria-pressed={tab === t}
              onClick={() => {
                stop();
                setTab(t);
              }}
            >
              {t}
            </button>
          ))}
        </div>
      </div>
      {tab === "外观" && (
        <>
          <div className="row">
            <h2>主题色</h2>
            <div className="grow" />
            <button onClick={() => apply("blue")}>恢复默认</button>
          </div>
          <div id="palettes">
            {Object.entries(palettes).map(([id, title]) => (
              <button
                key={id}
                className="palette"
                data-theme={id}
                aria-pressed={id === theme}
                onClick={() => apply(id)}
              >
                <span className="palette-art" />
                <span>{title}</span>
              </button>
            ))}
          </div>
          <div className="preview">
            <WavePreview theme={theme} />
            <div>
              <small>对话预览</small>
              <p className="mine">去杭州，哪段路适合带爸妈散步？</p>
              <h3>口袋渡鸦</h3>
              <p>从断桥沿北山街慢慢走吧。路比较平，还能在湖边歇一歇。</p>
            </div>
          </div>
        </>
      )}
      {tab === "声音" && (
        <>
          <div className="line wrap">
            <h3>唤醒词</h3>
            <input
              aria-label="唤醒词"
              maxLength={16}
              value={phrase}
              onChange={(e) => setPhrase(e.target.value)}
            />
            <button
              disabled={!phrase.trim()}
              onClick={() => {
                localStorage.wake = phrase.trim();
                notice("唤醒词已保存");
              }}
            >
              保存
            </button>
          </div>
          <div className="line">
            <div className="grow">
              <h3 id="quick-title">Codex 语音快答</h3>
              <small id="quick-description">
                支持时降低语音提问的推理强度，文字提问不变。
              </small>
            </div>
            <button
              role="switch"
              aria-checked={quickVoice}
              aria-labelledby="quick-title"
              aria-describedby="quick-description"
              onClick={() => {
                localStorage.quickVoice = String(!quickVoice);
                setQuickVoice(!quickVoice);
              }}
            >
              {quickVoice ? (
                <ToggleRight size={32} />
              ) : (
                <ToggleLeft size={32} style={{ color: "var(--muted)" }} />
              )}
            </button>
          </div>
          <h2>{c.voice ? "本机音色" : "当前使用系统朗读"}</h2>
          {voices.map((v) => (
            <div className="line" key={v.id}>
              <h3>{v.name}</h3>
              <small>{v.style}</small>
              <div className="grow" />
              {localStorage.voice === v.id && c.voice && <Check />}
              {previewing && previewId === v.id ? (
                <button onClick={stop}>停止试听</button>
              ) : (
                <button
                  disabled={!c.voice}
                  onClick={() => {
                    setPreviewId(v.id);
                    if (c.voicePacks?.length) preview(v.id);
                    else if (v.sample) {
                      localStorage.voice = v.id;
                      speak(v.sample, true);
                    }
                  }}
                >
                  选用并试听 <ChevronRight size={16} />
                </button>
              )}
            </div>
          ))}
        </>
      )}
      {tab === "设备" && <Devices {...props} />}
      {tab === "MCP 工具" && <Tools {...props} />}
      {tab === "模型与数据" && <Data {...props} />}
    </section>
  );
}
