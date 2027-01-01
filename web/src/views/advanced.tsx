import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Activity } from "@/views/activity"
import { Debugger } from "@/views/debugger"
import { Evaluation } from "@/views/evaluation"
import { Tuning } from "@/views/tuning"

const TABS = { debugger: "Debugger", evaluation: "Evaluation", tuning: "Tuning", activity: "Activity" }

export function Advanced({ tab, id }: { tab: string; id?: string }) {
  const at = tab in TABS ? tab : "debugger"
  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6">
      <div className="mb-6 overflow-x-auto">
        <Tabs value={at} onValueChange={(v) => { location.hash = `advanced/${v}` }}><TabsList>{Object.entries(TABS).map(([k, t]) => <TabsTrigger key={k} value={k}>{t}</TabsTrigger>)}</TabsList></Tabs>
      </div>
      {at === "debugger" && <Debugger id={id} />}
      {at === "evaluation" && <Evaluation id={id} />}
      {at === "tuning" && <Tuning />}
      {at === "activity" && <Activity id={id} />}
    </div>
  )
}
