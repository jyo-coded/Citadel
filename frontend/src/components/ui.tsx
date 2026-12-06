import { useEffect, useId, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AlertTriangle, Loader2, X } from "lucide-react";
import { ApiError } from "@/api";
import { STATUS_LABEL, shortSha } from "@/lib/format";

export const ICON = { size: 16, strokeWidth: 1.5 } as const;

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "secondary" | "ghost" | "danger" | "accent";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  icon?: ReactNode;
  block?: boolean;
};

export function Button({ variant = "default", size = "md", loading, icon, block, className = "", children, disabled, ...rest }: ButtonProps) {
  const classes = [
    "btn",
    variant !== "default" ? `btn-${variant}` : "",
    size === "sm" ? "btn-sm" : size === "lg" ? "btn-lg" : "",
    block ? "btn-block" : "",
    !children ? "btn-icon" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <button className={classes} disabled={disabled || loading} {...rest}>
      {loading ? <Loader2 {...ICON} className="spin" /> : icon}
      {children}
    </button>
  );
}

export function Field({ label, hint, error, children }: { label?: ReactNode; hint?: ReactNode; error?: string | null; children: ReactNode }) {
  return (
    <label className="field">
      {label ? <span className="label">{label}</span> : null}
      {children}
      {error ? <span className="error">{error}</span> : hint ? <span className="hint">{hint}</span> : null}
    </label>
  );
}

export function Input({ className = "", ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={`input ${className}`} {...rest} />;
}

export function Textarea({ className = "", ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={`textarea ${className}`} {...rest} />;
}

export function Select({ className = "", children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={`select ${className}`} {...rest}>
      {children}
    </select>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label?: ReactNode; disabled?: boolean }) {
  return (
    <label className="switch">
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      {label ? <span>{label}</span> : null}
    </label>
  );
}

export function Card({ children, className = "", pad }: { children: ReactNode; className?: string; pad?: boolean }) {
  return <section className={`card ${pad ? "card-pad" : ""} ${className}`}>{children}</section>;
}

export function CardHead({ title, meta, children }: { title: ReactNode; meta?: ReactNode; children?: ReactNode }) {
  return (
    <div className="card-head">
      <div className="row gap-12" style={{ minWidth: 0 }}>
        <h3>{title}</h3>
        {meta ? <span className="meta">{meta}</span> : null}
      </div>
      {children ? <div className="row">{children}</div> : null}
    </div>
  );
}

export function Stat({ label, value, delta, tone }: { label: string; value: ReactNode; delta?: ReactNode; tone?: "accent" | "warn" }) {
  return (
    <div className="card stat">
      <span className="label">{label}</span>
      <span className={`figure ${tone ?? ""}`}>{value}</span>
      {delta ? <span className="delta">{delta}</span> : null}
    </div>
  );
}

export function Badge({ tone, children }: { tone?: "ok" | "warn" | "danger" | "accent"; children: ReactNode }) {
  return <span className={`badge ${tone ?? ""}`}>{children}</span>;
}

export function Dot({ tone }: { tone?: "ok" | "warn" | "danger" | "accent" | "live" }) {
  return <span className={`dot ${tone ?? ""}`} aria-hidden />;
}

/** The signature: a team's physical desk number. */
export function Desk({ value }: { value: string | null | undefined }) {
  return value ? <span className="desk" title="Desk">{value}</span> : <span className="desk empty" title="No desk assigned">—</span>;
}

export function Sha({ value }: { value: string | null | undefined }) {
  return <span className="sha" title={value ?? undefined}>{shortSha(value)}</span>;
}

export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      {icon}
      <h3>{title}</h3>
      {children ? <div className="caption">{children}</div> : null}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="loading">
      <Loader2 {...ICON} className="spin" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorState({ error }: { error: unknown }) {
  const message = error instanceof ApiError ? error.message : "Something went wrong while loading this page.";
  return (
    <div className="notice danger">
      <AlertTriangle {...ICON} />
      <span>{message}</span>
    </div>
  );
}

export function Notice({ tone, icon, children }: { tone?: "warn" | "danger" | "accent"; icon?: ReactNode; children: ReactNode }) {
  return (
    <div className={`notice ${tone ?? ""}`}>
      {icon ?? <AlertTriangle {...ICON} />}
      <div className="grow">{children}</div>
    </div>
  );
}

export function Dialog({ open, onClose, title, sub, children, footer, wide }: { open: boolean; onClose: () => void; title: ReactNode; sub?: ReactNode; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`dialog ${wide ? "wide" : ""}`} role="dialog" aria-modal="true">
        <div className="dialog-head row between top">
          <div>
            <h2>{title}</h2>
            {sub ? <p className="sub">{sub}</p> : null}
          </div>
          <Button variant="ghost" size="sm" aria-label="Close" onClick={onClose} icon={<X {...ICON} />} />
        </div>
        <div className="dialog-body">{children}</div>
        {footer ? <div className="dialog-foot">{footer}</div> : null}
      </div>
    </div>
  );
}

export function Drawer({ open, onClose, title, actions, children }: { open: boolean; onClose: () => void; title: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true">
        <div className="drawer-head">
          <div className="grow row gap-12">{title}</div>
          {actions}
          <Button variant="ghost" size="sm" aria-label="Close" onClick={onClose} icon={<X {...ICON} />} />
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  );
}

/** A button that asks for confirmation (and optionally a reason) before acting. */
export function ConfirmButton({
  children,
  title,
  body,
  confirmLabel = "Confirm",
  onConfirm,
  variant = "secondary",
  size = "md",
  icon,
  reason,
  loading,
  disabled,
}: {
  children: ReactNode;
  title: string;
  body?: ReactNode;
  confirmLabel?: string;
  onConfirm: (reason: string) => unknown;
  variant?: ButtonProps["variant"];
  size?: ButtonProps["size"];
  icon?: ReactNode;
  reason?: { label: string; required?: boolean; placeholder?: string };
  loading?: boolean;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const id = useId();
  return (
    <>
      <Button variant={variant} size={size} icon={icon} onClick={() => setOpen(true)} disabled={disabled}>
        {children}
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={title}
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              variant={variant === "danger" ? "danger" : "primary"}
              loading={loading}
              disabled={reason?.required && text.trim().length < 5}
              onClick={async () => {
                await onConfirm(text.trim());
                setOpen(false);
                setText("");
              }}
            >
              {confirmLabel}
            </Button>
          </>
        }
      >
        {body ? <div className="secondary">{body}</div> : null}
        {reason ? (
          <Field label={reason.label} hint={reason.required ? "Recorded in the audit log" : undefined}>
            <Textarea id={id} value={text} placeholder={reason.placeholder} onChange={(e) => setText(e.target.value)} />
          </Field>
        ) : null}
      </Dialog>
    </>
  );
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: { value: T; label: ReactNode }[] }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.value} role="tab" aria-selected={t.value === value} className={`tab ${t.value === value ? "on" : ""}`} onClick={() => onChange(t.value)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[] }) {
  return (
    <div className="segmented">
      {options.map((o) => (
        <button key={o.value} className={o.value === value ? "on" : ""} onClick={() => onChange(o.value)} type="button">
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Bar({ value, max = 100, tone }: { value: number; max?: number; tone?: "accent" | "warn" }) {
  const ratio = Math.max(0, Math.min(1, max ? value / max : 0));
  return (
    <div className={`bar ${tone ?? ""}`} role="meter" aria-valuenow={value} aria-valuemax={max}>
      <span style={{ transform: `scaleX(${ratio})` }} />
    </div>
  );
}

export function Markdown({ children }: { children: string | null | undefined }) {
  if (!children) return null;
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>
        {children}
      </ReactMarkdown>
    </div>
  );
}

export function EventStatusPill({ status }: { status: string }) {
  const tone = status === "live" ? "live" : status === "submission_closed" ? "warn" : status === "results_published" ? "ok" : undefined;
  return (
    <span className="status-pill">
      <Dot tone={tone} />
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

export function PageHead({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub ? <p className="sub">{sub}</p> : null}
      </div>
      {children ? <div className="row wrap end">{children}</div> : null}
    </div>
  );
}
