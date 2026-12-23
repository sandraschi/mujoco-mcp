import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";
import { API_BASE, withBase } from "./lib/api";

if (API_BASE) window.fetch = withBase(window.fetch.bind(window), API_BASE);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
