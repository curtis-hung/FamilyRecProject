// Slice 1A.2 setup wizard. Multi-step form: family members → buildings →
// starter categories review → reconciliation start date → commit.
//
// The starter categories list is shown read-only-by-default; if the operator
// wants to rename / disable / add, they do that from Settings → Categories
// after setup completes. This keeps the wizard focused.

import { useEffect, useState } from "react";
import { api, type Category, type CostCenter } from "../api";

interface Props {
  onComplete: () => void;
}

type Step = "people" | "buildings" | "categories" | "dates" | "review";

const STEPS: { key: Step; title: string }[] = [
  { key: "people", title: "Family members" },
  { key: "buildings", title: "Buildings" },
  { key: "categories", title: "Categories" },
  { key: "dates", title: "Reconciliation start" },
  { key: "review", title: "Review" },
];

export function SetupWizard({ onComplete }: Props) {
  const [step, setStep] = useState<Step>("people");
  const [people, setPeople] = useState<string[]>([]);
  const [buildings, setBuildings] = useState<{ name: string; notes: string }[]>([
    { name: "", notes: "" },
  ]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [reconciliationStartDate, setReconciliationStartDate] = useState(() => {
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1).toISOString().slice(0, 10);
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api.listCostCenters({ only_active: true }).then((rows: CostCenter[]) => {
      setPeople(rows.filter((c) => c.kind === "personal").map((c) => c.name));
    });
    api.listCategories({ only_active: true }).then(setCategories);
  }, []);

  const stepIdx = STEPS.findIndex((s) => s.key === step);

  function goNext() {
    setError(null);
    if (step === "people") setStep("buildings");
    else if (step === "buildings") setStep("categories");
    else if (step === "categories") setStep("dates");
    else if (step === "dates") setStep("review");
  }
  function goPrev() {
    setError(null);
    if (step === "review") setStep("dates");
    else if (step === "dates") setStep("categories");
    else if (step === "categories") setStep("buildings");
    else if (step === "buildings") setStep("people");
  }

  async function handleSubmit() {
    setError(null);
    const cleanBuildings = buildings
      .filter((b) => b.name.trim().length > 0)
      .map((b) => ({ name: b.name.trim(), notes: b.notes.trim() || undefined }));

    setSubmitting(true);
    try {
      await api.commitSetup({
        people: people.map((n) => ({ name: n })),
        buildings: cleanBuildings,
        reconciliation_start_date: reconciliationStartDate,
      });
      onComplete();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="wizard">
      <div className="wizard-card">
        <header className="wizard-header">
          <h1>Set up your workspace</h1>
          <ol className="wizard-steps">
            {STEPS.map((s, i) => (
              <li
                key={s.key}
                className={i === stepIdx ? "current" : i < stepIdx ? "done" : "future"}
              >
                <span className="num">{i + 1}</span> {s.title}
              </li>
            ))}
          </ol>
        </header>

        <main className="wizard-body">
          {step === "people" && (
            <PeopleStep people={people} setPeople={setPeople} />
          )}
          {step === "buildings" && (
            <BuildingsStep buildings={buildings} setBuildings={setBuildings} />
          )}
          {step === "categories" && (
            <CategoriesStep categories={categories} />
          )}
          {step === "dates" && (
            <DatesStep
              value={reconciliationStartDate}
              onChange={setReconciliationStartDate}
            />
          )}
          {step === "review" && (
            <ReviewStep
              people={people}
              buildings={buildings.filter((b) => b.name.trim().length > 0)}
              categories={categories}
              reconciliationStartDate={reconciliationStartDate}
            />
          )}
        </main>

        {error && <div className="wizard-error">{error}</div>}

        <footer className="wizard-footer">
          <button
            className="ghost"
            disabled={stepIdx === 0 || submitting}
            onClick={goPrev}
          >
            Back
          </button>
          {step !== "review" ? (
            <button onClick={goNext}>Next</button>
          ) : (
            <button onClick={handleSubmit} disabled={submitting}>
              {submitting ? "Saving…" : "Finish setup"}
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}

// ─── Step components ─────────────────────────────────────────────────────────

function PeopleStep({
  people,
  setPeople,
}: {
  people: string[];
  setPeople: (p: string[]) => void;
}) {
  function update(idx: number, value: string) {
    const next = [...people];
    next[idx] = value;
    setPeople(next);
  }
  function add() {
    setPeople([...people, ""]);
  }
  function remove(idx: number) {
    setPeople(people.filter((_, i) => i !== idx));
  }
  return (
    <div className="step">
      <p className="step-help">
        Pre-filled with the defaults from the architecture (Francis, Peggy, Curtis, Jarett, Joint).
        Adjust if needed; you can also rename or add people later from Settings.
      </p>
      <ul className="rowlist">
        {people.map((name, i) => (
          <li key={i}>
            <input value={name} onChange={(e) => update(i, e.target.value)} />
            <button className="ghost" onClick={() => remove(i)} aria-label="remove">
              ×
            </button>
          </li>
        ))}
      </ul>
      <button className="ghost add" onClick={add}>
        + Add person
      </button>
    </div>
  );
}

function BuildingsStep({
  buildings,
  setBuildings,
}: {
  buildings: { name: string; notes: string }[];
  setBuildings: (b: { name: string; notes: string }[]) => void;
}) {
  function update(idx: number, field: "name" | "notes", value: string) {
    const next = buildings.map((b, i) => (i === idx ? { ...b, [field]: value } : b));
    setBuildings(next);
  }
  function add() {
    setBuildings([...buildings, { name: "", notes: "" }]);
  }
  function remove(idx: number) {
    setBuildings(buildings.filter((_, i) => i !== idx));
  }
  return (
    <div className="step">
      <p className="step-help">
        One row per building (a business cost center). Notes are optional — useful for things
        like "SF property, manager: Jane".
      </p>
      <ul className="rowlist">
        {buildings.map((b, i) => (
          <li key={i} className="building-row">
            <input
              placeholder="Building name (e.g. Building 1)"
              value={b.name}
              onChange={(e) => update(i, "name", e.target.value)}
            />
            <input
              placeholder="Notes (optional)"
              value={b.notes}
              onChange={(e) => update(i, "notes", e.target.value)}
            />
            <button className="ghost" onClick={() => remove(i)} aria-label="remove">
              ×
            </button>
          </li>
        ))}
      </ul>
      <button className="ghost add" onClick={add}>
        + Add building
      </button>
    </div>
  );
}

function CategoriesStep({ categories }: { categories: Category[] }) {
  return (
    <div className="step">
      <p className="step-help">
        These are your starter categories. They&rsquo;re already in the database — the upcoming
        grid will use them on day one. You can rename / disable / add categories later from
        Settings → Categories.
      </p>
      <ul className="chiplist">
        {categories.map((c) => (
          <li key={c.id}>{c.name}</li>
        ))}
      </ul>
    </div>
  );
}

function DatesStep({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="step">
      <p className="step-help">
        The <strong>reconciliation start date</strong> separates historical data (visible in
        trend dashboards) from current data (counted in per-entity running tallies). Set it to
        whatever date you want to start "actively reconciling" from — typically the start of a
        recent month.
      </p>
      <label className="dates">
        <span>Reconciliation start date</span>
        <input type="date" value={value} onChange={(e) => onChange(e.target.value)} />
      </label>
    </div>
  );
}

function ReviewStep({
  people,
  buildings,
  categories,
  reconciliationStartDate,
}: {
  people: string[];
  buildings: { name: string; notes: string }[];
  categories: Category[];
  reconciliationStartDate: string;
}) {
  return (
    <div className="step">
      <p className="step-help">
        Confirm before committing. After this, the workspace opens.
      </p>
      <dl className="review">
        <dt>People</dt>
        <dd>{people.join(", ") || "—"}</dd>
        <dt>Buildings</dt>
        <dd>
          {buildings.length === 0
            ? "—"
            : buildings.map((b) => b.name).join(", ")}
        </dd>
        <dt>Categories</dt>
        <dd>{categories.map((c) => c.name).join(", ")}</dd>
        <dt>Reconciliation start date</dt>
        <dd>{reconciliationStartDate}</dd>
      </dl>
    </div>
  );
}
