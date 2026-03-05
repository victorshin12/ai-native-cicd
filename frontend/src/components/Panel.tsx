import type { ReactNode } from "react";

interface PanelProps {
  title: string;
  description?: string;
  children: ReactNode;
}

export function Panel({ title, description, children }: PanelProps) {
  return (
    <section className="rounded-2xl border border-slate-800/80 bg-slate-900/70 shadow-lg shadow-slate-950/50 overflow-hidden">
      <div className="border-b border-slate-800 px-4 md:px-5 py-3 bg-gradient-to-r from-slate-900 to-slate-900/40">
        <h2 className="text-sm font-semibold tracking-tight text-slate-100">
          {title}
        </h2>
        {description && (
          <p className="mt-0.5 text-[11px] text-slate-400">{description}</p>
        )}
      </div>
      <div className="p-4 md:p-5 text-sm text-slate-100">{children}</div>
    </section>
  );
}

