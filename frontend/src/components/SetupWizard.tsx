// Setup wizard (slice 1A.2, extended in 1A.8). Multi-step form:
// family members → buildings → home locations → category overrides →
// starter categories review → reconciliation start date → commit.
//
// Home locations and overrides seed geography rules (slice 1A.8 / §3.3): each
// person's home place attributes charges there to them (priority 1), and an
// override like "NYC + Travel → Joint" wins for that category (priority 2).
// The starter categories list is shown read-only; full CRUD lives in the Categories tab.

import { useEffect, useState } from "react";
import { api, type Category, type CostCenter } from "../api";

interface Props {
  onComplete: () => void;
}

// One editable person row: a name plus an optional home location whose accepted
// spellings ("variants") are entered one per line.
interface Person {
  name: string;
  city: string;
  state: string;
  variants: string;
}

interface Override {
  costCenterName: string;
  categoryName: string;
  city: string;
  state: string;
  variants: string;
}

type Step =
  | "people"
  | "buildings"
  | "locations"
  | "overrides"
  | "categories"
  | "dates"
  | "review";

const STEPS: { key: Step; title: string }[] = [
  { key: "people", title: "Family members" },
  { key: "buildings", title: "Buildings" },
  { key: "locations", title: "Home locations" },
  { key: "overrides", title: "Location overrides" },
  { key: "categories", title: "Categories" },
  { key: "dates", title: "Reconciliation start" },
  { key: "review", title: "Review" },
];

export function SetupWizard({ onComplete }: Props) {
  const [step, setStep] = useState<Step>("people");
  const [people, setPeople] = useState<Person[]>([]);
  const [buildings, setBuildings] = useState<{ name: string; notes: string }[]>([
    { name: "", notes: "" },
  ]);
  const [overrides, setOverrides] = useState<Override[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [reconciliationStartDate, setReconciliationStartDate] = useState(() => {
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1).toISOString().slice(0, 10);
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api.listCostCenters({ only_active: true }).then((rows: CostCenter[]) => {
      setPeople(
        rows
          .filter((c) => c.kind === "personal" && !c.is_sentinel)
          .map((c) => ({ name: c.name, city: "", state: "", variants: "" })),
      );
    });
    api.listCategories({ only_active: true }).then(setCategories);
  }, []);

  const stepIdx = STEPS.findIndex((s) => s.key === step);

  function goNext() {
    setError(null);
    if (stepIdx < STEPS.length - 1) setStep(STEPS[stepIdx + 1].key);
  }
  function goPrev() {
    setError(null);
    if (stepIdx > 0) setStep(STEPS[stepIdx - 1].key);
  }

  function variantList(raw: string): string[] {
    return raw
      .split("\n")
      .map((v) => v.trim())
      .filter(Boolean);
  }

  async function handleSubmit() {
    setError(null);
    const cleanBuildings = buildings
      .filter((b) => b.name.trim().length > 0)
      .map((b) => ({ name: b.name.trim(), notes: b.notes.trim() || undefined }));

    const cleanPeople = people
      .filter((p) => p.name.trim().length > 0)
      .map((p) => ({
        name: p.name.trim(),
        home_city: p.city.trim() || null,
        home_state: p.state.trim() || null,
        home_variants: variantList(p.variants),
      }));

    const cleanOverrides = overrides
      .filter(
        (o) =>
          o.costCenterName &&
          o.categoryName &&
          (o.city.trim() || o.state.trim() || variantList(o.variants).length > 0),
      )
      .map((o) => ({
        cost_center_name: o.costCenterName,
        category_name: o.categoryName,
        city: o.city.trim() || null,
        state: o.state.trim() || null,
        variants: variantList(o.variants),
      }));

    setSubmitting(true);
    try {
      await api.commitSetup({
        people: cleanPeople,
        buildings: cleanBuildings,
        reconciliation_start_date: reconciliationStartDate,
        geography_overrides: cleanOverrides,
      });
      onComplete();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }

  const costCenterNames = [
    ...people.filter((p) => p.name.trim()).map((p) => p.name.trim()),
    ...buildings.filter((b) => b.name.trim()).map((b) => b.name.trim()),
  ];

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
          {step === "people" && <PeopleStep people={people} setPeople={setPeople} />}
          {step === "buildings" && (
            <BuildingsStep buildings={buildings} setBuildings={setBuildings} />
          )}
          {step === "locations" && <LocationsStep people={people} setPeople={setPeople} />}
          {step === "overrides" && (
            <OverridesStep
              overrides={overrides}
              setOverrides={setOverrides}
              costCenterNames={costCenterNames}
              categories={categories}
            />
          )}
          {step === "categories" && <CategoriesStep categories={categories} />}
          {step === "dates" && (
            <DatesStep value={reconciliationStartDate} onChange={setReconciliationStartDate} />
          )}
          {step === "review" && (
            <ReviewStep
              people={people}
              buildings={buildings.filter((b) => b.name.trim().length > 0)}
              overrides={overrides.filter((o) => o.costCenterName && o.categoryName)}
              categories={categories}
              reconciliationStartDate={reconciliationStartDate}
            />
          )}
        </main>

        {error && <div className="wizard-error">{error}</div>}

        <footer className="wizard-footer">
          <button className="ghost" disabled={stepIdx === 0 || submitting} onClick={goPrev}>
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
  people: Person[];
  setPeople: (p: Person[]) => void;
}) {
  function update(idx: number, value: string) {
    setPeople(people.map((p, i) => (i === idx ? { ...p, name: value } : p)));
  }
  function add() {
    setPeople([...people, { name: "", city: "", state: "", variants: "" }]);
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
        {people.map((p, i) => (
          <li key={i}>
            <input value={p.name} onChange={(e) => update(i, e.target.value)} />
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

function LocationsStep({
  people,
  setPeople,
}: {
  people: Person[];
  setPeople: (p: Person[]) => void;
}) {
  function update(idx: number, field: "city" | "state" | "variants", value: string) {
    setPeople(people.map((p, i) => (i === idx ? { ...p, [field]: value } : p)));
  }
  return (
    <div className="step">
      <p className="step-help">
        Optional. Where each person lives, so a charge in that place can be attributed to them
        automatically (always yellow-flagged for your review). Add accepted spellings of the same
        place — one per line — because banks write a city many ways. Leave blank to skip.
      </p>
      <p className="step-help">
        <em>
          Example — Curtis lives in New York, NY; also accept: NYC, Brooklyn, Manhattan, Queens,
          Bronx.
        </em>
      </p>
      <div className="loc-list">
        {people
          .filter((p) => p.name.trim())
          .map((p) => {
            const idx = people.indexOf(p);
            return (
              <div key={idx} className="loc-row">
                <div className="loc-name">{p.name}</div>
                <div className="loc-fields">
                  <input
                    placeholder="City (e.g. New York)"
                    value={p.city}
                    onChange={(e) => update(idx, "city", e.target.value)}
                  />
                  <input
                    className="loc-state"
                    placeholder="State (e.g. NY)"
                    value={p.state}
                    onChange={(e) => update(idx, "state", e.target.value)}
                  />
                  <textarea
                    placeholder={"Also accept (one per line):\nNYC\nBrooklyn\nManhattan"}
                    value={p.variants}
                    rows={3}
                    onChange={(e) => update(idx, "variants", e.target.value)}
                  />
                </div>
              </div>
            );
          })}
      </div>
    </div>
  );
}

function OverridesStep({
  overrides,
  setOverrides,
  costCenterNames,
  categories,
}: {
  overrides: Override[];
  setOverrides: (o: Override[]) => void;
  costCenterNames: string[];
  categories: Category[];
}) {
  function update(idx: number, field: keyof Override, value: string) {
    setOverrides(overrides.map((o, i) => (i === idx ? { ...o, [field]: value } : o)));
  }
  function add() {
    setOverrides([
      ...overrides,
      { costCenterName: "", categoryName: "", city: "", state: "", variants: "" },
    ]);
  }
  function remove(idx: number) {
    setOverrides(overrides.filter((_, i) => i !== idx));
  }
  return (
    <div className="step">
      <p className="step-help">
        Optional, advanced. A category-specific exception to a home location — e.g. “anything in
        NYC tagged <strong>Travel</strong> belongs to <strong>Joint</strong> (the parents were
        visiting),” which overrides the plain “NYC → Curtis” rule. Skip if you're not sure.
      </p>
      {overrides.length === 0 && <p className="muted">No overrides. Add one only if you need it.</p>}
      <div className="loc-list">
        {overrides.map((o, i) => (
          <div key={i} className="override-row">
            <div className="rf-row">
              <label className="rf-field">
                <span>Attribute to</span>
                <select
                  value={o.costCenterName}
                  onChange={(e) => update(i, "costCenterName", e.target.value)}
                >
                  <option value="">— pick —</option>
                  {costCenterNames.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              <label className="rf-field">
                <span>When category is</span>
                <select
                  value={o.categoryName}
                  onChange={(e) => update(i, "categoryName", e.target.value)}
                >
                  <option value="">— pick —</option>
                  {categories
                    .filter((c) => !c.is_sentinel)
                    .map((c) => (
                      <option key={c.id} value={c.name}>
                        {c.name}
                      </option>
                    ))}
                </select>
              </label>
              <button className="ghost" onClick={() => remove(i)} aria-label="remove">
                ×
              </button>
            </div>
            <div className="rf-row">
              <input
                placeholder="City (e.g. New York)"
                value={o.city}
                onChange={(e) => update(i, "city", e.target.value)}
              />
              <input
                className="loc-state"
                placeholder="State (e.g. NY)"
                value={o.state}
                onChange={(e) => update(i, "state", e.target.value)}
              />
            </div>
            <textarea
              placeholder={"Also accept (one per line): NYC, Brooklyn…"}
              value={o.variants}
              rows={2}
              onChange={(e) => update(i, "variants", e.target.value)}
            />
          </div>
        ))}
      </div>
      <button className="ghost add" onClick={add}>
        + Add override
      </button>
    </div>
  );
}

function CategoriesStep({ categories }: { categories: Category[] }) {
  return (
    <div className="step">
      <p className="step-help">
        These are your starter categories. They&rsquo;re already in the database — the upcoming
        grid will use them on day one. You can rename / disable / add categories later in the
        Categories tab.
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
  overrides,
  categories,
  reconciliationStartDate,
}: {
  people: Person[];
  buildings: { name: string; notes: string }[];
  overrides: Override[];
  categories: Category[];
  reconciliationStartDate: string;
}) {
  const withHome = people.filter((p) => p.name.trim() && (p.city.trim() || p.state.trim()));
  return (
    <div className="step">
      <p className="step-help">Confirm before committing. After this, the workspace opens.</p>
      <dl className="review">
        <dt>People</dt>
        <dd>{people.map((p) => p.name).filter(Boolean).join(", ") || "—"}</dd>
        <dt>Buildings</dt>
        <dd>{buildings.length === 0 ? "—" : buildings.map((b) => b.name).join(", ")}</dd>
        <dt>Home locations</dt>
        <dd>
          {withHome.length === 0
            ? "—"
            : withHome
                .map((p) => `${p.name}: ${[p.city.trim(), p.state.trim()].filter(Boolean).join(", ")}`)
                .join("; ")}
        </dd>
        <dt>Location overrides</dt>
        <dd>
          {overrides.length === 0
            ? "—"
            : overrides
                .map((o) => `${[o.city.trim(), o.state.trim()].filter(Boolean).join(", ")} + ${o.categoryName} → ${o.costCenterName}`)
                .join("; ")}
        </dd>
        <dt>Categories</dt>
        <dd>{categories.map((c) => c.name).join(", ")}</dd>
        <dt>Reconciliation start date</dt>
        <dd>{reconciliationStartDate}</dd>
      </dl>
    </div>
  );
}
