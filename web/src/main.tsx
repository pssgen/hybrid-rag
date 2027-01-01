import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import App from "./App"
import "./index.css"

// Follow the system theme.
const dark = matchMedia("(prefers-color-scheme: dark)")
const apply = () => document.documentElement.classList.toggle("dark", dark.matches)
dark.addEventListener("change", apply)
apply()

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>)
