import { AlertCircleIcon } from "lucide-react"
import { useState, type ReactNode } from "react"
import { toast } from "sonner"
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"

export function Pick({ items, value, onChange, label, className, id, size }: { items: [string, string][]; value: string; onChange: (v: string) => void; label?: string; className?: string; id?: string; size?: "sm" }) {
  return (
    <Select items={items.map(([value, label]) => ({ value, label }))} value={value} onValueChange={(v) => onChange(String(v ?? ""))}>
      <SelectTrigger aria-label={label} className={className} id={id} size={size}><SelectValue /></SelectTrigger>
      <SelectContent>{items.map(([v, t]) => <SelectItem key={v} value={v}>{t}</SelectItem>)}</SelectContent>
    </Select>
  )
}

export function Problem({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertCircleIcon />
      <AlertTitle>This did not work</AlertTitle>
      <AlertDescription>{text}</AlertDescription>
      {retry && <AlertAction><Button size="sm" variant="outline" onClick={retry}>Try again</Button></AlertAction>}
    </Alert>
  )
}

export const Loading = ({ rows = 3 }: { rows?: number }) => (
  <div className="space-y-3" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <Skeleton key={i} className="h-14 w-full" />)}</div>
)

/** A button that shows a spinner while its action runs and reports failures. */
export function Act({ run, children, ...p }: Omit<React.ComponentProps<typeof Button>, "onClick"> & { run: () => Promise<unknown> | void; children: ReactNode }) {
  const [busy, setBusy] = useState(false)
  return (
    <Button {...p} disabled={busy || p.disabled} onClick={async () => { setBusy(true); try { await run() } catch (e) { toast.error((e as Error).message) } setBusy(false) }}>
      {busy && <Spinner />}{children}
    </Button>
  )
}

export function Confirm({ title, text, action, run, children, ...p }: Omit<React.ComponentProps<typeof Button>, "onClick"> & { title: string; text: string; action: string; run: () => Promise<unknown>; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogTrigger render={<Button variant="ghost" size="sm" {...p} />}>{children}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader><AlertDialogTitle>{title}</AlertDialogTitle><AlertDialogDescription>{text}</AlertDialogDescription></AlertDialogHeader>
        <AlertDialogFooter><AlertDialogCancel>Cancel</AlertDialogCancel><Act variant="destructive" run={async () => { await run(); setOpen(false) }}>{action}</Act></AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export const Page = ({ title, text, actions, children, wide }: { title: string; text?: string; actions?: ReactNode; children: ReactNode; wide?: boolean }) => (
  <div className={`mx-auto w-full px-4 py-8 sm:px-6 ${wide ? "max-w-6xl" : "max-w-3xl"}`}>
    <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div><h1 className="text-xl font-semibold tracking-tight text-balance">{title}</h1>{text && <p className="mt-1 max-w-prose text-sm text-muted-foreground">{text}</p>}</div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
    {children}
  </div>
)
