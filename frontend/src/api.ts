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
  tally_threshold_cents: number | null;
}

export interface Category {
  id: number;
  name: string;
  slug: string;
  is_active: boolean;
  is_sentinel: boolean;
  proposed_by: string | null;
  sort_order: number;
  // Card payments / transfers / interest: tagged, but never counted in any total.
  exclude_from_totals: boolean;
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

// How a statement writes money in vs money out (saved with the mapping):
//   signed       one Amount column; money out is negative (BofA, most banks)
//   positive_out one Amount column; money out is POSITIVE (many card issuers)
//   debit_credit separate Debit (money out) and Credit (money in) columns
export type AmountStyle = "signed" | "positive_out" | "debit_credit";

// A column mapping: which CSV column feeds each normalized field.
export interface ColumnMapping {
  transaction_date: string;
  posted_date: string | null;
  // Absent on mappings saved before amount styles existed → the bank's default.
  amount_style?: AmountStyle | null;
  amount: string | null;
  debit?: string | null;
  credit?: string | null;
  description: string[];
  // The bank's per-transaction id, when the file has one. Distinguishes a real
  // duplicate charge (e.g. two same-fare subway rides) from re-importing a file.
  reference: string | null;
  // Optional free-text column carried onto the transaction's editable notes.
  notes: string | null;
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
  // Set when a credit-card file is mostly money IN — its signs are probably reversed.
  sign_warning?: string | null;
  warnings?: MappingWarning[]; // "looks mapped wrong" checks over the whole file
}

// One dry-run normalized preview row (what import *would* produce, no writes) —
// including the category + cost center each row would be tagged with.
export interface NormalizedPreviewRow {
  transaction_date: string;
  posted_date: string;
  amount_cents: number;
  description_raw: string;
  merchant: string | null;
  location_city: string | null;
  location_state: string | null;
  notes: string | null;
  reference: string | null;
  category_name: string;
  cost_center_name: string;
}

export interface NormalizedPreview {
  rows: NormalizedPreviewRow[];
  row_errors: ErrorRow[];
  // A mapping-level problem (missing required field / column not in file); when
  // set, `rows` is empty and this explains why.
  mapping_error: string | null;
  // Credit-card files only: the signs look reversed (see ImportResult).
  sign_warning?: string | null;
  // "This download looks mapped wrong" checks (backend app/ingest/checks.py).
  warnings?: MappingWarning[];
  // The recognised issuer layout (backend app/ingest/templates.py), in this
  // file's column spelling — what "Use the <issuer> layout" applies.
  template_key?: string | null;
  template_display?: string | null;
  template_mapping?: ColumnMapping | null;
}

export interface MappingWarning {
  // template_mismatch | issuer_mismatch | card_mismatch | payments_reversed |
  // empty_amount | description_suspect | dates_future | dates_swapped
  code: string;
  message: string;
}

// ─── Fix the mapping after import (re-map) ────────────────────────────────────

export interface RemapFile {
  id: number;
  filename: string;
  uploaded_at: string;
}

// One header layout on an account, with the stored files that use it.
export interface RemapLayout {
  signature: string;
  headers: string[];
  mapping: ColumnMapping;
  suggested_mapping: ColumnMapping | null;
  files: RemapFile[];
  sample_content: string; // newest file's CSV text — feeds the live preview
}

export interface RemapInfo {
  bank_display: string;
  layouts: RemapLayout[];
  legacy_files: RemapFile[]; // imported before files were kept → re-import once
}

export interface RemapSample {
  filename: string;
  line: number;
  before_date: string;
  before_amount_cents: number;
  before_description: string;
  after_date: string;
  after_amount_cents: number;
  after_description: string;
}

export interface RemapResult {
  files: number;
  rows_matched: number;
  unreadable: number; // existing rows the new mapping can't read → blocks Apply
  updated: number;
  sign_flips: number;
  retagged: number;
  kept_manual: number;
  added: number;
  skipped_duplicates: number;
  left_as_is: number;
  problems: string[]; // non-empty → nothing would be applied
  samples: RemapSample[];
  sign_warning: string | null;
}

export interface Transaction {
  id: number;
  posted_date: string;
  transaction_date: string;
  amount_cents: number;
  currency: string;
  description_raw: string;
  merchant: string | null;
  location_city: string | null;
  location_state: string | null;
  notes: string | null;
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

export interface TxnEvent {
  kind: string;
  payload: Record<string, unknown> | null;
  created_at: string;
}

export interface TransactionDetail extends Transaction {
  categorizer_ref_id: number | null;
  categorizer_ref_name: string | null;
  categorizer_confidence: number | null;
  categorizer_explanation: string | null;
  entity_ref_id: number | null;
  entity_ref_name: string | null;
  entity_confidence: number | null;
  entity_explanation: string | null;
  events: TxnEvent[];
  reimbursement_account?: boolean; // a row of the reimbursement (central) account
  split_portion?: boolean; // one building's part of a split deposit (managed on Reconcile)
}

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

export interface OverrideResult {
  transaction: Transaction;
  also_updated: Transaction[]; // other same-merchant rows the learning propagated to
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

// Geography rules (slice 1A.8) — the third rule kind, in their own table.
export interface GeoRule {
  id: number;
  name: string | null;
  match_city: string | null;
  match_city_variants: string[];
  match_state: string | null;
  match_category_id: number | null;
  match_category_name: string | null;
  cost_center_id: number;
  cost_center_name: string | null;
  cost_center_kind: "personal" | "business" | null;
  priority: number;
  is_active: boolean;
  notes: string | null;
  match_count: number;
}

export interface GeoRuleInput {
  name?: string | null;
  match_city?: string | null;
  match_city_variants?: string[];
  match_state?: string | null;
  match_category_id?: number | null;
  cost_center_id?: number;
  priority?: number | null;
  notes?: string | null;
  is_active?: boolean;
}

export interface LearnedMapEntry {
  id: number;
  merchant_normalized: string;
  category_id: number;
  category_name: string;
  occurrence_count: number;
  confidence: number;
  flag: FlagColor;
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

// Per-entity dashboards (slice 1A.11).
export interface EntitySummary {
  cost_center_id: number;
  name: string;
  kind: "personal" | "business";
  headline_cents: number;
  txn_count: number;
  last_activity: string | null;
  tally_threshold_cents: number | null;
  tally_flagged: boolean;
}
export interface CategorySpend {
  name: string;
  spend_cents: number;
}
export interface WindowSpend {
  days: number;
  label: string;
  total_cents: number;
  by_category: CategorySpend[];
}
export interface SparkPoint {
  date: string;
  cents: number;
}
export interface DashboardRecentTxn {
  id: number;
  posted_date: string;
  merchant: string | null;
  amount_cents: number;
  category_name: string;
  flag: FlagColor;
}
export interface EntityDetail {
  cost_center_id: number;
  name: string;
  kind: "personal" | "business";
  last_activity: string | null;
  txn_count: number;
  reconciliation_start_date: string | null;
  tally_cents: number;
  tally_threshold_cents: number | null;
  tally_flagged: boolean;
  cumulative: SparkPoint[];
  windows: WindowSpend[];
  recent: DashboardRecentTxn[];
  custom_window: WindowSpend | null; // set when fetched with a custom date range
}

// Flag dock (slice 1A.10).
export interface OverdueItem {
  rule_id: number;
  name: string;
  frequency: string;
  expected_date: string;
  last_seen: string;
  days_overdue: number;
  entry_key: string;
  is_snoozed: boolean;
  snoozed_until: string | null;
}
export interface DockEntityGroup {
  cost_center_id: number;
  name: string;
  kind: "personal" | "business";
  red: number;
  yellow: number;
}
export interface DockTallyAlert {
  cost_center_id: number;
  name: string;
  tally_cents: number;
  threshold_cents: number;
}
export interface DockData {
  overdue: OverdueItem[];
  overdue_active: number;
  entity_groups: DockEntityGroup[];
  tally_alerts: DockTallyAlert[];
}

export interface RulePreviewInput {
  vendor_mode: VendorMode;
  vendor_pattern: string;
  amount_min_cents?: number | null;
  amount_max_cents?: number | null;
  account_ids?: number[];
}
export interface RulePreview {
  checked: number;
  matched: number;
  samples: { id: number; merchant: string | null; posted_date: string; amount_cents: number }[];
  error: string | null;
}

// AI / Claude settings (slice 1A.9).
export interface AiModelOption {
  id: string;
  label: string;
}
export interface AiSettings {
  key_set: boolean;
  key_hint: string | null;
  model: string;
  auto_classify: boolean;
  default_model: string;
  models: AiModelOption[];
}

export interface SetupPerson {
  name: string;
  home_city?: string | null;
  home_state?: string | null;
  home_variants?: string[];
}

export interface SetupOverride {
  cost_center_name: string;
  category_name: string;
  city?: string | null;
  state?: string | null;
  variants?: string[];
  name?: string | null;
}

export interface SetupCommit {
  people: SetupPerson[];
  buildings: { name: string; notes?: string }[];
  reconciliation_start_date: string; // ISO date
  geography_overrides?: SetupOverride[];
}

// Historical Excel import (slice 1B.1, dev/training tool).
// The suggested mapping comes from the backend as a plain object with these
// fields; posted_date arrives as "" (not null) when unguessed.
export interface HistoricalMapping {
  transaction_date: string;
  posted_date: string | null;
  amount: string;
  description: string[];
  merchant: string | null;
  category: string | null;
  cost_center: string | null;
  location: string | null;
  reference: string | null;
  notes: string | null;
}
export interface HistoricalSheetPreview {
  name: string;
  headers: string[];
  sample_rows: Record<string, string>[];
  row_count: number;
  suggested_mapping: HistoricalMapping;
}
export interface HistoricalPreview {
  sheets: HistoricalSheetPreview[];
}
export interface HistoricalSheetPlan {
  sheet_name: string;
  action: "import" | "skip";
  account_id: number | null; // null → synthetic "Historical (consolidated)"
  flip_sign: boolean;
  mapping: HistoricalMapping | null;
}
export interface HistoricalSheetResult {
  sheet_name: string;
  status: string; // 'imported' | 'skipped'
  account_display_name: string | null;
  imported: number;
  skipped: number;
  errors: number;
  error_samples: string[];
}
export interface HistoricalImportResult {
  sheets: HistoricalSheetResult[];
  imported: number;
  skipped: number;
  errors: number;
  created_categories: string[];
}

// Part 2 — canonical category review (group historical category variants, merge).
export interface HistoricalCategoryProposal {
  id: number;
  name: string;
  txn_count: number;
  suggested_action: "merge" | "activate";
  suggested_target_id: number | null;
  suggested_target_name: string | null;
}
export interface HistoricalReviewTarget {
  id: number;
  name: string;
  is_active: boolean;
}
export interface HistoricalCategoryReview {
  proposals: HistoricalCategoryProposal[];
  targets: HistoricalReviewTarget[];
}
export interface HistoricalMergeDecision {
  proposal_id: number;
  action: "activate" | "merge" | "skip";
  target_id?: number | null;
}
export interface HistoricalReviewApplyResult {
  activated: number;
  merged: number;
  skipped: number;
  reassigned_transactions: number;
}

// Part 3 — seed rule generation (merchant → category, mined from history).
export interface HistoricalRuleSeed {
  merchant: string;
  sample_merchant: string;
  category_id: number;
  category_name: string;
  count: number;
  confidence: number;
  distinct_categories: number;
}
export interface HistoricalRuleSeeds {
  min_count: number;
  seeds: HistoricalRuleSeed[];
}
export interface HistoricalRuleSeedSelection {
  merchant: string;
  category_id: number;
}
export interface HistoricalRuleSeedApplyResult {
  created: number;
  skipped: number;
}

// Part 4 — seal the shippable seed.db.
export interface HistoricalSeedExportResult {
  path: string;
  deleted: Record<string, number>;
  kept: Record<string, number>;
}

// Read a binary file (an .xlsx) as base64 text for the JSON upload payload.
export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error ?? new Error("Could not read file"));
    reader.onload = () => {
      const result = String(reader.result);
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

// A 423 means the DB was locked mid-session — almost always a backend restart
// (dev `--reload`, or the machine slept), which drops the in-memory passphrase.
// Broadcast it so the PassphraseGate can re-prompt instead of leaving raw errors
// scattered across whichever panel happened to fire the request.
function notifyIfLocked(res: Response): void {
  if (res.status === 423) window.dispatchEvent(new Event("recon:db-locked"));
}

// Reconciliation runs (Phase 2, §10 chunk B + carry-forward 2.7).
export interface ReconWriteoff {
  id: number;
  amount_cents: number;
  reason: string | null;
  created_at: string;
}
export interface ReconEntityResult {
  cost_center_id: number;
  name: string;
  opening_cents: number; // carried in from the previous run
  charges_cents: number;
  reimbursements_cents: number;
  outstanding_cents: number; // period delta = charges − reimbursements (this window)
  writeoff_cents: number; // forgiven this run
  closing_cents: number; // opening + outstanding − writeoff (rolls forward)
  charge_count: number;
  reimbursement_count: number;
  status: "settled" | "outstanding" | "overpaid" | string;
  writeoffs: ReconWriteoff[];
}
export interface ReconRunSummary {
  id: number;
  window_start: string;
  window_end: string;
  lag_buffer_days: number;
  status: string;
  created_at: string;
  total_outstanding_cents: number; // sum of period deltas
  total_closing_cents: number; // running total owed as of this run
  entity_count: number;
}
export interface ReconRunDetail extends ReconRunSummary {
  entities: ReconEntityResult[];
}
// Lump-sum deposit split across buildings (§10 2.6 / C4).
export interface ReconSplitSuggestionAlloc {
  cost_center_id: number;
  name: string;
  outstanding_cents: number;
  suggested_cents: number;
}
export interface ReconSplitSuggestion {
  deposit: {
    id: number;
    posted_date: string;
    description_raw: string;
    merchant: string | null;
    amount_cents: number;
  };
  allocations: ReconSplitSuggestionAlloc[];
  unallocated_cents: number;
}
export interface ReconSplitInfo {
  id: number;
  posted_date: string;
  description_raw: string;
  merchant: string | null;
  amount_cents: number;
  created_at: string;
  allocations: { name: string; amount_cents: number }[];
}
export interface ReconDrillTxn {
  id: number;
  posted_date: string;
  merchant: string | null;
  description_raw: string;
  amount_cents: number;
  account_display_name: string;
  kind: "charge" | "reimbursement" | string;
  source: string;
}
export interface ReconCoverageGap {
  account_id: number;
  account_display_name: string;
  missing: [string, string][]; // [start, end] date ranges the account hasn't imported
}
export interface ReconCoverageCheck {
  gaps: ReconCoverageGap[];
}
export interface DepositMapEntry {
  id: number;
  payer_key: string;
  cost_center_id: number;
  cost_center_name: string;
  occurrence_count: number;
  match_count: number; // deposits currently attributed via this rule
}
export interface UnmatchedDeposit {
  id: number;
  posted_date: string;
  description_raw: string;
  merchant: string | null;
  amount_cents: number;
  payer_key: string | null; // what assigning this will teach the map
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    notifyIfLocked(res);
    throw new Error(`${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

async function sendJson<T>(method: string, path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    notifyIfLocked(res);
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
  // Change the reconciliation start date after setup (dashboard tally cutoff).
  setReconciliationStartDate: (isoDate: string) =>
    sendJson<SetupStatus>("PUT", "/api/setup/reconciliation-start-date", {
      reconciliation_start_date: isoDate,
    }),

  listCostCenters: (opts: { include_sentinels?: boolean; only_active?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (opts.include_sentinels) qs.set("include_sentinels", "true");
    if (opts.only_active) qs.set("only_active", "true");
    const suffix = qs.toString() ? `?${qs}` : "";
    return getJson<CostCenter[]>(`/api/cost-centers${suffix}`);
  },
  createCostCenter: (kind: "personal" | "business", name: string, notes?: string) =>
    sendJson<CostCenter>("POST", "/api/cost-centers", { kind, name, notes }),
  patchCostCenter: (
    id: number,
    patch: Partial<{
      name: string;
      is_active: boolean;
      notes: string;
      tally_threshold_cents: number | null;
    }>,
  ) =>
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
  patchCategory: (
    id: number,
    patch: Partial<{ name: string; is_active: boolean; exclude_from_totals: boolean }>,
  ) =>
    sendJson<Category>("PATCH", `/api/categories/${id}`, patch),
  deleteCategory: async (id: number, opts?: { cascade?: boolean }) => {
    const qs = opts?.cascade ? "?cascade=true" : "";
    const res = await fetch(`/api/categories/${id}${qs}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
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
  getCentralAccount: () => getJson<Account | null>("/api/accounts/central"),
  createCentralAccount: (body: { display_name: string; bank: string; last4?: string | null }) =>
    sendJson<Account>("POST", "/api/accounts/central", body),

  createReconRun: (body: {
    window_start: string;
    window_end: string;
    lag_buffer_days?: number;
    ignore_coverage?: boolean;
  }) => sendJson<ReconRunDetail>("POST", "/api/reconciliation/runs", body),
  reconCoverageCheck: (body: { window_start: string; window_end: string; lag_buffer_days?: number }) =>
    sendJson<ReconCoverageCheck>("POST", "/api/reconciliation/coverage-check", body),
  listUnmatchedDeposits: () =>
    getJson<UnmatchedDeposit[]>("/api/reconciliation/unmatched-deposits"),
  // Untagged money going OUT of the reimbursement account (same row shape).
  listUnreviewedOutgoing: () =>
    getJson<UnmatchedDeposit[]>("/api/reconciliation/unreviewed-outgoing"),
  listDepositMap: () => getJson<DepositMapEntry[]>("/api/deposit-map"),
  patchDepositMap: (id: number, costCenterId: number) =>
    sendJson<DepositMapEntry>("PATCH", `/api/deposit-map/${id}`, { cost_center_id: costCenterId }),
  deleteDepositMap: (id: number) =>
    sendJson<{ reverted: number }>("DELETE", `/api/deposit-map/${id}`, {}),
  listReconRuns: () => getJson<ReconRunSummary[]>("/api/reconciliation/runs"),
  getReconRun: (id: number) => getJson<ReconRunDetail>(`/api/reconciliation/runs/${id}`),
  reconEntityTransactions: (runId: number, costCenterId: number) =>
    getJson<ReconDrillTxn[]>(
      `/api/reconciliation/runs/${runId}/entities/${costCenterId}/transactions`,
    ),
  // Carry-forward write-offs (§10 slice 2.7): forgive part of a building's
  // outstanding balance so it stops rolling forward. Returns the updated report.
  addReconWriteoff: (
    runId: number,
    body: { cost_center_id: number; amount_cents: number; reason?: string | null },
  ) => sendJson<ReconRunDetail>("POST", `/api/reconciliation/runs/${runId}/writeoffs`, body),
  deleteReconWriteoff: async (id: number) => {
    const res = await fetch(`/api/reconciliation/writeoffs/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },
  // Lump-sum deposit split across buildings (§10 2.6 / C4).
  depositSplitSuggestion: (txnId: number) =>
    getJson<ReconSplitSuggestion>(`/api/reconciliation/deposits/${txnId}/split-suggestion`),
  createDepositSplit: (
    txnId: number,
    allocations: { cost_center_id: number; amount_cents: number }[],
  ) =>
    sendJson<ReconSplitInfo>("POST", `/api/reconciliation/deposits/${txnId}/split`, {
      allocations,
    }),
  listDepositSplits: () => getJson<ReconSplitInfo[]>("/api/reconciliation/splits"),
  deleteDepositSplit: async (id: number) => {
    const res = await fetch(`/api/reconciliation/splits/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },
  deleteReconRun: async (id: number) => {
    const res = await fetch(`/api/reconciliation/runs/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },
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
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  },

  // `content` is CSV text; for an .xlsx upload, pass `contentB64` instead (the
  // backend converts the workbook's first sheet to CSV).
  previewImport: (accountId: number, filename: string, content: string, contentB64?: string | null) =>
    sendJson<ImportPreview>("POST", `/api/accounts/${accountId}/imports/preview`, {
      filename,
      content,
      content_b64: contentB64 ?? null,
    }),
  runImport: (
    accountId: number,
    body: {
      filename: string;
      content?: string;
      content_b64?: string | null;
      mapping: ColumnMapping;
      save_mapping: boolean;
      force_keys?: string[];
    },
  ) => sendJson<ImportResult>("POST", `/api/accounts/${accountId}/imports`, body),
  // Live-preview dry run: normalize the first rows under a candidate mapping, no
  // writes. Called (debounced) as the operator edits the mapping.
  previewImportRows: (
    accountId: number,
    content: string,
    contentB64: string | null,
    mapping: ColumnMapping,
  ) =>
    sendJson<NormalizedPreview>("POST", `/api/accounts/${accountId}/imports/preview-rows`, {
      content,
      content_b64: contentB64,
      mapping,
    }),
  getRemap: (accountId: number) => getJson<RemapInfo>(`/api/accounts/${accountId}/remap`),
  // Dry run: what applying `mapping` to the account's stored files would change.
  previewRemap: (accountId: number, signature: string, mapping: ColumnMapping) =>
    sendJson<RemapResult>("POST", `/api/accounts/${accountId}/remap/preview`, {
      signature,
      mapping,
    }),
  applyRemap: (accountId: number, signature: string, mapping: ColumnMapping) =>
    sendJson<RemapResult>("POST", `/api/accounts/${accountId}/remap`, { signature, mapping }),
  previewHistorical: (filename: string, contentB64: string) =>
    sendJson<HistoricalPreview>("POST", "/api/historical/preview", {
      filename,
      content_b64: contentB64,
    }),
  previewHistoricalRows: (
    contentB64: string,
    sheetName: string,
    flipSign: boolean,
    accountId: number | null,
    mapping: HistoricalMapping,
  ) =>
    sendJson<NormalizedPreview>("POST", "/api/historical/preview-rows", {
      content_b64: contentB64,
      sheet_name: sheetName,
      flip_sign: flipSign,
      account_id: accountId,
      mapping,
    }),
  importHistorical: (filename: string, contentB64: string, sheets: HistoricalSheetPlan[]) =>
    sendJson<HistoricalImportResult>("POST", "/api/historical/import", {
      filename,
      content_b64: contentB64,
      sheets,
    }),
  getCategoryReview: () => getJson<HistoricalCategoryReview>("/api/historical/category-review"),
  applyCategoryReview: (decisions: HistoricalMergeDecision[]) =>
    sendJson<HistoricalReviewApplyResult>("POST", "/api/historical/category-review/apply", {
      decisions,
    }),
  getRuleSeeds: (minCount: number) =>
    getJson<HistoricalRuleSeeds>(`/api/historical/rule-seeds?min_count=${minCount}`),
  applyRuleSeeds: (selections: HistoricalRuleSeedSelection[]) =>
    sendJson<HistoricalRuleSeedApplyResult>("POST", "/api/historical/rule-seeds/apply", {
      selections,
    }),
  exportSeed: () => sendJson<HistoricalSeedExportResult>("POST", "/api/historical/export-seed", {}),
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
  getTransaction: (id: number) => getJson<TransactionDetail>(`/api/transactions/${id}`),
  confirmTransaction: (id: number, axes?: { category?: boolean; cost_center?: boolean }) =>
    sendJson<OverrideResult>("POST", `/api/transactions/${id}/confirm`, axes ?? {}),
  flagCounts: (
    filters: { account_id?: number; cost_center_id?: number; date_from?: string; date_to?: string } = {},
  ) => {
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
  ) => sendJson<OverrideResult>("PATCH", `/api/transactions/${id}`, patch),
  updateNotes: (id: number, notes: string | null) =>
    sendJson<Transaction>("PATCH", `/api/transactions/${id}/notes`, { notes }),
  bulkOverride: (
    ids: number[],
    patch: { category_id?: number; cost_center_id?: number },
  ) => sendJson<{ updated: number }>("POST", "/api/transactions/bulk", { ids, ...patch }),
  recategorize: () =>
    sendJson<{ updated: number; total: number }>("POST", "/api/transactions/recategorize", {}),
  // Apply one just-saved rule to the rows it matches (only the axes a rule
  // decides) — unlike recategorize, other rows' AI / learned tags are untouched.
  applyRule: (ruleId: number) =>
    sendJson<{ updated: number; total: number }>(
      "POST",
      `/api/transactions/apply-rule/${ruleId}`,
      {},
    ),

  listRules: (kind?: RuleKind) =>
    getJson<Rule[]>(`/api/rules${kind ? `?kind=${kind}` : ""}`),
  createRule: (body: RuleInput) => sendJson<Rule>("POST", "/api/rules", body),
  reorderRules: (ids: number[]) => sendJson<Rule[]>("PUT", "/api/rules/reorder", { ids }),
  reorderGeoRules: (ids: number[]) =>
    sendJson<GeoRule[]>("PUT", "/api/geography-rules/reorder", { ids }),
  reorderLearnedMap: (ids: number[]) =>
    sendJson<LearnedMapEntry[]>("PUT", "/api/learned-map/reorder", { ids }),
  patchRule: (id: number, patch: RuleInput) =>
    sendJson<Rule>("PATCH", `/api/rules/${id}`, patch),
  deleteRule: async (id: number) => {
    const res = await fetch(`/api/rules/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },

  confirmBulk: (ids: number[], axes: { category?: boolean; cost_center?: boolean }) =>
    sendJson<{ updated: number }>("POST", "/api/transactions/confirm-bulk", { ids, ...axes }),

  classifyTransaction: (id: number) =>
    sendJson<TransactionDetail>("POST", `/api/transactions/${id}/classify`, {}),
  classifyBulk: (ids: number[]) =>
    sendJson<{ classified: number; skipped: number; errored: number }>(
      "POST",
      "/api/transactions/classify-bulk",
      { ids },
    ),

  getAiSettings: () => getJson<AiSettings>("/api/ai/settings"),
  setApiKey: (apiKey: string) => sendJson<AiSettings>("PUT", "/api/ai/key", { api_key: apiKey }),
  clearApiKey: () => sendJson<AiSettings>("DELETE", "/api/ai/key", {}),
  patchAiSettings: (patch: { model?: string; auto_classify?: boolean }) =>
    sendJson<AiSettings>("PUT", "/api/ai/settings", patch),

  listDashboards: () => getJson<EntitySummary[]>("/api/dashboards"),
  getDashboard: (id: number, range?: { start: string; end: string }) =>
    getJson<EntityDetail>(
      range
        ? `/api/dashboards/${id}?range_start=${range.start}&range_end=${range.end}`
        : `/api/dashboards/${id}`,
    ),

  getDock: () => getJson<DockData>("/api/dock"),
  snoozeDock: (entryKey: string, until: string) =>
    sendJson<DockData>("POST", "/api/dock/snooze", { entry_key: entryKey, until }),
  unsnoozeDock: (entryKey: string) =>
    sendJson<DockData>("DELETE", `/api/dock/snooze/${encodeURIComponent(entryKey)}`, {}),

  previewRule: (body: RulePreviewInput) =>
    sendJson<RulePreview>("POST", "/api/rules/preview", body),

  listGeoRules: () => getJson<GeoRule[]>("/api/geography-rules"),
  createGeoRule: (body: GeoRuleInput) =>
    sendJson<GeoRule>("POST", "/api/geography-rules", body),
  patchGeoRule: (id: number, patch: GeoRuleInput) =>
    sendJson<GeoRule>("PATCH", `/api/geography-rules/${id}`, patch),
  deleteGeoRule: async (id: number) => {
    const res = await fetch(`/api/geography-rules/${id}`, { method: "DELETE" });
    if (res.status === 204) return;
    notifyIfLocked(res);
    const detail = await res
      .json()
      .then((j: { detail?: string }) => j.detail ?? res.statusText)
      .catch(() => res.statusText);
    throw new Error(detail);
  },

  listLearnedMap: () => getJson<LearnedMapEntry[]>("/api/learned-map"),
  patchLearnedMap: (id: number, category_id: number) =>
    sendJson<LearnedMapEntry>("PATCH", `/api/learned-map/${id}`, { category_id }),
  deleteLearnedMap: (id: number) =>
    sendJson<{ recategorized: number }>("DELETE", `/api/learned-map/${id}`, {}),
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
