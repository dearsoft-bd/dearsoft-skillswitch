import React from "react";
import { createRoot } from "react-dom/client";
import { Login } from "./pages/Login";
import { AppsMatrix } from "./pages/AppsMatrix";

const API = "http://127.0.0.1:8765";

function App() {
  const [token, setToken] = React.useState<string | null>(null);
  if (!token) return <Login onLogin={(t) => setToken(t)} api={API} />;
  return <AppsMatrix api={API} token={token} />;
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);