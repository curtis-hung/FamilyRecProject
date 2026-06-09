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

export interface Account {
  id: number;
  kind: string;
  display_name: string;
  bank: string | null;
  last4: string | null;
  default_cost_center_id: number | null;
  is_active: boolean;
  sort_order: number;
  notes: string | null;
  transaction_count: number;
}

export interface Bank {
  key: string;
  display: string;
}

// A column mapping: which CSV column feeds each normalized field.
export interface ColumnMapping {
  transaction_date: string;
  posted_date: string | null;
  amount: string;
  description: string[];
  // The bank's per-transaction id, when the file has one. Distinguishes a real
  // duplicate charge (e.g. two same-fare subway rides) from re-importing a file.
  reference: string | null;
}

export interface ImportPreview {
  headers: string[];
  signature: string;
  bank_display: string;
  saved_mapping: ColumnMapping | null;
  suggested_mapping: ColumnMapping | null;
  sample_rows: Record<string, string>[];
  row_count: number;
}

export interface SkippedRow {
  dedupe_key: string;
  posted_date: string;
  description_raw: string;
  amount_cents: number;
}

export interface ImportedRow {
  posted_date: string;
  transaction_date: string;
  amount_cents: number;
  description_raw: string;
  merchant: string | null;
}

export interface ErrorRow {
  line: number;
  reason: string;
}

export interface ImportResult {
  imported: number;
  skipped: number;
  errors: number;
  skipped_rows: SkippedRow[];
  error_rows: ErrorRow[];
  imported_preview: ImportedRow[];
  source_file_id: number | null;
  signature: string | null;
  mapping_saved: boolean;
}

export interface Transaction {
  id: number;
  posted_date: string;
  transaction_date: string;
  amount_cents: number;
  currency: string;
  description_raw: string;
  merchant: string | null;
  account_id: number;
  account_display_name: string;
  account_bank: string | null;
  account_last4: string | null;
  category_id: number;
  category_name: string;
  cost_center_id: number;
  cost_center_name: string;
  cost_center_kind: "personal" | "business";
  category_flag: FlagColor;
  entity_flag: FlagColor;
  flag_color_effective: FlagColor;
  categorizer_source: string;
  entity_source: string;
}

export type FlagColor = "green" | "yellow" | "red";
export type FlagView = "review" | "red" | "yellow" | "green" | "all";

export interface TransactionList {
  rows: Transaction[];
  total: number;
  limit: number;
  offset: number;
}

export interface FlagCounts {
  red: number;
  yellow: number;
  green: number;
  total: number;
}

export interface TransactionFilters {
  flag?: FlagView;
  account_id?: number;
  category_id?: number;
  cost_center_id?: number;
  date_from?: string;
  date_to?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface ImportHistoryItem {
  id: number;
  filename: string;
  uploaded_at: string;
  account_id: number | null;
  account_display_name: string | null;
  coverage_start: string | null;
  coverage_end: string | null;
  row_count: number | null;
  imported_count: number;
}

export interface CoverageSpan {
  start: string; // ISO date
  end: string;
}
export interface AccountCoverage {
  account_id: number;
  account_display_name: string;
  covered: CoverageSpan[];
  gaps: CoverageSpan[];
}
export interface CoverageResponse {
  min_date: string | null;
  max_date: string | null;
  accounts: AccountCoverage[];
}

export type RuleKind = "recurring_expectation" | "one_off_rule";
export type VendorMode = "substring" | "regex" | "exact";

export interface Rule {
  id: number;
  kind: RuleKind;
  name: string;
  category_id: number | null;
  category_name: string | null;
  cost_center_id: number | null;
  cost_center_name: string | null;
  cost_center_kind: "personal" | "business" | null;
  vendor_mode: VendorMode;
  vendor_pattern: string;
  amount_min_cents: number | null;
  amount_max_cents: number | null;
  account_ids: number[];
  frequency: string | null;
  expected_day: number | null;
  tolerance_days: number | null;
  expected_card_id: number | null;
  typical_amount_min_cents: number | null;
  typical_amount_max_cents: number | null;
  priority: number;
  is_active: boolean;
  notes: string | null;
  match_count: number;
}

// What the create/patch forms send (cents already converted from dollars).
export interface RuleInput {
  kind?: RuleKind;
  name?: string;
  category_id?: number | null;
  cost_center_id?: number | null;
  vendor_mode?: VendorMode;
  vendor_pattern?: string;
  amount_min_cents?: number | null;
  amount_max_cents?: number | null;
  account_ids?: number[];
  frequency?: string | null;
  expected_day?: number | null;
  tolerance_days?: number | null;
  expected_card_id?: number | null;
  typical_amount_min_cents?: number | null;
  typical_amount_max_cents?: number | null;
  priority?: number;
  notes?: string | null;
  is_active?: boolean;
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

  listBanks: () => getJson<Bank[]>("/api/accounts/banks"),
  listAccounts: (opts: { only_active?: boolean } = {}) => {
    const qs = opts.only_active ? "?only_active=true" : "";
    return getJson<Account[]>(`/api/accounts${qs}`);
  },
  createAccount: (body: {
    display_name: string;
    bank: string;
    last4?: string | null;
    default_cost_center_id?: number | null;
    notes?: string | null;
  }) => sendJson<Account>("POST", "/api/accounts", body),
  patchAccount: (
    id: number,
    patch: Partial<{
      display_name: string;
      bank: string;
      last4: string | null;
      default_cost_center_id: number | null;
      is_active: boolean;
      notes: string | null;
    }>,
  ) => sendJson<Account>("PATCH", `/api/accounts/${id}`, patch),
  reorderAccounts: (ids: number[]) => sendJson<Account[]>("PUT", "/api/accounts/reorder", { ids }),
  deleteAccount: async (id: number, opts?: { cascade?: boolean }) => {
    const qs = opts?.cascade ? "?cascade=true" : "";
    const res = await fetch(`/api/accounts/${id}${qs}`, { method: "DELETE" });
    if (res.status === 204) return;
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  },

  previewImport: (accountId: number, filename: string, content: string) =>
    sendJson<ImportPreview>("POST", `/api/accounts/${accountId}/imports/preview`, {
      filename,
      content,
    }),
  runImport: (
    accountId: number,
    body: {
      filename: string;
      content: string;
      mapping: ColumnMapping;
      save_mapping: boolean;
      force_keys?: string[];
    },
  ) => sendJson<ImportResult>("POST", `/api/accounts/${accountId}/imports`, body),
  listImports: () => getJson<ImportHistoryItem[]>("/api/imports"),
  coverage: () => getJson<CoverageResponse>("/api/imports/coverage"),
  deleteImport: (id: number) =>
    sendJson<{ deleted_transactions: number }>("DELETE", `/api/imports/${id}`, {}),

  listTransactions: (filters: TransactionFilters = {}) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    }
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJson<TransactionList>(`/api/transactions${suffix}`);
  },
  flagCounts: (filters: { account_id?: number; date_from?: string; date_to?: string } = {}) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    }
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJson<FlagCounts>(`/api/transactions/flag-counts${suffix}`);
  },
  overrideTransaction: (
    id: number,
    patch: { category_id?: number; cost_center_id?: number },
  ) => sendJson<Transaction>("PATCH", `/api/transactions/${id}`, patch),
  bulkOverride: (
    ids: number[],
    patch: { category_id?: number; cost_center_id?: number },
  ) => sendJson<{ updated: number }>("POST", "/api/transactions/bulk", { ids, ...patch }),
  recategorize: () =>
    sendJson<{ updated: number; total: number }>("POST", "/api/transactions/recategorize", {}),

  listRules: (kind?: RuleKind) =>
    getJson<Rule[]>(`/api/rules${kind ? `?kind=${kind}` : ""}`),
  createRule: (body: RuleInput) => sendJson<Rule>("POST", "/api/rules", body),
  patchRule: (id: number, patch: RuleInput) =>
    sendJson<Rule>("PATCH", `/api/rules/${id}`, patch),
  deleteRule: async (id: number) => {
    const res = await fetch(`/api/rules/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },
};

// Dollars ↔ signed-cents-magnitude helpers for rule amount fields.
export function dollarsToCents(v: string): number | null {
  const n = parseFloat(v);
  return Number.isFinite(n) ? Math.round(n * 100) : null;
}
export function centsToDollars(c: number | null): string {
  return c == null ? "" : (c / 100).toFixed(2);
}

// Shared formatter: signed integer cents → "-$82.34".
export function formatCents(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(cents);
  return `${sign}$${(abs / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}
