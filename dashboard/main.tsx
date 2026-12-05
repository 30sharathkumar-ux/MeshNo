import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ArrowUpRight,
  BookOpen,
  Box,
  CircleAlert,
  Database,
  FlaskConical,
  GitBranch,
  GitCommitHorizontal,
  KeyRound,
  Layers3,
  Radio,
  RotateCw,
  Scale,
  ShieldCheck,
  SlidersHorizontal,
  SquareActivity,
  Waypoints,
} from "lucide-react";
import {
  request,
  slotName,
  type Slot,
  type Ruling,
  type Claim,
  type Conflict,
  type Revision,
  type Cascade,
} from "./client";
import {
  CascadeGraph,
  Conflicts,
  Decisions,
  Empty,
  Quarantine,
  Recent,
  Timeline,
} from "./views";
import "@fontsource/dm-sans/400.css";
import "@fontsource/dm-sans/600.css";
import "@fontsource/dm-sans/700.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./style.css";

const sections = [
  {
    name: "Timeline",
    title: "Claim timeline",
    icon: Activity,
    desc: "Explore when claims were valid and when they entered memory.",
  },
  {
    name: "Decision feed",
    title: "Decision feed",
    icon: GitCommitHorizontal,
    desc: "Inspect the rulings that shaped this entity and reverse eligible decisions.",
  },
  {
    name: "Conflict queue",
    title: "Conflict queue",
    icon: Scale,
    desc: "Compare competing assertions and record a review decision.",
  },
  {
    name: "Cascade graph",
    title: "Cascade graph",
    icon: GitBranch,
    desc: "Trace how a change to supporting evidence affected dependent claims.",
  },
  {
    name: "Quarantine",
    title: "Quarantine",
    icon: ShieldCheck,
    desc: "Review held claims, their provenance, and the reason for quarantine.",
  },
];
function Contours() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, 640, 210);
    for (let j = 0; j < 42; j++) {
      ctx.beginPath();
      for (let i = 0; i <= 640; i += 3) {
        const y =
          25 +
          j * 4.4 +
          Math.sin(i / 89 + j / 10) * 14 -
          61 * Math.exp(-((i - 390 - j * 2) ** 2) / 8700) +
          28 * Math.exp(-((i - 233 - j * 2) ** 2) / 6600);
        if (i === 0) ctx.moveTo(i, y);
        else ctx.lineTo(i, y);
      }
      ctx.strokeStyle = "rgba(139,217,166," + (0.22 + j / 140) + ")";
      ctx.stroke();
    }
  }, []);
  return <canvas ref={ref} width={640} height={210} aria-hidden="true" />;
}
type Snapshot = {
  slots: Slot[];
  entity: string;
  slot?: Slot;
  feed: Ruling[];
  conflicts: Conflict[];
  holds: Claim[];
  rows: Revision[];
  cascade?: Cascade;
  cascadeId?: string;
};
const blank: Snapshot = {
  slots: [],
  entity: "",
  feed: [],
  conflicts: [],
  holds: [],
  rows: [],
};
function App() {
  const [view, setView] = useState(0),
    [key, setKey] = useState(""),
    [draft, setDraft] = useState(""),
    [auth, setAuth] = useState(false);
  const [entity, setEntity] = useState(""),
    [slot, setSlot] = useState(""),
    [report, setReport] = useState(""),
    [feedLimit, setFeedLimit] = useState(50);
  const [data, setData] = useState<Snapshot>(blank),
    [waiting, setWaiting] = useState(true),
    [online, setOnline] = useState(false),
    [busy, setBusy] = useState(false);
  const [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [version, setVersion] = useState(0);
  const [readError, setReadError] = useState("");
  const refresh = () => setVersion((v) => v + 1);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    setWaiting(true);
    async function load() {
      try {
        const options = await request<Slot[]>("/slots", key);
        const chosen = options.some((s) => s.entity === entity)
          ? entity
          : options[0]?.entity || "";
        const slots = options.filter((s) => s.entity === chosen);
        const selected =
          slots.find((s) => slotName(s) === slot) ??
          slots.find((s) => s.attribute === "python_version") ??
          slots[0];
        const q = "?entity=" + encodeURIComponent(chosen);
        const [feed, conflicts, holds, rows] = chosen
          ? await Promise.all([
              request<Ruling[]>("/rulings" + q + "&limit=" + feedLimit, key),
              request<Conflict[]>("/conflicts" + q, key),
              request<Claim[]>("/quarantine" + q, key),
              request<Revision[]>("/history", key, "POST", selected),
            ])
          : [[], [], [], []];
        const reports = feed.filter((r) => r.has_cascade);
        const id = reports.some((r) => r.ruling_id === report)
          ? report
          : (
              [...reports].reverse().find((r) => r.action === "REPLACE") ??
              reports[0]
            )?.ruling_id;
        const cascade =
          view === 3 && id
            ? await request<Cascade>("/rulings/" + id + "/cascade", key)
            : undefined;
        if (alive) {
          setData({
            entity: chosen,
            slot: selected,
            slots: options,
            feed,
            conflicts,
            holds,
            rows,
            cascade,
            cascadeId: id,
          });
          setOnline(true);
          setReadError("");
        }
      } catch (e) {
        if (alive) {
          setOnline(false);
          setData(blank);
          setReadError((e as Error).message);
          if ((e as { status: number }).status === 401) setAuth(true);
        }
      } finally {
        if (alive) {
          setWaiting(false);
          timer = setTimeout(load, 5000);
        }
      }
    }
    void load();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [entity, slot, report, view, key, version, feedLimit]);
  async function mutate(path: string, body: unknown, message: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await request<Slot>(path, key, "POST", body);
      if (path === "/demo") {
        setEntity(result.entity);
        setSlot(slotName(result));
        setView(0);
        setReport("");
      }
      setNotice(message);
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const section = sections[view],
    options = data.slots.filter((s) => s.entity === data.entity);
  function changeView(i: number) {
    if (view !== i) setWaiting(true);
    setView(i);
    setNotice("");
    setError("");
  }
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <aside>
        <div className="brand">
          <span className="brandmark">
            <Layers3 />
          </span>
          Meshno<span className="branddot">.</span>
        </div>
        <div className="sidecap">WORKSPACE</div>
        <nav aria-label="Workspace views">
          {sections.map(({ name, icon: Icon }, i) => (
            <button
              className={view === i ? "selected" : ""}
              key={name}
              aria-current={view === i ? "page" : undefined}
              onClick={() => changeView(i)}
            >
              <Icon size={18} />
              {name}
              {i === 2 && data.conflicts.length > 0 && (
                <b>{data.conflicts.length}</b>
              )}
            </button>
          ))}
        </nav>
        <div className="sidebottom">
          <a href="/docs" target="_blank" rel="noreferrer">
            <BookOpen size={17} />
            API reference
            <ArrowUpRight size={14} />
          </a>
          <button onClick={() => setAuth(!auth)}>
            <KeyRound size={16} /> API access
          </button>
          <div className="health">
            <i className={online ? "on" : ""} />
            {online
              ? "Graph connected"
              : waiting
                ? "Connecting"
                : "Graph offline"}
          </div>
        </div>
      </aside>
      <main id="main" tabIndex={-1}>
        <header>
          <span>
            <Box size={16} /> Workspace <em>/</em>{" "}
            <strong>{section.name}</strong>
          </span>
          <button
            className="seed"
            disabled={busy}
            onClick={() => mutate("/demo", undefined, "Demo entity created.")}
          >
            <FlaskConical size={16} />
            Seed demo
          </button>
        </header>
        <div className="content">
          {auth && (
            <form
              className="auth"
              onSubmit={(e) => {
                e.preventDefault();
                setKey(draft);
                setDraft("");
                setAuth(false);
                setError("");
                refresh();
              }}
            >
              <label>
                API key{" "}
                <input
                  type="password"
                  autoComplete="off"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                />
              </label>
              <button>Connect</button>
            </form>
          )}
          <div className="hero">
            <Contours />
            <div className="herocopy">
              <span className="eyebrow">
                <Radio size={13} /> TEMPORAL MEMORY CONSOLE
              </span>
              <h1>{section.title}</h1>
              <p>{section.desc}</p>
            </div>
          </div>
          {(error || readError) && (
            <div role="alert" className="alert">
              <CircleAlert size={16} />
              {error || readError}
              <button
                onClick={() => {
                  setError("");
                  refresh();
                }}
              >
                Refresh graph data
              </button>
            </div>
          )}
          {notice && (
            <div className="notice" role="status">
              {notice}
              <button
                aria-label="Dismiss message"
                onClick={() => setNotice("")}
              >
                ×
              </button>
            </div>
          )}
          <div className="filterbar">
            <SlidersHorizontal size={17} />
            <label>
              <span id="entity-label">Entity</span>
              <select
                aria-labelledby="entity-label"
                value={data.entity}
                disabled={!data.slots.length}
                onChange={(e) => {
                  setEntity(e.target.value);
                  setSlot("");
                  setReport("");
                  setNotice("");
                }}
              >
                {!data.slots.length && <option>No entities</option>}
                {[...new Set(data.slots.map((s) => s.entity))].map((e) => (
                  <option key={e}>{e}</option>
                ))}
              </select>
            </label>
            {view === 0 && (
              <label>
                <span id="slot-label">Slot</span>
                <select
                  aria-labelledby="slot-label"
                  value={data.slot ? slotName(data.slot) : ""}
                  disabled={!options.length}
                  onChange={(e) => setSlot(e.target.value)}
                >
                  {!options.length && <option>No slots</option>}
                  {options.map((s) => (
                    <option key={slotName(s)}>{slotName(s)}</option>
                  ))}
                </select>
              </label>
            )}
            <button
              className="refresh"
              aria-label="Refresh graph"
              onClick={refresh}
            >
              <RotateCw size={16} />
            </button>
          </div>
          <div className="metrics">
            {[
              {
                label: "Tracked slots",
                n: options.length,
                icon: Database,
                c: "mint",
                i: 0,
              },
              {
                label: "Recent rulings",
                n: data.feed.length,
                icon: SquareActivity,
                c: "blue",
                i: 1,
              },
              {
                label: "Open disputes",
                n: data.conflicts.length,
                icon: Scale,
                c: "amber",
                i: 2,
              },
              {
                label: "Quarantined",
                n: data.holds.length,
                icon: ShieldCheck,
                c: "plum",
                i: 4,
              },
            ].map(({ label, n, icon: Icon, c, i }) => (
              <button
                key={label}
                className="metric"
                onClick={() => changeView(i)}
              >
                <span className={"metricicon " + c}>
                  <Icon size={17} />
                </span>
                <span>
                  {label}
                  <strong>{waiting ? "…" : n}</strong>
                </span>
              </button>
            ))}
          </div>
          {waiting ? (
            <div className="loading" role="status">
              Loading graph records…
            </div>
          ) : readError ? (
            <Empty>
              Graph records are unavailable. Refresh the connection above.
            </Empty>
          ) : (
            <>
              {view === 0 && (
                <>
                  <Timeline
                    rows={data.rows}
                    slot={data.slot ? slotName(data.slot) : ""}
                  />
                  <Recent rows={data.feed} go={() => changeView(1)} />
                </>
              )}
              {view === 1 && (
                <>
                  <Decisions
                    rows={data.feed}
                    busy={busy}
                    mutate={mutate}
                    openCascade={(id) => {
                      setReport(id);
                      changeView(3);
                    }}
                  />
                  {data.feed.length === feedLimit && feedLimit < 200 && (
                    <button
                      onClick={() =>
                        setFeedLimit(Math.min(200, feedLimit + 50))
                      }
                    >
                      Show older rulings
                    </button>
                  )}
                </>
              )}
              {view === 2 && (
                <Conflicts items={data.conflicts} mutate={mutate} busy={busy} />
              )}
              {view === 3 && (
                <section className="panel">
                  <div className="panelhead">
                    <h2>
                      <Waypoints size={18} /> Dependency map
                    </h2>
                    {data.cascadeId && (
                      <label>
                        <span id="trigger-label">Trigger</span>
                        <select
                          aria-labelledby="trigger-label"
                          value={data.cascadeId}
                          onChange={(e) => setReport(e.target.value)}
                        >
                          {data.feed
                            .filter((r) => r.has_cascade)
                            .map((r) => (
                              <option key={r.ruling_id} value={r.ruling_id}>
                                {r.action} · {r.attribute} · rev {r.revision}
                              </option>
                            ))}
                        </select>
                      </label>
                    )}
                  </div>
                  {data.cascade ? (
                    <CascadeGraph data={data.cascade} />
                  ) : (
                    <Empty>No cascade reports for this entity.</Empty>
                  )}
                </section>
              )}
              {view === 4 && (
                <Quarantine
                  items={data.holds}
                  conflicts={data.conflicts}
                  mutate={mutate}
                  busy={busy}
                  review={() => changeView(2)}
                />
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
