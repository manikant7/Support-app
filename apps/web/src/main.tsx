import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { makeApp } from "./app";
import "./i18n";
import "./styles.css";
import { applyTheme, getTheme } from "./theme";

applyTheme(getTheme());

createRoot(document.getElementById("root")!).render(<StrictMode>{makeApp()}</StrictMode>);
