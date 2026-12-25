"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { clsx } from "clsx";

const navItems = [
  { href: "/", label: "Workspace" },
  { href: "/knowledge", label: "项目知识" },
  { href: "/rag", label: "RAG 工作室" },
  { href: "/repos", label: "Repos" },
  { href: "/action-drafts", label: "Drafts" },
  { href: "/workflow-runs", label: "Runs" },
  { href: "/workspaces", label: "Reports" },
  { href: "/code-graph", label: "Code Graph" },
  { href: "/evals", label: "Evals" }
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="min-h-screen bg-panel text-ink">
      <header className="sticky top-0 z-30 border-b border-line bg-white/95 backdrop-blur-sm">
        <div className="mx-auto flex h-13 max-w-[1600px] items-center justify-between gap-4 px-5 py-2.5">
          <div className="flex min-w-0 items-center gap-4">
            <Link href="/" className="group flex shrink-0 items-center gap-2.5 pr-1">
              <span className="grid h-7 w-7 place-items-center rounded-md bg-accent text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.16)] transition group-hover:bg-stone-800">
                <svg width="15" height="15" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <circle cx="4.5" cy="4" r="1.75" stroke="currentColor" strokeWidth="1.5" />
                  <circle cx="4.5" cy="12" r="1.75" stroke="currentColor" strokeWidth="1.5" />
                  <circle cx="11.5" cy="5.5" r="1.75" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M4.5 5.75V10.25" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  <path d="M11.5 7.25C11.5 9.5 9.2 10.25 6.25 10.25" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </span>
              <span className="text-[14px] font-semibold tracking-[-0.02em] text-ink">MergeGuard</span>
            </Link>

            <span className="h-4 w-px shrink-0 bg-line" aria-hidden="true" />

            <nav className="flex items-center gap-0.5 overflow-x-auto" aria-label="Primary navigation">
              {navItems.map((item) => {
                const active = item.href === "/" ? pathname === "/" : pathname === item.href || pathname.startsWith(`${item.href}/`);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={clsx(
                      "whitespace-nowrap rounded-md px-2.5 py-1.5 text-[13px] transition-colors",
                      active
                        ? "bg-stone-900 font-medium text-white shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                        : "font-normal text-stone-600 hover:bg-stone-100 hover:text-ink"
                    )}
                  >
                    {item.label}
                  </Link>
                );
              })}
            </nav>
          </div>

          <div className="hidden shrink-0 items-center gap-2 text-[11px] font-mono text-stone-500 xl:flex">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" aria-hidden="true" />
            <span>GOVERNANCE PLANE</span>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1600px] px-5 py-5">{children}</main>
    </div>
  );
}
