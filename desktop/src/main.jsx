import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles.css";

createRoot(document.getElementById("root")).render(<App />);

// Touch feedback in the spirit of ColorOS: a soft ripple grows from the exact point pressed.
const RIPPLE = ".btn,.nav,.chip,.row,.tl-row,.check,.schema button";
document.addEventListener("pointerdown", (e) => {
  const el = e.target.closest(RIPPLE);
  if (!el || el.disabled || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const r = el.getBoundingClientRect();
  const d = Math.max(r.width, r.height) * 2.2;
  const span = document.createElement("span");
  span.className = "ripple";
  span.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
  el.appendChild(span);
  span.addEventListener("animationend", () => span.remove());
});
