import { useId, useState } from "react";
import {
  ArrowRight,
  Clock3,
  GitBranch,
  Layers3,
  ListTree,
  Undo2,
  ShieldCheck,
  Scale,
} from "lucide-react";
import {
  date,
  stamp,
  slotName,
  type Revision,
  type Ruling,
  type Claim,
  type Conflict,
  type Cascade,
} from "./client";

export function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="empty">
      <Layers3 size={24} />
      <p>{children}</p>
    </div>
  );
}
export function Badge({ status }: { status: string }) {
  return (
    <span className={"badge s-" + status.toLowerCase()}>
      {status.replaceAll("_", " ").toLowerCase()}
    </span>
  );
}
export function Timeline({ rows, slot }: { rows: Revision[]; slot: string }) {
  const [recorded, setRecorded] = useState(false);
  const visible = recorded ? rows : rows.filter((r) => r.known_to === null);
  const spans = visible.map((r) => ({
    r,
    start: recorded ? r.known_from : r.valid_from,
    end: recorded ? r.known_to : r.valid_to,
  }));
  const min = Math.min(...spans.map((s) => s.start)),
    max = Math.max(...spans.map((s) => s.end ?? Math.max(Date.now(), s.start))),
    range = Math.max(1, max - min);
  return (
    <section className="panel">
      <div className="panelhead">
        <div>
          <h2>Interval explorer</h2>
          <small>{slot || "Claim intervals"} · UTC</small>
        </div>
        <div className="seg" aria-label="Time axis">
          {["Valid time", "Recorded time"].map((a, i) => (
            <button
              key={a}
              aria-pressed={recorded === Boolean(i)}
              onClick={() => setRecorded(Boolean(i))}
            >
              {a}
            </button>
          ))}
        </div>
      </div>
      {!spans.length ? (
        <Empty>
          No intervals yet. Seed the demo or ingest a claim to start the
          timeline.
        </Empty>
      ) : (
        <div className="chartscroll">
          <div className="timeline">
            <div className="axis">
              <span>Claim value</span>
              <div>
                {[0, 1, 2, 3, 4].map((i) => (
                  <time key={i}>{date(min + (range * i) / 4).slice(0, 6)}</time>
                ))}
              </div>
            </div>
            {spans.map(({ r, start, end }) => (
              <div className="trackrow" key={r.claim_id + "-" + r.known_from}>
                <div className="valuename">
                  <strong>{r.value}</strong>
                  <Badge status={r.retracted_at ? "RETRACTED" : r.status} />
                </div>
                <div className="track">
                  <div
                    className={
                      "interval s-" +
                      (r.retracted_at ? "retired" : r.status.toLowerCase())
                    }
                    style={{
                      left: Math.min(99, ((start - min) / range) * 100) + "%",
                      width:
                        Math.max(0.6, (((end ?? max) - start) / range) * 100) +
                        "%",
                    }}
                    title={
                      stamp(start) +
                      " → " +
                      (end === null ? "Open" : stamp(end))
                    }
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      {spans.length > 0 && (
        <details>
          <summary>Exact interval timestamps ({spans.length})</summary>
          {spans.map(({ r, start, end }) => (
            <p key={r.claim_id + "-" + r.known_from}>
              <b>{r.value}</b> · {stamp(start)} →{" "}
              {end === null ? "Open" : stamp(end)}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
export type Mutate = (path: string, body: unknown, message: string) => void;
export function Decisions({
  rows,
  mutate,
  busy,
  openCascade,
}: {
  rows: Ruling[];
  mutate: Mutate;
  busy: boolean;
  openCascade: (id: string) => void;
}) {
  return (
    <section className="panel">
      <div className="panelhead">
        <h2>Decision stream</h2>
        <span className="live">
          <i /> Polls every 5s
        </span>
      </div>
      {!rows.length ? (
        <Empty>No rulings for this entity.</Empty>
      ) : (
        rows.map((r) => (
          <article className="feedrow" key={r.ruling_id}>
            <div className="nodeicon">
              <ListTree size={18} />
            </div>
            <div className="grow">
              <div className="rowtitle">
                <Badge status={r.action} />
                <strong>{r.attribute}</strong>
              </div>
              <p>{r.reasons.join(" ")}</p>
              <small>
                {stamp(r.created_at)} · {r.policy_version} · rev {r.revision}
              </small>
            </div>
            <div className="actions">
              {r.has_cascade && (
                <button onClick={() => openCascade(r.ruling_id)}>
                  <GitBranch size={15} />
                  Cascade
                </button>
              )}
              <button
                disabled={!r.can_undo || busy}
                onClick={() =>
                  mutate(
                    "/rulings/" + r.ruling_id + "/undo",
                    undefined,
                    "Ruling undone.",
                  )
                }
              >
                <Undo2 size={15} />
                Undo
              </button>
            </div>
          </article>
        ))
      )}
    </section>
  );
}
function ClaimSide({ claim, label }: { claim: Claim; label: string }) {
  return (
    <div className="side">
      <small>{label}</small>
      <h3>{claim.value}</h3>
      <p>Source · {claim.sources.join(", ") || "Unknown"}</p>
      <p>Agent · {claim.agents.join(", ") || "Unknown"}</p>
    </div>
  );
}
function DisputeCard({
  item,
  mutate,
  busy,
}: {
  item: Conflict;
  mutate: Mutate;
  busy: boolean;
}) {
  const [reason, setReason] = useState("");
  const id = useId();
  return (
    <article className="review">
      <h3>
        <Scale size={18} /> {slotName(item.challenger)}
      </h3>
      <div className="pair">
        <ClaimSide label="Incumbent · old" claim={item.incumbent} />
        <ClaimSide label="Challenger · new" claim={item.challenger} />
      </div>
      <label htmlFor={id}>Review reason</label>
      <input
        id={id}
        maxLength={2048}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="Why should this decision apply?"
      />
      <div className="actions">
        {["keep_new", "keep_old", "keep_both"].map((c) => (
          <button
            key={c}
            disabled={!item.conflict_id || busy || !reason.trim()}
            onClick={() =>
              mutate(
                "/conflicts/" + item.conflict_id + "/resolve",
                { choice: c, reason },
                "Conflict resolved.",
              )
            }
          >
            {c.replace("_", " ")}
          </button>
        ))}
      </div>
    </article>
  );
}
export function Conflicts({
  items,
  mutate,
  busy,
}: {
  items: Conflict[];
  mutate: Mutate;
  busy: boolean;
}) {
  return (
    <section className="panel">
      <div className="panelhead">
        <h2>Open disputes</h2>
      </div>
      {items.length ? (
        items.map((x) => (
          <DisputeCard
            key={x.conflict_id + "-" + x.incumbent.claim_id}
            item={x}
            mutate={mutate}
            busy={busy}
          />
        ))
      ) : (
        <Empty>The conflict queue is clear.</Empty>
      )}
    </section>
  );
}
export function Quarantine({
  items,
  conflicts,
  mutate,
  busy,
  review,
}: {
  items: Claim[];
  conflicts: Conflict[];
  mutate: Mutate;
  busy: boolean;
  review: () => void;
}) {
  return (
    <section className="panel">
      <div className="panelhead">
        <h2>Claims under review</h2>
      </div>
      {items.length ? (
        items.map((c) => (
          <article className="feedrow" key={c.claim_id}>
            <ShieldCheck className="muted" size={21} />
            <div className="grow">
              <small>{slotName(c)}</small>
              <h3>{c.value}</h3>
              <p>{c.reason}</p>
              <p>Source · {c.sources.join(", ") || "Unknown"}</p>
              <small>
                {c.actor} ·{" "}
                {c.timestamp === null ? "Time unknown" : stamp(c.timestamp)}
              </small>
            </div>
            {conflicts.some((x) => x.challenger.claim_id === c.claim_id) ? (
              <button onClick={review}>Review dispute</button>
            ) : (
              <button
                disabled={busy}
                onClick={() =>
                  mutate(
                    "/claims/" + c.claim_id + "/release",
                    undefined,
                    "Claim released.",
                  )
                }
              >
                Release
              </button>
            )}
          </article>
        ))
      ) : (
        <Empty>No claims are in quarantine.</Empty>
      )}
    </section>
  );
}
export function CascadeGraph({ data }: { data: Cascade }) {
  const depths = new Map<string, number>(
    data.report.roots.map((id) => [id, 0]),
  );
  data.report.entries.forEach((e) => depths.set(e.claim_id, e.depth));
  const nodes = [...depths.keys()];
  const levels = [...new Set(depths.values())].sort((a, b) => a - b);
  const positions = new Map<string, { x: number; y: number }>();
  levels.forEach((depth, col) =>
    nodes
      .filter((id) => depths.get(id) === depth)
      .forEach((id, row) =>
        positions.set(id, { x: 24 + col * 220, y: 24 + row * 94 }),
      ),
  );
  const width = Math.max(...[...positions.values()].map((p) => p.x)) + 198;
  const height = Math.max(...[...positions.values()].map((p) => p.y)) + 90;
  return (
    <>
      <div className="graphscroll">
        <div className="graph" style={{ width, height }}>
          <svg width={width} height={height} aria-hidden="true">
            {data.edges.map((e) => {
              const a = positions.get(e.source)!,
                b = positions.get(e.dependent)!;
              return (
                <line
                  key={e.source + e.dependent}
                  x1={a.x + 84}
                  y1={a.y + 30}
                  x2={b.x + 84}
                  y2={b.y + 30}
                  stroke="#839b97"
                  strokeWidth={2}
                />
              );
            })}
          </svg>
          {nodes.map((id) => {
            const p = positions.get(id)!;
            const status =
              data.report.entries.find((e) => e.claim_id === id)?.current ??
              "TRIGGER";
            return (
              <div
                className={"graphnode s-" + status.toLowerCase()}
                key={id}
                style={{ left: p.x, top: p.y }}
              >
                <small>{status}</small>
                <strong>{data.labels[id] || id}</strong>
              </div>
            );
          })}
        </div>
      </div>
      {data.edges.map((e) => (
        <p className="edge" key={e.source + e.dependent}>
          <GitBranch size={14} />
          {data.labels[e.source]} <ArrowRight size={13} />
          {data.labels[e.dependent]} · {e.strength}
        </p>
      ))}
      {data.report.truncated && (
        <p>Traversal stopped at the configured cascade limit.</p>
      )}
    </>
  );
}
export function Recent({ rows, go }: { rows: Ruling[]; go: () => void }) {
  return (
    <section className="panel">
      <div className="panelhead">
        <h2>
          <Clock3 size={18} /> Recent decisions
        </h2>
        <button className="link" onClick={go}>
          View feed <ArrowRight size={14} />
        </button>
      </div>
      {rows.length ? (
        rows.slice(0, 3).map((r) => (
          <div className="recent" key={r.ruling_id}>
            <Badge status={r.action} />
            <strong>{r.attribute}</strong>
            <small>{r.policy_version}</small>
            <time>{date(r.created_at)}</time>
          </div>
        ))
      ) : (
        <div className="quiet">Recorded rulings will appear here.</div>
      )}
    </section>
  );
}
