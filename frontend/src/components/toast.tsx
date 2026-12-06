import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";

type Tone = "info" | "ok" | "warn" | "danger";
interface Toast {
  id: number;
  title: string;
  body?: string;
  tone: Tone;
  sticky?: boolean;
}

interface ToastApi {
  show: (toast: Omit<Toast, "id">) => void;
}

const ToastContext = createContext<ToastApi>({ show: () => undefined });

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(1);

  const dismiss = useCallback((id: number) => setToasts((list) => list.filter((t) => t.id !== id)), []);

  const show = useCallback(
    (toast: Omit<Toast, "id">) => {
      const id = next.current++;
      setToasts((list) => [...list.slice(-3), { ...toast, id }]);
      if (!toast.sticky) window.setTimeout(() => dismiss(id), toast.tone === "danger" ? 7000 : 4500);
    },
    [dismiss],
  );

  const value = useMemo(() => ({ show }), [show]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.tone}`}>
            <span className="icon">
              {t.tone === "ok" ? <CheckCircle2 size={16} strokeWidth={1.5} /> : t.tone === "info" ? <Info size={16} strokeWidth={1.5} /> : <AlertTriangle size={16} strokeWidth={1.5} />}
            </span>
            <div className="grow">
              <div className="title">{t.title}</div>
              {t.body ? <div className="body">{t.body}</div> : null}
            </div>
            <button className="btn btn-ghost btn-icon btn-sm" aria-label="Dismiss" onClick={() => dismiss(t.id)}>
              <X size={14} strokeWidth={1.5} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  return useContext(ToastContext);
}
