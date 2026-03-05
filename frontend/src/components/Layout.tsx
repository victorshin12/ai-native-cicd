import type { ReactNode } from "react";

interface LayoutProps {
  children: ReactNode;
}

export function Layout({ children }: LayoutProps) {
  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-50">
      <header className="h-16 border-b border-slate-800 bg-slate-950/80 backdrop-blur flex items-center px-4 md:px-6">
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-xl bg-gradient-to-tr from-sky-500 to-violet-500" />
          <div>
            <h1 className="text-lg font-semibold tracking-tight">
              AI-Native CI/CD Dashboard
            </h1>
          </div>
        </div>
      </header>
      <main className="flex-1 overflow-auto px-4 md:px-6 py-4 bg-gradient-to-b from-slate-950 to-slate-900">
        <div className="max-w-6xl mx-auto space-y-4">{children}</div>
      </main>
    </div>
  );
}
