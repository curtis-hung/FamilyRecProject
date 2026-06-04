// Backend client.
//
// Vite's dev server proxies /api/* to the FastAPI backend (see vite.config.ts).

export interface AuthStatus {
  locked: boolean;
  db_exists: boolean;
}

export interface UnlockResponse {
  ok: boolean;
  created: boolean;
}

export interface Health {
  ok: boolean;
  version: string;
}

export interface CostCenter {
  id: number;
  kind: "personal" | "business";
  name: string;
  slug: string;
  is_sentinel: boolean;
  is_active: boolean;
  notes: string | null;
}

export interface Category {
  id: number;
  name: string;
  slug: string;
  is_active: boolean;
  is_sentinel: boolean;
  proposed_by: string | null;
  sort_order: number;
  transaction_count: number;
}

export interface SetupStatus {
  completed: boolean;
  reconciliation_start_date: string | null; // ISO date
}

export interface SetupCommit {
  people: { name: string }[];
  buildings: { name: string; notes?: string }[];
  reconciliation_start_date: string; // ISO date
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

async function sendJson<T>(method: string, path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => getJson<Health>("/api/health"),
  authStatus: () => getJson<AuthStatus>("/api/auth/status"),
  unlock: (passphrase: string) => sendJson<UnlockResponse>("POST", "/api/auth/unlock", { passphrase }),
  lock: () => sendJson<AuthStatus>("POST", "/api/auth/lock", {}),

  setupStatus: () => getJson<SetupStatus>("/api/setup/status"),
  commitSetup: (body: SetupCommit) => sendJson<SetupStatus>("POST", "/api/setup", body),

  listCostCenters: (opts: { include_sentinels?: boolean; only_active?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (opts.include_sentinels) qs.set("include_sentinels", "true");
    if (opts.only_active) qs.set("only_active", "true");
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJson<CostCenter[]>(`/api/cost-centers${suffix}`);
  },
  createCostCenter: (kind: "personal" | "business", name: string, notes?: string) =>
    sendJson<CostCenter>("POST", "/api/cost-centers", { kind, name, notes }),
  patchCostCenter: (id: number, patch: Partial<{ name: string; is_active: boolean; notes: string }>) =>
    sendJson<CostCenter>("PATCH", `/api/cost-centers/${id}`, patch),

  listCategories: (opts: { include_sentinels?: boolean; only_active?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (opts.include_sentinels) qs.set("include_sentinels", "true");
    if (opts.only_active) qs.set("only_active", "true");
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJson<Category[]>(`/api/categories${suffix}`);
  },
  createCategory: (name: string) =>
    sendJson<Category>("POST", "/api/categories", { name }),
  patchCategory: (id: number, patch: Partial<{ name: string; is_active: boolean }>) =>
    sendJson<Category>("PATCH", `/api/categories/${id}`, patch),
  deleteCategory: async (id: number, opts?: { cascade?: boolean }) => {
    const qs = opts?.cascade ? "?cascade=true" : "";
    const res = await fetch(`/api/categories/${id}${qs}`, { method: "DELETE" });
    if (res.status === 204) return;
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  },
  reorderCategories: (ids: number[]) =>
    sendJson<Category[]>("PUT", "/api/categories/reorder", { ids }),
  reassignTransactions: (fromId: number, toId: number) =>
    sendJson<{ moved: number }>(
      "POST",
      `/api/categories/${fromId}/reassign-to/${toId}`,
      {},
    ),
};
