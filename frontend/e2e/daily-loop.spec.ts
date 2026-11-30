// The operator's daily loop, end to end in a real browser (decision 2026-10-05):
// first launch → import a card statement (catching reversed signs) → see it in
// the grid → building balance on the dashboard → import the reimbursement
// statement → run a reconciliation. Each test builds on the previous one's data,
// so they run in order against one throwaway database (playwright.config.ts).
//
// Setup the UI isn't testing here (adding accounts, tagging two charges) goes
// through the same HTTP API the UI uses, to keep the tests short and focused.

import { expect, test, type Page } from "@playwright/test";

test.describe.configure({ mode: "serial" });

const PASSPHRASE = "e2e test passphrase";
const BUILDING = "Maple Court";

// A card export that writes charges as POSITIVE numbers (the payment negative) —
// exactly the case the "amount style" setting exists for.
const CARD_CSV = [
  "Date,Description,Amount",
  "09/02/2026,STARBUCKS STORE 1234,5.25",
  "09/03/2026,WHOLE FOODS MKT,82.34",
  "09/05/2026,SHELL OIL,40.00",
  "09/08/2026,DELTA AIR LINES,345.10",
  "09/10/2026,PAYMENT THANK YOU,-500.00",
].join("\n");

// The central (reimbursement) account: one deposit naming the building.
const CENTRAL_CSV = ["Date,Description,Amount", `09/20/2026,ACH DEPOSIT ${BUILDING} REIMB,100.00`].join(
  "\n",
);

// One page for the whole run, so the unlocked session carries between tests.
let page: Page;
test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
});
test.afterAll(async () => {
  await page.close();
});

async function api<T>(method: string, path: string, data?: unknown): Promise<T> {
  const res = await page.request.fetch(path, { method, data });
  expect(res.ok(), `${method} ${path} → ${res.status()} ${await res.text()}`).toBeTruthy();
  return (await res.json()) as T;
}

function nav(name: string) {
  return page.getByRole("navigation", { name: "Primary" }).getByRole("button", { name, exact: true });
}

// The Import tab's two kinds of statement (UI overhaul 2026-10-08).
async function openImport(kind: "cards" | "bank") {
  await nav("Import").click();
  const label = kind === "bank" ? /Reimbursement bank statement/ : /Credit-card statements/;
  await page.getByRole("tab", { name: label }).click();
}

async function dropFile(name: string, csv: string) {
  await page
    .locator('input[type="file"]')
    .setInputFiles({ name, mimeType: "text/csv", buffer: Buffer.from(csv) });
}

test("first launch: create the encrypted database and finish setup", async () => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Set a passphrase" })).toBeVisible();
  const pw = page.locator('input[type="password"]');
  await pw.nth(0).fill(PASSPHRASE);
  await pw.nth(1).fill(PASSPHRASE);
  await page.getByRole("button", { name: "Create database" }).click();

  // Setup wizard: keep the defaults, add one building.
  await page.getByRole("button", { name: "Next" }).click(); // → Buildings
  await page.getByPlaceholder("Building name (e.g. Building 1)").fill(BUILDING);
  while (await page.getByRole("button", { name: "Next" }).isVisible()) {
    await page.getByRole("button", { name: "Next" }).click();
  }
  await page.getByRole("button", { name: "Finish setup" }).click();
  await expect(nav("Workspace")).toBeVisible();
});

test("card import: reversed signs are flagged, then fixed with the amount style", async () => {
  // Count every charge from January, so the September statement lands in the tally.
  await api("PUT", "/api/setup/reconciliation-start-date", {
    reconciliation_start_date: "2026-01-01",
  });
  await api("POST", "/api/accounts", {
    display_name: "Positive-charge card",
    bank: "generic",
    last4: "4242",
  });

  await nav("Import").click();
  await dropFile("card.csv", CARD_CSV);
  const form = page.locator(".mapping");
  await expect(form).toBeVisible();

  // The suggested style is "money out is negative", so these charges would
  // import as money IN — the preview warns.
  await expect(form.locator(".sign-warning")).toContainText("4 of 5 rows are money IN");

  await form.getByLabel(/Amount style/).selectOption("positive_out");
  await expect(form.locator(".sign-warning")).toHaveCount(0);
  await expect(form.locator(".live-preview")).toContainText("-$82.34");

  await form.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.locator(".result-toast")).toContainText("Imported 5 new rows");
});

test("issuer template: a Citi download is recognised; a mis-mapping is flagged and fixed in one click", async () => {
  const CITI_CSV = [
    "Status,Date,Description,Debit,Credit",
    "Cleared,09/12/2026,HOME DEPOT #4410,120.00,",
    "Cleared,09/20/2026,ONLINE PAYMENT THANK YOU,,-500.00",
  ].join("\n");

  // Add the card right on the Import tab, choosing its issuer; it's selected at once.
  // (Step away first: the previous test left the tab on its import result.)
  await nav("Workspace").click();
  await openImport("cards");
  await page.getByRole("button", { name: "+ New card" }).click();
  const newCard = page.locator(".new-card");
  await newCard.getByLabel("Card name").fill("Citi card");
  await newCard.getByLabel("Issuer").selectOption({ label: "Citi" });
  await newCard.getByLabel("Last 4 (optional)").fill("7731");
  await newCard.getByRole("button", { name: "Add card" }).click();
  await expect(newCard).toHaveCount(0); // form closes once the card exists
  const picker = page.locator(".import-account select");
  await expect(picker.locator("option:checked")).toHaveText("Citi card (Citi ••7731)");
  await dropFile("citi.csv", CITI_CSV);
  const form = page.locator(".mapping");
  // Recognised from its headers → Citi's Debit/Credit layout, nothing to warn about.
  await expect(form.getByLabel(/Amount style/)).toHaveValue("debit_credit");
  await expect(form.locator(".live-preview")).toContainText("-$120.00");
  await expect(form.locator(".sign-warning")).toHaveCount(0);

  // Mis-map it as one amount column → "looks like a Citi download", with the fix.
  await form.getByLabel(/Amount style/).selectOption("positive_out");
  await form.getByRole("combobox", { name: "Amount *", exact: true }).selectOption("Debit");
  await expect(form.locator(".sign-warning").first()).toContainText("looks like a Citi download");
  await form.getByRole("button", { name: "Use the Citi layout" }).click();
  await expect(form.getByLabel(/Amount style/)).toHaveValue("debit_credit");
  await expect(form.locator(".sign-warning")).toHaveCount(0);
  await expect(form.locator(".live-preview")).toContainText("$500.00");

  await form.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.locator(".result-toast")).toContainText("Imported 2 new rows");
});

test("workspace grid shows the imported charges as money out", async () => {
  await nav("Workspace").click();
  const grid = page.locator(".ag-root");
  await expect(grid.getByText("WHOLE FOODS MKT").first()).toBeVisible();
  await expect(grid.getByText("-$82.34").first()).toBeVisible();
  await expect(grid.getByText("$500.00").first()).toBeVisible(); // the payment, money in
});

test("dashboard: the building's running tally sums its charges", async () => {
  // Tag two charges to the building (the grid edit path, via its API).
  const ccs = await api<{ id: number; name: string }[]>("GET", "/api/cost-centers");
  const building = ccs.find((c) => c.name === BUILDING);
  expect(building, "building created by the setup wizard").toBeTruthy();
  const list = await api<{ rows: { id: number; description_raw: string }[] }>(
    "GET",
    "/api/transactions?flag=all",
  );
  for (const desc of ["WHOLE FOODS MKT", "DELTA AIR LINES"]) {
    const t = list.rows.find((r) => r.description_raw === desc);
    expect(t, desc).toBeTruthy();
    await api("PATCH", `/api/transactions/${t!.id}`, { cost_center_id: building!.id });
  }

  await nav("Dashboards").click();
  await page.locator(".dash-list").getByText(BUILDING).click();
  await expect(page.locator(".dash-tally")).toHaveText("Owed to family $427.44"); // 82.34 + 345.10

  // Balance over time: sweep the mouse across the chart to a jump (a day with
  // charges), click it, and the Activity table narrows to that day.
  const chart = page.locator(".balance-chart svg");
  const box = (await chart.boundingBox())!;
  let found = false;
  for (let px = box.x + 2; px < box.x + box.width && !found; px += 3) {
    await page.mouse.move(px, box.y + box.height / 2);
    found = (await page.locator(".bc-readout").textContent())?.includes("click") ?? false;
  }
  expect(found, "a clickable jump on the chart").toBeTruthy();
  await page.mouse.down();
  await page.mouse.up();
  const chip = page.locator(".dash-activity-toolbar .dock-entity-chip");
  await expect(chip).toContainText("2026-09-0");
  await expect(page.locator("tr.focus-row")).toHaveCount(1);
  await chip.click(); // clear → the whole window again
  await expect(page.locator("tr.focus-row")).toHaveCount(0);
});

test("reconcile: a named deposit is attributed and a run reports the balance", async () => {
  await api("POST", "/api/accounts/central", { display_name: "Family Reimbursement" });

  // The bank statement is imported on the Import tab (its own mode), not on Reconcile.
  await openImport("bank");
  await dropFile("central.csv", CENTRAL_CSV);
  const form = page.locator(".mapping");
  await expect(form).toBeVisible();
  await form.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.locator(".result-toast")).toContainText("Imported 1 new row");

  await nav("Reconcile").click();
  const runForm = page.locator(".recon-runform");
  await runForm.getByRole("button", { name: "Custom" }).click();
  await runForm.getByLabel("From").fill("2026-09-01");
  await runForm.getByLabel("To").fill("2026-09-30");
  await runForm.getByRole("button", { name: "Run reconciliation" }).click();

  // The statements don't cover all of September, so the coverage gate asks first.
  await expect(page.locator(".recon-coverage-gate")).toBeVisible();
  await page.getByRole("button", { name: "Run anyway" }).click();

  // $427.44 charged − $100.00 reimbursed = $327.44 still owed by the building.
  const report = page.locator(".recon-report");
  await expect(report).toContainText(BUILDING);
  await expect(report).toContainText("Owed to family $327.44");

  // Write off part of it in the in-app dialog, then undo from the building's details.
  await report.locator("tr", { hasText: BUILDING }).getByRole("button", { name: "Write off" }).click();
  const dialog = page.getByRole("dialog", { name: /Write off for/ });
  await dialog.getByLabel("Amount ($)").fill("27.44");
  await dialog.getByLabel("Reason (optional)").fill("e2e");
  await dialog.getByRole("button", { name: "Write off $27.44" }).click();
  await expect(report.locator("tr", { hasText: BUILDING })).toContainText("Owed to family $300.00");

  await report.locator("tr", { hasText: BUILDING }).getByRole("button", { name: "Details" }).click();
  const side = page.getByRole("dialog", { name: BUILDING });
  await side.getByRole("button", { name: "Undo" }).click();
  await page.getByRole("dialog", { name: "Undo this write-off?" }).getByRole("button", { name: "Undo write-off" }).click();
  await expect(side).toContainText("Owed to family $327.44");
  await page.keyboard.press("Escape");
  await expect(report.locator("tr", { hasText: BUILDING })).toContainText("Owed to family $327.44");
});

test("a remembered layout can be undone and re-mapped", async () => {
  // Re-upload the card file: its layout is remembered, so it imports straight
  // away (all 5 rows are duplicates now) — no mapping form.
  await nav("Import").click();
  await dropFile("card.csv", CARD_CSV);
  await expect(page.locator(".result-toast")).toContainText("Imported 0 new rows; 5 skipped");

  // "Undo & re-map" reopens the form with the remembered mapping, amount style included.
  await page.getByRole("button", { name: "Undo & re-map" }).click();
  // Confirmed in the in-app dialog (no browser popups any more).
  await page.getByRole("dialog", { name: "Undo & re-map?" }).getByRole("button", { name: "Undo & re-map" }).click();
  const form = page.locator(".mapping");
  await expect(form).toContainText("Fix the mapping for this layout");
  await expect(form.getByLabel(/Amount style/)).toHaveValue("positive_out");
});

test("reimbursement account: card payments + interest tagged out of totals, with a rule", async () => {
  // The account's full activity: two card payments out and some interest in.
  const OTHER_CSV = [
    "Date,Description,Amount",
    "09/24/2026,CITI AUTOPAY DES:PAYMENT ID:XXXX1111,-1500.00",
    "09/25/2026,CITI AUTOPAY DES:PAYMENT ID:XXXX2222,-900.00",
    "09/26/2026,Interest Earned,0.63",
  ].join("\n");
  type Summary = { name: string; headline_cents: number };
  const before = await api<Summary[]>("GET", "/api/dashboards");

  await openImport("bank");
  await dropFile("central-other.csv", OTHER_CSV); // remembered layout → imports straight away
  await expect(page.locator(".result-toast").first()).toContainText("Imported 3 new rows");
  await nav("Reconcile").click();

  // Money out: tag one card payment as a Transfer with a rule → the other follows.
  const out = page.locator(".panel", { has: page.getByRole("heading", { name: "Money out to review" }) });
  await expect(out.locator("tbody tr")).toHaveCount(2);
  await out.getByRole("button", { name: "Tag…" }).first().click();
  const editor = out.locator(".central-tag-editor");
  await expect(editor.getByLabel("Category")).toHaveValue(/\d+/);
  await expect(editor.locator("option:checked").first()).toHaveText("Transfer (left out of totals)");
  await expect(editor.getByLabel("Rule pattern")).toHaveValue("CITI AUTOPAY");
  await expect(editor).toContainText("matches 2 rows on this account");
  await editor.getByRole("button", { name: "Tag + make rule" }).click();
  await expect(out).toContainText("Nothing to review");

  // Interest: "Not a reimbursement…" → Interest, no rule.
  const deposits = page.locator(".panel", { has: page.getByRole("heading", { name: "Deposits to attribute" }) });
  const interestRow = deposits.locator("tr", { hasText: "Interest Earned" });
  await interestRow.getByRole("button", { name: "Not a reimbursement…" }).click();
  const tagger = deposits.locator(".central-tag-editor");
  await expect(tagger.locator("option:checked").first()).toHaveText("Interest (left out of totals)");
  await tagger.getByText("Make a rule").click(); // untick
  await tagger.getByRole("button", { name: "Tag", exact: true }).click();
  await expect(deposits.locator("tr", { hasText: "Interest Earned" })).toHaveCount(0);

  // None of it counts: every person's spend and building balance is unchanged.
  const after = await api<Summary[]>("GET", "/api/dashboards");
  expect(after.map((e) => [e.name, e.headline_cents])).toEqual(
    before.map((e) => [e.name, e.headline_cents]),
  );

  // A rule written in the Rules tab can be limited to the reimbursement account
  // too (only rules that name it apply there).
  await page.getByRole("navigation", { name: "Setup" }).getByRole("button", { name: "Rules", exact: true }).click();
  await page.getByRole("button", { name: "+ New rule" }).click();
  await page.getByRole("button", { name: /One-off rule/ }).click();
  const accountPick = page.locator(".rf-accounts label", { hasText: "(reimbursement account)" });
  await expect(accountPick).toContainText("Family Reimbursement");
  await page.getByRole("button", { name: "Cancel" }).first().click();
});

test("fix mapping after import: wrong signs corrected in place, hand-set tags kept", async () => {
  // A second card imported with the WRONG amount style (charges land as money in).
  const card = await api<{ id: number }>("POST", "/api/accounts", {
    display_name: "Wrong-sign card",
    bank: "generic",
  });
  await api("POST", `/api/accounts/${card.id}/imports`, {
    filename: "wrong.csv",
    content: CARD_CSV,
    mapping: {
      transaction_date: "Date",
      description: ["Description"],
      amount: "Amount",
      amount_style: "signed",
    },
    save_mapping: true,
  });
  // Tag one of its charges to the building by hand before noticing the mistake.
  type Row = { id: number; description_raw: string; amount_cents: number; cost_center_name?: string };
  const ccs = await api<{ id: number; name: string }[]>("GET", "/api/cost-centers");
  const building = ccs.find((c) => c.name === BUILDING)!;
  const before = await api<{ rows: Row[] }>("GET", "/api/transactions?flag=all");
  const delta = before.rows.find((r) => r.description_raw === "DELTA AIR LINES" && r.amount_cents > 0);
  expect(delta, "the wrongly-signed Delta charge").toBeTruthy();
  await api("PATCH", `/api/transactions/${delta!.id}`, { cost_center_id: building.id });

  // Accounts → Fix mapping on that card.
  await page.getByRole("navigation", { name: "Setup" }).getByRole("button", { name: "Accounts", exact: true }).click();
  await page.getByRole("row", { name: /Wrong-sign card/ }).getByRole("button", { name: "Fix mapping" }).click();
  const panel = page.locator(".remap-panel");
  await expect(panel.locator(".sign-warning")).toContainText("4 of 5 rows are money IN");

  await panel.getByLabel(/Amount style/).selectOption("positive_out");
  await panel.getByRole("button", { name: "Review changes" }).click();
  const summary = panel.locator(".remap-summary");
  await expect(summary).toContainText("of 5 existing rows will change");
  await expect(summary).toContainText("switch money in ↔ money out");
  await expect(summary).toContainText("tags you set by hand");

  await panel.getByRole("button", { name: "Apply to 5 rows" }).click();
  await expect(panel.locator(".result-toast")).toContainText("Mapping fixed. 5 rows updated");

  // Same row, now money out, still tagged to the building.
  const after = await api<Row & { cost_center_id: number }>("GET", `/api/transactions/${delta!.id}`);
  expect(after.amount_cents).toBe(-34510);
  expect(after.cost_center_id).toBe(building.id);
});
