import React from "react";
import ReactDOM from "react-dom/client";
import { AllCommunityModule, ModuleRegistry } from "ag-grid-community";
import { App } from "./App";
import "./styles.css";

// AG Grid v33+ requires explicit module registration. The Community bundle
// covers everything the grid uses (cell editing, filters, selection, sorting).
ModuleRegistry.registerModules([AllCommunityModule]);

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
