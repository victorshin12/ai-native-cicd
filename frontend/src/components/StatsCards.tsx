interface StatCardProps {
  label: string;
  value: string | number;
  description?: string;
}

export function StatCard({ label, value, description }: StatCardProps) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3 shadow-sm shadow-slate-950/50">
      <div className="text-xs font-medium text-slate-400">{label}</div>
      <div className="mt-1 text-xl font-semibold tracking-tight text-slate-50">
        {value}
      </div>
      {description && (
        <div className="mt-1 text-[11px] text-slate-500">{description}</div>
      )}
    </div>
  );
}

interface GridProps {
  children: React.ReactNode;
}

export function StatsGrid({ children }: GridProps) {
  return (
    <div className="grid gap-3 grid-cols-2 md:grid-cols-4 lg:grid-cols-6">
      {children}
    </div>
  );
}

