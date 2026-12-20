import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { PwaProvider } from "./pwa";
import { StudioStateProvider } from "./context/StudioStateContext";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <PwaProvider>
      <StudioStateProvider>
        <App />
      </StudioStateProvider>
    </PwaProvider>
  </StrictMode>
);
