export type Slot = {
  entity: string;
  attribute: string;
  scope: Record<string, string>;
};
export type Revision = {
  claim_id: string;
  value: string;
  status: string;
  valid_from: number;
  valid_to: number | null;
  known_from: number;
  known_to: number | null;
  retracted_at: number | null;
};
export type Claim = Slot & {
  claim_id: string;
  value: string;
  status: string;
  agents: string[];
  sources: string[];
  reason: string | null;
  actor: string | null;
  timestamp: number | null;
};
export type Conflict = {
  conflict_id: string | null;
  challenger: Claim;
  incumbent: Claim;
};
export type Ruling = {
  ruling_id: string;
  entity: string;
  attribute: string;
  action: string;
  reasons: string[];
  policy_version: string;
  created_at: number;
  revision: number;
  can_undo: boolean;
  has_cascade: boolean;
};
export type Cascade = {
  report: {
    roots: string[];
    truncated: boolean;
    entries: {
      claim_id: string;
      current: string;
      previous: string;
      depth: number;
    }[];
  };
  labels: Record<string, string>;
  edges: { source: string; dependent: string; strength: number }[];
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function request<T>(
  path: string,
  key: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const response = await fetch("/api" + path, {
    method,
    headers: {
      ...(key ? { "X-API-Key": key } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok || payload === null)
    throw new ApiError(
      response.status,
      payload?.error?.message ||
        "Cannot reach the memory API. Check that make run-api is running.",
    );
  return payload as T;
}
export const date = (n: number) =>
  new Date(n).toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
export const stamp = (n: number) =>
  new Date(n).toISOString().replace("T", " ").replace("Z", " UTC");
export const slotName = (s: Slot) =>
  s.attribute +
  Object.entries(s.scope)
    .map(([k, v]) => " · " + k + "=" + v)
    .join("");
