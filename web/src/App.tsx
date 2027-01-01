import { FileTextIcon, MessageSquareIcon, SlidersHorizontalIcon, SparklesIcon } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Toaster } from "@/components/ui/sonner"
import { api, useLoad, useRoute, type Any } from "@/lib/api"
import { Advanced } from "@/views/advanced"
import { Agents } from "@/views/agents"
import { Ask } from "@/views/ask"
import { DocumentDetail, Documents } from "@/views/documents"
import { Model } from "@/views/model"

const NAV = [["ask", "Ask", MessageSquareIcon], ["documents", "Documents", FileTextIcon], ["model", "Model", SparklesIcon], ["advanced", "Advanced", SlidersHorizontalIcon]] as const

export default function App() {
  const [view = "", arg, arg2] = useRoute()
  const at = view === "agents" || NAV.some(([k]) => k === view) ? view : "ask"
  const chat = useChat()
  const model = useLoad("/model", [at])
  useEffect(() => { document.title = `${NAV.find(([k]) => k === at)?.[1] ?? "Agents"} - Hybrid RAG` }, [at])
  return (
    <div className="flex min-h-dvh flex-col bg-background text-foreground">
      <header className="sticky top-0 z-20 border-b bg-background">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-1 px-2 sm:px-6">
          <a href="#ask" className="mr-3 hidden rounded px-1 font-semibold tracking-tight outline-none focus-visible:ring-2 focus-visible:ring-ring sm:block">Hybrid RAG</a>
          <nav className="flex flex-1 items-center gap-1" aria-label="Main">
            {NAV.map(([k, label, Icon], i) => (
              <Button key={k} variant={at === k ? "secondary" : "ghost"} className={`h-10 flex-1 sm:h-8 sm:flex-none ${i === 2 ? "sm:ml-auto" : ""}`} nativeButton={false} render={<a href={"#" + k} aria-current={at === k ? "page" : undefined} />}>
                <Icon className="hidden sm:block" />{label}
              </Button>
            ))}
          </nav>
        </div>
      </header>
      <main className="flex flex-1 flex-col">
        {at === "ask" && <Ask chat={chat} model={model.data} />}
        {at === "agents" && <Agents use={(id) => { chat.setAgent(id); location.hash = "ask" }} />}
        {at === "documents" && (arg ? <DocumentDetail id={arg} /> : <Documents />)}
        {at === "model" && <Model onSaved={model.reload} />}
        {at === "advanced" && <Advanced tab={arg || "debugger"} id={arg2} />}
      </main>
      <Toaster position="top-center" />
    </div>
  )
}

/** The current chat. It is stored on the server; the browser only remembers which one it is. */
function useChat() {
  const [id, setId] = useState(() => localStorage.getItem("chat") ?? crypto.randomUUID())
  const [agent, setAgentState] = useState(() => localStorage.getItem("agent") ?? "default")
  const [turns, setTurns] = useState<Any[]>([])
  useEffect(() => {
    localStorage.setItem("chat", id)
    let stop = false
    api(`/chats/${id}`).then((c) => { if (!stop && c.turns.length) { setTurns((now) => (now.length ? now : c.turns.map((t: Any, i: number) => ({ id: i, ...t })))); setAgentState(c.agent) } }).catch(() => { /* the page itself reports an unreachable app */ })
    return () => { stop = true }
  }, [id])
  const setAgent = useCallback((a: string) => { localStorage.setItem("agent", a); setAgentState(a) }, [])
  const restart = useCallback(() => { void api(`/chats/${id}`, { method: "DELETE" }).catch(() => {}); setTurns([]); setId(crypto.randomUUID()) }, [id])
  return { id, agent, setAgent, turns, setTurns, restart }
}
export type Chat = ReturnType<typeof useChat>

export const loadSamples = () => api("/sample", { json: {} })
