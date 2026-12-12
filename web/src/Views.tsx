import { useEffect, useRef, useState, type ReactNode } from "react";
import { X, LocateFixed } from "lucide-react";
import { api, type Row, names, notice } from "./api";

export function Modal({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog ref={dialog} onCancel={close}>
      <div className="row">
        <h2>{title}</h2>
        <div className="grow" />
        <button onClick={close} aria-label="关闭">
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function Graph({
  rows,
  open,
  importFiles,
}: {
  rows: Row[];
  open: (r: Row) => void;
  importFiles: (v: string) => void;
}) {
  const ref = useRef<HTMLIFrameElement>(null);
  function send() {
    const records = rows
      .filter((r) => r.kind !== "memory")
      .map((r) => ({
        id: r.id,
        type: r.kind === "turn" ? "turn" : "note",
        time: r.created,
        title: r.title || r.text.slice(0, 32),
        scene: r.scene,
        body: r.text.slice(0, 4096),
        question: r.text.slice(0, 180),
      }));
    ref.current?.contentWindow?.postMessage({ records }, location.origin);
  }
  useEffect(() => {
    send();
    function receive(e: MessageEvent) {
      if (
        e.origin !== location.origin ||
        e.source !== ref.current?.contentWindow
      )
        return;
      const row = rows.find((r) => r.id === e.data?.openSource);
      if (row) open(row);
      if (e.data?.importFiles) importFiles(e.data.scene);
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [rows]);
  return (
    <iframe
      ref={ref}
      src="/graph/evidence-graph.html"
      title="知识图谱"
      onLoad={send}
    />
  );
}

export function MapView({
  provider,
  question,
  close,
}: {
  provider: string;
  question: string;
  close: () => void;
}) {
  const [kind, setKind] = useState(
    /吃|美食/.test(question)
      ? "food"
      : /好玩|景点/.test(question)
        ? "fun"
        : "route",
  );
  const [city, setCity] = useState("");
  const [origin, setOrigin] = useState("");
  const [destination, setDest] = useState(
    question.match(
      /(?:去|到)([^？?，。]+?)(?:怎么走|有多远|多远|[？?。]|$)/,
    )?.[1] || "",
  );
  const [mode, setMode] = useState("walking");
  const [result, setResult] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(
    () => () => {
      alive.current = false;
    },
    [],
  );
  async function query(gps = false) {
    setBusy(true);
    setResult("");
    try {
      let start: unknown = origin;
      if (gps) {
        const { coords } = await new Promise<GeolocationPosition>(
          (resolve, reject) =>
            navigator.geolocation.getCurrentPosition(resolve, reject, {
              maximumAge: 0,
              timeout: 9000,
              enableHighAccuracy: true,
            }),
        );
        if (coords.accuracy > 200) throw Error("定位误差过大，请填写地标");
        start = {
          latitude: coords.latitude,
          longitude: coords.longitude,
          accuracy: coords.accuracy,
        };
      }
      if (!alive.current) return;
      const reply = await api<{ answer: string }>("maps", {
        provider,
        kind,
        mode,
        city,
        origin: start,
        destination,
        consent: gps,
      });
      setResult(reply.answer);
    } catch (e) {
      notice(e instanceof Error ? e : "定位未获准，请填写起点地标");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={names[provider]} close={close}>
      <div className="form">
        <div className="tabs">
          {["路线", "附近美食", "附近景点"].map((title, i) => {
            const key = ["route", "food", "fun"][i];
            return (
              <button
                key={key}
                aria-pressed={kind === key}
                onClick={() => setKind(key)}
              >
                {title}
              </button>
            );
          })}
        </div>
        <input
          placeholder="城市"
          value={city}
          onChange={(e) => setCity(e.target.value)}
        />
        <input
          placeholder="起点地标"
          value={origin}
          onChange={(e) => setOrigin(e.target.value)}
        />
        {kind === "route" && (
          <>
            <input
              placeholder="目的地"
              value={destination}
              onChange={(e) => setDest(e.target.value)}
            />
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="walking">步行</option>
              <option value="driving">驾车</option>
              <option value="transit">公交</option>
            </select>
          </>
        )}
        <div className="row wrap">
          <button
            className="primary"
            onClick={() => query()}
            disabled={
              busy ||
              !origin.trim() ||
              (kind === "route" && !destination.trim())
            }
          >
            按地标查询
          </button>
          <button
            onClick={() => query(true)}
            disabled={busy || (kind === "route" && !destination.trim())}
          >
            <LocateFixed size={17} />
            仅这次使用本机定位
          </button>
        </div>
        <p className="body">{busy ? "查询中…" : result}</p>
      </div>
    </Modal>
  );
}
